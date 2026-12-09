"""
IEEE conference paper (IEEEtran, [conference] option).

Structure follows IEEE's own conference template: IEEEauthorblockN/A author
blocks, abstract and IEEEkeywords environments, numbered \\section{}s, and a
thebibliography of \\bibitem{bn} entries cited as \\cite{bn}. Model III's
flowcharts are TikZ pictures and its tables are IEEE grid tables, numbered by
LaTeX in the order the PDF typesetter numbers them. Needs IEEEtran.cls and
TikZ (TeX Live: texlive-publishers, texlive-pictures).
"""

import re

from config.sections import SECTIONS_BY_KEY
from core.text_cleanup import clean_abstract, clean_keywords, title_case

from .base import PaperBundle, RenderedPaper, Template
from .floats import FloatContext
from .latex import FigureAllocator, body_to_latex, cite_key, escape, inline_text, text_line
from .refstyle import citation_text, ieee_tail
from core.typeset.inline import section_numerals

PREAMBLE = r"""\documentclass[conference]{IEEEtran}
\IEEEoverridecommandlockouts
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{cite}
\usepackage{amsmath,amssymb,amsfonts}
\usepackage{graphicx}
\usepackage{textcomp}
\usepackage{tikz}
\usetikzlibrary{arrows.meta}
"""


def latex_body_sections(bundle):
    return [(row['section_key'], row['content']) for row in bundle.body_sections()]


class IEEETemplate(Template):
    mode = 'IEEE'
    name = 'IEEE conference (IEEEtran)'
    column_width_bp = 252.0

    # ------------------------------------------------------------ front matter

    def author_block(self, authors):
        if not authors:
            return '\\author{}'
        blocks = []
        for a in authors:
            lines = [text_line(a[k]) for k in ('department', 'institution', 'location') if (a.get(k) or '').strip()]
            if a.get('email'):
                lines.append(f"\\texttt{{{escape(a['email'])}}}")
            block = f"\\IEEEauthorblockN{{{text_line(a['name'])}}}"
            if lines:
                block += '\n\\IEEEauthorblockA{' + ' \\\\\n'.join(lines) + '}'
            blocks.append(block)
        return '\\author{\n' + '\n\\and\n'.join(blocks) + '\n}'

    # --------------------------------------------------------------- back matter

    @staticmethod
    def bibitem(ref):
        text = citation_text(ref)
        venue = (ref.get('venue') or '').strip()
        latex = text_line(text)
        latex = re.sub(r'\bet al\.', r'\\textit{et al.}', latex)
        if venue and text_line(venue) in latex:
            latex = latex.replace(text_line(venue), f'\\textit{{{text_line(venue)}}}', 1)
        tail = ieee_tail(ref)
        if tail and tail[0] == 'doi':
            latex = latex.rstrip('.') + f', doi: {escape(tail[1])}.'
        elif tail:
            latex = (latex if latex.endswith(('.', ".''")) else latex + '.') + f' [Online]. Available: {escape(tail[1])}'
        return f"\\bibitem{{{cite_key(ref['position'])}}} {latex}"

    def bibliography(self, references):
        if not references:
            return ''       # an empty thebibliography is a LaTeX error
        items = '\n'.join(self.bibitem(r) for r in references)
        return f'\\begin{{thebibliography}}{{{len(references):02d}}}\n{items}\n\\end{{thebibliography}}'

    # ----------------------------------------------------------------- document

    def section_command(self, heading):
        return f'\\section{{{text_line(heading)}}}'

    def render(self, bundle: PaperBundle) -> RenderedPaper:
        citable = frozenset(r['position'] for r in bundle.references)
        section_ids = {s['id'] for s in bundle.sections if s.get('id')}
        figures = FigureAllocator(bundle.assets, section_ids)
        floats = FloatContext(bundle.figures, latex_body_sections(bundle), self.mode, self.column_width_bp,
                              escape_inline=inline_text)
        stats = {'math_kept': 0, 'math_escaped': 0}
        fragments = {}

        abstract = bundle.section('abstract')
        if abstract:
            # IEEE abstracts carry no citations or figures.
            body = body_to_latex(clean_abstract(abstract['content']), heading='Abstract', stats=stats)
            fragments['abstract'] = self.abstract_block(body, bundle)

        keywords = bundle.section('keywords')
        if keywords and clean_keywords(keywords['content']):
            fragments['keywords'] = self.keywords_block(clean_keywords(keywords['content']))

        for row in bundle.body_sections():
            heading = SECTIONS_BY_KEY[row['section_key']].heading
            # "Section II" in IEEE, "Section 2" in Springer, whichever the model wrote.
            body = body_to_latex(section_numerals(row['content'], self.mode), heading=heading, section_id=row.get('id'),
                                 figures=figures, citable=citable, stats=stats, floats=floats)
            fragments[row['section_key']] = f'{self.section_command(heading)}\n{body}'

        bib = self.bibliography(bundle.references)
        if bib:
            fragments['references'] = bib

        order = ['abstract', 'keywords'] + [r['section_key'] for r in bundle.body_sections()] + ['references']
        latex = self.document(bundle, fragments, order)

        warnings = list(figures.warnings)
        placeholders = figures.count - len(figures.manifest)
        if placeholders:
            warnings.append(f'{placeholders} figure(s) have no uploaded image and are shown as placeholders')
        if stats['math_escaped']:
            warnings.append(f"{stats['math_escaped']} math expression(s) used unsupported commands and are shown as text")
        stats.update(figures=figures.count + sum(1 for f in floats.emitted if floats.items[f]['kind'] == 'figure'),
                     tables=sum(1 for f in floats.emitted if floats.items[f]['kind'] == 'table'),
                     figures_uploaded=len(figures.manifest), references=len(bundle.references))

        return RenderedPaper(latex=latex, sections=fragments, figures=figures.manifest,
                             warnings=warnings, stats=stats)

    # Hooks the Springer template overrides.

    def title(self, bundle):
        return text_line(title_case(bundle.paper.get('title') or bundle.paper.get('research_topic') or 'Untitled Paper'))

    def abstract_block(self, body, bundle):
        return f'\\begin{{abstract}}\n{body}\n\\end{{abstract}}'

    def keywords_block(self, keywords):
        return f'\\begin{{IEEEkeywords}}\n{escape(keywords)}\n\\end{{IEEEkeywords}}'

    def document(self, bundle, fragments, order):
        return (
            PREAMBLE + '\n\\begin{document}\n\n'
            f'\\title{{{self.title(bundle)}}}\n\n{self.author_block(bundle.authors)}\n\n\\maketitle\n\n'
            + '\n\n'.join(fragments[k] for k in order if k in fragments)
            + '\n\n\\end{document}\n'
        )
