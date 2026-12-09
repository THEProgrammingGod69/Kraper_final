"""
Checks for the plagiarism checker's precomputed source-sentence vectors
(core/plagiarism.py SentenceVectors, data/faiss_index/sentence_vectors.npz).

    python eval/sentence_vectors_test.py      (from rag_service/)

1. Round trip: vectors built, saved and loaded match on-the-fly embeddings
   (cosine >= 0.999 per unit).
2. A chunk whose text changed since the build gets None (embedded on the fly),
   never another text's vectors.
3. A file built for another corpus size or embedding model is not loaded.
4. The shipped file loads for the shipped FAISS index, and a check on a real
   paper embeds no corpus sentences on the fly.
5. The checker's per-section cache: a repeated check gives the same report,
   and after one section changes only that section is analysed again.
"""

import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import plagiarism  # noqa: E402
from core.embeddings import get_embeddings  # noqa: E402

TEXTS = [
    'Recurrent neural networks process a sequence one token at a time and keep a hidden state. '
    'Long short-term memory units add gates that decide what the state keeps and forgets over many steps.',
    'Convolutional filters slide over word embeddings and respond to local n-gram patterns in the text. '
    'Max pooling over time keeps the strongest response of each filter for the whole sentence.',
    'Short.',
    'Attention lets a model weigh every input position when producing each output. '
    'Transformers stack self-attention and feed-forward layers without any recurrence at all, '
    'which makes training on long documents much faster on parallel hardware.',
]

failures = []


def check(name, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + name + (f'  ({detail})' if detail else ''))
    if not ok:
        failures.append(name)


emb = get_embeddings()
model = plagiarism._embedding_model_name()

# 1. Round trip
sv = plagiarism.SentenceVectors.build(TEXTS, emb)
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / plagiarism.SENTENCE_VECTOR_FILE
    sv.save(path, model)
    loaded = plagiarism.SentenceVectors.load(path, len(TEXTS), model)
    check('saved file loads', loaded is not None)
    worst = 1.0
    for i, text in enumerate(TEXTS):
        units = plagiarism.source_units(plagiarism.clean_source(text))
        got = loaded.get(i, units)
        if not units:
            check(f'chunk {i} without units gives an empty matrix', got is not None and len(got) == 0)
            continue
        want = plagiarism._unit(emb.embed_documents(units))
        cos = float(np.min(np.sum(got * want, axis=1)))
        worst = min(worst, cos)
    check('stored vectors match on-the-fly embeddings', worst >= 0.999, f'worst cosine {worst:.5f}')

    # 2. Changed text -> None
    units = plagiarism.source_units(plagiarism.clean_source(TEXTS[0]))
    check('changed unit text is refused', loaded.get(0, [units[0] + ' extra'] + units[1:]) is None)
    check('different unit count is refused', loaded.get(0, units[:1]) is None)
    check('chunk id out of range is refused', loaded.get(len(TEXTS), units) is None)

    # 3. Stale files are not loaded
    check('other corpus size is not loaded', plagiarism.SentenceVectors.load(path, len(TEXTS) + 1, model) is None)
    check('other embedding model is not loaded', plagiarism.SentenceVectors.load(path, len(TEXTS), 'other/model') is None)
    check('missing file is not loaded', plagiarism.SentenceVectors.load(Path(tmp) / 'nope.npz', 4, model) is None)

# 4. The shipped file, used by a real check
from config.settings import settings  # noqa: E402
from core.rag_pipeline import get_rag_pipeline  # noqa: E402

pipe = get_rag_pipeline()
checker = plagiarism.PlagiarismChecker(pipe.vectorstore, pipe.embeddings, settings.FAISS_INDEX_PATH)
check('shipped sentence_vectors.npz loads for the shipped index', checker.sentence_vectors is not None)
if checker.sentence_vectors is not None:
    calls = []
    real = checker.embeddings.embed_documents

    class Spy:
        def __getattr__(self, name):
            return getattr(pipe.embeddings, name)

        def embed_documents(self, texts):
            calls.append(len(texts))
            return real(texts)

    checker.embeddings = Spy()
    section = {'section_key': 'methodology', 'heading': 'Methodology', 'content': (
        'Long short-term memory networks add input, forget and output gates to a recurrent cell so the '
        'cell state can carry information across many time steps. Convolutional neural networks apply '
        'filters of several widths over word embeddings and keep the maximum response of each filter. '
        'The model is trained with the Adam optimizer and dropout to reduce overfitting on small datasets.')}
    report = checker.check([section])
    sentences = len([1 for a, b in plagiarism.split_sentences(section['content'])])
    check('a check embeds only the paper\'s own sentences', sum(calls) <= sentences,
          f'{sum(calls)} texts embedded for {sentences} paper sentences, in {len(calls)} calls')

# 5. Per-section cache
import copy  # noqa: E402

checker = plagiarism.PlagiarismChecker(pipe.vectorstore, pipe.embeddings, settings.FAISS_INDEX_PATH)
paper = [
    {'section_key': 'introduction', 'heading': 'Introduction', 'content': (
        'Fake news spreads quickly on social media and manual fact-checking cannot keep up with it [1]. '
        'Recurrent neural networks have been used to classify news articles from their text alone [2].')},
    {'section_key': 'methodology', 'heading': 'Methodology', 'content': (
        'Long short-term memory networks add input, forget and output gates to a recurrent cell so the '
        'cell state can carry information across many time steps. Convolutional filters slide over word '
        'embeddings and respond to local n-gram patterns.')},
    {'section_key': 'conclusion', 'heading': 'Conclusion', 'content': (
        'The hybrid model combines local features with long-range context and reaches high accuracy on '
        'long articles, which suggests further work on multilingual embeddings.')},
]
refs = [{'position': 1, 'title': 'A survey of fake news detection'}, {'position': 2, 'title': 'LSTM networks'}]


def strip(report):
    r = copy.deepcopy(report)
    r.pop('checked_at'), r.pop('duration_ms')
    return r


analysed = []
real_verbatim = checker._verbatim


def spy_verbatim(section, extra):
    analysed.append(section.key)
    return real_verbatim(section, extra)


checker._verbatim = spy_verbatim
first = checker.check(paper, refs)
check('first check analyses every section', analysed == ['introduction', 'methodology', 'conclusion'], str(analysed))
analysed.clear()
again = checker.check(paper, refs)
check('a repeated check gives the same report', strip(first) == strip(again))
check('a repeated check analyses nothing again', analysed == [], str(analysed))
changed = copy.deepcopy(paper)
changed[1]['content'] = changed[1]['content'].replace('Convolutional filters slide', 'Convolution kernels move')
analysed.clear()
after = checker.check(changed, refs)
check('after one section changes, only it is analysed', analysed == ['methodology'], str(analysed))
fresh = plagiarism.PlagiarismChecker(pipe.vectorstore, pipe.embeddings, settings.FAISS_INDEX_PATH).check(changed, refs)
check("the partly cached report equals a fresh checker's", strip(after) == strip(fresh))
check('verdicts follow the reference list, not the cache',
      strip(checker.check(paper, [])) == strip(plagiarism.PlagiarismChecker(
          pipe.vectorstore, pipe.embeddings, settings.FAISS_INDEX_PATH).check(paper, [])))

print()
if failures:
    print(f'{len(failures)} FAILED: ' + ', '.join(failures))
    sys.exit(1)
print('ALL SENTENCE VECTOR CASES PASSED')
