"""
IEEE conference paper (IEEEtran, [conference] option).

Structure follows IEEE's own conference template: IEEEauthorblockN/A author
blocks, abstract and IEEEkeywords environments, numbered \\section{}s, and a
thebibliography of \\bibitem{bn} entries cited as \\cite{bn}. Needs IEEEtran.cls
(TeX Live: texlive-publishers).
"""

import re

from config.sections import SECTIONS_BY_KEY

from .base import PaperBundle, RenderedPaper, Template
from .latex import FigureAllocator, body_to_latex, cite_key, escape, plain_list, text_line

PREAMBLE = r"""\documentclass[conference]{IEEEtran}
\IEEEoverridecommandlockouts
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{cite}
\usepackage{amsmath,amssymb,amsfonts}
\usepackage{graphicx}
\usepackage{textcomp}
"""


class IEEETemplate(Template):
    mode = 'IEEE'
    name = 'IEEE conference (IEEEtran)'

    # ------------------------------------------------------------ front matter

    def author_block(self, authors):
        if not authors:
            return '\\author{}'
        blocks = []
        for a in authors:
            lines = []
            if a.get('department'):
                lines.append(f"\\textit{{{text_line(a['department'])}}}")
            if a.get('institution'):
                lines.append(f"\\textit{{{text_line(a['institution'])}}}")
            if a.get('email'):
                lines.append(escape(a['email']))
            block = f"\\IEEEauthorblockN{{{text_line(a['name'])}}}"
            if lines:
                block += '\n\\IEEEauthorblockA{' + ' \\\\\n'.join(lines) + '}'
            blocks.append(block)
        return '\\author{\n' + '\n\\and\n'.join(blocks) + '\n}'

    # --------------------------------------------------------------- back matter

    @staticmethod
    def bibitem(ref):
        text = re.sub(r'^\s*\[\d+\]\s*', '', ref['raw_citation'] or '')
        text = text.rstrip()
        if ref.get('doi'):
            text = f"{text.rstrip('.')}, doi: {ref['doi']}."
        elif ref.get('url'):
            # IEEE online style: '<citation>. [Online]. Available: <url>'
            if not text.endswith(('.', '."')):
                text += '.'
            text = f"{text} [Online]. Available: {ref['url']}"
        latex = text_line(text)
        return f"\\bibitem{{{cite_key(ref['position'])}}} {latex}"

    def bibliography(self, references):
        if not references:
            return ''       # an empty thebibliography is a LaTeX error
        items = '\n'.join(self.bibitem(r) for r in references)
        return f'\\begin{{thebibliography}}{{{len(references):02d}}}\n{items}\n\\end{{thebibliography}}'

    # ----------------------------------------------------------------- document

    def render(self, bundle: PaperBundle) -> RenderedPaper:
        citable = frozenset(r['position'] for r in bundle.references)
        section_ids = {s['id'] for s in bundle.sections}
        figures = FigureAllocator(bundle.assets, section_ids)
        stats = {'math_kept': 0, 'math_escaped': 0}
        fragments = {}

        abstract = bundle.section('abstract')
        if abstract:
            # IEEE abstracts carry no citations or figures.
            body = body_to_latex(abstract['content'], heading='Abstract', stats=stats)
            fragments['abstract'] = f'\\begin{{abstract}}\n{body}\n\\end{{abstract}}'

        keywords = bundle.section('keywords')
        if keywords:
            fragments['keywords'] = f"\\begin{{IEEEkeywords}}\n{plain_list(keywords['content'], 'Keywords')}\n\\end{{IEEEkeywords}}"

        for row in bundle.body_sections():
            heading = SECTIONS_BY_KEY[row['section_key']].heading
            body = body_to_latex(row['content'], heading=heading, section_id=row['id'],
                                 figures=figures, citable=citable, stats=stats)
            fragments[row['section_key']] = f'\\section{{{text_line(heading)}}}\n{body}'

        bib = self.bibliography(bundle.references)
        if bib:
            fragments['references'] = bib

        order = ['abstract', 'keywords'] + [r['section_key'] for r in bundle.body_sections()] + ['references']
        title = text_line(bundle.paper.get('title') or 'Untitled Paper')
        latex = (
            PREAMBLE + '\n\\begin{document}\n\n'
            f'\\title{{{title}}}\n\n{self.author_block(bundle.authors)}\n\n\\maketitle\n\n'
            + '\n\n'.join(fragments[k] for k in order if k in fragments)
            + '\n\n\\end{document}\n'
        )

        warnings = list(figures.warnings)
        placeholders = figures.count - len(figures.manifest)
        if placeholders:
            warnings.append(f'{placeholders} figure(s) have no uploaded image and are shown as placeholders')
        if stats['math_escaped']:
            warnings.append(f"{stats['math_escaped']} math expression(s) used unsupported commands and are shown as text")
        stats.update(figures=figures.count, figures_uploaded=len(figures.manifest), references=len(bundle.references))

        return RenderedPaper(latex=latex, sections=fragments, figures=figures.manifest,
                             warnings=warnings, stats=stats)
