"""
Model II: the de-plagiarizer.

Model I (core/rag_pipeline.py) writes each section from retrieved corpus
excerpts, so some sentences inevitably land close to their sources. Model II
finds those sentences and rewrites them until they are the paper's own words,
without changing what they say.

    detect   -> core/plagiarism.py (fingerprints + span alignment + MiniLM +
                paraphrase cross-encoder) reports every copied / paraphrased span
    plan     -> each flagged span is widened to whole sentences; overlapping
                spans are merged; quotes, citations-only lines and figure
                placeholders are left alone
    rewrite  -> an LLM (settings.deplag_*; Llama by default) proposes several
                rewrites of each sentence, seeing the source it must move away
                from and the sentences around it
    verify   -> every candidate is checked locally before it is accepted:
                  hard rules  same [n] citation markers, same numbers, same
                              inline math, sane length
                  meaning     MiniLM cosine to the original >= MEANING_MIN
                  originality no copied span (same aligner the checker uses)
                              AND the checker's own paraphrase rule
                              (is_paraphrase) no longer fires against the
                              whole corpus, not just the one source
                the lowest-risk passing candidate wins; if none passes the
                sentence is retried once with stricter instructions, and
                otherwise kept unchanged and reported as unresolved
    re-check -> the whole paper is checked again; rounds repeat (new flags
                only) until the flagged share is <= DEPLAG_TARGET_FLAGGED or
                DEPLAG_MAX_ROUNDS is reached

Nothing is trained; the verification is the same detector the report uses, so
"accepted" means the checker itself no longer flags the sentence.
"""

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from config.settings import settings
from core import plagiarism
from core.llm_client import get_rewriter_client

logger = logging.getLogger(__name__)

REWRITE_VERDICTS = {'uncited_copy', 'needs_quotes', 'uncited_paraphrase'}
MEANING_MIN = 0.80            # cosine(candidate, original): same claim
MEANING_FLOOR = 0.72          # fallback acceptance when nothing reaches MEANING_MIN
MAX_SHARED_RUN = 5            # longest run of words a candidate may share with its source
CANDIDATES = 3
MAX_WORKERS = 4
MIN_TARGET_WORDS = 6

_NUMBER = re.compile(r'(?<![\w.])\d+(?:[.,]\d+)*%?')
_CITE = re.compile(r'\[\d{1,3}(?:\s*[,–—-]\s*\d{1,3})*\]')
_MATH = re.compile(r'\$\$.+?\$\$|\$[^$\n]+\$')
_PLACEHOLDER = re.compile(r'\[IMAGE SUGGESTION|\[\[(?:FIGURE|TABLE)\b|^\s*[-*#|]|^\s*\*\*\[', re.I)
_REF = re.compile(r'\[\[ref:[A-Za-z0-9_-]{1,32}\]\]')

SYSTEM_PROMPT = """You are Model II of an academic writing pipeline: an originality editor.
A passage from a research paper is too close to a published source. Rewrite it so it is
genuinely original wording while saying exactly the same thing.

Rules:
1. Keep the meaning, every claim, and the level of certainty. Add nothing, drop nothing.
2. Keep every citation marker like [3] exactly as written, attached to the claim it supports.
   Keep every figure/table reference token like [[ref:fig1]] exactly as written; it stands for
   "Fig. 1" or "Table I" and must stay a grammatical noun in the sentence.
3. Keep every number, unit, symbol, inline math ($...$), dataset, model and method name unchanged.
4. Change the sentence structure, not just individual words: reorder clauses, switch between
   active and passive voice, merge or split sentences, use different verbs and connectives.
5. Never reuse a run of more than four consecutive words from the SOURCE.
6. Formal academic register, third person, IEEE style. No first person, no filler, no hype.
7. Return ONLY JSON: {"rewrites": ["...", "...", "..."]} with three different rewrites."""


def _shared_run(a_words, b_words):
    """Longest run of consecutive words two token lists share."""
    if not a_words or not b_words:
        return 0
    import difflib
    m = difflib.SequenceMatcher(None, a_words, b_words, autojunk=False)
    return max((blk.size for blk in m.get_matching_blocks()), default=0)


def _words(text):
    return [t[0] for t in plagiarism.tokenize(text)]


def _parse_rewrites(raw):
    text = re.sub(r'```(?:json)?', '', raw or '').strip()
    start, end = text.find('{'), text.rfind('}')
    if start != -1 and end > start:
        try:
            data = json.loads(text[start:end + 1])
            items = data.get('rewrites') if isinstance(data, dict) else None
            if isinstance(items, list):
                return [str(x).strip() for x in items if str(x).strip()]
        except json.JSONDecodeError:
            pass
    start, end = text.find('['), text.rfind(']')
    if start != -1 and end > start:
        try:
            items = json.loads(text[start:end + 1])
            if isinstance(items, list):
                return [str(x).strip() for x in items if str(x).strip()]
        except json.JSONDecodeError:
            pass
    # Last resort: one rewrite per non-empty line, numbering stripped.
    lines = [re.sub(r'^\s*(?:\d+[.)]|[-*])\s*', '', ln).strip().strip('"') for ln in text.splitlines()]
    return [ln for ln in lines if len(ln.split()) >= 4]


def _repair(candidate, original):
    """Re-attach citation markers the model dropped (before the final punctuation)."""
    candidate = candidate.strip().strip('"“”')
    missing = [c for c in _CITE.findall(original) if c not in candidate]
    if missing:
        m = re.search(r'([.!?])\s*$', candidate)
        tail = ' ' + ' '.join(missing)
        candidate = (candidate[:m.start()] + tail + m.group(1)) if m else candidate + tail
    if original.rstrip()[-1:] in '.!?' and candidate[-1:] not in '.!?':
        candidate += original.rstrip()[-1]
    return candidate


@dataclass
class Target:
    section_key: str
    heading: str
    start: int
    end: int
    text: str
    verdict: str
    type: str
    source_id: str
    source_title: str
    source_text: str
    similarity: float = None
    before: str = ''
    after: str = ''


@dataclass
class Outcome:
    target: Target
    rewritten: str = None
    status: str = 'unresolved'        # rewritten | unresolved | failed
    reason: str = ''
    scores: dict = field(default_factory=dict)
    attempts: int = 0
    duration_ms: int = 0


class Deplagiarizer:
    def __init__(self, checker, rewriter=None):
        self.checker = checker
        self.rewriter = rewriter or get_rewriter_client()
        self.embeddings = checker.embeddings
        self._lock = threading.Lock()
        self.tokens = {'prompt': 0, 'completion': 0, 'calls': 0}
        self.extra_sources = []       # literature abstracts, compared exactly as the checker does

    def _set_literature(self, literature):
        self.extra_sources = [
            plagiarism._Source(f"doi:{w['doi']}" if w.get('doi') else f"lit:{i}", 'literature',
                               w.get('title') or 'Untitled', w.get('abstract') or '', doi=w.get('doi'))
            for i, w in enumerate(literature or []) if (w.get('abstract') or '').strip()
        ]

    # ------------------------------------------------------------------ plan

    def plan(self, report, skip_texts=()):
        """Flagged matches in a report -> sentence-level rewrite targets."""
        sources = {s['id']: s for s in report.get('sources', [])}
        targets = []
        for sec in report.get('sections', []):
            content = sec.get('content') or ''
            sentences = plagiarism.split_sentences(content)
            spans = []
            for m in sec.get('matches', []):
                wanted = m['verdict'] in REWRITE_VERDICTS or (
                    m['verdict'] == 'cited_paraphrase'
                    and (m.get('similarity') or 0) >= settings.DEPLAG_CITED_PARAPHRASE_SIMILARITY)
                if not wanted:
                    continue
                a = min((s for s, e in sentences if s <= m['start'] < e), default=m['start'])
                b = max((e for s, e in sentences if s < m['end'] <= e), default=m['end'])
                spans.append([a, b, m])
            spans.sort(key=lambda s: s[0])
            merged = []
            for a, b, m in spans:
                if merged and a < merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], b)
                    merged[-1][2].append(m)
                else:
                    merged.append([a, b, [m]])
            for a, b, ms in merged:
                text = content[a:b]
                if len(_words(text)) < MIN_TARGET_WORDS or _PLACEHOLDER.search(text) or text in skip_texts:
                    continue
                main = max(ms, key=lambda m: m['words'])
                src = sources.get(main['source_id'], {})
                prev_s = [content[s:e] for s, e in sentences if e <= a][-1:]
                next_s = [content[s:e] for s, e in sentences if s >= b][:1]
                targets.append(Target(
                    section_key=sec['section_key'], heading=sec['heading'], start=a, end=b, text=text,
                    verdict=main['verdict'], type=main['type'], source_id=main['source_id'],
                    source_title=src.get('title') or main['source_id'],
                    source_text=' '.join(m['source_text'] for m in ms)[:1500],
                    similarity=main.get('similarity'),
                    before=prev_s[0] if prev_s else '', after=next_s[0] if next_s else '',
                ))
        return targets

    # --------------------------------------------------------------- rewrite

    def _prompt(self, t, stricter=None):
        keep = []
        cites = _CITE.findall(t.text)
        refs = _REF.findall(t.text)
        nums = _NUMBER.findall(_CITE.sub(' ', _REF.sub(' ', t.text)))
        maths = _MATH.findall(t.text)
        if cites:
            keep.append('citation markers ' + ' '.join(dict.fromkeys(cites)))
        if refs:
            keep.append('figure/table reference tokens ' + ' '.join(dict.fromkeys(refs)))
        if nums:
            keep.append('numbers ' + ', '.join(dict.fromkeys(nums)))
        if maths:
            keep.append('math ' + ' '.join(maths))
        extra = ''
        if stricter:
            extra = ("\nYOUR PREVIOUS REWRITES WERE REJECTED: " + stricter +
                     "\nRestructure more boldly this time, but keep the meaning exact.\n")
        return f"""SOURCE (published text this passage is too close to; do not reuse its wording):
<<<{t.source_text}>>>

PAPER SECTION: {t.heading}
SENTENCE BEFORE (context only, do not rewrite): {t.before or '(none)'}
PASSAGE TO REWRITE:
<<<{t.text}>>>
SENTENCE AFTER (context only, do not rewrite): {t.after or '(none)'}

MUST KEEP EXACTLY: {'; '.join(keep) if keep else 'nothing special'}
{extra}
Return JSON only: {{"rewrites": ["...", "...", "..."]}}"""

    def _ask(self, t, stricter=None, temperature=0.7):
        # A failed rewrite only leaves that sentence for the user, so give up sooner.
        result = self.rewriter.complete(SYSTEM_PROMPT, self._prompt(t, stricter),
                                        max_tokens=900, temperature=temperature, deadline=45.0, attempts=2)
        with self._lock:
            self.tokens['calls'] += 1
            self.tokens['prompt'] += result.prompt_tokens or 0
            self.tokens['completion'] += result.completion_tokens or 0
        return [_repair(c, t.text) for c in _parse_rewrites(result.text)][:CANDIDATES + 2]

    # ---------------------------------------------------------------- verify

    def _verify(self, t, candidates):
        """Score candidates; returns [(candidate, scores, problems)] sorted best first."""
        if not candidates:
            return []
        orig_cites = sorted(_CITE.findall(t.text))
        orig_refs = sorted(_REF.findall(t.text))
        orig_nums = set(_NUMBER.findall(_CITE.sub(' ', _REF.sub(' ', t.text))))
        orig_math = set(_MATH.findall(t.text))
        orig_words = _words(t.text)
        src_words = _words(t.source_text)

        vecs = plagiarism._unit(self.embeddings.embed_documents([t.text] + candidates))
        meaning = (vecs[1:] @ vecs[0]).tolist()
        nearest = self.checker.best_paraphrases(candidates, self.extra_sources)

        scored = []
        for i, cand in enumerate(candidates):
            problems = []
            words = _words(cand)
            if words == orig_words or _shared_run(words, orig_words) >= max(8, int(0.8 * len(orig_words))):
                problems.append('barely changed from the original')
            if sorted(_CITE.findall(cand)) != orig_cites:
                problems.append('citation markers changed')
            if sorted(_REF.findall(cand)) != orig_refs or '[[' in _REF.sub('', cand):
                problems.append('figure/table reference tokens changed')
            missing = orig_nums - set(_NUMBER.findall(_CITE.sub(' ', _REF.sub(' ', cand))))
            if missing:
                problems.append('numbers dropped: ' + ', '.join(sorted(missing)))
            if orig_math - set(_MATH.findall(cand)):
                problems.append('math changed')
            ratio = len(words) / max(1, len(orig_words))
            if not 0.55 <= ratio <= 1.8:
                problems.append(f'length changed too much ({ratio:.1f}x)')
            run = _shared_run(words, src_words)
            if run > MAX_SHARED_RUN:
                problems.append(f'still shares {run} consecutive words with the source')
            best = nearest[i]
            flagged = bool(plagiarism.is_paraphrase(best))
            if flagged:
                problems.append('the detector still reads it as a paraphrase')
            src_sim = float(best['similarity']) if best else 0.0
            sc = {
                'meaning': round(float(meaning[i]), 3),
                'source_similarity': round(src_sim, 3),
                'lexical': round(float(best['lexical']), 2) if best else 0.0,
                'paraphrase_score': None if not best or best.get('ce') is None else round(float(best['ce']), 3),
                'shared_run': int(run),
                'flagged': flagged,
            }
            if meaning[i] < MEANING_FLOOR:
                problems.append(f'meaning drifted (similarity {meaning[i]:.2f})')
            # Lower is better: closeness to the corpus, penalised for meaning loss.
            sc['risk'] = round(src_sim + 0.5 * max(0.0, MEANING_MIN - meaning[i]) + (0.3 if flagged else 0.0), 4)
            scored.append((cand, sc, problems))
        scored.sort(key=lambda x: (len(x[2]) > 0, x[1]['meaning'] < MEANING_MIN, x[1]['risk']))
        return scored

    def rewrite(self, t):
        started = time.monotonic()
        out = Outcome(target=t)
        stricter = None
        try:
            for attempt in (1, 2):
                out.attempts = attempt
                candidates = self._ask(t, stricter, temperature=0.7 if attempt == 1 else 0.95)
                scored = self._verify(t, candidates)
                if scored and not scored[0][2]:
                    cand, sc, _ = scored[0]
                    out.rewritten, out.scores, out.status = cand, sc, 'rewritten'
                    break
                if scored:
                    reasons = sorted({p for _, _, ps in scored for p in ps})
                    stricter = '; '.join(reasons)[:400]
                    out.reason = stricter
                    out.scores = scored[0][1]
                else:
                    stricter = out.reason = 'no usable rewrite was returned'
        except Exception as e:
            logger.warning("Rewrite failed for a sentence in %s: %s", t.section_key, e)
            out.status, out.reason = 'failed', str(e)[:300]
        out.duration_ms = int((time.monotonic() - started) * 1000)
        return out

    # ------------------------------------------------------------------- run

    def run(self, sections, references=(), literature=(), report=None, emit=None):
        """
        sections: [{section_key, heading, content}]
        Returns {sections: {key: text}, report, initial_report, changes, rounds, ...}.
        `emit(phase, data)` receives progress for streaming.
        """
        emit = emit or (lambda *_: None)
        started = time.monotonic()
        current = {s['section_key']: dict(s) for s in sections}
        self._set_literature(literature)
        def progress(phase, round_no):
            return lambda done, total, heading: emit(phase, {'round': round_no, 'done': done, 'total': total,
                                                             'heading': heading})

        initial = report or self.checker.check(list(current.values()), references, literature,
                                               progress=progress('detecting', 0))
        emit('detected', {'round': 0, 'summary': initial['summary']})
        report = initial
        changes, rounds, given_up = [], 0, set()

        while rounds < settings.DEPLAG_MAX_ROUNDS and report['summary']['flagged'] > settings.DEPLAG_TARGET_FLAGGED:
            targets = self.plan(report, skip_texts=given_up)
            if not targets:
                break
            rounds += 1
            emit('planned', {'round': rounds, 'targets': len(targets)})
            outcomes = []
            with ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix='rewrite') as pool:
                futures = [pool.submit(self.rewrite, t) for t in targets]
                for done, fut in enumerate(as_completed(futures), 1):
                    o = fut.result()
                    outcomes.append(o)
                    change = self._change(o, rounds)
                    changes.append(change)
                    emit('rewrote', {'round': rounds, 'done': done, 'total': len(targets), 'change': change})

            by_section = {}
            for o in outcomes:
                if o.status == 'rewritten':
                    by_section.setdefault(o.target.section_key, []).append(o)
                else:
                    given_up.add(o.target.text)
            for key, items in by_section.items():
                text = current[key]['content']
                for o in sorted(items, key=lambda o: -o.target.start):
                    t = o.target
                    if text[t.start:t.end] == t.text:
                        text = text[:t.start] + o.rewritten + text[t.end:]
                current[key]['content'] = text

            emit('verifying', {'round': rounds})
            report = self.checker.check(list(current.values()), references, literature,
                                        progress=progress('verifying', rounds))
            emit('verified', {'round': rounds, 'summary': report['summary']})

        rewritten = sum(1 for c in changes if c['status'] == 'rewritten')
        return {
            'model': {'provider': self.rewriter.provider, 'model': self.rewriter.model_name},
            'rounds': rounds,
            'before': initial['summary'],
            'after': report['summary'],
            'rewritten': rewritten,
            'unresolved': len(changes) - rewritten,
            'changes': changes,
            'report': report,
            'initial_report': initial,
            'sections': {k: v['content'] for k, v in current.items()},
            'changed_sections': sorted({c['section_key'] for c in changes if c['status'] == 'rewritten'}),
            'tokens': dict(self.tokens),
            'duration_ms': int((time.monotonic() - started) * 1000),
        }

    @staticmethod
    def _change(o, round_no):
        t = o.target
        return {
            'round': round_no, 'section_key': t.section_key, 'heading': t.heading,
            'verdict': t.verdict, 'type': t.type, 'source_id': t.source_id, 'source_title': t.source_title,
            'source_text': t.source_text[:600], 'original': t.text, 'rewritten': o.rewritten,
            'status': o.status, 'reason': o.reason, 'attempts': o.attempts,
            'before': {'similarity': t.similarity},
            'after': o.scores, 'duration_ms': o.duration_ms,
        }


def originality_summary(result=None, report=None):
    """Compact numbers stored in generation_metadata['originality'] (shown in lists)."""
    if result:
        return {
            'similarity_before': result['before']['similarity'], 'flagged_before': result['before']['flagged'],
            'similarity': result['after']['similarity'], 'flagged': result['after']['flagged'],
            'rewritten': result['rewritten'], 'unresolved': result['unresolved'], 'rounds': result['rounds'],
            'rewriter': result['model'], 'checked_at': result['report']['checked_at'],
        }
    s = report['summary']
    return {'similarity_before': s['similarity'], 'flagged_before': s['flagged'], 'similarity': s['similarity'],
            'flagged': s['flagged'], 'rewritten': 0, 'unresolved': 0, 'rounds': 0, 'rewriter': None,
            'checked_at': report['checked_at']}


def changes_log(result):
    """What is persisted of a run (the full reports are stored separately)."""
    return {k: result[k] for k in ('model', 'rounds', 'before', 'after', 'rewritten', 'unresolved',
                                   'changes', 'changed_sections', 'tokens', 'duration_ms')}
