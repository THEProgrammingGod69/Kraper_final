"""
One paper generation run: expansion, section generation, persistence, usage
logging and progress events.

The run executes on its own thread and reports through a queue. /generate
relays the queue as Server-Sent Events (or drains it for ?stream=false), and
because the run does not depend on the HTTP connection, a client that closes
the tab mid-stream does not stop it: every section is still generated and saved.

Each section is upserted the moment it completes, so a failure (or a killed
process) keeps every section finished before it.

References are not generated. Before the sections run, the corpus chunks
retrieved for this paper plus a literature search become a numbered registry
of real sources (core/citations.py); each section may only cite what it was
shown. After the last section, the [n] markers are reconciled (invalid ones
stripped, the rest renumbered in order of first citation), the affected
sections are re-saved, and the cited sources are resolved into IEEE
references in paper_references.

Model III (core/figures) designs the paper's flowcharts and tables on its own
thread, started as soon as the answers are expanded, so it runs while Model I
writes. Once the sections and references are in, its figures and tables are
anchored to the paragraphs that discuss them (core/figures/placement.py),
before Model II, which keeps the anchors intact.

Events on the queue, as (name, data):
  start    {paper_id, total}
  section  {section_key, heading, status, completed, total, content | error}
  stage    {stage: 'model1' | 'figures' | 'model2', status: 'running' | 'done' | 'failed' | 'skipped', ...}
  figures  {status, items, placement, sections}   Model III result once placed
  originality {phase, ...}  Model II progress (detecting, detected, planned,
                            rewrote, verifying, verified)
  done     legacy /generate result + {paper_id, status, failed_sections}
  error    {error, message, paper_id}           (run aborted before finishing)
"""

import logging
import queue
import threading
import time

from collections import Counter

from config.sections import SECTION_ORDER, SECTIONS, SECTIONS_BY_KEY
from config.settings import settings
from core import citations, db
from core.originality import run_originality_pass
from core.input_expansion import expand_questionnaire, is_new_format, merge_for_generation
from config.prompts import is_hypothetical
from core.figures import placement
from core.figures.planner import plan_figures, source_text_of
from core.llm_client import get_figure_client
from core.rag_pipeline import MAX_WORKERS, PRIOR_SECTION_CHARS, build_front_matter, summarize_sources

logger = logging.getLogger(__name__)

TOTAL_SECTIONS = len(SECTIONS)
NOT_CHECKED = ('keywords', 'references')
FIGURE_WAIT_S = 240          # how long the finished text waits for Model III
TERMINAL_EVENTS = ('done', 'error')


def _elapsed_ms(start):
    return int((time.monotonic() - start) * 1000)


class GenerationRun:
    def __init__(self, pipeline, user_id, paper_id, questionnaire):
        self.pipeline = pipeline
        self.user_id = user_id
        self.paper_id = paper_id
        self.questionnaire = questionnaire
        self.model = pipeline.llm_client.model_name
        self.provider = pipeline.llm_client.provider
        self.events = queue.Queue()
        self._prompt_tokens = 0
        self._completion_tokens = 0

    def start(self):
        threading.Thread(target=self._run, name=f'paper-{self.paper_id[:8]}', daemon=True).start()
        return self

    def iter_events(self, heartbeat=None):
        """
        Yield (name, data) until the run ends. With `heartbeat` seconds set,
        yields None whenever nothing arrived in that time (for SSE keep-alives).
        """
        while True:
            try:
                item = self.events.get(timeout=heartbeat)
            except queue.Empty:
                yield None
                continue
            yield item
            if item[0] in TERMINAL_EVENTS:
                return

    # ------------------------------------------------------------------ run

    def _emit(self, name, data):
        self.events.put((name, data))

    def _log_event(self, section_key, prompt_tokens, completion_tokens, duration_ms, error):
        db.log_generation_event(
            self.user_id, self.paper_id, 'full_paper', section_key, self.model, self.provider,
            prompt_tokens, completion_tokens, duration_ms,
            error is None, str(error) if error else None,
        )

    def _expand(self, questionnaire):
        """New-format answers are expanded once before sections run (one LLM call)."""
        if not is_new_format(questionnaire):
            return questionnaire, None
        expansion = None
        expanded_fields = questionnaire.get('expanded')
        if not expanded_fields:
            started = time.monotonic()
            self._emit('stage', {'stage': 'brief', 'status': 'running'})
            try:
                expansion = expand_questionnaire(questionnaire)
            except Exception as e:
                self._log_event('input_expansion', None, None, _elapsed_ms(started), e)
                raise
            self._log_event('input_expansion', None, None, _elapsed_ms(started), None)
            expanded_fields = expansion['fields']
            self._emit('stage', {'stage': 'brief', 'status': 'done', 'degraded': expansion.get('degraded', False),
                                 'ms': _elapsed_ms(started)})
        else:
            self._emit('stage', {'stage': 'brief', 'status': 'skipped'})
        return merge_for_generation(questionnaire, expanded_fields), expansion

    def _persist(self, outcome):
        """Log the call and upsert the section. Returns an error string if saving failed."""
        section, result = outcome.section, outcome.result
        prompt_tokens = result.prompt_tokens if result else None
        completion_tokens = result.completion_tokens if result else None
        self._prompt_tokens += prompt_tokens or 0
        self._completion_tokens += completion_tokens or 0

        # Event first: it is best-effort and must survive a failing section write.
        self._log_event(section.key, prompt_tokens, completion_tokens, outcome.duration_ms, outcome.error)

        tokens_used = None
        if prompt_tokens is not None or completion_tokens is not None:
            tokens_used = (prompt_tokens or 0) + (completion_tokens or 0)
        try:
            db.upsert_section(
                self.user_id, self.paper_id, section.key, section.heading, SECTION_ORDER[section.key],
                content=result.text if result else None,
                status='generated' if outcome.ok else 'failed',
                model=self.model, provider=self.provider, tokens_used=tokens_used,
                generation_error=str(outcome.error) if outcome.error else None,
            )
        except Exception as e:
            # Keep going: the other sections can still be saved.
            logger.exception("Could not save section %s of paper %s", section.key, self.paper_id)
            return f'section generated but not saved: {e}'
        return None

    def _references(self, texts, registry, completed):
        """
        Reconcile citation markers, save the renumbered sections and the
        reference list. Returns (citation_stats, error). Mutates `texts`.
        """
        started = time.monotonic()
        section = SECTIONS_BY_KEY['references']
        try:
            new_texts, cited, stats = citations.reconcile(texts, registry, PRIOR_SECTION_CHARS)
            for key, text in new_texts.items():
                if text != texts[key]:
                    db.update_section_content(self.user_id, self.paper_id, key, text)
            texts.update(new_texts)

            rows = citations.build_reference_rows(cited)
            db.replace_paper_references(self.user_id, self.paper_id, rows)
            content = citations.references_text(rows)
            db.upsert_section(
                self.user_id, self.paper_id, section.key, section.heading, SECTION_ORDER[section.key],
                content=content, status='generated', model=None, provider=None, tokens_used=None,
            )
            texts[section.key] = content

            stats.update(
                registry=registry.summary(),
                references=len(rows),
                verified=sum(r['is_verified'] for r in rows),
                by_source=dict(Counter(r['source'] for r in rows)),
            )
            logger.info("Paper %s citations: %s", self.paper_id, stats)
            db.log_generation_event(self.user_id, self.paper_id, 'reference_lookup', None, None, None,
                                    None, None, _elapsed_ms(started), True, None)
            self._emit('section', {
                'section_key': section.key, 'heading': section.heading, 'status': 'generated',
                'completed': completed, 'total': TOTAL_SECTIONS, 'content': content,
                'citations': stats,
            })
            return stats, None
        except Exception as e:
            logger.exception("Building references for paper %s failed", self.paper_id)
            db.log_generation_event(self.user_id, self.paper_id, 'reference_lookup', None, None, None,
                                    None, None, _elapsed_ms(started), False, str(e))
            try:
                db.upsert_section(
                    self.user_id, self.paper_id, section.key, section.heading, SECTION_ORDER[section.key],
                    content=None, status='failed', model=None, provider=None, tokens_used=None,
                    generation_error=str(e),
                )
            except Exception:
                logger.exception("Could not mark references failed for paper %s", self.paper_id)
            self._emit('section', {
                'section_key': section.key, 'heading': section.heading, 'status': 'failed',
                'completed': completed, 'total': TOTAL_SECTIONS, 'error': str(e),
            })
            return None, e

    def _start_figures(self, questionnaire):
        """Start Model III on its own thread. Returns a handle for _figures()."""
        box = {}
        if not settings.FIGURES_ENABLED:
            self._emit('stage', {'stage': 'figures', 'status': 'skipped', 'reason': 'disabled'})
            return None, box

        def work():
            try:
                box['plan'] = plan_figures(get_figure_client(), questionnaire, self.questionnaire)
            except Exception as e:          # plan_figures never raises; the client factory might
                logger.exception("Model III could not start for paper %s", self.paper_id)
                box['error'] = str(e)

        thread = threading.Thread(target=work, name=f'figures-{self.paper_id[:8]}', daemon=True)
        thread.start()
        self._emit('stage', {'stage': 'figures', 'status': 'running'})
        return thread, box

    def _figures(self, handle, questionnaire, texts):
        """
        Wait for Model III, anchor its figures/tables in the text and save the
        sections that changed. Mutates `texts`. Returns the metadata block.
        Never fails the paper: without a plan the text is only cleaned up.
        """
        thread, box = handle
        started = time.monotonic()
        if thread is not None:
            thread.join(FIGURE_WAIT_S)
            if thread.is_alive():
                box = {'error': f'no plan within {FIGURE_WAIT_S}s'}
        plan = box.get('plan') or {'items': [], 'status': 'failed' if thread is not None else 'disabled',
                                   'error': box.get('error'), 'model': None, 'duration_ms': None, 'tokens': {}}
        body = {k: v for k, v in texts.items() if k not in NOT_CHECKED and v}
        try:
            new_texts, kept, report = placement.place(
                body, plan['items'], relevance=self.pipeline.relevance,
                source_text=source_text_of(questionnaire, self.questionnaire),
                hypothetical=is_hypothetical(questionnaire),
            )
        except Exception as e:
            logger.exception("Placing figures failed for paper %s", self.paper_id)
            new_texts, kept, report = body, [], {'placed': [], 'dropped': [it['id'] for it in plan['items']],
                                                 'from_text': [], 'error': str(e)}
        changed = []
        for key, text in new_texts.items():
            if text != texts.get(key):
                try:
                    db.update_section_content(self.user_id, self.paper_id, key, text)
                except Exception:
                    logger.exception("Could not save section %s with its figures", key)
                    continue
                texts[key] = text
                changed.append(key)
        if plan.get('model') and thread is not None:
            tokens = plan.get('tokens') or {}
            db.log_generation_event(
                self.user_id, self.paper_id, 'full_paper', 'figure_plan', plan['model'].get('model'),
                plan['model'].get('provider'), tokens.get('prompt'), tokens.get('completion'),
                plan.get('duration_ms'), plan['status'] in ('done', 'fallback'), plan.get('error'),
            )
        figures = {
            'items': kept,
            'status': plan['status'],
            'error': plan.get('error'),
            'model': plan.get('model'),
            'duration_ms': plan.get('duration_ms'),
            'wait_ms': _elapsed_ms(started),
            'placement': report,
        }
        self._emit('figures', {'status': plan['status'], 'items': kept, 'placement': report,
                               'sections': {k: texts[k] for k in changed}})
        self._emit('stage', {'stage': 'figures', 'status': 'done' if kept or plan['status'] != 'failed' else 'failed',
                             'figures': sum(1 for it in kept if it['kind'] == 'figure'),
                             'tables': sum(1 for it in kept if it['kind'] == 'table'),
                             'error': plan.get('error')})
        return figures

    def _model_two(self, texts, literature):
        """
        Stage 2: Model II checks the fresh paper and rewrites what is too close
        to its sources. Mutates `texts` with the rewritten sections. A failure
        here never fails the paper: the Model I draft is already saved.
        """
        wanted = self.questionnaire.get('deplagiarize')
        deplagiarize = settings.AUTO_DEPLAGIARIZE if wanted is None else bool(wanted)
        sections = [{'section_key': s.key, 'heading': s.heading, 'content': texts[s.key]}
                    for s in SECTIONS if s.key in texts and s.key not in NOT_CHECKED and texts[s.key]]
        if not sections:
            self._emit('stage', {'stage': 'model2', 'status': 'skipped', 'reason': 'no text to check'})
            return None

        self._emit('stage', {'stage': 'model2', 'status': 'running', 'mode': 'rewrite' if deplagiarize else 'check'})
        try:
            references = db.load_paper_bundle(self.user_id, self.paper_id)['references']
            out = run_originality_pass(
                self.pipeline, self.user_id, self.paper_id, sections, references, literature,
                emit=lambda phase, data: self._emit('originality', {'phase': phase, **data}),
                deplagiarize=deplagiarize,
            )
        except Exception as e:
            logger.exception("Model II failed on paper %s", self.paper_id)
            self._emit('stage', {'stage': 'model2', 'status': 'failed', 'error': str(e)})
            return None
        for key, text in out['sections'].items():
            if key in texts:
                texts[key] = text
        self._emit('stage', {'stage': 'model2', 'status': 'done', 'originality': out['originality']})
        return out

    def _run(self):
        started = time.monotonic()
        try:
            db.upsert_paper_authors(self.user_id, self.paper_id, self.questionnaire.get('authors') or [])
            db.mark_paper_status(self.user_id, self.paper_id, 'generating')
            self._emit('start', {'paper_id': self.paper_id, 'total': TOTAL_SECTIONS,
                                 'generator': self.pipeline.llm_client.get_provider_info()})
            self._emit('stage', {'stage': 'model1', 'status': 'running'})

            questionnaire, expansion = self._expand(self.questionnaire)
            # Model III works in parallel with everything below.
            figure_handle = self._start_figures(questionnaire)

            # Everything citable, numbered once for the whole paper.
            self._emit('stage', {'stage': 'retrieve', 'status': 'running'})
            retrieved = self.pipeline.retrieve_all(questionnaire)
            literature = citations.search_literature(questionnaire, relevance=self.pipeline.relevance)
            registry = citations.Registry(retrieved, literature)
            self._emit('stage', {'stage': 'retrieve', 'status': 'done',
                                 'passages': sum(len(v) for v in retrieved.values()),
                                 'literature': len(literature)})
            self._emit('stage', {'stage': 'draft', 'status': 'running'})

            outcomes, texts, failed = [], {}, []
            for outcome in self.pipeline.generate_sections(questionnaire, retrieved, registry):
                outcomes.append(outcome)
                save_error = self._persist(outcome)
                key = outcome.section.key
                event = {
                    'section_key': key,
                    'heading': outcome.section.heading,
                    'status': 'generated' if outcome.ok and not save_error else 'failed',
                    'completed': len(outcomes),
                    'total': TOTAL_SECTIONS,
                }
                if outcome.ok:
                    texts[key] = outcome.result.text
                    event['content'] = outcome.result.text
                if not outcome.ok or save_error:
                    failed.append(key)
                    event['error'] = str(outcome.error) if outcome.error else save_error
                self._emit('section', event)

            citation_stats, ref_error = self._references(texts, registry, len(outcomes) + 1)
            if ref_error:
                failed.append('references')

            figures = self._figures(figure_handle, questionnaire, texts)

            retrieved_chunks, sources, section_sources = summarize_sources(outcomes)
            metadata = {
                'model': self.model,
                'model_used': self.model,  # key the current frontend reads
                'provider': self.provider,
                'retrieved_chunks': retrieved_chunks,
                'sources': sources,
                'section_sources': section_sources,
                'processing_time_ms': _elapsed_ms(started),
                'max_workers': MAX_WORKERS,
                'failed_sections': failed,
                'citations': citation_stats,
                'figures': figures,
                # What the model was shown besides the corpus, so the plagiarism
                # checker can compare the text against these abstracts too.
                'literature': [
                    {'title': w.title, 'doi': w.doi, 'abstract': w.abstract}
                    for w in (registry.sources[n].work for n in registry.literature)
                ],
            }
            db.set_generation_metadata(self.user_id, self.paper_id, metadata)
            self._emit('stage', {'stage': 'model1', 'status': 'done', 'failed_sections': failed})

            originality = self._model_two(texts, metadata['literature'])
            if originality:
                metadata['originality'] = originality['originality']

            status = 'draft' if failed else 'generated'
            db.mark_paper_status(self.user_id, self.paper_id, status)
            # Summary row (section_key NULL) is what the full_paper quota counts;
            # a partial paper is not charged.
            db.log_generation_event(
                self.user_id, self.paper_id, 'full_paper', None, self.model, self.provider,
                self._prompt_tokens, self._completion_tokens, _elapsed_ms(started),
                not failed, f"{len(failed)} section(s) failed: {', '.join(failed)}" if failed else None,
            )

            paper_sections = {'Title and Author': build_front_matter(questionnaire)}
            for section in SECTIONS:
                if section.key in texts:
                    paper_sections[section.heading] = texts[section.key]
            result = {
                'paper_sections': paper_sections,
                'metadata': metadata,
                'paper_id': self.paper_id,
                'status': status,
                'failed_sections': failed,
                'originality': originality['originality'] if originality else None,
            }
            if expansion:
                # Hand the expansion back so the client can cache it for regeneration.
                result['expanded'] = expansion
            logger.info("Paper %s %s in %.1fs (%d/%d sections)", self.paper_id, status,
                        (time.monotonic() - started), TOTAL_SECTIONS - len(failed), TOTAL_SECTIONS)
            self._emit('done', result)

        except Exception as e:
            logger.exception("Generation of paper %s aborted: %s", self.paper_id, e)
            db.log_generation_event(
                self.user_id, self.paper_id, 'full_paper', None, self.model, self.provider,
                self._prompt_tokens, self._completion_tokens, _elapsed_ms(started), False, str(e),
            )
            try:
                # Back to draft so it is not stuck in 'generating'; saved sections stay.
                db.mark_paper_status(self.user_id, self.paper_id, 'draft')
            except Exception:
                logger.exception("Could not reset status of paper %s", self.paper_id)
            self._emit('error', {'error': 'GenerationError', 'message': str(e), 'paper_id': self.paper_id})
