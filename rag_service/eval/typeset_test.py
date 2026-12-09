"""
Edge cases for the IEEE / Springer typesetter and LaTeX templates.

    python eval/typeset_test.py

No network, no LLM: builds paper bundles directly and checks the typeset PDF
(page size, fonts, type sizes, text inside the margins, no stray markers) and
the LaTeX (balanced, every \\ref has a \\label) for both formats, for:
no figures, one/two/five authors, many references with long URLs, unknown
figure tokens, broken and unsupported math, a wide table, non-Latin text,
empty and failed sections, and a float that is referred to but has no marker.
"""

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault('HF_HUB_OFFLINE', '1')

from core import formatting  # noqa: E402
from core.figures.markers import number_floats  # noqa: E402
from core.typeset.document import fit_columns, render_pdf  # noqa: E402
from eval.checks import check_latex, check_pdf, column_text  # noqa: E402

MODES = ('IEEE', 'SPRINGER')

PARA = ('Detection systems must keep pace with the volume of posts published every minute, and they must do so '
        'without a human in the loop for the clear cases. ')


def author(i):
    return {'name': f'Author Number{i}', 'email': f'author{i}@example.edu',
            'department': 'Department of Computer Engineering', 'institution': 'Example Institute of Technology',
            'location': 'Pune, India'}


def ref(i, url=False):
    r = {'position': i, 'title': f'A study of topic {i} in large-scale systems', 'authors': 'Jane Smith; Ravi Kumar',
         'venue': f'Journal of Examples {i}', 'year': 2020 + i % 5, 'doi': f'10.1000/example.{i}.{"x" * 30}',
         'url': None, 'source': 'crossref', 'is_verified': True,
         'raw_citation': f'J. Smith and R. Kumar, "A study of topic {i} in large-scale systems," Journal of Examples {i}, 2021.'}
    if url:
        r.update(venue=None, doi=None, url=f'https://example.org/a/very/long/path/to/resource/number/{i}/' + 'y' * 40)
    return r


FLOW = {'nodes': [{'id': f'n{i}', 'label': lab, 'shape': 'process'} for i, lab in
                  enumerate(['Input data', 'Preprocessing', 'Feature extraction', 'Classifier', 'Prediction'], 1)],
        'edges': [{'from': f'n{i}', 'to': f'n{i + 1}'} for i in range(1, 5)]}


def figure(fid, section='methodology'):
    return {'id': fid, 'kind': 'figure', 'type': 'flowchart', 'section_key': section,
            'caption': 'Workflow of the proposed approach', 'flowchart': FLOW}


def table(fid, cols=3, section='results_and_discussion'):
    columns = ['Method'] + [f'Metric number {j}' for j in range(1, cols)]
    rows = [[f'Method variant {i}'] + [f'{80 + i + j / 10:.1f}%' for j in range(1, cols)] for i in range(4)]
    return {'id': fid, 'kind': 'table', 'type': 'table', 'section_key': section,
            'caption': 'Comparison of the evaluated methods',
            'table': {'columns': columns, 'rows': rows, 'align': ['left'] + ['right'] * (cols - 1)}}


def body(**override):
    s = {
        'abstract': 'This paper studies automatic detection of misleading posts. ' + PARA * 2,
        'keywords': 'misinformation, text classification, deep learning',
        'introduction': (PARA * 3 + '[1]\n\n') * 2,
        'related_work': PARA * 3 + '[2]',
        'methodology': PARA * 2 + 'The loss is\n\n$$L = -\\frac{1}{N}\\sum_{i=1}^{N} y_i \\log \\hat{y}_i$$\n\n'
                       'where $N$ is the number of samples. ' + PARA,
        'results_and_discussion': PARA * 3,
        'conclusion': PARA * 2,
    }
    s.update(override)
    return s


def bundle(sections, authors=1, refs=3, figures=(), title='Detecting Misleading Posts With Neural Text Models',
           failed=()):
    rows = [{'id': f's{i}', 'section_key': k, 'content': v, 'status': 'failed' if k in failed else 'generated'}
            for i, (k, v) in enumerate(sections.items())]
    refs_list = refs if isinstance(refs, list) else [ref(i) for i in range(1, refs + 1)]
    return {'paper': {'title': title, 'research_topic': title}, 'authors': [author(i) for i in range(1, authors + 1)],
            'sections': rows, 'references': refs_list, 'figures': list(figures)}


def run(name, b, expect_figs=0, expect_tabs=0, captions=None):
    for mode in MODES:
        pdf, report = render_pdf(b, {'items': b['figures']}, mode)
        text, pages = check_pdf(pdf, mode, captions=(expect_figs + expect_tabs > 0) if captions is None else captions)
        placed = report['floats']
        assert sum(1 for f in placed if f.startswith('fig')) == expect_figs, (name, mode, placed)
        assert sum(1 for f in placed if f.startswith('tab')) == expect_tabs, (name, mode, placed)
        for fid, where in placed.items():
            assert 1 <= where['page'] <= pages, (name, mode, fid, where)
        rendered = formatting.get_template(mode).render(formatting.PaperBundle(
            paper=b['paper'], authors=b['authors'], sections=b['sections'], references=b['references'],
            assets=[], figures=b['figures']))
        check_latex(rendered.latex)
        assert rendered.latex.count('\\begin{figure}') == expect_figs, (name, mode)
        assert rendered.latex.count('\\begin{table}') == expect_tabs, (name, mode)
        yield mode, text, pages, report, rendered, pdf


def main():
    results = []

    def case(name, *a, **k):
        out = list(run(name, *a, **k))
        results.append((name, ', '.join(f'{m} {p}p' for m, _, p, *_ in out)))
        return out

    # 1. No figures at all, single author.
    case('no figures, 1 author', bundle(body()))

    # 2. Two and five authors (IEEE author grid wraps to a second row).
    for n in (2, 5):
        out = case(f'{n} authors', bundle(body(), authors=n))
        for mode, text, *_ in out:
            assert all(f'Author Number{i}' in text for i in range(1, n + 1)), (mode, n)

    # 3. Many references, long DOIs and URLs (no venue -> URL printed).
    refs = [ref(i, url=i % 3 == 0) for i in range(1, 15)]
    out = case('14 references, long URLs', bundle(body(conclusion=PARA * 2 + ' '.join(f'[{i}]' for i in range(1, 15))),
                                                  refs=refs))
    for mode, _, _, _, _, pdf in out:
        flat = column_text(pdf, mode)
        for i in (3, 6, 9, 12):    # every long URL is printed whole, inside the margins
            assert f'https://example.org/a/very/long/path/to/resource/number/{i}/' + 'y' * 40 in flat, (mode, i)

    # 4. Figures and tables with markers, plus an unknown ref and a marker for a missing item.
    sec = body(
        methodology=PARA * 2 + 'The pipeline is shown in [[ref:fig1]].\n\n[[FIGURE fig1]]\n\n' + PARA
        + 'A later stage appears in [[ref:fig9]], which does not exist.\n\n[[FIGURE fig7]]\n\n'
        'Only this sentence cites [[ref:fig8]].',
        results_and_discussion=PARA + '[[ref:tab1]] lists the scores.\n\n[[TABLE tab1]]\n\n' + PARA * 2)
    out = case('markers, unknown ref, missing item', bundle(sec, figures=[figure('fig1'), table('tab1')]),
               expect_figs=1, expect_tabs=1)
    for mode, text, *_ in out:
        assert 'does not exist' not in text, (mode, 'sentence citing a missing figure must go')
        assert 'Only this sentence' not in text, (mode, 'one-sentence paragraph citing a missing figure must go')
        assert 'Fig. ?' not in text and 'Table ?' not in text, mode
        assert 'Fig. 1' in text, mode
        assert ('TABLE I' if mode == 'IEEE' else 'Table 1') in text, mode

    # 5. A float with only a reference (no marker): anchored after that paragraph, numbered by position.
    sec = body(related_work=PARA + 'Prior systems are compared in [[ref:tab2]].',
               results_and_discussion=PARA + 'Scores are in [[ref:tab1]].\n\n[[TABLE tab1]]\n\n' + PARA)
    b = bundle(sec, figures=[table('tab1'), table('tab2', section='related_work')])
    nums = number_floats([(r['section_key'], r['content']) for r in b['sections']], b['figures'])
    assert nums['tab2']['number'] == 1 and nums['tab1']['number'] == 2, nums
    case('markerless float', b, expect_tabs=2)

    # 6. Broken and unsupported math must not break the document.
    sec = body(methodology=PARA + 'Broken inline $\\frac{a}{$ and unknown $\\weirdmacro{x}$ math.\n\n'
                                  '$$\\begin{bmatrix} a & b \\\\ c & d \\end{bmatrix}$$\n\n' + PARA)
    out = case('broken math', bundle(sec))
    for mode, text, *_ in out:
        assert 'Broken inline' in text, mode

    # 7. A wide table (7 columns) is fitted to the column.
    case('wide table', bundle(body(results_and_discussion=PARA + '[[ref:tab1]] shows all metrics.\n\n[[TABLE tab1]]'),
                              figures=[table('tab1', cols=7)]), expect_tabs=1)

    # 8. Non-Latin text, symbols and smart punctuation come out as printable text.
    sec = body(introduction='Greek α, β and γ; arrows → and ≤ ≥; quotes “like this” and ‘this’; '
                            'an em dash — and CJK 中文 text; emoji 🙂 too. ' + PARA)
    out = case('unicode', bundle(sec))
    for mode, text, *_ in out:
        assert 'like this' in text, mode

    # 9. Empty and failed sections are left out cleanly.
    case('empty and failed sections', bundle(body(related_work='   ', experimental_setup='Never shown.'),
                                             failed=('experimental_setup',)))

    # 10. Column fitting keeps short columns on one line and never goes below the longest word.
    w = fit_columns([140, 45, 112], [50, 40, 50], 252)
    assert abs(sum(w) - 252) < 0.5 and w[1] == 45, w
    assert fit_columns([60, 40], [30, 20], 252) == [60, 40]
    results.append(('column fitting', 'ok'))

    # 11. What the generator wrote in a real IEEE paper that came out broken: rule lines under
    #     headings, a multi-line aligned block, prose and pipelines inside $$, a table drawn as
    #     \begin{array}, an over-wide loss, "[8],." and a slash word before a justified line end.
    sec = body(
        methodology='### Pipeline\n------------------------------\nThe system workflow can be summarized as follows:\n\n'
        r'$$\text{Raw Email} \rightarrow \text{Header and Body Parsing} \rightarrow \text{URL and Domain '
        r'Feature Extraction} \rightarrow \text{Tokenization} \rightarrow \text{Classification}$$' '\n\n'
        'The linear layer outputs a phishing/legitimate score, as earlier work did [1], [2],.\n\n'
        r'$$L = -\sum_{i=1}^{N} ( y_i \log \hat{y}_i + (1 - y_i) \log (1 - \hat{y}_i) ) + \lambda '
        r'\lVert \theta \rVert_2^2 + \alpha \, \mathrm{KL}\left(p_{T} \,\Vert\, p_{S}\right)$$' '\n\n' + PARA,
        results_and_discussion='A. Quantitative Results\n--------------------\n' + PARA + '\n\n$$\n\\begin{aligned}\n'
        + ''.join(f'\\text{{F1 score of model number {i}}} &= 0.9{i}2 \\\\\n' for i in range(1, 8))
        + '\\text{Inference time} &= 8 \\text{ ms}\n\\end{aligned}\n$$\n\nResult Interpretation\n=====================\n'
        + PARA + '\n\n$$\\begin{array}{|l|c|c|} \\hline \\text{Model} & \\text{Accuracy} & \\text{F1} \\\\ \\hline '
        '\\text{Hybrid} & 94.2\\% & 0.93 \\\\ \\text{SVM} & 88.4\\% & - \\\\ \\hline \\end{array}$$\n\n' + PARA,
        limitations_and_future_scope='$$\\text{Future Work:}$$\n\n' + PARA)
    out = case('generator artifacts', bundle(sec))
    for mode, text, _, report, _, _ in out:
        flat = re.sub(r'\s+', ' ', text)
        # Two numbered equations (the loss and the aligned block): the pipeline, the "Future Work:"
        # label and the array table are not equations. (The arrow is a Symbol glyph, which
        # pdfplumber does not read back as "→".)
        for bad in ('---', '===', '\\begin', '\\text', '\\rightarrow', '],.', '(3)'):
            assert bad not in flat, (mode, bad)
        assert 'Raw Email' in flat and 'Header and Body Parsing' in flat and 'Future Work:' in flat, mode
        assert 'Hybrid' in flat and '94.2%' in flat and 'Result Interpretation' in flat, mode
        assert 'F1 score of model number 7' in flat, mode
        assert not report['warnings'], (mode, report['warnings'])

    width = max(len(n) for n, _ in results)
    for name, info in results:
        print(f'  {name:<{width}}  {info}')
    print(f'\nALL {len(results)} TYPESET CASES PASSED')


if __name__ == '__main__':
    main()
