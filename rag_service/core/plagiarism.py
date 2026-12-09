"""
Plagiarism (originality) checker for generated papers.

Three mechanisms, cheapest first. None of them is trained here: hashing and
alignment are exact algorithms, and the paraphrase step uses pretrained models
(the MiniLM embedder the retriever already loads, plus a paraphrase
cross-encoder), both on CPU through ONNX.

1. Verbatim fingerprints (MOSS-style winnowing).
   Text is lowercased, citation markers and inline math are masked, and it is
   cut into overlapping K-word shingles. Each shingle is hashed (blake2b, so
   hashes are stable across processes and can be saved). For the corpus only a
   winnowed sample is kept: the minimum hash of every W consecutive shingles.
   That guarantees any shared run of K + W - 1 words is found, at a fraction
   of the storage. The index is built from the FAISS docstore and saved next
   to it as fingerprints.npz. Its job is to find WHICH chunks a section shares
   text with, out of all 5.7k, in one vectorised lookup.

2. Span alignment.
   For each candidate chunk, difflib aligns the section's words with the
   chunk's words; every matching run of MIN_SPAN_WORDS or more is a copied
   span, with character offsets into the section (for highlighting) and the
   source text it matches. Per source, the share of the section's K-word
   shingles that also occur in that source is reported (`shingle_overlap`).

3. Paraphrase.
   Each sentence not already covered by a verbatim span is embedded; FAISS
   finds the nearest chunks; the sentence is compared with every sentence of
   those chunks (cosine). Chunk sentences are embedded once, ahead of time,
   into sentence_vectors.npz next to the FAISS index (SentenceVectors), so a
   check only embeds the paper's own sentences. It is a paraphrase when EITHER
     a) the cosine reaches PARAPHRASE_THRESHOLD and enough of its content
        words occur in that source sentence (PARAPHRASE_MIN_LEXICAL), or
     b) a paraphrase cross-encoder (settings.PLAGIARISM_CROSS_ENCODER), which
        reads both sentences together, judges one of the closest
        CROSS_ENCODER_TOP_K source sentences a paraphrase.
   Both rules were chosen on data/plagiarism_calibration.jsonl; see the note
   at PARAPHRASE_THRESHOLD and `python core/plagiarism.py calibrate`.

Citations decide the verdict (core/citations.py numbers and paper_references):
  uncited_copy        verbatim, source not cited in that sentence      (flag)
  needs_quotes        verbatim, source cited but text not in quotes    (flag)
  uncited_paraphrase  paraphrase, source not cited                     (flag)
  cited_paraphrase    paraphrase, source cited                         (ok)
  quoted              verbatim inside quotation marks                  (ok)

Re-calibrate the paraphrase thresholds whenever the embedding model or the
corpus changes, with best_paraphrases() on labelled pairs.

CLI (from rag_service/):
    python core/plagiarism.py build-index [--force]
                                               build the sentence index (core/corpus_index.py)
    python core/plagiarism.py build            rebuild fingerprints.npz
    python core/plagiarism.py build-vectors    rebuild sentence_vectors.npz (a few minutes)
    python core/plagiarism.py download         fetch the cross-encoder (render.yaml build step)
    python core/plagiarism.py check FILE.txt   check a text file against the corpus
    python core/plagiarism.py calibrate        score the labelled set, print the threshold grid
    python core/plagiarism.py make-dataset N   ask the LLM for paraphrases of N corpus sentences
                                               (and look-alike non-paraphrases), append to the set
"""

import difflib
import hashlib
import json
import logging
import re
import sys
import threading
import time
import zlib
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.append(str(Path(__file__).parent.parent))

logger = logging.getLogger(__name__)

CHECKER_VERSION = 'plagiarism-2'

K = 8                         # words per shingle
W = 4                         # winnowing window: shared runs of K+W-1 = 11 words are always found
MIN_SPAN_WORDS = 8            # shortest aligned run reported as copied
COMMON_SHINGLE_POSTINGS = 25  # a fingerprint in more chunks than this is stock phrasing; ignored
MAX_CANDIDATE_CHUNKS = 12     # chunks aligned per section (most shared fingerprints first)

# Paraphrase rules, chosen on data/plagiarism_calibration.jsonl (2026-12-03:
# 32 hand-written paraphrases of corpus sentences, 26 sentences that must not be
# flagged: 12 generic on-topic, 14 that reuse a source's terms for a different
# claim, e.g. "LDA is applied to the complaint logs"):
#   cosine >= 0.85 alone                   20/32 caught   0/26 false alarms
#   cosine >= 0.72 alone                   31/32          3/26
#   rule a: cosine >= 0.78 and lex >= 0.5  20/32          0/26
#   rule b: quora cross-encoder >= 0.5     22/32          0/26
#   a OR b                                 23/32          0/26   (chosen)
#   synonym-aware lex (word vectors)       21/32          1/26   (not used)
#   STS-B cross-encoders                   up to 28/32    3-25/26 (not used)
# MiniLM scores topic as much as meaning, so cosine alone cannot tell a generic
# "attention lets models focus on relevant input" (0.81 vs the Transformer
# paper) from a real paraphrase. The quora cross-encoder is near-binary: every
# non-paraphrase scored <= 0.40, most paraphrases >= 0.88. Heavy rewordings
# (whole sentence restructured) are still mostly missed: 1/4.
PARAPHRASE_THRESHOLD = 0.78   # rule a: cosine, MiniLM
PARAPHRASE_MIN_LEXICAL = 0.5  # rule a: share of the sentence's content words also in the source sentence
CROSS_ENCODER_THRESHOLD = 0.5  # rule b: cross-encoder probability
CROSS_ENCODER_MIN_COSINE = 0.70  # rule b runs only for sentences this close to some source (speed)
CROSS_ENCODER_TOP_K = 2       # source sentences the cross-encoder reads per sentence
PARAPHRASE_NEIGHBOURS = 8     # chunks searched per sentence (a sentence vs a 1000-char chunk scores low)
PARAPHRASE_MAX_DISTANCE = 1.2  # squared L2 sentence->chunk; beyond this the chunk is unrelated
MIN_SENTENCE_WORDS = 6
LONG_SOURCE_SENTENCE = 40     # PDF "sentences" longer than this (glued headers, lists) are windowed
SOURCE_WINDOW, SOURCE_STRIDE = 25, 12
COVERED_SENTENCE_SHARE = 0.5  # a sentence this much inside verbatim spans skips the paraphrase step

SKIP_SECTIONS = {'references': 'reference list', 'keywords': 'keyword list'}
FLAGGED_VERDICTS = ('uncited_copy', 'needs_quotes', 'uncited_paraphrase')

FINGERPRINT_FILE = 'fingerprints.npz'
SENTENCE_VECTOR_FILE = 'sentence_vectors.npz'
SECTION_CACHE_SIZE = 96         # analysed sections kept (about 8 papers)

# Sentence bank: every corpus chunk's source_units() embedded ahead of time
# (python core/plagiarism.py build-bank, run in the Render build). Without it
# the paraphrase layer embeds ~5-8k chunk sentences on a paper's first check,
# which took ~7 minutes on Render's free 0.1-CPU instance.
BANK_VERSION = 1
BANK_DIRNAME = 'sentence_bank'
EMBED_CACHE_SIZE = 6000       # paper sentences kept embedded (detect -> verify re-check)

# [3]  [1, 4]  [2-5]: same shapes as core/citations.py
_CITATION = re.compile(r'\[(\d{1,3}(?:\s*[,–—-]\s*\d{1,3})*)\]')
_MATH = re.compile(r'\$\$.+?\$\$|\$[^$\n]+\$|\\\[.+?\\\]|\\\(.+?\\\)', re.S)
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
_FLOAT_TOKEN = re.compile(r'\[\[[^\[\]\n]{1,80}\]\]')   # [[FIGURE fig1]], [[ref:tab1]]
_QUOTED = re.compile(r'"[^"\n]{12,}"|“[^”\n]{12,}”')


# =============================================================================
# Text primitives
# =============================================================================

def _mask(text, pattern):
    """Blank out matches with spaces so character offsets are unchanged."""
    return pattern.sub(lambda m: ' ' * len(m.group(0)), text)


def tokenize(text):
    """[(word_lower, start, end)] over the text, ignoring citation markers and math."""
    masked = _mask(_mask(_mask(text or '', _FLOAT_TOKEN), _CITATION), _MATH)
    return [(m.group(0).lower(), m.start(), m.end()) for m in _WORD.finditer(masked)]


def clean_source(text):
    """PDF chunk text: rejoin hyphenated line breaks, collapse whitespace."""
    text = re.sub(r'(\w)-\s*\n\s*(\w)', r'\1\2', text or '')
    return re.sub(r'\s+', ' ', text).strip()


def _hash(words):
    return int.from_bytes(hashlib.blake2b(' '.join(words).encode('utf-8'), digest_size=8).digest(), 'little')


def shingle_hashes(words, k=K):
    return [_hash(words[i:i + k]) for i in range(len(words) - k + 1)]


def winnow(hashes, w=W):
    """Indices of the winnowed fingerprints: rightmost minimum of every window of w."""
    if not hashes:
        return []
    if len(hashes) <= w:
        m = min(hashes)
        return [max(i for i, h in enumerate(hashes) if h == m)]
    selected, last = [], -1
    for start in range(len(hashes) - w + 1):
        window = hashes[start:start + w]
        m = min(window)
        idx = start + max(i for i, h in enumerate(window) if h == m)
        if idx != last:
            selected.append(idx)
            last = idx
    return selected


def split_sentences(text):
    """[(start, end)] of sentences, by line, then at sentence-ending punctuation."""
    out = []
    for line in re.finditer(r'[^\n]+', text or ''):
        pos = line.start()
        for piece in re.split(r'(?<=[.!?])\s+(?=["“(\[]?[A-Z0-9])', line.group()):
            start = text.find(piece, pos)
            end = start + len(piece)
            pos = end
            stripped = piece.strip()
            if stripped:
                lead = len(piece) - len(piece.lstrip())
                out.append((start + lead, start + lead + len(stripped)))
    return out


def source_units(text):
    """
    Comparable pieces of a source: its sentences, with over-long ones (PDF
    title + authors + first sentence glued together, run-on lists) cut into
    overlapping SOURCE_WINDOW-word windows so one sentence is not drowned out.
    """
    units = []
    for a, b in split_sentences(text):
        sentence = text[a:b]
        words = list(_WORD.finditer(sentence))
        if len(words) < MIN_SENTENCE_WORDS:
            continue
        if len(words) <= LONG_SOURCE_SENTENCE:
            units.append(sentence)
            continue
        starts = list(range(0, len(words) - SOURCE_WINDOW + 1, SOURCE_STRIDE))
        if starts[-1] != len(words) - SOURCE_WINDOW:
            starts.append(len(words) - SOURCE_WINDOW)
        for i in starts:
            units.append(sentence[words[i].start():words[i + SOURCE_WINDOW - 1].end()])
    return units


_STOP = frozenset('''a about above after again against all also an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further had has have having he her
here hers him his how i if in into is it its itself just may might more most must no nor not now of off on once only
or other our ours out over own same she should so some such than that the their theirs them then there these they
this those through to too under until up very was we were what when where which while who whom why will with would
you your yours paper work approach proposed propose method methods model models using used use based new show shows
results study'''.split())


def content_stems(text):
    """Crude stems (first 6 letters) of the non-stopword words: 'recurrence'/'recurrent' -> 'recurr'."""
    return {w[:6] for w in (m.group(0).lower() for m in _WORD.finditer(text or ''))
            if len(w) > 2 and w not in _STOP and not w.isdigit()}


def lexical_overlap(sentence, source):
    """Share of the sentence's content stems that also occur in the source text."""
    mine = content_stems(sentence)
    return len(mine & content_stems(source)) / len(mine) if mine else 0.0


def citation_numbers(text):
    numbers = set()
    for m in _CITATION.finditer(text or ''):
        for part in re.split(r'\s*,\s*', m.group(1)):
            bounds = [int(b) for b in re.split(r'\s*[–—-]\s*', part) if b]
            if len(bounds) == 2 and 0 < bounds[0] < bounds[1] <= bounds[0] + 20:
                numbers.update(range(bounds[0], bounds[1] + 1))
            elif bounds:
                numbers.add(bounds[0])
    numbers.discard(0)
    return numbers


def _unit(rows):
    arr = np.asarray(rows, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[None, :]
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


def _pct(part, whole):
    return round(100.0 * part / whole, 1) if whole else 0.0


# =============================================================================
# Corpus fingerprint index
# =============================================================================

class CorpusFingerprints:
    """Sorted winnowed hashes of every FAISS chunk, with the chunk each came from."""

    def __init__(self, hashes, chunk_ids, chunk_count):
        self.hashes = hashes          # uint64, sorted
        self.chunk_ids = chunk_ids    # int32, aligned with hashes
        self.chunk_count = chunk_count

    @classmethod
    def build(cls, texts):
        started = time.monotonic()
        hashes, ids = [], []
        for i, text in enumerate(texts):
            words = [t[0] for t in tokenize(clean_source(text))]
            h = shingle_hashes(words)
            for j in winnow(h):
                hashes.append(h[j])
                ids.append(i)
        h_arr = np.array(hashes, dtype=np.uint64)
        id_arr = np.array(ids, dtype=np.int32)
        order = np.argsort(h_arr, kind='stable')
        logger.info("Built %d fingerprints for %d chunks in %.1fs",
                    len(h_arr), len(texts), time.monotonic() - started)
        return cls(h_arr[order], id_arr[order], len(texts))

    def save(self, path):
        np.savez_compressed(path, hashes=self.hashes, chunk_ids=self.chunk_ids,
                            meta=np.array(json.dumps({'k': K, 'w': W, 'chunk_count': self.chunk_count,
                                                      'version': CHECKER_VERSION})))

    @classmethod
    def load(cls, path, expected_chunks):
        """The saved index, or None if missing or built with other settings."""
        if not Path(path).exists():
            return None
        data = np.load(path)
        meta = json.loads(str(data['meta']))
        if meta.get('k') != K or meta.get('w') != W or meta.get('chunk_count') != expected_chunks:
            logger.warning("%s is stale (%s); rebuilding", Path(path).name, meta)
            return None
        return cls(data['hashes'], data['chunk_ids'], meta['chunk_count'])

    def candidates(self, hashes):
        """Counter {chunk_id: shared fingerprints} for a section's shingle hashes."""
        if not hashes or not len(self.hashes):
            return Counter()
        q = np.unique(np.array(hashes, dtype=np.uint64))
        left = np.searchsorted(self.hashes, q, side='left')
        right = np.searchsorted(self.hashes, q, side='right')
        counts = Counter()
        for lo, hi in zip(left[right > left], right[right > left]):
            ids = set(self.chunk_ids[lo:hi].tolist())
            if len(ids) > COMMON_SHINGLE_POSTINGS:
                continue
            counts.update(ids)
        return counts


class SentenceBank:
    """
    Pre-embedded corpus sentences: unique source_units() across all chunks,
    their unit vectors (float16, memory-mapped), and each chunk's unit ids.
    """

    FILES = ('manifest.json', 'units.json', 'chunks.npz', 'vectors.npy')

    def __init__(self, units, offsets, ids, vectors):
        self.units, self.offsets, self.ids, self.vectors = units, offsets, ids, vectors

    def chunk(self, cid):
        idx = self.ids[self.offsets[cid]:self.offsets[cid + 1]]
        if not len(idx):
            return [], np.zeros((0, self.vectors.shape[1]), np.float32)
        return [self.units[i] for i in idx], _unit(np.asarray(self.vectors[idx], dtype=np.float32))

    @staticmethod
    def expected_manifest(chunk_count, index_dir, embedding_model):
        return {
            'version': BANK_VERSION, 'chunks': chunk_count, 'embedding_model': embedding_model,
            'index_sha256': _file_sha256(Path(index_dir) / 'index.faiss'),
            'units_config': [MIN_SENTENCE_WORDS, LONG_SOURCE_SENTENCE, SOURCE_WINDOW, SOURCE_STRIDE],
        }

    @classmethod
    def load(cls, bank_dir, chunk_count, index_dir, embedding_model):
        bank_dir = Path(bank_dir)
        try:
            manifest = json.loads((bank_dir / 'manifest.json').read_text(encoding='utf-8'))
            want = cls.expected_manifest(chunk_count, index_dir, embedding_model)
            if {k: manifest.get(k) for k in want} != want:
                logger.warning("Sentence bank in %s is stale (corpus, model or splitting changed); "
                               "run core/plagiarism.py build-bank", bank_dir)
                return None
            units = json.loads((bank_dir / 'units.json').read_text(encoding='utf-8'))
            chunks = np.load(bank_dir / 'chunks.npz')
            vectors = np.load(bank_dir / 'vectors.npy', mmap_mode='r')
        except FileNotFoundError:
            logger.warning("No sentence bank in %s: the first check of each paper will be slow "
                           "(run core/plagiarism.py build-bank)", bank_dir)
            return None
        except (OSError, ValueError, KeyError) as e:
            logger.warning("Could not load sentence bank from %s: %s", bank_dir, e)
            return None
        bank = cls(units, chunks['offsets'], chunks['ids'], vectors)
        logger.info("Sentence bank loaded: %d unique sentences for %d chunks", len(units), chunk_count)
        return bank


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def build_sentence_bank(store, embeddings, index_dir, bank_dir, embedding_model, batch=256):
    """Embed every chunk's source units once and write the bank (atomically)."""
    import os
    import shutil
    started = time.monotonic()
    docs = chunk_texts(store)
    uniq, ids, offsets = {}, [], [0]
    for d in docs:
        for u in source_units(d.page_content):
            ids.append(uniq.setdefault(u, len(uniq)))
        offsets.append(len(ids))
    units = list(uniq)
    vectors = None
    for i in range(0, len(units), batch):
        part = _unit(embeddings.embed_documents(units[i:i + batch])).astype(np.float16)
        if vectors is None:
            vectors = np.empty((len(units), part.shape[1]), np.float16)
        vectors[i:i + len(part)] = part
        if (i // batch) % 20 == 0:
            logger.info("sentence bank: %d/%d embedded (%.0fs)", i + len(part), len(units), time.monotonic() - started)
    if vectors is None:
        vectors = np.zeros((0, 384), np.float16)
    bank_dir = Path(bank_dir)
    tmp = bank_dir.with_name(bank_dir.name + '.tmp')
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    (tmp / 'units.json').write_text(json.dumps(units, ensure_ascii=False), encoding='utf-8')
    np.savez(tmp / 'chunks.npz', offsets=np.asarray(offsets, np.int64), ids=np.asarray(ids, np.int32))
    np.save(tmp / 'vectors.npy', vectors)
    manifest = SentenceBank.expected_manifest(len(docs), index_dir, embedding_model)
    manifest.update(units=len(units), unit_refs=len(ids), seconds=round(time.monotonic() - started, 1))
    (tmp / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    shutil.rmtree(bank_dir, ignore_errors=True)
    os.replace(tmp, bank_dir)
    return manifest


def chunk_texts(vectorstore):
    """Every chunk's Document, in FAISS position order."""
    mapping = vectorstore.index_to_docstore_id
    return [vectorstore.docstore.search(mapping[i]) for i in range(vectorstore.index.ntotal)]


def save_fingerprints(vectorstore, index_dir):
    """Build and save fingerprints.npz for a FAISS store (called by core/ingest.py)."""
    docs = chunk_texts(vectorstore)
    fp = CorpusFingerprints.build([d.page_content for d in docs])
    fp.save(Path(index_dir) / FINGERPRINT_FILE)
    return fp


# =============================================================================
# Precomputed source-sentence vectors
# =============================================================================

def _embedding_model_name():
    from config.settings import settings
    return settings.EMBEDDING_MODEL


class SentenceVectors:
    """
    MiniLM vectors of every chunk's source_units(), embedded once and saved
    next to the FAISS index as sentence_vectors.npz.

    The paraphrase step compares each paper sentence with every unit of its
    nearest chunks: about 5k units for one paper. Embedding them on the fly
    was ~95% of a check on a fresh process (98 s of 98 s on a 20-core laptop,
    far more on a small host), and it ran again for every new chunk a
    rewrite came near. Looking them up instead gives the same vectors.

    Stored as int8 with one scale per row, a quarter of float32; the cosine
    error is below 0.001, far inside every threshold's margin. Each chunk
    keeps a CRC32 of its units, so a chunk whose text or unit splitting has
    changed since the build is embedded on the fly as before instead of
    getting stale vectors.
    """

    VERSION = 1

    def __init__(self, codes, scales, offsets, checksums):
        self.codes = codes            # int8 [units, dim]
        self.scales = scales          # float32 [units]
        self.offsets = offsets        # int64 [chunks + 1]: chunk i owns rows offsets[i]:offsets[i+1]
        self.checksums = checksums    # uint32 [chunks]

    @staticmethod
    def checksum(units):
        return zlib.crc32('\x1e'.join(units).encode('utf-8'))

    @classmethod
    def build(cls, texts, embeddings, batch=64):
        started = time.monotonic()
        units = [source_units(clean_source(t)) for t in texts]
        flat = [u for chunk in units for u in chunk]
        offsets = np.zeros(len(units) + 1, dtype=np.int64)
        offsets[1:] = np.cumsum([len(chunk) for chunk in units])
        # Similar lengths per batch: less padding, about twice as fast.
        order = sorted(range(len(flat)), key=lambda i: len(flat[i]))
        vectors = None
        for start in range(0, len(order), batch):
            rows = order[start:start + batch]
            vecs = _unit(embeddings.embed_documents([flat[i] for i in rows]))
            if vectors is None:
                vectors = np.zeros((len(flat), vecs.shape[1]), dtype=np.float32)
            vectors[rows] = vecs
            if start // batch % 100 == 0:
                logger.info("Embedded %d / %d source units", start + len(rows), len(flat))
        if vectors is None:
            vectors = np.zeros((0, 1), dtype=np.float32)
        scales = np.abs(vectors).max(axis=1) / 127.0 if len(vectors) else np.zeros(0, np.float32)
        scales[scales == 0] = 1.0
        codes = np.clip(np.rint(vectors / scales[:, None]), -127, 127).astype(np.int8)
        checksums = np.array([cls.checksum(chunk) for chunk in units], dtype=np.uint32)
        logger.info("Embedded %d source units of %d chunks in %.0fs",
                    len(flat), len(texts), time.monotonic() - started)
        return cls(codes, scales.astype(np.float32), offsets, checksums)

    def save(self, path, model):
        np.savez_compressed(path, codes=self.codes, scales=self.scales, offsets=self.offsets,
                            checksums=self.checksums,
                            meta=np.array(json.dumps({'model': model, 'chunk_count': len(self.checksums),
                                                      'units': int(len(self.codes)), 'version': self.VERSION})))

    @classmethod
    def load(cls, path, expected_chunks, model):
        """The saved vectors, or None if missing or built for another corpus or model."""
        if not Path(path).exists():
            return None
        data = np.load(path)
        meta = json.loads(str(data['meta']))
        if (meta.get('version') != cls.VERSION or meta.get('model') != model
                or meta.get('chunk_count') != expected_chunks):
            logger.warning("%s is stale (%s); source sentences will be embedded on the fly", Path(path).name, meta)
            return None
        return cls(data['codes'], data['scales'], data['offsets'], data['checksums'])

    def get(self, chunk_id, units):
        """Unit vectors for a chunk's units, or None if they were built from other text."""
        if not 0 <= chunk_id < len(self.checksums):
            return None
        lo, hi = int(self.offsets[chunk_id]), int(self.offsets[chunk_id + 1])
        if hi - lo != len(units) or int(self.checksums[chunk_id]) != self.checksum(units):
            return None
        return _unit(self.codes[lo:hi].astype(np.float32) * self.scales[lo:hi, None])


def save_sentence_vectors(vectorstore, index_dir, embeddings=None):
    """Build and save sentence_vectors.npz for a FAISS store (called by core/ingest.py)."""
    if embeddings is None:
        from core.embeddings import get_embeddings
        embeddings = get_embeddings()
    docs = chunk_texts(vectorstore)
    sv = SentenceVectors.build([d.page_content for d in docs], embeddings)
    sv.save(Path(index_dir) / SENTENCE_VECTOR_FILE, _embedding_model_name())
    return sv


# =============================================================================
# Paraphrase cross-encoder
# =============================================================================

_cross_encoder = None
_cross_encoder_error = None
_cross_encoder_lock = threading.Lock()


def get_cross_encoder():
    """
    The configured paraphrase cross-encoder (fastembed, ONNX, CPU), loaded once;
    None when disabled ('none') or when it could not be loaded (logged, and
    reported in the check's notes). The first load downloads the model.
    """
    global _cross_encoder, _cross_encoder_error
    from config.settings import settings
    name = (settings.PLAGIARISM_CROSS_ENCODER or '').strip()
    if not name or name.lower() == 'none':
        return None
    with _cross_encoder_lock:
        if _cross_encoder is None and _cross_encoder_error is None:
            try:
                from fastembed.common.model_description import ModelSource
                from fastembed.rerank.cross_encoder import TextCrossEncoder
                alias = f'{name}:{settings.PLAGIARISM_CROSS_ENCODER_FILE}'
                if alias not in {m['model'] for m in TextCrossEncoder.list_supported_models()}:
                    TextCrossEncoder.add_custom_model(model=alias, sources=ModelSource(hf=name),
                                                      model_file=settings.PLAGIARISM_CROSS_ENCODER_FILE)
                started = time.monotonic()
                _cross_encoder = TextCrossEncoder(model_name=alias, cache_dir=str(settings.EMBEDDING_CACHE_DIR))
                logger.info("Paraphrase cross-encoder %s loaded in %.1fs", alias, time.monotonic() - started)
            except Exception as e:
                _cross_encoder_error = f'{name}: {e}'
                logger.exception("Paraphrase cross-encoder %s unavailable; using embeddings + key terms only", name)
        return _cross_encoder


def _cross_encoder_name():
    from config.settings import settings
    return settings.PLAGIARISM_CROSS_ENCODER


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-float(x)))


def is_paraphrase(best):
    """The decision rule (see the calibration note at PARAPHRASE_THRESHOLD)."""
    if not best:
        return False
    rule_a = best['similarity'] >= PARAPHRASE_THRESHOLD and best['lexical'] >= PARAPHRASE_MIN_LEXICAL
    rule_b = best.get('ce') is not None and best['ce'] >= CROSS_ENCODER_THRESHOLD
    return rule_a or rule_b


# =============================================================================
# Sources
# =============================================================================

class _Source:
    """One thing text can be copied from: a corpus chunk or a literature abstract."""

    def __init__(self, source_id, kind, title, text, file=None, page=None, doi=None):
        self.source_id = source_id    # report-level id: corpus file name or "doi:<doi>"
        self.kind = kind              # 'corpus' | 'literature'
        self.title = title
        self.file = file
        self.page = page
        self.doi = doi
        self.text = clean_source(text)
        self.tokens = tokenize(self.text)
        self.words = [t[0] for t in self.tokens]

    def snippet(self, i, size):
        a, b = self.tokens[i][1], self.tokens[i + size - 1][2]
        return self.text[a:b]


class _Section:
    def __init__(self, key, heading, content):
        self.key = key
        self.heading = heading
        self.content = content or ''
        self.tokens = tokenize(self.content)
        self.words = [t[0] for t in self.tokens]
        self.hashes = shingle_hashes(self.words)
        self.sentences = split_sentences(self.content)
        self.quotes = [(m.start(), m.end()) for m in _QUOTED.finditer(self.content)]

    def char_span(self, i, size):
        return self.tokens[i][1], self.tokens[i + size - 1][2]

    def sentence_around(self, start, end):
        """Text of the sentences overlapping [start, end) (where its citations sit)."""
        parts = [self.content[a:b] for a, b in self.sentences if a < end and b > start]
        return ' '.join(parts) if parts else self.content[start:end]

    def in_quotes(self, start, end):
        return any(a <= start and end <= b for a, b in self.quotes)

    def word_range(self, start, end):
        """Indices of the words lying inside [start, end)."""
        return [i for i, t in enumerate(self.tokens) if t[1] >= start and t[2] <= end]


# =============================================================================
# Checker
# =============================================================================

class PlagiarismChecker:
    def __init__(self, vectorstore, embeddings, index_dir):
        self.store = vectorstore
        self.embeddings = embeddings
        self.docs = chunk_texts(vectorstore) if vectorstore else []
        self.fingerprints = None
        if vectorstore:
            path = Path(index_dir) / FINGERPRINT_FILE
            self.fingerprints = CorpusFingerprints.load(path, len(self.docs))
            if self.fingerprints is None:
                self.fingerprints = CorpusFingerprints.build([d.page_content for d in self.docs])
                try:
                    self.fingerprints.save(path)
                except OSError as e:
                    logger.warning("Could not save %s: %s (kept in memory)", path, e)
        self._chunk_sources = {}
        self._sentence_cache = OrderedDict()
        self._section_cache = OrderedDict()
        self._embed_cache = OrderedDict()
        self._lock = threading.Lock()
        # Chunk sentences embedded ahead of time: the sentence bank (built in the Render build) when it
        # is there, else the committed sentence_vectors.npz. Only one is held in memory.
        self.bank = None
        self.sentence_vectors = None
        if vectorstore:
            from config.settings import settings
            self.bank = SentenceBank.load(Path(index_dir).parent / BANK_DIRNAME, len(self.docs), index_dir,
                                          settings.EMBEDDING_MODEL)
            if self.bank is None:
                path = Path(index_dir) / SENTENCE_VECTOR_FILE
                self.sentence_vectors = SentenceVectors.load(path, len(self.docs), _embedding_model_name())
                if self.sentence_vectors is None:
                    logger.warning("No usable %s either: source sentences are embedded on the fly, which makes "
                                   "the first checks slow. Build it with: python core/plagiarism.py build-vectors",
                                   path.name)
                else:
                    logger.info("Using %s for corpus sentence vectors", path.name)

    def _embed(self, texts):
        """Unit vectors for texts; each distinct text is embedded once (LRU)."""
        texts = list(texts)
        with self._lock:
            missing = list(dict.fromkeys(t for t in texts if t not in self._embed_cache))
        if missing:
            fresh = _unit(self.embeddings.embed_documents(missing))
            with self._lock:
                for t, v in zip(missing, fresh):
                    self._embed_cache[t] = v
                while len(self._embed_cache) > EMBED_CACHE_SIZE:
                    self._embed_cache.popitem(last=False)
        with self._lock:
            rows = []
            for t in texts:
                v = self._embed_cache.get(t)
                if v is None:            # evicted meanwhile by another thread
                    v = _unit(self.embeddings.embed_documents([t]))[0]
                else:
                    self._embed_cache.move_to_end(t)
                rows.append(v)
        return np.vstack(rows) if rows else np.zeros((0, 1), np.float32)

    # ------------------------------------------------------------- sources

    def _chunk_source(self, chunk_id):
        src = self._chunk_sources.get(chunk_id)
        if src is None:
            doc = self.docs[chunk_id]
            meta = doc.metadata
            src = _Source(meta.get('source', 'unknown'), 'corpus', meta.get('title') or meta.get('source'),
                          doc.page_content, file=meta.get('source'), page=meta.get('page'))
            self._chunk_sources[chunk_id] = src
        return src

    def _source_sentences(self, cache_key, source):
        """(sentences, unit vectors) of a source, embedded once and cached."""
        if self.bank is not None and cache_key.startswith('chunk:'):
            return self.bank.chunk(int(cache_key[6:]))
        with self._lock:
            hit = self._sentence_cache.get(cache_key)
            if hit is not None:
                self._sentence_cache.move_to_end(cache_key)
                return hit
        sentences = source_units(source.text)
        vectors = None
        if self.sentence_vectors is not None and cache_key.startswith('chunk:'):
            vectors = self.sentence_vectors.get(int(cache_key[6:]), sentences)
        if vectors is None:
            vectors = _unit(self.embeddings.embed_documents(sentences)) if sentences else np.zeros((0, 1), np.float32)
        with self._lock:
            self._sentence_cache[cache_key] = (sentences, vectors)
            while len(self._sentence_cache) > 4000:
                self._sentence_cache.popitem(last=False)
        return sentences, vectors

    # ---------------------------------------------- mechanism 1 + 2: verbatim

    def _verbatim(self, section, extra_sources):
        """Copied spans in one section, plus each source's shingle overlap."""
        candidates = []
        if self.fingerprints:
            shared = self.fingerprints.candidates(section.hashes)
            candidates = [(self._chunk_source(cid), f'chunk:{cid}') for cid, _ in shared.most_common(MAX_CANDIDATE_CHUNKS)]
        candidates += [(src, f'lit:{src.source_id}') for src in extra_sources]

        section_shingles = set(section.hashes)
        overlap = defaultdict(set)     # source_id -> section shingles found in it
        spans = []                     # (size, sec_i, source, src_i)
        for source, _ in candidates:
            common = section_shingles & set(shingle_hashes(source.words))
            if not common:
                continue
            overlap[source.source_id] |= common
            matcher = difflib.SequenceMatcher(None, section.words, source.words, autojunk=False)
            for a, b, size in matcher.get_matching_blocks():
                if size >= MIN_SPAN_WORDS:
                    spans.append((size, a, source, b))

        # Longest spans first; a later span only keeps the words nobody claimed yet
        # (overlapping corpus chunks repeat the same passage).
        covered = [False] * len(section.words)
        matches = []
        for size, a, source, b in sorted(spans, key=lambda s: -s[0]):
            run_start = None
            for offset in range(size + 1):
                free = offset < size and not covered[a + offset]
                if free and run_start is None:
                    run_start = offset
                elif not free and run_start is not None:
                    length = offset - run_start
                    if length >= MIN_SPAN_WORDS:
                        for j in range(run_start, offset):
                            covered[a + j] = True
                        start, end = section.char_span(a + run_start, length)
                        matches.append({
                            'type': 'verbatim', 'start': start, 'end': end, 'words': length,
                            'source': source, 'source_text': source.snippet(b + run_start, length),
                        })
                    run_start = None
        shingle_overlap = {sid: len(s) for sid, s in overlap.items()}
        return matches, covered, shingle_overlap

    # ------------------------------------------------- mechanism 3: paraphrase

    def _paraphrase(self, section, covered, extra_sources):
        todo = []
        for start, end in section.sentences:
            idx = section.word_range(start, end)
            if len(idx) < MIN_SENTENCE_WORDS:
                continue
            if sum(covered[i] for i in idx) / len(idx) >= COVERED_SENTENCE_SHARE:
                continue
            todo.append((start, end, idx))
        if not todo:
            return []

        texts = [section.content[s:e] for s, e, _ in todo]
        matches = []
        for (start, end, idx), best in zip(todo, self.best_paraphrases(texts, extra_sources)):
            if not is_paraphrase(best):
                continue
            for i in idx:
                covered[i] = True
            matches.append({
                'type': 'paraphrase', 'start': start, 'end': end, 'words': len(idx),
                'similarity': round(best['similarity'], 3), 'lexical': round(best['lexical'], 2),
                'paraphrase_score': None if best['ce'] is None else round(best['ce'], 3),
                'source': best['source'], 'source_text': best['source_text'],
            })
        return matches

    def best_paraphrases(self, texts, extra_sources=(), use_cross_encoder=True,
                         ce_min_cosine=CROSS_ENCODER_MIN_COSINE):
        """
        For each sentence, its closest source sentence:
          {similarity, lexical, ce, source, source_text}, or None if nothing is near.
        The source sentence is the closest by cosine, unless the cross-encoder
        judged another of the top CROSS_ENCODER_TOP_K a paraphrase; `ce` is
        the best cross-encoder probability (None when it did not run). No
        decision is made here; is_paraphrase() applies the thresholds.
        """
        vectors = self._embed(texts)
        neighbours = [[] for _ in texts]
        if self.store is not None:
            distances, positions = self.store.index.search(vectors, PARAPHRASE_NEIGHBOURS)
            for row, (dists, ids) in enumerate(zip(distances, positions)):
                neighbours[row] = [int(c) for d, c in zip(dists, ids) if c >= 0 and d <= PARAPHRASE_MAX_DISTANCE]
        cross_encoder = get_cross_encoder() if use_cross_encoder else None

        out = []
        for row, text in enumerate(texts):
            pool = [(self._chunk_source(cid), f'chunk:{cid}') for cid in neighbours[row]]
            pool += [(src, f'lit:{src.source_id}') for src in extra_sources]
            ranked = {}                # source sentence -> (cosine, source); closest first after sorting
            for source, key in pool:
                units, mat = self._source_sentences(key, source)
                if not units:
                    continue
                sims = mat @ vectors[row]
                for j in np.argsort(-sims)[:CROSS_ENCODER_TOP_K]:
                    if units[j] not in ranked or ranked[units[j]][0] < sims[j]:
                        ranked[units[j]] = (float(sims[j]), source)
            if not ranked:
                out.append(None)
                continue
            top = sorted(ranked.items(), key=lambda kv: -kv[1][0])[:CROSS_ENCODER_TOP_K]
            unit, (cos, source) = top[0]
            best = {'similarity': cos, 'top_similarity': cos, 'source': source, 'source_text': unit, 'ce': None}

            if cross_encoder is not None and cos >= ce_min_cosine:
                scores = [_sigmoid(s) for s in cross_encoder.rerank(text, [u for u, _ in top])]
                k = int(np.argmax(scores))
                best['ce'] = scores[k]
                if scores[k] >= CROSS_ENCODER_THRESHOLD and k != 0:
                    unit, (cos, source) = top[k]
                    best.update(similarity=cos, source=source, source_text=unit)
            best['lexical'] = lexical_overlap(text, best['source_text'])
            out.append(best)
        return out

    def _analyse(self, key, heading, content, extra_sources):
        """
        (section, verbatim matches, paraphrase matches, shingle overlap) of one
        section. These depend only on the text and the sources compared, and
        the check is deterministic, so they are cached: the re-check after
        Model II rewrites a few sentences only analyses the sections that
        changed. Verdicts (which depend on the reference list) are not cached.
        """
        cache_key = (key, heading, content or '',
                     tuple((src.source_id, hashlib.blake2b(src.text.encode('utf-8'), digest_size=8).hexdigest())
                           for src in extra_sources))
        with self._lock:
            hit = self._section_cache.get(cache_key)
            if hit is not None:
                self._section_cache.move_to_end(cache_key)
                return hit
        section = _Section(key, heading, content)
        verbatim, paraphrase, overlap = [], [], {}
        if section.words:
            verbatim, covered, overlap = self._verbatim(section, extra_sources)
            paraphrase = self._paraphrase(section, covered, extra_sources)
        result = (section, verbatim, paraphrase, overlap)
        with self._lock:
            self._section_cache[cache_key] = result
            while len(self._section_cache) > SECTION_CACHE_SIZE:
                self._section_cache.popitem(last=False)
        return result

    # ------------------------------------------------------------- verdicts

    @staticmethod
    def _cites(source, numbers, references):
        from core.citations import corpus_references, titles_match
        for n in numbers:
            ref = references.get(n)
            if not ref:
                continue
            if source.doi and ref.get('doi') and source.doi.lower() == ref['doi'].lower():
                return True
            titles = [source.title]
            if source.file:
                record = corpus_references().get(source.file) or {}
                titles.append(record.get('title'))
            if any(t and ref.get('title') and titles_match(t, ref['title']) for t in titles):
                return True
        return False

    def _verdict(self, section, match, references):
        if match['type'] == 'verbatim' and section.in_quotes(match['start'], match['end']):
            return 'quoted'
        numbers = citation_numbers(section.sentence_around(match['start'], match['end']))
        cited = self._cites(match['source'], numbers, references)
        if match['type'] == 'verbatim':
            return 'needs_quotes' if cited else 'uncited_copy'
        return 'cited_paraphrase' if cited else 'uncited_paraphrase'

    # ---------------------------------------------------------------- report

    def check(self, sections, references=(), literature=(), progress=None):
        """
        sections:   [{section_key, heading, content}]
        references: paper_references rows ({position, title, doi, ...})
        literature: works shown to the model ({title, doi, abstract})
        progress:   optional callback(done, total, heading), after each section
        Returns the report dict (JSON-serialisable).
        """
        started = time.monotonic()
        refs = {r.get('position'): r for r in references or []}
        extra = [_Source(f"doi:{w['doi']}" if w.get('doi') else f"lit:{i}", 'literature', w.get('title') or 'Untitled',
                         w.get('abstract') or '', doi=w.get('doi'))
                 for i, w in enumerate(literature or []) if (w.get('abstract') or '').strip()]

        notes = []
        if self.store is None:
            notes.append('The corpus index is not loaded, so only literature abstracts were checked.')
        cross_encoder = get_cross_encoder()
        if cross_encoder is None and _cross_encoder_error:
            notes.append('The paraphrase model could not be loaded; paraphrases were judged by meaning '
                         'similarity and shared key terms only.')

        out_sections, skipped = [], []
        sources = {}
        totals = Counter()
        shingle_totals = Counter()
        total_shingles = 0
        verdicts = Counter()

        for n_done, s in enumerate(sections, 1):
            if progress and n_done > 1:
                progress(n_done - 1, len(sections), sections[n_done - 2].get('heading'))
            key, content = s.get('section_key'), (s.get('content') or '').strip()
            if key in SKIP_SECTIONS:
                skipped.append({'section_key': key, 'heading': s.get('heading'), 'reason': SKIP_SECTIONS[key]})
                continue
            if not content:
                skipped.append({'section_key': key, 'heading': s.get('heading'), 'reason': 'empty'})
                continue

            section, verbatim, paraphrase, overlap = self._analyse(key, s.get('heading') or key,
                                                                   s.get('content'), extra)
            if not section.words:
                skipped.append({'section_key': key, 'heading': section.heading, 'reason': 'no text'})
                continue

            words = len(section.words)
            per = Counter()
            out_matches = []
            for m in sorted(verbatim + paraphrase, key=lambda m: m['start']):
                verdict = self._verdict(section, m, refs)
                verdicts[verdict] += 1
                src = m['source']
                info = sources.setdefault(src.source_id, {
                    'id': src.source_id, 'kind': src.kind, 'title': src.title, 'file': src.file,
                    'doi': src.doi, 'pages': set(), 'words': 0, 'matches': 0, 'shingles': 0,
                })
                if src.page:
                    info['pages'].add(src.page)
                info['words'] += m['words']
                info['matches'] += 1
                per[m['type']] += m['words']
                if verdict in FLAGGED_VERDICTS:
                    per['flagged'] += m['words']
                out_matches.append({
                    'type': m['type'], 'verdict': verdict, 'start': m['start'], 'end': m['end'],
                    'words': m['words'], 'source_id': src.source_id, 'page': src.page,
                    'source_text': m['source_text'], 'similarity': m.get('similarity'),
                    'lexical': m.get('lexical'), 'paraphrase_score': m.get('paraphrase_score'),
                })
            for sid, count in overlap.items():
                shingle_totals[sid] += count
            total_shingles += len(set(section.hashes))

            totals['words'] += words
            for k in ('verbatim', 'paraphrase', 'flagged'):
                totals[k] += per[k]
            out_sections.append({
                'section_key': key, 'heading': section.heading, 'content': section.content, 'words': words,
                'similarity': _pct(per['verbatim'] + per['paraphrase'], words),
                'verbatim': _pct(per['verbatim'], words),
                'paraphrase': _pct(per['paraphrase'], words),
                'flagged': _pct(per['flagged'], words),
                'shingle_overlap': {sid: _pct(n, len(set(section.hashes))) for sid, n in overlap.items()},
                'matches': out_matches,
            })

        for sid, info in sources.items():
            info['pages'] = sorted(info['pages'])
            info['shingle_overlap'] = _pct(shingle_totals.get(sid, 0), total_shingles)
            info.pop('shingles', None)

        return {
            'checker_version': CHECKER_VERSION,
            'checked_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'duration_ms': int((time.monotonic() - started) * 1000),
            'thresholds': {
                'shingle_words': K, 'winnow_window': W, 'min_span_words': MIN_SPAN_WORDS,
                'paraphrase_similarity': PARAPHRASE_THRESHOLD, 'paraphrase_lexical': PARAPHRASE_MIN_LEXICAL,
                'cross_encoder': _cross_encoder_name() if cross_encoder is not None else None,
                'cross_encoder_threshold': CROSS_ENCODER_THRESHOLD,
            },
            'summary': {
                'words': totals['words'],
                'similarity': _pct(totals['verbatim'] + totals['paraphrase'], totals['words']),
                'verbatim': _pct(totals['verbatim'], totals['words']),
                'paraphrase': _pct(totals['paraphrase'], totals['words']),
                'flagged': _pct(totals['flagged'], totals['words']),
                'sections_checked': len(out_sections),
                'verdicts': dict(verdicts),
                'corpus_chunks': len(self.docs),
                'literature_checked': len(extra),
            },
            'sources': sorted(sources.values(), key=lambda s: -s['words']),
            'sections': out_sections,
            'skipped': skipped,
            'notes': notes,
        }


_checker = None
_checker_lock = threading.Lock()


def get_checker(pipeline):
    """One checker per process, built lazily (the first build hashes the corpus)."""
    global _checker
    with _checker_lock:
        if _checker is None:
            from config.settings import settings
            _checker = PlagiarismChecker(pipeline.vectorstore, pipeline.embeddings, settings.FAISS_INDEX_PATH)
        return _checker


# =============================================================================
# CLI
# =============================================================================

def _load_store():
    from langchain_community.vectorstores import FAISS

    from config.settings import settings
    from core.embeddings import get_embeddings
    embeddings = get_embeddings()
    store = FAISS.load_local(str(settings.FAISS_INDEX_PATH), embeddings, allow_dangerous_deserialization=True)
    return store, embeddings, settings.FAISS_INDEX_PATH


CALIBRATION_FILE = Path(__file__).resolve().parent.parent / 'data' / 'plagiarism_calibration.jsonl'


def load_calibration(path=CALIBRATION_FILE):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def calibrate(checker, path=CALIBRATION_FILE):
    """
    Score every labelled sentence (cross-encoder run on all of them, whatever
    their cosine) and print how each rule and threshold would do. Positives
    should be caught, negatives must not be.
    """
    items = load_calibration(path)
    bests = checker.best_paraphrases([it['text'] for it in items], ce_min_cosine=-1.0)
    pos = [(it, b) for it, b in zip(items, bests) if it['label'] == 1]
    neg = [(it, b) for it, b in zip(items, bests) if it['label'] == 0]
    have_ce = any(b and b['ce'] is not None for b in bests)

    def score(rule):
        tp = sum(1 for it, b in pos if b and rule(b))
        fp = sum(1 for it, b in neg if b and rule(b))
        levels = {}
        for it, b in pos:
            hit, total = levels.get(it.get('level'), (0, 0))
            levels[it.get('level')] = (hit + bool(b and rule(b)), total + 1)
        hard = sum(1 for it, b in neg if b and rule(b) and it.get('level') == 'hard_negative')
        by_level = ', '.join(f'{lv} {h}/{t}' for lv, (h, t) in sorted(levels.items(), key=lambda kv: str(kv[0])))
        return f'caught {tp:>3}/{len(pos)}   false alarms {fp:>3}/{len(neg)} (hard {hard})   [{by_level}]'

    print(f'{len(items)} labelled sentences ({len(pos)} paraphrases, {len(neg)} must-not-flag) from {path}')
    print(f'cross-encoder: {_cross_encoder_name() if have_ce else "off"}\n')
    print('cosine alone')
    for c in (0.72, 0.75, 0.78, 0.80, 0.85):
        print(f'  cos >= {c:.2f}                    ', score(lambda b, c=c: b['similarity'] >= c))
    print('rule a: cosine and shared key terms')
    for c in (0.72, 0.75, 0.78, 0.80):
        for lx in (0.4, 0.5, 0.6):
            print(f'  cos >= {c:.2f} & lex >= {lx:.1f}       ',
                  score(lambda b, c=c, lx=lx: b['similarity'] >= c and b['lexical'] >= lx))
    if have_ce:
        print('rule b: cross-encoder (only for sentences with cosine >= floor)')
        for floor in (0.0, 0.65, 0.70, 0.75):
            for t in (0.3, 0.5, 0.7, 0.9):
                print(f'  floor {floor:.2f} & ce >= {t:.1f}       ',
                      score(lambda b, f=floor, t=t: b['top_similarity'] >= f and b['ce'] >= t))

    def current(b):
        if b is None:
            return False
        b = dict(b)
        if b['top_similarity'] < CROSS_ENCODER_MIN_COSINE:
            b['ce'] = None     # the live check would not have run the cross-encoder
        return is_paraphrase(b)

    print('\nCURRENT SETTINGS (rule a OR rule b):', score(current))
    wrong_src = [it['text'][:70] for it, b in pos if b and current(b) and it.get('source')
                 and b['source'].file != it['source']]
    if wrong_src:
        print(f'  caught but matched to a different paper than expected: {len(wrong_src)}')
    print('\nMisclassified under current settings:')
    for it, b in pos + neg:
        if bool(b and current(b)) != bool(it['label']):
            kind = 'MISSED' if it['label'] else 'FALSE ALARM'
            ce = 'n/a' if not b or b['ce'] is None else f"{b['ce']:.2f}"
            sim = f"{b['similarity']:.2f}" if b else 'n/a'
            lex = f"{b['lexical']:.2f}" if b else 'n/a'
            print(f'  {kind:<11} [{it.get("level")}] cos {sim} lex {lex} ce {ce}  {it["text"][:80]}')


_CLAIM = re.compile(r'\b(we (propose|present|introduce|show|describe|demonstrate|find|argue)|'
                    r'this (paper|work|article)|in this (paper|work)|our (model|method|approach|results))\b', re.I)


def _is_clean_claim(unit):
    """A well-formed prose claim: not math, a citation, a table row or a reference entry."""
    chars = [c for c in unit if not c.isspace()]
    return (unit[:1].isupper() and unit.rstrip().endswith('.') and '@' not in unit and '=' not in unit
            and not re.search(r'\b(19|20)\d\d\b|et al\.|Proceedings', unit)
            and sum(c.isalpha() for c in chars) / max(1, len(chars)) >= 0.85
            and 14 <= len(unit.split()) <= 40 and bool(_CLAIM.search(unit)))

MAKE_DATASET_PROMPT = """Here is a sentence from a published research paper:

"{sentence}"

Write three new sentences, in formal academic English and third person:
1. "light": a paraphrase that keeps the meaning and most of the technical terms but changes the wording.
2. "heavy": a paraphrase that keeps the meaning but restructures the sentence completely and uses as few of the original words as possible.
3. "negative": a sentence on the same topic that reuses some of the same technical terms but makes a DIFFERENT claim, as a new paper applying or citing this work would (it must NOT be a paraphrase).

Respond with only a JSON object: {{"light": "...", "heavy": "...", "negative": "..."}}"""


def make_dataset(store, n, path=CALIBRATION_FILE, seed=7):
    """
    Ask the LLM for a light and a heavy paraphrase plus a look-alike
    non-paraphrase of N corpus sentences; append them (kind "llm") to the
    calibration set. Review the new lines before trusting them: the LLM can
    write a "negative" that is in fact a paraphrase.
    """
    import random

    from core.llm_client import get_llm_client

    docs = chunk_texts(store)
    pool = []
    for doc in docs:
        for unit in source_units(clean_source(doc.page_content)):
            if _is_clean_claim(unit):
                pool.append((unit, doc.metadata.get('source')))
    random.Random(seed).shuffle(pool)
    known = {it.get('source_sentence') for it in load_calibration(path)} if Path(path).exists() else set()

    llm = get_llm_client()
    added = 0
    with open(path, 'a', encoding='utf-8') as out:
        for sentence, source in pool:
            if added >= n:
                break
            if sentence in known:
                continue
            try:
                raw = llm.generate('You write evaluation data for a plagiarism detector. JSON only.',
                                   MAKE_DATASET_PROMPT.format(sentence=sentence), max_tokens=400, temperature=0.7)
                data = json.loads(raw[raw.find('{'):raw.rfind('}') + 1])
                rows = [
                    {'label': 1, 'level': 'light', 'text': data['light']},
                    {'label': 1, 'level': 'heavy', 'text': data['heavy']},
                    {'label': 0, 'level': 'hard_negative', 'text': data['negative']},
                ]
            except Exception as e:
                logger.warning("Skipping a sentence from %s: %s", source, e)
                continue
            for row in rows:
                if not isinstance(row['text'], str) or len(row['text'].split()) < MIN_SENTENCE_WORDS:
                    continue
                row.update(kind='llm', source=source if row['label'] else None, source_sentence=sentence)
                out.write(json.dumps(row, ensure_ascii=False) + '\n')
            added += 1
            print(f'{added}/{n}  {source}')
    print(f'Appended {added} sentence(s) x3 to {path}. Review them, then run: python core/plagiarism.py calibrate')


if __name__ == '__main__':
    from config.log import configure_logging
    configure_logging()
    command = sys.argv[1] if len(sys.argv) > 1 else ''
    if command == 'build-index':
        from core import corpus_index
        manifest = corpus_index.build_index(force='--force' in sys.argv)
        stats = (manifest or json.loads((corpus_index._index_dir() / 'manifest.json').read_text(encoding='utf-8')))['stats']
        load = corpus_index.measure_load_fresh()
        print('\nSimilarity index' + (' (unchanged, not rebuilt)' if manifest is None else ''))
        print(f"  PDFs            {stats['pdfs']}" + (f"  (no text: {stats['pdfs_without_text']})" if stats['pdfs_without_text'] else ''))
        print(f"  sentences       {stats['sentences']}")
        print(f"  windows         {sum(stats['windows'].values())}  ({', '.join(f'{k}: {v}' for k, v in stats['windows'].items())})")
        print(f"  unique 6-grams  {stats['unique_ngrams']}  ({stats['ngram_postings']} postings)")
        print(f"  common 6-grams  {stats['common_ngrams']} = {stats['common_pct']}%  (in >= {stats['common_df']} PDFs)")
        print(f"  dropped lines   {stats['dropped_lines']}")
        print(f"  on disk         {stats['disk_mb']} MB  ({corpus_index._index_dir()})")
        print(f"  build time      {stats['seconds']}")
        print(f"  build peak RAM  {stats.get('build_peak_rss_mb')} MB  (embedding batch {stats.get('embed_batch')})")
        print(f"  RAM when loaded {load['arrays_mb']} MB of arrays, process grew {load['rss_delta_mb']} MB, loaded in {load['load_seconds']} s")
    elif command == 'build-bank':
        store, embeddings, index_dir = _load_store()
        from config.settings import settings
        bank_dir = Path(index_dir).parent / BANK_DIRNAME
        chunks = len(chunk_texts(store))
        if '--force' not in sys.argv and SentenceBank.load(bank_dir, chunks, index_dir, settings.EMBEDDING_MODEL):
            print(f'Sentence bank in {bank_dir} is current; --force rebuilds')
        else:
            m = build_sentence_bank(store, embeddings, index_dir, bank_dir, settings.EMBEDDING_MODEL)
            print(f"Sentence bank: {m['units']} unique sentences for {m['chunks']} chunks in {m['seconds']}s -> {bank_dir}")
    elif command == 'download':
        from core.embeddings import get_embeddings
        get_embeddings()
        print('paraphrase cross-encoder:', 'ready' if get_cross_encoder() is not None else 'off or unavailable')
    elif command == 'calibrate':
        store, embeddings, index_dir = _load_store()
        calibrate(PlagiarismChecker(store, embeddings, index_dir), Path(sys.argv[2]) if len(sys.argv) > 2 else CALIBRATION_FILE)
    elif command == 'make-dataset':
        store, _, _ = _load_store()
        make_dataset(store, int(sys.argv[2]) if len(sys.argv) > 2 else 50)
    elif command == 'build':
        store, _, index_dir = _load_store()
        fp = save_fingerprints(store, index_dir)
        print(f'{len(fp.hashes)} fingerprints for {fp.chunk_count} chunks -> {Path(index_dir) / FINGERPRINT_FILE}')
    elif command == 'build-vectors':
        store, embeddings, index_dir = _load_store()
        sv = save_sentence_vectors(store, index_dir, embeddings)
        out = Path(index_dir) / SENTENCE_VECTOR_FILE
        print(f'{len(sv.codes)} source units of {len(sv.checksums)} chunks -> {out} '
              f'({out.stat().st_size / 1e6:.1f} MB)')
    elif command == 'check' and len(sys.argv) > 2:
        store, embeddings, index_dir = _load_store()
        text = Path(sys.argv[2]).read_text(encoding='utf-8')
        report = PlagiarismChecker(store, embeddings, index_dir).check(
            [{'section_key': 'text', 'heading': Path(sys.argv[2]).name, 'content': text}])
        summary = report['summary']
        print(f"similarity {summary['similarity']}%  verbatim {summary['verbatim']}%  "
              f"paraphrase {summary['paraphrase']}%  flagged {summary['flagged']}%  ({summary['words']} words)")
        for section in report['sections']:
            for m in section['matches']:
                print(f"- {m['type']:<10} {m['verdict']:<18} {m['words']:>3} words  {m['source_id']} p.{m['page']}"
                      + (f"  sim={m['similarity']} lex={m['lexical']} ce={m['paraphrase_score']}" if m['similarity'] else ''))
                print(f"    text:   {section['content'][m['start']:m['end']][:160]}")
                print(f"    source: {m['source_text'][:160]}")
    else:
        print('usage: python core/plagiarism.py build-index [--force] | build-bank [--force] | build | build-vectors | download | check FILE.txt | calibrate [FILE.jsonl] | make-dataset [N]')
