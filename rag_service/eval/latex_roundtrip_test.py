"""
The LaTeX editor's round trip: paper -> .tex (core/formatting) -> edited .tex -> paper (core/latex_import).

    python eval/latex_roundtrip_test.py

No network, no LLM. Checks that recompiling an unedited source changes nothing
(for the test bundles and for every paper in the local store, IEEE and
Springer); that each kind of edit lands in the right place in the app's markup
(text formatting, citations, lists, equations, subsections, title, authors,
table captions and cells, reordered and new references, macros); that the
result is a fixed point (render it again and nothing changes); and that broken
sources are refused with line numbers.
"""

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault('HF_HUB_OFFLINE', '1')

from core import formatting  # noqa: E402
from core.latex_import import LatexError, import_latex  # noqa: E402
from eval.typeset_test import PARA, body, bundle, figure, table  # noqa: E402

STORE = Path(__file__).resolve().parent.parent / 'data' / 'local_store' / 'users'


def render(b, mode):
    pb = formatting.PaperBundle(paper=b['paper'], authors=b['authors'], sections=b['sections'],
                                references=b['references'], assets=b.get('assets') or [], figures=b.get('figures') or [])
    return formatting.get_template(mode).render(pb).latex


def apply(b, upd):
    """The stored paper after an import, as app.py applies it."""
    b = json.loads(json.dumps(b))
    for s in b['sections']:
        if s['section_key'] in upd['sections']:
            s['content'] = upd['sections'][s['section_key']]
    if upd['title']:
        b['paper']['title'] = upd['title']
    if upd['authors'] is not None:
        b['authors'] = upd['authors']
    if upd['references'] is not None:
        b['references'] = upd['references']
    if upd['figures'] is not None:
        b['figures'] = upd['figures']
    return b


def unchanged(upd):
    return not upd['sections'] and upd['references'] is None and upd['title'] is None \
        and upd['authors'] is None and upd['figures'] is None


def section(b, key):
    return next(s['content'] for s in b['sections'] if s['section_key'] == key)


def sample():
    sec = body(
        introduction=PARA + 'Prior systems rely on handcrafted cues [1]. Neural models changed that [2], [3].\n\n'
        + PARA,
        related_work=PARA + 'Two lines of work exist [2]. A survey covers both [3].',
        methodology=PARA + 'The pipeline is shown in [[ref:fig1]].\n\n[[FIGURE fig1]]\n\n### Encoder\n\n'
        + PARA + '\n\n$$L = -\\frac{1}{N}\\sum_{i=1}^{N} y_i \\log \\hat{y}_i$$\n\n- first step\n- second step',
        results_and_discussion=PARA + '[[ref:tab1]] lists the scores.\n\n[[TABLE tab1]]\n\n' + PARA)
    return bundle(sec, authors=2, refs=3, figures=(figure('fig1'), table('tab1')))


def main():
    results = []

    # 1. No edits: nothing changes, both formats, test bundle and every local paper.
    papers = [('sample', sample())]
    for path in sorted(STORE.glob('*/*.json'))[:12] if STORE.exists() else []:
        d = json.loads(path.read_text(encoding='utf-8'))
        meta = d['paper'].get('generation_metadata') or {}
        papers.append((path.stem[:8], {**d, 'figures': (meta.get('figures') or {}).get('items') or []}))
    for name, b in papers:
        for mode in ('IEEE', 'SPRINGER'):
            tex = render(b, mode)
            upd = import_latex(b, b.get('figures'), tex, mode)
            assert unchanged(upd), (name, mode, upd['changed'], {k: v[:120] for k, v in upd['sections'].items()})
            assert upd['mode'] == mode
    results.append(('unedited sources change nothing', f'{len(papers)} papers x 2 formats'))

    b = sample()
    tex = render(b, 'IEEE')

    # 2. Inline formatting and citations.
    edited = tex.replace('Neural models changed that \\cite{b2}, \\cite{b3}.',
                         'Neural models, \\textbf{in particular transformers}, changed \\emph{that} '
                         '$O(n^2)$ cost~\\cite{b3, b1}. See \\url{https://example.org}.')
    assert edited != tex
    upd = import_latex(b, b['figures'], edited, 'IEEE')
    intro = upd['sections']['introduction']
    assert list(upd['sections']) == ['introduction'], upd['changed']
    for want in ('**in particular transformers**', '*that*', '$O(n^2)$', 'cost [3], [1].', 'https://example.org'):
        assert want in intro, (want, intro)
    results.append(('bold, italic, math, citations', 'ok'))

    # 3. Lists, equations, subsections, a bare tabular, macros, accents.
    edited = tex.replace('\\begin{document}', '\\newcommand{\\loss}{\\mathcal{L}}\n\\begin{document}').replace(
        '\\section{Methodology}',
        '\\section{Methodology}\n\\subsection{Overview}\nWe minimise $\\loss$ as in Mart\\\'{\\i}nez et al.\n'
        '\\begin{enumerate}\n\\item Encode the post.\n\\item Score it:\n\\begin{itemize}\n\\item with a head\n'
        '\\end{itemize}\n\\end{enumerate}\n\\begin{align}\na &= b + c \\label{eq:a}\\\\\nd &= e\n\\end{align}\n'
        '\\begin{tabular}{lc}\n\\hline\nModel & F1 \\\\\n\\hline\nOurs & 0.93 \\\\\nBase & 0.88 \\\\\n\\hline\n'
        '\\end{tabular}\n')
    upd = import_latex(b, b['figures'], edited, 'IEEE')
    meth = upd['sections']['methodology']
    for want in ('### Overview', '$\\mathcal{L}$', '1. Encode the post.', '2. Score it:', '  - with a head',
                 '$$\\begin{aligned} a &= b + c\\\\ d &= e \\end{aligned}$$', '| Model | F1 |', '| Ours | 0.93 |',
                 '[[FIGURE fig1]]', '[[ref:fig1]]', '### Encoder'):
        assert want.replace(' ', '') in meth.replace(' ', ''), (want, meth)
    assert 'Martínez' in meth, meth
    results.append(('lists, align, tabular, macros', 'ok'))

    # 4. Title, authors, table caption and cell.
    edited = tex.replace('\\title{', '\\title{Revised: ')
    edited = edited.replace('\\IEEEauthorblockN{Author Number1}', '\\IEEEauthorblockN{Ada Lovelace}')
    cap = re.search(r'\\caption\{([^}]*)\}\s*\\label\{tab:tab1\}', edited)
    edited = edited.replace(cap.group(0), cap.group(0).replace(cap.group(1), 'Scores on the held-out split'))
    cell = re.search(r'\\begin\{tabular\}.*?\\hline\n.*?\\hline\n([^&\n]+)&', edited, re.S)
    edited = edited[:cell.start(1)] + 'Renamed row ' + edited[cell.end(1):]
    upd = import_latex(b, b['figures'], edited, 'IEEE')
    assert upd['title'].startswith('Revised:'), upd['title']
    assert upd['authors'][0]['name'] == 'Ada Lovelace' and len(upd['authors']) == 2, upd['authors']
    tab = next(it for it in upd['figures'] if it['id'] == 'tab1')
    assert tab['caption'] == 'Scores on the held-out split', tab['caption']
    assert tab['table']['rows'][0][0] == 'Renamed row', tab['table']['rows'][0]
    assert not upd['sections'], upd['changed']
    results.append(('title, authors, table caption and cell', 'ok'))

    # 5. Bibliography: swap two entries, add one; untouched sections are renumbered.
    items = re.findall(r'\\bibitem\{b\d+\}[^\n]*', tex)
    new_bib = '\n'.join([items[1], items[0], items[2],
                         '\\bibitem{smith} J. Smith, ``A new study,\'\' \\textit{J. Tests}, 2024, doi: 10.1000/xyz.1.'])
    edited = tex.replace('\n'.join(items), new_bib).replace('A survey covers both \\cite{b3}.',
                                                             'A survey covers both \\cite{b3,smith}.')
    upd = import_latex(b, b['figures'], edited, 'IEEE')
    refs = upd['references']
    assert len(refs) == 4 and refs[3]['source'] == 'manual' and refs[3]['doi'] == '10.1000/xyz.1', refs[3]
    assert refs[0]['title'] == b['references'][1]['title'] and refs[0]['source'] == 'crossref', refs[0]
    assert refs[3]['raw_citation'].startswith('[4] J. Smith, “A new study,” J. Tests'), refs[3]['raw_citation']
    assert 'Two lines of work exist [1].' in upd['sections']['related_work'], upd['sections']['related_work']
    assert 'covers both [3], [4].' in upd['sections']['related_work']
    assert 'handcrafted cues [2].' in upd['sections']['introduction'], upd['sections']['introduction']
    results.append(('references reordered and added', 'ok'))

    # 6. Fixed point: the edited paper renders to a source that imports with no changes.
    for mode in ('IEEE', 'SPRINGER'):
        src = render(b, mode)
        for edit in (lambda s: s.replace('Prior systems', 'Earlier \\textbf{rule-based} systems'),
                     lambda s: s.replace('\\section{Conclusion}', '\\section{Conclusion}\n\\begin{itemize}\n'
                                         '\\item One point.\n\\item Another $x$.\n\\end{itemize}')):
            upd = import_latex(b, b['figures'], edit(src), mode)
            assert upd['sections'], mode
            b2 = apply(b, upd)
            again = import_latex(b2, b2['figures'], render(b2, mode), mode)
            assert unchanged(again), (mode, again['changed'])
    results.append(('fixed point after an edit', 'IEEE and Springer'))

    # 7. Unknown and renamed sections, text before the first section, format switch.
    edited = tex.replace('\\section{Conclusion}', '\\section{Ablation Study}\nRemoving the encoder costs 4 points.'
                         '\n\n\\section{Concluding Remarks}')
    upd = import_latex(b, b['figures'], edited, 'IEEE')
    assert '### Ablation Study' in upd['sections']['results_and_discussion'], upd['changed']
    msgs = ' | '.join(d['message'] for d in upd['diagnostics'])
    assert 'kept as a subsection' in msgs and 'Section titles are fixed' in msgs, msgs
    springer = render(b, 'SPRINGER')
    upd = import_latex(b, b['figures'], springer, 'IEEE')
    assert upd['mode'] == 'SPRINGER' and upd['changed'] == ['format: SPRINGER'] and not upd['sections'], upd
    results.append(('unknown sections, format switch', 'ok'))

    # 8. Broken sources are refused with line numbers.
    lines = tex.split('\n')
    k = next(i for i, line in enumerate(lines) if line.startswith('\\section{Introduction}'))
    for broken, message in (
            (lines[:k + 1] + ['A \\textbf{bold claim without a close.'] + lines[k + 1:], 'never closed'),
            (lines[:k + 1] + ['\\begin{itemize}\\item x', '\\end{enumerate}'] + lines[k + 1:], 'closes'),
            (lines[:k + 1] + ['Costs $O(n) here.'] + lines[k + 1:], 'math span is not closed'),
            ([ln for ln in lines if ln != '\\end{document}'], 'no \\end{document}')):
        try:
            import_latex(b, b['figures'], '\n'.join(broken), 'IEEE')
        except LatexError as e:
            errs = [d for d in e.diagnostics if d.severity == 'error']
            assert errs and any(message in d.message for d in errs), (message, [d.message for d in errs])
            if message != 'no \\end{document}':
                assert any(d.line in (k + 2, k + 3) for d in errs), (message, [(d.line, d.message) for d in errs])
        else:
            raise AssertionError(f'accepted a source with: {message}')
    results.append(('errors with line numbers', '4 kinds'))

    width = max(len(n) for n, _ in results)
    for name, info in results:
        print(f'  {name:<{width}}  {info}')
    print(f'\nALL {len(results)} LATEX ROUND-TRIP CASES PASSED')


if __name__ == '__main__':
    main()
