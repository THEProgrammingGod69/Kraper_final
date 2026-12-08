"""
Run from rag_service/:  python eval/sample_paper_test.py

Sample Kraper-style paper with planted plagiarism, labelled per sentence, run
through (A) the shipped checker (core/plagiarism.py, plagiarism-2) and (B) a
prototype of the Phase 2 rules on the new sentence index (core/corpus_index.py).
"""
import sys, time, json, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # rag_service/
sys.stdout.reconfigure(encoding='utf-8')
import logging; logging.disable(logging.WARNING)
import numpy as np

# label: exact | homoglyph | light | paraphrase | common | original | quoted
# (label, expected source pdf prefix or None, cited?, text)
PAPER = {
 'abstract': ('Abstract', [
  ('common', None, 0, 'In this paper, we propose a novel framework for the automatic triage of customer complaints.'),
  ('original', None, 0, 'Our system routes each incoming complaint ticket to one of fourteen resolution teams within two seconds of submission.'),
  ('original', None, 0, 'On a corpus of 48,000 anonymised tickets from a regional telecom operator, it reaches a macro-averaged F1 of 0.81.'),
  ('common', None, 0, 'Experimental results demonstrate the effectiveness of the proposed approach compared with strong baselines.'),
 ]),
 'introduction': ('Introduction', [
  ('common', None, 0, 'Deep learning has achieved remarkable success in a wide range of natural language processing tasks in recent years.'),
  ('original', None, 0, 'Complaint triage is still largely manual in mid-sized operators, where supervisors read every ticket before assigning it.'),
  ('original', None, 0, 'Misrouted tickets bounce between teams an average of 2.3 times, which delays resolution by more than a day.'),
  ('exact', '43_', 0, 'In this work we demonstrate that simple feed-forward networks without any recurrence can achieve comparable or better accuracies than LSTMs, as long as they are globally normalized.'),
  ('light', '65_', 0, 'One advantage of neural machine translation is that it avoids many brittle design decisions found in traditional phrase-based translation systems.'),
  ('common', None, 0, 'The rest of this paper is organized as follows.'),
 ]),
 'literature_review': ('Literature Review', [
  ('exact', '2_', 0, 'Conditional random fields offer several advantages over hidden Markov models and stochastic grammars for such tasks, including the ability to relax strong independence assumptions made in those models.'),
  ('exact', '2_', 0, 'Conditional random fields also avoid a fundamental limitation of maximum entropy Markov models (MEMMs) and other discriminative Markov models based on directed graphical models, which can be biased towards states with few successor states.'),
  ('exact', '2_', 0, 'We present iterative parameter estimation algorithms for conditional random fields and compare the performance of the resulting models to HMMs and MEMMs on synthetic and natural-language data.'),
  ('exact', '26_', 1, 'LDA is a three-level hierarchical Bayesian model, in which each item of a collection is modeled as a finite mixture over an underlying set of topics [2].'),
  ('paraphrase', '26_', 0, 'Because it is a properly specified generative model, LDA extends naturally to documents it has not seen before.'),
  ('quoted', '26_', 1, 'Blei et al. note that “LDA is based on a simple exchangeability assumption for the words and topics in a document” [2].'),
  ('light', '22_', 1, 'The representation of the source sentence can also change dynamically by using an attention mechanism that considers only the words relevant for translation at any given time [3].'),
  ('original', None, 0, 'Earlier complaint-routing systems relied on keyword rules maintained by each team, which drifted as products changed.'),
 ]),
 'methodology': ('Methodology', [
  ('original', None, 0, 'Each ticket is first stripped of account numbers and phone numbers by a rule-based anonymiser before any model sees it.'),
  ('light', '33_', 0, 'Our architecture uses a convolutional neural network and a highway network over characters, and its output is fed to a long short-term memory recurrent neural network language model.'),
  ('exact', '12_', 0, 'Dropout prevents co-adaptation of hidden units by randomly dropping out—i.e., setting to zero—a proportion p of the hidden units during fowardbackpropagation.'),
  ('light', '1_', 0, 'Hence, we want our learning algorithm to exploit the unlabeled data as much as it possibly can.'),
  ('original', None, 0, 'Tickets written in a mix of Hindi and English are transliterated to Latin script so that a single vocabulary covers both.'),
  ('original', None, 0, 'The routing head is a fourteen-way softmax trained with class weights inversely proportional to team ticket volume.'),
  ('homoglyph', '11_', 0, 'We cоnstructed sеveral largescale dаtasets to show that chаracter-level convolutional netwоrks cou\u200bld achieve state-of-the-art or competitive results.'),
 ]),
 'results': ('Results and Discussion', [
  ('original', None, 0, 'Routing accuracy rose from 71 percent with the keyword rules to 86 percent with the hybrid model on the held-out month.'),
  ('paraphrase', '44_', 0, 'Even with only a modest amount of manually annotated trees for training, the model performs on par with conventional parsers, so it needs far less data than encoder-decoder networks lacking attention.'),
  ('paraphrase', '60_', 0, 'The authors describe a sequence learning method trained end to end that assumes very little about how the input and output sequences are structured.'),
  ('exact', '18_', 0, 'Using the DistBelief distributed framework, it should be possible to train the CBOW and Skip-gram models even on corpora with one trillion words, for basically unlimited size of the vocabulary.'),
  ('original', None, 0, 'Most remaining errors involve billing disputes that mention a network outage, which two teams could legitimately own.'),
  ('original', None, 0, 'Supervisors overrode the model on 6 percent of tickets during the four-week pilot, mostly for high-value enterprise accounts.'),
 ]),
}
REFERENCES = [
    {'position': 1, 'title': 'Conditional Random Fields: Probabilistic Models for Segmenting and Labeling Sequence Data', 'doi': None},
    {'position': 2, 'title': 'Latent Dirichlet Allocation', 'doi': None},
    {'position': 3, 'title': 'Skip-Thought Vectors', 'doi': None},
]
POSITIVE = {'exact', 'homoglyph', 'light', 'paraphrase'}
NEGATIVE = {'common', 'original'}


def build_sections():
    sections, truth = [], []
    for key, (heading, rows) in PAPER.items():
        content, pos = '', 0
        for label, src, cited, text in rows:
            if content:
                content += ' '
            start = len(content)
            content += text
            truth.append({'section': key, 'start': start, 'end': len(content), 'label': label, 'src': src,
                          'cited': cited, 'text': text})
        sections.append({'section_key': key, 'heading': heading, 'content': content})
    return sections, truth


def prf(rows, flagged):
    tp = sum(1 for r in rows if r['label'] in POSITIVE and flagged(r))
    fn = sum(1 for r in rows if r['label'] in POSITIVE and not flagged(r))
    fp = sum(1 for r in rows if r['label'] in NEGATIVE and flagged(r))
    p = tp / (tp + fp) if tp + fp else 0.0
    rc = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * rc / (p + rc) if p + rc else 0.0
    return tp, fp, fn, p, rc, f1


def per_category(rows, flagged):
    out = {}
    for lab in ('exact', 'homoglyph', 'light', 'paraphrase', 'common', 'original', 'quoted'):
        sel = [r for r in rows if r['label'] == lab]
        out[lab] = f"{sum(1 for r in sel if flagged(r))}/{len(sel)}"
    return out


sections, truth = build_sections()
print(f"sample paper: {len(sections)} sections, {len(truth)} sentences, "
      f"{sum(len(s['content'].split()) for s in sections)} words")
print('labels:', {lab: sum(1 for t in truth if t['label'] == lab) for lab in ('exact', 'homoglyph', 'light', 'paraphrase', 'common', 'original', 'quoted')})

# ---------------------------------------------------------------- A: shipped checker
from core import plagiarism as P
store, embeddings, index_dir = P._load_store()
checker = P.PlagiarismChecker(store, embeddings, index_dir)
checker.check(sections[:1])                                   # warm-up (model loads)
t = time.perf_counter()
report = checker.check(sections, references=REFERENCES)
a_ms = (time.perf_counter() - t) * 1000
by_key = {s['section_key']: s for s in report['sections']}
for r in truth:
    r['A'] = None
    for m in by_key[r['section']]['matches']:
        overlap = min(m['end'], r['end']) - max(m['start'], r['start'])
        if overlap > 0.5 * (r['end'] - r['start']):
            r['A'] = m
            break

# ---------------------------------------------------------------- B: Phase 2 prototype on the new index
from core import corpus_index as C
from config.settings import settings
idx = C.CorpusIndex(settings.PLAGIARISM_INDEX_PATH)
model = embeddings.model
ce = P.get_cross_encoder()
t = time.perf_counter()
for r in truth:
    text = C.normalize_text(r['text'])
    toks = C.content_tokens(text)
    r['B'] = None
    if r['label'] == 'quoted' or len(re.findall(r'\w+', text)) < 8:
        r['B'] = {'skipped': True}
        continue
    grams = C.ngram_hashes([k for k, _, _ in toks])
    hits = {}
    for h in set(grams):
        i = int(np.searchsorted(idx.ngram_hashes, np.uint64(h)))
        if i < len(idx.ngram_hashes) and idx.ngram_hashes[i] == np.uint64(h):
            if idx.ngram_df[i] >= settings.PLAGIARISM_COMMON_DF:
                continue
            for sid in idx.ngram_postings[idx.ngram_offsets[i]:idx.ngram_offsets[i + 1]]:
                hits[int(sid)] = hits.get(int(sid), 0) + 1
    best_sid, shared = max(hits.items(), key=lambda kv: kv[1]) if hits else (None, 0)
    containment = shared / len(set(grams)) if grams else 0.0
    vec = np.asarray(list(model.embed([text])), dtype=np.float32)
    vec /= np.linalg.norm(vec)
    D, I = idx.faiss.search(vec, 5)
    units = [(float(d), int(u)) for d, u in zip(D[0], I[0])]
    unit_text = lambda u: ' '.join(idx.sentences[idx.unit_first[u] + j][3] for j in range(idx.unit_size[u]))
    cos, top_u = units[0]
    ce_scores = [P._sigmoid(s) for s in ce.rerank(text, [unit_text(u) for _, u in units])] if ce else [0.0] * 5
    k = int(np.argmax(ce_scores))
    pdf_of = lambda sid: idx.pdfs[idx.sentences[sid][0]]['file']
    r['B'] = {'containment': containment, 'exact_src': pdf_of(best_sid) if best_sid is not None else None,
              'cos': cos, 'cos_src': pdf_of(int(idx.unit_first[top_u])), 'ce': ce_scores[k],
              'ce_src': pdf_of(int(idx.unit_first[units[k][1]])), 'source_text': unit_text(top_u)}
b_ms = (time.perf_counter() - t) * 1000

COPIED, PARA, REVIEW_LO = 0.5, 0.85, 0.75
def b_label(b, rerank=False, use_ngram=True, use_emb=True):
    if not b or b.get('skipped'):
        return 'SKIPPED'
    if use_ngram and b['containment'] >= COPIED:
        return 'COPIED'
    if use_emb and (b['cos'] >= PARA or (rerank and b['ce'] >= 0.5 and b['cos'] >= 0.70)):
        return 'PARAPHRASED'
    if use_emb and b['cos'] >= REVIEW_LO:
        return 'REVIEW'
    return 'CLEAN'

variants = {
    'A  shipped checker (plagiarism-2)': lambda r: r['A'] is not None,
    'B1 n-gram only (containment >= 0.5)': lambda r: b_label(r['B'], use_emb=False) == 'COPIED',
    'B2 embedding only (cos >= 0.85)': lambda r: b_label(r['B'], use_ngram=False) == 'PARAPHRASED',
    'B3 both': lambda r: b_label(r['B']) in ('COPIED', 'PARAPHRASED'),
    'B4 both + rerank (quora CE >= 0.5)': lambda r: b_label(r['B'], rerank=True) in ('COPIED', 'PARAPHRASED'),
    'B4 + REVIEW counted as flagged': lambda r: b_label(r['B'], rerank=True) in ('COPIED', 'PARAPHRASED', 'REVIEW'),
}
print(f"\ntimes: A {a_ms:.0f} ms for the paper, B {b_ms:.0f} ms ({b_ms / len(truth):.0f} ms/sentence)\n")
print('| detector | TP | FP | FN | precision | recall | F1 | exact | homoglyph | light | paraphrase | common (FP) | original (FP) | quoted |')
print('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
for name, fl in variants.items():
    tp, fp, fn, p, rc, f1 = prf(truth, fl)
    c = per_category(truth, fl)
    print(f"| {name} | {tp} | {fp} | {fn} | {p:.2f} | {rc:.2f} | {f1:.2f} | {c['exact']} | {c['homoglyph']} | {c['light']} | {c['paraphrase']} | {c['common']} | {c['original']} | {c['quoted']} |")

print('\nshipped checker report summary:', json.dumps(report['summary']))
print('\nper sentence:')
for r in truth:
    a = r['A']
    b = r['B']
    al = f"{a['verdict']}({a['type'][:4]}, {a['source_id'][:12]})" if a else '-'
    bl = b_label(b, rerank=True)
    bd = '' if b.get('skipped') else f"cont={b['containment']:.2f} cos={b['cos']:.2f} ce={b['ce']:.2f} src={(b['exact_src'] if b['containment'] >= COPIED else b['cos_src'])[:12]}"
    print(f"{r['label']:<10} exp={str(r['src']):<5} A={al:<45} B={bl:<11} {bd} | {r['text'][:60]}")
