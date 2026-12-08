"""
Sentence-level index of the 82-paper corpus for the similarity checker.

Built from the PDFs themselves (not the RAG chunks), so every match can point
at one sentence on one page. Written to settings.PLAGIARISM_INDEX_PATH:

    manifest.json    corpus hash, build config, stats
    sentences.json   pdfs [{file, title}] and sentences [[pdf, page, sentence_idx, text]]
    units.npz        embedding units: first sentence id and length (1, 2 or 3 sentences)
    ngrams.npz       6-gram inverted index: sorted hashes, offsets into postings
                     (sentence ids), and df (distinct PDFs containing the 6-gram)
    embeddings.npy   float32, L2-normalised, one row per unit; loaded into a FAISS
                     IndexFlatIP at startup (inner product = cosine), not stored twice

Pipeline per PDF: pypdf text per page -> normalise (NFKC, homoglyphs,
invisible characters) -> drop running headers/footers, page numbers, maths
lines, and the reference list -> rejoin hyphenated line breaks -> sentences
(with page numbers) -> windows of 2 and 3 consecutive sentences.

Exact-layer tokens: lowercase words without punctuation, stopwords and
config/plagiarism_terms.py terms removed, then lemmatised by `lemma()`.

Lemmatiser choice: a rule-based one that strips inflections only (plural -s/
-es/-ies, -ing, -ed, a final -e, a few irregulars). spaCy would mean ~15MB of
model plus its own runtime on a 512MB host and is ~50x slower per token;
NLTK's WordNet lemmatiser needs a corpus download and a part-of-speech tag to
be accurate. Linguistic correctness does not matter here, only that both
sides map inflected forms to the same key ("computes", "computed",
"computing" -> "comput"), and the same function runs on both sides.
Derivations are left alone on purpose: "classifier" and "classification" are
different words.

CLI: python core/plagiarism.py build-index [--force]
"""

import gc
import hashlib
import json
import logging
import math
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.append(str(Path(__file__).parent.parent))

from config.plagiarism_terms import DOMAIN_TERMS  # noqa: E402

logger = logging.getLogger(__name__)

INDEX_FORMAT = 2
NGRAM = 6                    # words per exact-layer n-gram
WINDOW_SIZES = (2, 3)        # consecutive sentences per extra embedding unit
MIN_SENTENCE_WORDS = 4       # shorter fragments are not indexed
MAX_SENTENCE_WORDS = 60      # longer "sentences" (glued lists, tables) are cut...
SPLIT_SENTENCE_WORDS = 40    # ...into pieces of this many words
HEADER_LINES = 3             # lines at the top and bottom of a page checked for running headers/footers
EMBED_BATCH = 32            # small: ONNX Runtime memory grows with batch x text length

# =============================================================================
# Normalisation
# =============================================================================

_INVISIBLE = dict.fromkeys(map(ord, '­​‌‍‎‏⁠⁡⁢⁣⁤﻿᠎'))

# Cyrillic and Greek letters drawn like Latin ones.
_HOMOGLYPHS = str.maketrans({
    'а': 'a', 'в': 'b', 'е': 'e', 'к': 'k', 'м': 'm', 'н': 'h', 'о': 'o', 'р': 'p', 'с': 'c', 'т': 't',
    'у': 'y', 'х': 'x', 'ѕ': 's', 'і': 'i', 'ј': 'j', 'ԁ': 'd', 'ԛ': 'q', 'ԝ': 'w', 'ү': 'y', 'һ': 'h',
    'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H', 'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T',
    'У': 'Y', 'Х': 'X', 'Ѕ': 'S', 'І': 'I', 'Ј': 'J',
    'α': 'a', 'ο': 'o', 'ν': 'v', 'ρ': 'p', 'ι': 'i', 'κ': 'k', 'υ': 'u', 'χ': 'x', 'ε': 'e', 'τ': 't',
    'Α': 'A', 'Β': 'B', 'Ε': 'E', 'Ζ': 'Z', 'Η': 'H', 'Ι': 'I', 'Κ': 'K', 'Μ': 'M', 'Ν': 'N', 'Ο': 'O',
    'Ρ': 'P', 'Τ': 'T', 'Υ': 'Y', 'Χ': 'X',
})
_CONFUSABLE = frozenset(k for k in map(chr, _HOMOGLYPHS) if k)
_ANY_WORD = re.compile(r'\w+')


def _fix_word(m: re.Match) -> str:
    word = m.group(0)
    if not _CONFUSABLE.intersection(word):
        return word
    # Mixed-script words ("pаper" with a Cyrillic а) and multi-letter words made
    # only of look-alikes ("оn") are obfuscation. A lone α or β is maths.
    has_latin = any('a' <= c.lower() <= 'z' for c in word)
    only_confusable = all(c in _CONFUSABLE for c in word)
    if has_latin or (only_confusable and len(word) > 1):
        return word.translate(_HOMOGLYPHS)
    return word


def normalize_text(text: str) -> str:
    """NFKC (ligatures, full-width forms), invisible characters removed, Latin look-alikes mapped to Latin."""
    text = unicodedata.normalize('NFKC', text or '').translate(_INVISIBLE)
    return _ANY_WORD.sub(_fix_word, text)


# Standard English function words. Academic stock phrasing ("in this paper we
# propose") is not listed: the document-frequency filter removes it instead.
STOPWORDS = frozenset('''a about above after again against all am an and any are aren't as at be because been before
being below between both but by can cannot could couldn't did didn't do does doesn't doing don't down during each
few for from further had hadn't has hasn't have haven't having he her here hers herself him himself his how i if in
into is isn't it it's its itself let's me more most mustn't my myself no nor not of off on once only or other ought
our ours ourselves out over own same shan't she should shouldn't so some such than that that's the their theirs them
themselves then there there's these they this those through to too under until up very was wasn't we were weren't
what when where which while who whom why will with won't would wouldn't you your yours yourself yourselves also
however thus hence may might must shall via upon within without whether either neither'''.split())

_IRREGULAR = {
    'data': 'data', 'used': 'use', 'uses': 'use', 'using': 'use', 'was': 'be', 'were': 'be', 'is': 'be', 'are': 'be', 'been': 'be',
    'has': 'have', 'had': 'have', 'having': 'have', 'does': 'do', 'did': 'do', 'done': 'do',
    'children': 'child', 'men': 'man', 'women': 'woman', 'mice': 'mouse', 'indices': 'index',
    'matrices': 'matrix', 'vertices': 'vertex', 'analyses': 'analysis', 'hypotheses': 'hypothesis',
    'theses': 'thesis', 'criteria': 'criterion', 'phenomena': 'phenomenon', 'corpora': 'corpus',
    'better': 'good', 'best': 'good', 'worse': 'bad', 'worst': 'bad',
    'took': 'take', 'taken': 'take', 'gave': 'give', 'given': 'give', 'made': 'make', 'found': 'find',
    'shown': 'show', 'seen': 'see', 'saw': 'see', 'known': 'know', 'knew': 'know', 'written': 'write',
    'wrote': 'write', 'chosen': 'choose', 'chose': 'choose', 'held': 'hold', 'led': 'lead', 'built': 'build',
    'learnt': 'learn', 'ran': 'run', 'began': 'begin', 'begun': 'begin', 'brought': 'bring', 'thought': 'think',
}
_KEEP_S = ('ss', 'us', 'is', 'ys', 'as', 'os')
_DOUBLE = re.compile(r'([bdfgklmnprtz])\1$')


def lemma(word: str) -> str:
    """Inflection-stripping key for a lowercase word (see module docstring)."""
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    w = word
    if len(w) > 4 and w.endswith('ies'):
        w = w[:-3] + 'y'
    elif len(w) > 4 and w.endswith(('sses', 'xes', 'ches', 'shes', 'zes')):
        w = w[:-2]
    elif len(w) > 3 and w.endswith('s') and not w.endswith(_KEEP_S):
        w = w[:-1]
    if len(w) > 5 and w.endswith('ing'):
        w = w[:-3]
    elif len(w) > 4 and w.endswith('ied'):
        w = w[:-3] + 'y'
    elif len(w) > 4 and w.endswith('ed') and not w.endswith('eed'):
        w = w[:-2]
    else:
        if len(w) > 4 and w.endswith('e') and not w.endswith(('ee', 'le')):
            w = w[:-1]
        return w
    if _DOUBLE.search(w):                       # running -> runn -> run
        w = w[:-1]
    if len(w) > 4 and w.endswith('e') and not w.endswith('ee'):
        w = w[:-1]
    return w


_TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
_CITATION = re.compile(r'\[\d{1,3}(?:\s*[,–—-]\s*\d{1,3})*\]')


def content_tokens(text: str) -> list[tuple[str, int, int]]:
    """
    [(key, start, end)] for the exact layer: lowercase, punctuation-free words
    with stopwords, domain terms and [n] citation markers removed, lemmatised.
    Offsets are into `text`, so matches can be highlighted.
    """
    masked = _CITATION.sub(lambda m: ' ' * len(m.group(0)), text or '')
    out = []
    for m in _TOKEN.finditer(masked):
        w = m.group(0).lower().replace('’', "'")
        if w in STOPWORDS or w in DOMAIN_TERMS or (len(w) == 1 and not w.isdigit()):
            continue
        out.append((lemma(w), m.start(), m.end()))
    return out


def ngram_hash(words) -> int:
    return int.from_bytes(hashlib.blake2b(' '.join(words).encode('utf-8'), digest_size=8).digest(), 'little')


def ngram_hashes(keys: list[str], n: int = NGRAM) -> list[int]:
    return [ngram_hash(keys[i:i + n]) for i in range(len(keys) - n + 1)]


# =============================================================================
# PDF -> clean text with page offsets
# =============================================================================

_PAGE_NUMBER = re.compile(r'^\s*(page\s*)?[-–]?\s*\d{1,4}\s*[-–]?(\s*(of|/)\s*\d{1,4})?\s*$', re.I)
_ARXIV_STAMP = re.compile(r'^\s*arxiv:\s*\d{4}\.\d{4,5}', re.I)
_REFERENCES = re.compile(r'^\s*(?:(?:\d{1,2}|[ivx]{1,4}|[a-z])[.)]?\s+)?(references|bibliography|works cited|literature cited|reference list)\s*:?\s*$', re.I)
_APPENDIX = re.compile(r'^\s*(?:[a-z][.)]?\s+)?(appendix|appendices|supplementary material)\b', re.I)
_MATH_CHARS = set('=+−-*/^_∑∏∫∂∇√≤≥≠≈∈∉⊂⊆∪∩∀∃→←↔⇒×·∞∝|<>{}()[]')


def _line_key(line: str) -> str:
    return re.sub(r'\d+', '#', re.sub(r'\s+', ' ', line.strip().lower()))


def _is_math_line(line: str) -> bool:
    chars = [c for c in line if not c.isspace()]
    if not chars:
        return True
    alpha = sum(c.isalpha() for c in chars) / len(chars)
    words = re.findall(r'[A-Za-z]{3,}', line)
    if alpha < 0.5:
        return True
    math = sum(c in _MATH_CHARS for c in chars)
    return math >= 3 and len(words) < 4


def _running_lines(pages: list[list[str]]) -> set[str]:
    """Header/footer lines: same text (digits ignored) near the top or bottom of many pages."""
    if len(pages) < 3:
        return set()
    counts = Counter()
    for lines in pages:
        edge = lines[:HEADER_LINES] + lines[-HEADER_LINES:]
        counts.update({_line_key(line) for line in edge if line.strip()})
    need = max(3, int(0.3 * len(pages)))
    return {key for key, c in counts.items() if c >= need and len(key) > 1}


def _drop_references(lines: list[tuple[int, str]]) -> tuple[list[tuple[int, str]], int]:
    """Cut from the last References heading in the second half up to an Appendix heading (or the end)."""
    start = None
    for i in range(len(lines) - 1, len(lines) // 3, -1):
        if _REFERENCES.match(lines[i][1]):
            start = i
            break
    if start is None:
        return lines, 0
    end = next((j for j in range(start + 1, len(lines)) if _APPENDIX.match(lines[j][1])), len(lines))
    return lines[:start] + lines[end:], end - start


def read_pages(path: Path) -> list[list[str]]:
    """Normalised text lines of every page (pypdf, the same extractor core/ingest.py uses)."""
    from pypdf import PdfReader

    logging.getLogger('pypdf').setLevel(logging.ERROR)   # per-glyph font warnings, thousands per paper
    pages = []
    for page in PdfReader(str(path)).pages:
        try:
            raw = page.extract_text() or ''
        except Exception as e:                      # one bad page must not lose the paper
            logger.warning("%s: page unreadable (%s)", path.name, e)
            raw = ''
        pages.append([normalize_text(line).rstrip() for line in raw.splitlines()])
    return pages


# --- Repair of old TeX PDFs -------------------------------------------------
# Papers set in Type 3 / bitmap TeX fonts come out of pypdf with words split at
# kerning gaps ("Lab eled", "b y"), glyphs pypdf cannot name printed as
# "/-", "/#28" or "/" (a missing fi/ffi ligature), and in one case every
# letter as a coded glyph name ("/D8/CW/CT" = "the"). Pages that look like
# this are repaired; clean pages are never touched.

_GLYPH_CODE = re.compile(r'/([A-Z])([0-9A-Z])')
_HEX_GLYPH = re.compile(r'/#([0-9A-Fa-f]{2})')
_TEX_LIGATURES = {0x0B: 'ff', 0x0C: 'fi', 0x0D: 'fl', 0x0E: 'ffi', 0x0F: 'ffl'}
_SHORT_WORDS = frozenset('a i an as at be by do go he if in is it me my no of on or so to up us we am'.split())
_LIGATURE = '\x00'                    # stands for a lost ligature until the vocabulary picks one
_ALPHA = re.compile(r'[a-z]+')


def _glyph_char(m: re.Match) -> str:
    code = (ord(m.group(1)) - 65) * 36 + int(m.group(2), 36)
    return chr(code) if 32 <= code < 127 else ''


def page_is_broken(lines: list[str]) -> bool:
    """Coded glyph names, slash artefacts, or many 1-2 letter fragments that are not words."""
    text = ' '.join(lines)
    if len(_GLYPH_CODE.findall(text)) > 30:
        return True
    if text.count('/,') + text.count('/.') + text.count('/-') > 5:
        return True
    words = re.findall(r'[A-Za-z]+', text)
    if len(words) < 50:
        return False
    fragments = sum(1 for w in words if len(w) <= 2 and w.lower() not in _SHORT_WORDS)
    return fragments / len(words) > 0.2


def build_vocabulary(pages_by_pdf: list[list[list[str]]]) -> Counter:
    """Word counts over every page that is not broken: the reference for rejoining split words."""
    vocab = Counter()
    for pages in pages_by_pdf:
        for lines in pages:
            if not page_is_broken(lines):
                vocab.update(_ALPHA.findall(' '.join(lines).lower()))
    return vocab


_LIGATURE_CHARS = {code: lig for code, lig in _TEX_LIGATURES.items()}


def _fix_glyphs(line: str) -> str:
    if len(_GLYPH_CODE.findall(line)) >= 2:
        line = _GLYPH_CODE.sub(_glyph_char, line)
    line = _HEX_GLYPH.sub(lambda m: _TEX_LIGATURES.get(int(m.group(1), 16), '')
                          if int(m.group(1), 16) < 32 else chr(int(m.group(1), 16)), line)
    line = re.sub(r'/(?=[\x0b-\x0f])', '', line).translate(_LIGATURE_CHARS)   # raw OT1 ligature codes
    line = re.sub(r'/(?=[^\sA-Za-z])', '', line)                # "/," "/-" "/1/5" -> "," "-" "15"
    line = re.sub(r'(?<=[a-z])/\s?(?=[a-z])', _LIGATURE, line)  # "classi/cation" -> ligature slot
    return line.replace('/', '')


class WordRepairer:
    """
    Rejoins and re-splits the words of a broken line by the most likely
    segmentation under a unigram model of the corpus's clean pages.
    """

    LIGATURES = ('fi', 'ffi', 'fl', 'ff', 'ffl')
    MIN_PIECE_COUNT = 3              # a word must occur this often to be a piece of a split

    def __init__(self, vocab: Counter):
        self.vocab = vocab
        self.total = max(1, sum(vocab.values()))
        self.unknown = math.log(1 / self.total)
        self._cache: dict[str, tuple[float, str]] = {}

    def _logp(self, word: str) -> float | None:
        count = self.vocab.get(word, 0)
        return math.log(count / self.total) if count else None

    def _unknown_word(self, core: str) -> tuple[float, str]:
        """Best reading of an alphabetic word that is not in the vocabulary."""
        if core in self._cache:
            return self._cache[core]
        best = (self.unknown - 2.0 * len(core), core)
        if len(core) >= 5:
            # A ligature that vanished without a trace: "classication" -> "classification".
            for i in range(1, len(core)):
                for lig in self.LIGATURES:
                    lp = self._logp(core[:i] + lig + core[i:])
                    if lp is not None and lp - 3.0 > best[0]:
                        best = (lp - 3.0, core[:i] + lig + core[i:])
            # Words glued together: "methodsaswell" -> "methods as well".
            if len(core) >= 6:
                seg: list[tuple[float, list[str]] | None] = [(0.0, [])] + [None] * len(core)
                for e in range(1, len(core) + 1):
                    for s in range(max(0, e - 20), e):
                        piece = core[s:e]
                        if seg[s] is None or (len(piece) == 1 and piece not in ('a', 'i')):
                            continue
                        if self.vocab.get(piece, 0) < self.MIN_PIECE_COUNT:
                            continue
                        cand = (seg[s][0] + math.log(self.vocab[piece] / self.total) - 1.0, seg[s][1] + [piece])
                        if seg[e] is None or cand[0] > seg[e][0]:
                            seg[e] = cand
                if seg[-1] is not None and len(seg[-1][1]) > 1 and seg[-1][0] > best[0]:
                    best = (seg[-1][0], ' '.join(seg[-1][1]))
        self._cache[core] = best
        return best

    def _score(self, parts: list[str]) -> tuple[float, str]:
        word = ''.join(parts)
        lead = len(word) - len(word.lstrip('.,;:!?()[]"\'“”‘’-'))
        trail = len(word) - len(word.rstrip('.,;:!?()[]"\'“”‘’-'))
        core = word[lead:len(word) - trail]
        low = core.lower()
        if _LIGATURE in low:
            lig = max(self.LIGATURES, key=lambda g: self.vocab.get(low.replace(_LIGATURE, g), 0))
            low, core = low.replace(_LIGATURE, lig), core.replace(_LIGATURE, lig)
        if not low.isalpha():                       # numbers, symbols: keep as they are, never merge
            return (-1.0 if len(parts) == 1 else -50.0), word.replace(_LIGATURE, 'fi')
        lp = self._logp(low)
        if lp is None:
            lp, fixed = self._unknown_word(low)
            if fixed != low:
                core = fixed[0].upper() + fixed[1:] if core[:1].isupper() else fixed
        return lp, word[:lead] + core + word[len(word) - trail:]

    def line(self, line: str) -> str:
        tokens = _fix_glyphs(line).split()
        if not tokens:
            return line
        best: list[tuple[float, list[str]]] = [(0.0, [])]
        for i in range(1, len(tokens) + 1):
            candidates = []
            for j in range(max(0, i - 5), i):
                parts = tokens[j:i]
                # Merge only across bare letters: punctuation inside the run means a real word boundary.
                if any(re.search(r'[.,;:!?)\]]$', p) for p in parts[:-1]) or any(re.match(r'[(\[]', p) for p in parts[1:]):
                    continue
                s, word = self._score(parts)
                candidates.append((best[j][0] + s, best[j][1] + [word]))
            best.append(max(candidates, key=lambda c: c[0]))
        return ' '.join(best[-1][1])


def extract_pdf(path: Path, vocab: Counter | None = None, pages: list[list[str]] | None = None,
                repairer: 'WordRepairer | None' = None) -> tuple[str, list[int], dict]:
    """
    Clean text of one PDF and the character offset where each page starts
    (page_starts[i] is page i + 1). Also returns counts of what was dropped.
    Broken pages are repaired when a vocabulary (build_vocabulary) or a repairer is given.
    """
    pages = pages if pages is not None else read_pages(path)
    dropped = Counter()
    repairer = repairer or (WordRepairer(vocab) if vocab else None)
    if repairer:
        for i, lines in enumerate(pages):
            if page_is_broken(lines):
                pages[i] = [repairer.line(line) for line in lines]
                dropped['repaired_pages'] += 1

    running = _running_lines(pages)
    kept: list[tuple[int, str]] = []
    for page_no, lines in enumerate(pages, start=1):
        n = len(lines)
        for i, line in enumerate(lines):
            if not line.strip():
                continue
            near_edge = i < HEADER_LINES or i >= n - HEADER_LINES
            if near_edge and _line_key(line) in running:
                dropped['header_footer'] += 1
            elif _PAGE_NUMBER.match(line):
                dropped['page_number'] += 1
            elif _ARXIV_STAMP.match(line):
                dropped['header_footer'] += 1
            elif _REFERENCES.match(line) or _APPENDIX.match(line):
                kept.append((page_no, line))        # kept for _drop_references, removed below
            elif _is_math_line(line):
                dropped['math'] += 1
            else:
                kept.append((page_no, line))
    kept, ref_lines = _drop_references(kept)
    dropped['reference_lines'] = ref_lines
    kept = [(p, line) for p, line in kept if not (_REFERENCES.match(line) or _APPENDIX.match(line))]

    # Join lines; a word hyphenated across a line break is rejoined.
    parts: list[str] = []
    page_starts: list[int | None] = [None] * len(pages)
    length = 0
    for page_no, line in kept:
        line = line.strip()
        if parts and parts[-1].endswith('-') and len(parts[-1]) > 1 and parts[-1][-2].islower() and line[:1].islower():
            parts[-1] = parts[-1][:-1]
            length -= 1
        elif parts:
            parts.append(' ')
            length += 1
        if page_starts[page_no - 1] is None:
            page_starts[page_no - 1] = length
        parts.append(line)
        length += len(line)
    nxt = length                                    # a page with no kept text starts where the next one does
    for i in range(len(page_starts) - 1, -1, -1):
        if page_starts[i] is None:
            page_starts[i] = nxt
        nxt = page_starts[i]
    return ''.join(parts), page_starts, dict(dropped)


# =============================================================================
# Sentences
# =============================================================================

_ABBREVIATIONS = frozenset('''al e.g i.e etc fig figs eq eqs sec secs ref refs vs cf approx resp no nos vol pp ch
tab dr mr mrs ms prof inc ltd jr sr st est var max min avg std'''.split())
_BOUNDARY = re.compile(r'[.!?]["”’)\]]*\s+(?=["“(\[]?[A-Z0-9])')


def split_sentences(text: str) -> list[tuple[int, int]]:
    """[(start, end)] of sentences; does not split after "et al.", "e.g.", "Fig." or an initial ("J. Smith")."""
    spans, start = [], 0
    for m in _BOUNDARY.finditer(text):
        before = text[start:m.start() + 1]
        word = re.search(r'(\S+)\.$', before)
        if word:
            w = word.group(1).lower().strip('("[')
            if w in _ABBREVIATIONS or w.rstrip('.') in _ABBREVIATIONS or (len(w) == 1 and w.isalpha()):
                continue
        end = m.end()
        spans.append((start, end))
        start = end
    if start < len(text):
        spans.append((start, len(text)))
    out = []
    for a, b in spans:
        piece = text[a:b]
        lead = len(piece) - len(piece.lstrip())
        stripped = piece.strip()
        if stripped:
            out.append((a + lead, a + lead + len(stripped)))
    return out


def _cut_long(text: str, a: int, b: int) -> list[tuple[int, int]]:
    words = list(re.finditer(r'\S+', text[a:b]))
    if len(words) <= MAX_SENTENCE_WORDS:
        return [(a, b)]
    pieces = []
    for i in range(0, len(words), SPLIT_SENTENCE_WORDS):
        chunk = words[i:i + SPLIT_SENTENCE_WORDS]
        pieces.append((a + chunk[0].start(), a + chunk[-1].end()))
    return pieces


def _usable(sentence: str) -> bool:
    words = re.findall(r'[^\W\d_]{2,}', sentence)
    chars = [c for c in sentence if not c.isspace()]
    return len(sentence.split()) >= MIN_SENTENCE_WORDS and len(words) >= 3 and \
        sum(c.isalpha() for c in chars) / max(1, len(chars)) >= 0.6


def pdf_sentences(text: str, page_starts: list[int]) -> list[tuple[int, str]]:
    """[(page, sentence)] in reading order."""
    import bisect
    out = []
    for a, b in split_sentences(text):
        for s, e in _cut_long(text, a, b):
            sentence = text[s:e]
            if _usable(sentence):
                out.append((bisect.bisect_right(page_starts, s), sentence))
    return out


# =============================================================================
# Build
# =============================================================================

def _index_dir() -> Path:
    from config.settings import settings
    return settings.PLAGIARISM_INDEX_PATH


def corpus_hash(pdf_dir: Path) -> str:
    """
    sha256 over (file name, size, content hash) of every PDF and titles.json.
    Content rather than mtime: a git checkout (every Render deploy) resets
    mtimes, which would force a 10-minute rebuild for an unchanged corpus.
    Hashing the ~70MB corpus takes well under a second.
    """
    h = hashlib.sha256()
    files = sorted(pdf_dir.glob('*.pdf')) + [p for p in [pdf_dir / 'titles.json'] if p.exists()]
    for p in files:
        digest = hashlib.sha256()
        with open(p, 'rb') as f:
            for block in iter(lambda: f.read(1 << 20), b''):
                digest.update(block)
        h.update(f'{p.name}|{p.stat().st_size}|{digest.hexdigest()}\n'.encode('utf-8'))
    return h.hexdigest()


def build_config() -> dict:
    """Everything besides the PDFs that changes the index's content."""
    from config.settings import settings
    return {
        'format': INDEX_FORMAT,
        'ngram': NGRAM,
        'windows': list(WINDOW_SIZES),
        'embedding_model': settings.EMBEDDING_MODEL,
        'tokens': hashlib.sha256(json.dumps([sorted(STOPWORDS), sorted(DOMAIN_TERMS), sorted(_IRREGULAR.items()),
                                             MIN_SENTENCE_WORDS, MAX_SENTENCE_WORDS]).encode()).hexdigest()[:16],
    }


def _rss_mb(peak: bool = False) -> float | None:
    """Resident memory of this process in MB, current or peak (Linux /proc, Windows API); None if unknown."""
    try:
        if sys.platform.startswith('linux'):
            field = 'VmHWM:' if peak else 'VmRSS:'
            with open('/proc/self/status') as f:
                for line in f:
                    if line.startswith(field):
                        return int(line.split()[1]) / 1024
        if sys.platform == 'win32':
            import ctypes
            from ctypes import wintypes

            class _Counters(ctypes.Structure):
                _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                            ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                            ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                            ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                            ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]
            c = _Counters()
            c.cb = ctypes.sizeof(c)
            kernel32, psapi = ctypes.WinDLL('kernel32'), ctypes.WinDLL('psapi')
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE          # 64-bit handle, not int
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            if psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb):
                return (c.PeakWorkingSetSize if peak else c.WorkingSetSize) / 2 ** 20
    except Exception:
        pass
    return None


def is_current(index_dir: Path | None = None) -> bool:
    from config.settings import settings
    index_dir = Path(index_dir or _index_dir())
    try:
        manifest = json.loads((index_dir / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    files = ('sentences.json', 'units.npz', 'ngrams.npz', 'embeddings.npy')
    return (manifest.get('corpus_hash') == corpus_hash(settings.PDF_DIRECTORY)
            and manifest.get('config') == build_config()
            and all((index_dir / f).exists() for f in files))


def build_index(force: bool = False, index_dir: Path | None = None) -> dict | None:
    """Build the index unless it is current. Returns the manifest (None when skipped)."""
    from config.settings import settings
    from core.embeddings import get_embeddings

    index_dir = Path(index_dir or _index_dir())
    if not force and is_current(index_dir):
        logger.info("Similarity index in %s is current (corpus and config unchanged); --force rebuilds", index_dir)
        return None
    t0 = time.perf_counter()
    pdf_dir = settings.PDF_DIRECTORY
    titles = json.loads((pdf_dir / 'titles.json').read_text(encoding='utf-8')) if (pdf_dir / 'titles.json').exists() else {}
    pdf_files = sorted(pdf_dir.glob('*.pdf'), key=lambda p: (int(p.name.split('_')[0]) if p.name.split('_')[0].isdigit() else 10 ** 6, p.name))
    if not pdf_files:
        raise ValueError(f"No PDF files found in {pdf_dir}")

    # 1-3. text (two passes: the clean pages give the vocabulary that repairs broken ones), sentences
    raw = {}
    for path in pdf_files:
        try:
            raw[path] = read_pages(path)
        except Exception as e:
            logger.error("Skipping %s: %s", path.name, e)
    repairer = WordRepairer(build_vocabulary(list(raw.values())))
    pdfs, sentences, dropped, empty = [], [], Counter(), []
    for pdf_no, path in enumerate(pdf_files):
        if path not in raw:
            continue
        text, page_starts, d = extract_pdf(path, pages=raw.pop(path), repairer=repairer)
        dropped.update(d)
        found = pdf_sentences(text, page_starts)
        if not found:
            empty.append(path.name)
        pdfs.append({'file': path.name, 'title': titles.get(path.name) or path.stem})
        pdf_idx = len(pdfs) - 1
        for i, (page, sentence) in enumerate(found):
            sentences.append([pdf_idx, page, i, sentence])
        logger.info("%3d/%d %-60s %4d sentences", pdf_no + 1, len(pdf_files), path.name[:60], len(found))
    t_text = time.perf_counter() - t0

    # Windows of 2 and 3 consecutive sentences of the same PDF.
    first = list(range(len(sentences)))
    size = [1] * len(sentences)
    for w in WINDOW_SIZES:
        for i in range(len(sentences) - w + 1):
            if sentences[i][0] == sentences[i + w - 1][0]:
                first.append(i)
                size.append(w)
    first_arr = np.asarray(first, dtype=np.int32)
    size_arr = np.asarray(size, dtype=np.int8)

    # 4a-b. 6-gram inverted index and document frequency
    t1 = time.perf_counter()
    hashes, sids = [], []
    for sid, (_, _, _, sentence) in enumerate(sentences):
        hs = set(ngram_hashes([k for k, _, _ in content_tokens(sentence)]))
        hashes.extend(hs)
        sids.extend([sid] * len(hs))
    h = np.asarray(hashes, dtype=np.uint64)
    s = np.asarray(sids, dtype=np.int32)
    order = np.lexsort((s, h))
    h, s = h[order], s[order]
    uniq, offsets = np.unique(h, return_index=True)
    offsets = np.append(offsets, len(h)).astype(np.int64)
    pdf_of = np.asarray([row[0] for row in sentences], dtype=np.int32)
    pairs = np.unique(np.stack([h, pdf_of[s].astype(np.uint64)], axis=1), axis=0) if len(h) else np.zeros((0, 2), np.uint64)
    df = np.zeros(len(uniq), dtype=np.uint16)
    if len(pairs):
        u, counts = np.unique(pairs[:, 0], return_counts=True)
        df[np.searchsorted(uniq, u)] = counts
    t_ngram = time.perf_counter() - t1

    # 4c. embeddings of sentences and windows
    t2 = time.perf_counter()
    texts = [' '.join(sentences[f + j][3] for j in range(n)) for f, n in zip(first, size)]
    model = get_embeddings().model
    # Shortest first: a batch is padded to its longest text, so similar lengths
    # together waste far less compute, and small batches keep ONNX Runtime's
    # memory (which grows with batch x length) low.
    order_by_len = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    emb = None
    for i in range(0, len(texts), 4096):
        ids = order_by_len[i:i + 4096]
        vecs = np.asarray(list(model.embed([texts[k] for k in ids], batch_size=EMBED_BATCH)), dtype=np.float32)
        if emb is None:
            emb = np.empty((len(texts), vecs.shape[1]), dtype=np.float32)
        emb[ids] = vecs
        logger.info("embedded %d/%d units", min(i + 4096, len(texts)), len(texts))
    del texts
    norms = np.linalg.norm(emb, axis=1, keepdims=True)
    emb /= np.maximum(norms, 1e-12)
    t_embed = time.perf_counter() - t2

    # Save (to a temp dir first, so a failed build never leaves a half-written index)
    tmp = index_dir.with_name(index_dir.name + '.tmp')
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / 'sentences.json').write_text(json.dumps({'pdfs': pdfs, 'sentences': sentences}, ensure_ascii=False), encoding='utf-8')
    np.savez(tmp / 'units.npz', first=first_arr, size=size_arr)
    np.savez(tmp / 'ngrams.npz', hashes=uniq, offsets=offsets, postings=s, df=df)
    np.save(tmp / 'embeddings.npy', emb)

    from config.settings import settings as cfg
    common = int((df >= cfg.PLAGIARISM_COMMON_DF).sum())
    stats = {
        'pdfs': len(pdfs),
        'pdfs_without_text': empty,
        'sentences': len(sentences),
        'windows': {f'{w}_sentences': int((size_arr == w).sum()) for w in WINDOW_SIZES},
        'units': len(first),
        'unique_ngrams': int(len(uniq)),
        'ngram_postings': int(len(s)),
        'common_ngrams': common,
        'common_pct': round(100 * common / max(1, len(uniq)), 2),
        'common_df': cfg.PLAGIARISM_COMMON_DF,
        'dropped_lines': dict(dropped),
        'seconds': {'text': round(t_text, 1), 'ngrams': round(t_ngram, 1), 'embeddings': round(t_embed, 1)},
        'embed_batch': EMBED_BATCH,
        'build_peak_rss_mb': round(_rss_mb(peak=True) or 0, 1) or None,
    }
    manifest = {'corpus_hash': corpus_hash(pdf_dir), 'config': build_config(), 'stats': stats,
                'built_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    (tmp / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    if index_dir.exists():
        for f in index_dir.iterdir():
            f.unlink()
        index_dir.rmdir()
    os.replace(tmp, index_dir)
    stats['seconds']['total'] = round(time.perf_counter() - t0, 1)
    stats['disk_mb'] = round(sum(f.stat().st_size for f in index_dir.iterdir()) / 2 ** 20, 1)
    manifest['stats'] = stats
    (index_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return manifest


# =============================================================================
# Load (query side; Phase 2 adds the search methods)
# =============================================================================

class CorpusIndex:
    """The built index, held in memory once per process."""

    def __init__(self, index_dir: Path):
        import faiss

        index_dir = Path(index_dir)
        meta = json.loads((index_dir / 'sentences.json').read_text(encoding='utf-8'))
        self.manifest = json.loads((index_dir / 'manifest.json').read_text(encoding='utf-8'))
        self.pdfs: list[dict] = meta['pdfs']
        self.sentences: list[list] = meta['sentences']
        units = np.load(index_dir / 'units.npz')
        self.unit_first, self.unit_size = units['first'], units['size']
        ngrams = np.load(index_dir / 'ngrams.npz')
        self.ngram_hashes, self.ngram_offsets = ngrams['hashes'], ngrams['offsets']
        self.ngram_postings, self.ngram_df = ngrams['postings'], ngrams['df']
        # The vectors are stored once (embeddings.npy) and copied into the FAISS
        # index here; the memory-mapped file is released afterwards.
        vectors = np.load(index_dir / 'embeddings.npy', mmap_mode='r')
        self.faiss = faiss.IndexFlatIP(vectors.shape[1])
        self.faiss.add(np.ascontiguousarray(vectors, dtype=np.float32))
        del vectors

    def sentences_with(self, h: int) -> np.ndarray:
        """Sentence ids containing the 6-gram with hash h (empty if none)."""
        i = int(np.searchsorted(self.ngram_hashes, np.uint64(h)))
        if i >= len(self.ngram_hashes) or self.ngram_hashes[i] != np.uint64(h):
            return self.ngram_postings[:0]
        return self.ngram_postings[self.ngram_offsets[i]:self.ngram_offsets[i + 1]]

    def array_mb(self) -> float:
        arrays = (self.unit_first, self.unit_size, self.ngram_hashes, self.ngram_offsets, self.ngram_postings, self.ngram_df)
        return (sum(a.nbytes for a in arrays) + self.faiss.ntotal * self.faiss.d * 4) / 2 ** 20


def measure_load(index_dir: Path | None = None) -> dict:
    """Load the index in this process and report what it costs in RAM."""
    import faiss  # noqa: F401  (imported first so the delta is the index, not the library)
    gc.collect()
    before = _rss_mb()
    t = time.perf_counter()
    idx = CorpusIndex(index_dir or _index_dir())
    seconds = time.perf_counter() - t
    gc.collect()
    after = _rss_mb()
    return {'load_seconds': round(seconds, 2), 'arrays_mb': round(idx.array_mb(), 1),
            'rss_delta_mb': round(after - before, 1) if before is not None and after is not None else None}


def measure_load_fresh(index_dir: Path | None = None) -> dict:
    """measure_load in a new Python process, so leftovers from a build do not count."""
    import subprocess
    code = ('import json, sys; sys.path.insert(0, sys.argv[1]); from core import corpus_index as c; '
            'print(json.dumps(c.measure_load(sys.argv[2])))')
    out = subprocess.run([sys.executable, '-c', code, str(Path(__file__).resolve().parent.parent),
                          str(index_dir or _index_dir())], capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


if __name__ == '__main__' and len(sys.argv) > 1 and sys.argv[1] == 'measure':
    print(json.dumps(measure_load()))
