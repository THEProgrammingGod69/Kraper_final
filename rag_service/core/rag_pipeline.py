"""
RAG Pipeline - Retrieval Augmented Generation

Core logic for:
1. Loading the FAISS vector store (built by core/ingest.py)
2. Per-section similarity search
3. Constructing prompts
4. Generating sections with the LLM, in parallel stages
"""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from typing import Optional

from langchain_community.vectorstores import FAISS

from .embeddings import get_embeddings
from .llm_client import LLMResult, get_llm_client
from config.prompts import SYSTEM_PROMPT, build_generation_prompt
from config.sections import SECTIONS, SECTIONS_BY_KEY, STAGES
from config.settings import settings
from core.text_cleanup import clean_section

logger = logging.getLogger(__name__)

# Configuration
FAISS_INDEX_PATH = settings.FAISS_INDEX_PATH
EMBEDDING_MODEL = settings.EMBEDDING_MODEL
TOP_K = settings.TOP_K_RETRIEVAL
# Distinct sources a section is asked to cite (capped by what it was given).
CITE_TARGETS = {'related_work': 10, 'introduction': 5, 'methodology': 3, 'experimental_setup': 2,
                'results_and_discussion': 3, 'limitations_and_future_scope': 2}
INDEX_META_FILE = 'index_meta.json'

# Concurrent LLM calls. FastRouter publishes no fixed RPM/TPM figure (limits are
# per project/key in its dashboard); check those before raising this.
MAX_WORKERS = 4

# Characters of each earlier section shown to a stage-2 section.
PRIOR_SECTION_CHARS = 2000
# The embedder truncates at 256 tokens; longer queries only dilute.
MAX_QUERY_CHARS = 1000

# FAISS returns its top-k whatever they are, so chunks further than this
# (squared L2 on unit vectors, = 2 - 2*cosine) are dropped as unrelated.
# Calibrated on the 82-paper corpus: on-topic hits 0.43-0.85, off-topic
# queries (supply chain, inventory, crop yield) 0.975-1.45.
MAX_DISTANCE = 0.9

NO_CONTEXT = ("No excerpts from the local paper corpus matched this section. Write from general "
              "academic knowledge, and do not attribute any statement to a source that is not "
              "in the citable list.")


@dataclass
class SectionOutcome:
    """One finished LLM call. Exactly one of result / error is set."""
    section: object
    result: Optional[LLMResult]
    error: Optional[Exception]
    duration_ms: int
    sources: list = field(default_factory=list)

    @property
    def ok(self):
        return self.error is None


class RAGPipeline:
    """
    Main RAG pipeline for academic text generation
    """

    def __init__(self):
        """
        Initialize the RAG pipeline with vector store and LLM client
        """
        logger.info("Initializing RAG pipeline")

        self.vectorstore = None
        self.index_meta = None
        self.index_status = 'missing'
        self.index_error = None

        # Load embeddings model (ONNX via fastembed, CPU only)
        logger.info("Loading embeddings: %s", EMBEDDING_MODEL)
        self.embeddings = get_embeddings()

        self._load_index()

        # Initialize LLM client
        self.llm_client = get_llm_client()

        logger.info("RAG pipeline ready (retrieval %s)", 'ON' if self.vectorstore else 'OFF')

    def _load_index(self):
        logger.info("Loading FAISS index: %s", FAISS_INDEX_PATH)
        if not (FAISS_INDEX_PATH / 'index.faiss').exists():
            logger.warning("FAISS index not found at %s. Starting in pure LLM mode (no RAG).", FAISS_INDEX_PATH)
            return

        meta_path = FAISS_INDEX_PATH / INDEX_META_FILE
        if meta_path.exists():
            self.index_meta = json.loads(meta_path.read_text(encoding='utf-8'))
            built_with = self.index_meta.get('embedding_model')
            if built_with != EMBEDDING_MODEL:
                # Vectors from another model are meaningless to this one's queries.
                self.index_status = 'model_mismatch'
                self.index_error = f'index built with {built_with}, service uses {EMBEDDING_MODEL}; re-run core/ingest.py'
                logger.error("FAISS index not loaded: %s", self.index_error)
                return
        else:
            logger.warning("%s missing; index provenance unknown (re-run core/ingest.py)", meta_path.name)

        try:
            self.vectorstore = FAISS.load_local(
                str(FAISS_INDEX_PATH),
                self.embeddings,
                allow_dangerous_deserialization=True  # our own index.pkl, built by core/ingest.py
            )
            self.index_status = 'loaded'
            logger.info("FAISS index loaded: %d chunks", self.vectorstore.index.ntotal)
        except Exception as e:
            self.index_status = 'load_failed'
            self.index_error = str(e)
            logger.warning("Failed to load FAISS index: %s", e)

    # ------------------------------------------------------------------ status

    def rag_status(self):
        """What /health/rag reports. Runs one real search to prove retrieval works."""
        status = {
            'retrieval_live': False,
            'index_status': self.index_status,
            'chunk_count': self.vectorstore.index.ntotal if self.vectorstore else 0,
            'embedding_model': EMBEDDING_MODEL,
            'top_k': TOP_K,
            'index_meta': self.index_meta,
        }
        if self.index_error:
            status['error'] = self.index_error
        if self.vectorstore:
            try:
                started = time.monotonic()
                hits = self.vectorstore.similarity_search('neural language model', k=1)
                status['probe_ms'] = int((time.monotonic() - started) * 1000)
                status['retrieval_live'] = bool(hits)
                if hits:
                    status['probe_hit'] = _source_of(hits[0])
            except Exception as e:
                status['error'] = f'probe search failed: {e}'
        return status

    # --------------------------------------------------------------- retrieval

    @staticmethod
    def section_query(questionnaire, section):
        """Search query tuned to one section: its hint plus its most relevant fields."""
        parts = [section.query_hint]
        for key in section.query_fields:
            value = questionnaire.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
        return '. '.join(parts)[:MAX_QUERY_CHARS]

    def retrieve_for_section(self, questionnaire, section, top_k=TOP_K):
        """
        Chunks relevant to one section: [{source, page, title, text, distance}].
        Empty when nothing in the corpus is close enough (see MAX_DISTANCE).
        """
        if not self.vectorstore or not section.llm:
            return []

        query = self.section_query(questionnaire, section)
        try:
            hits = self.vectorstore.similarity_search_with_score(query, k=top_k)
        except Exception as e:
            logger.warning("Vector search error for %s: %s", section.key, e)
            return []

        chunks = []
        for doc, distance in hits:
            if distance <= MAX_DISTANCE:
                chunks.append({**_source_of(doc), 'text': doc.page_content, 'distance': round(float(distance), 3)})
        return chunks

    def retrieve_all(self, questionnaire):
        """Per-section retrieval for the whole paper. Cheap and local."""
        retrieved = {s.key: self.retrieve_for_section(questionnaire, s) for s in SECTIONS}
        logger.info("Retrieved %d relevant chunks across %d sections",
                    sum(len(c) for c in retrieved.values()), sum(1 for c in retrieved.values() if c))
        return retrieved

    def relevance(self, query, texts):
        """Cosine similarity of each text to the query (the embeddings are unit length)."""
        q = self.embeddings.embed_query(query)
        return [sum(a * b for a, b in zip(q, d)) for d in self.embeddings.embed_documents(texts)]

    @staticmethod
    def section_context(section, chunks, registry):
        """Corpus excerpts, each labelled with the citation number of its paper."""
        if not chunks:
            return NO_CONTEXT
        blocks = []
        for chunk in chunks:
            number = registry.number_for_file(chunk['source'])
            label = chunk['title'] or chunk['source']
            blocks.append(f"[{number}] Excerpt from \"{label}\", p. {chunk['page']}:\n{chunk['text']}")
        return "\n\n---\n\n".join(blocks)

    @staticmethod
    def citation_rules(section, registry):
        if not section.cites:
            return "Do not include any citation markers in this section."
        allowed = sorted(registry.shown.get(section.key, ()))
        if not allowed:
            return ("No citable sources are available for this section: do not include any [n] citation "
                    "markers, author-year citations or reference list.")
        numbers = ', '.join(f'[{n}]' for n in allowed)
        rules = (f"CITATIONS: the only sources you may cite are {numbers}. Cite one as [n] only for a statement "
                 "its excerpt or abstract above supports; write a statement without a citation when none fits. "
                 "Never invent citations, reference numbers, authors or publication details, and do not write "
                 "a reference list.")
        # A paper that cites four works reads as unresearched; IEEE papers of this length cite 15-25.
        target = min(CITE_TARGETS.get(section.key, 0), len(allowed))
        if target >= 2:
            rules += (f" Ground this section in the literature: cite at least {target} different sources from the "
                      "list, spread over the section, each where its abstract or excerpt supports the sentence.")
            if section.key == 'related_work':
                rules += (" Discuss most of the listed works in turn, a sentence or two each on what it does and "
                          "where it falls short, grouped by approach.")
        return rules

    # -------------------------------------------------------------- generation

    def _generate_one(self, questionnaire, section, context, sources, prior_sections, literature, rules):
        """One section's LLM call. Never raises: failures come back in the outcome."""
        user_prompt = build_generation_prompt(questionnaire, context, section.heading, prior_sections,
                                              literature=literature, citation_rules=rules)
        started = time.monotonic()
        try:
            result = self.llm_client.complete(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
                max_tokens=section.max_tokens,
                temperature=0.3
            )
            error = None
            # Chatter, echoed titles and abstract labels never reach the paper.
            cleaned = clean_section(section.key, section.heading, result.text)
            if cleaned != result.text:
                result = replace(result, text=cleaned)
            if not (cleaned or '').strip():
                result, error = None, ValueError('the model returned no usable text')
        except Exception as e:
            result, error = None, e
        return SectionOutcome(section, result, error, int((time.monotonic() - started) * 1000), sources)

    def generate_sections(self, questionnaire, retrieved, registry):
        """
        Generate every LLM-written section, yielding a SectionOutcome as each
        one finishes. `retrieved` comes from retrieve_all(); `registry`
        (core/citations.py) numbers the sources each section may cite.

        Stage 1 sections run in parallel (MAX_WORKERS at a time); stage 2 starts
        once stage 1 is done and sees the stage-1 text it lists in `prior`.
        References are not generated here. A failed section is yielded with its
        error and the run continues, so the caller can keep everything that
        succeeded.
        """
        logger.info("Starting full paper generation")
        literature = registry.literature_block()

        written = {}
        pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix='section')
        try:
            for stage in STAGES:
                futures = []
                for section in (s for s in SECTIONS if s.stage == stage and s.llm):
                    chunks = retrieved.get(section.key, [])
                    sources = [{k: c[k] for k in ('source', 'page', 'title')} for c in chunks]
                    prior = {
                        SECTIONS_BY_KEY[k].heading: written[k][:PRIOR_SECTION_CHARS]
                        for k in section.prior if k in written
                    }
                    futures.append(pool.submit(
                        self._generate_one, questionnaire, section,
                        self.section_context(section, chunks, registry), sources, prior,
                        literature if section.cites else None, self.citation_rules(section, registry),
                    ))

                for future in as_completed(futures):
                    outcome = future.result()
                    if outcome.ok:
                        written[outcome.section.key] = outcome.result.text
                        logger.info("Section %s completed in %dms (%d chars)",
                                    outcome.section.key, outcome.duration_ms, len(outcome.result.text))
                    else:
                        logger.error("Section %s failed after %dms: %s",
                                     outcome.section.key, outcome.duration_ms, outcome.error)
                    yield outcome
        finally:
            # If the consumer stops early, do not start sections nobody will read.
            pool.shutdown(wait=False, cancel_futures=True)


def _source_of(doc):
    return {
        'source': doc.metadata.get('source', 'unknown'),
        'page': doc.metadata.get('page'),
        'title': doc.metadata.get('title'),
    }


def summarize_sources(outcomes):
    """(retrieved_chunks, unique sources, per-section sources) across a run."""
    per_section = {o.section.key: o.sources for o in outcomes}
    unique = []
    seen = set()
    for sources in per_section.values():
        for src in sources:
            key = (src['source'], src['page'])
            if key not in seen:
                seen.add(key)
                unique.append(src)
    total = sum(len(s) for s in per_section.values())
    return total, unique, per_section


def build_front_matter(questionnaire):
    """Title and author block, built by hand (not generated)."""
    authors = questionnaire.get('authors', [])
    # Fallback for old single-author format or empty
    if not authors:
        authors = [{
            'name': questionnaire.get('author_name', '[Author Name]'),
            'department': questionnaire.get('author_department', ''),
            'institution': questionnaire.get('author_institution', ''),
            'email': questionnaire.get('author_email', '')
        }]

    author_lines = []
    for auth in authors:
        name = auth.get('name', '')
        dept = auth.get('department', '')
        inst = auth.get('institution', '')
        email = auth.get('email', '')

        # IEEE Format: Name, Affiliation, Email, stacked
        parts = [name]
        if dept or inst:
            parts.append(f"{dept}, {inst}".strip(", "))
        if email:
            parts.append(email)

        author_lines.append("\n".join(parts))

    author_block = "\n\nAND\n\n".join(author_lines)

    return f"""
{questionnaire.get('research_topic', 'Research Paper Title').upper()}

{author_block}
""".strip()


# Singleton instance
_rag_pipeline_instance = None

def get_rag_pipeline():
    """
    Returns a singleton instance of the RAG pipeline
    """
    global _rag_pipeline_instance
    if _rag_pipeline_instance is None:
        _rag_pipeline_instance = RAGPipeline()
    return _rag_pipeline_instance
