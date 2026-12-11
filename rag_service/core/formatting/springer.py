"""
Springer Lecture Notes in Computer Science (llncs class, splncs04 references).

Follows Springer's LNCS author template: \\title, \\titlerunning, \\author with
\\inst{} marks, \\authorrunning, \\institute with \\email, an abstract holding
\\keywords{a \\and b}, numbered sections and a thebibliography in splncs04
style. Model III's floats are TikZ flowcharts and booktabs tables. Needs
llncs.cls (Springer's LaTeX package or TeX Live: texlive-publishers), TikZ and
booktabs.
"""

from .ieee import IEEETemplate
from .latex import cite_key, escape, text_line
from .refstyle import citation_text, initials, springer_fields

PREAMBLE = r"""\documentclass[runningheads]{llncs}
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{amsmath,amssymb}
\usepackage{graphicx}
\usepackage{booktabs}
\usepackage{tikz}
\usetikzlibrary{arrows.meta}
"""


def _short_name(name):
    parts = name.strip().split()
    return f"{initials(' '.join(parts[:-1]))} {parts[-1]}".strip() if len(parts) > 1 else name.strip()


class SpringerTemplate(IEEETemplate):
    mode = 'SPRINGER'
    name = 'Springer LNCS (llncs)'
    column_width_bp = 345.83

    # ------------------------------------------------------------ front matter

    def front_matter(self, authors):
        if not authors:
            return '\\author{}\n\\institute{}'
        insts, inst_of = [], []
        for a in authors:
            affil = ', '.join(x.strip() for x in (a.get('department'), a.get('institution'), a.get('location'))
                              if (x or '').strip())
            if affil and affil not in insts:
                insts.append(affil)
            inst_of.append(insts.index(affil) + 1 if affil else None)
        multi = len(insts) > 1
        names = [text_line(a['name']) + (f'\\inst{{{k}}}' if multi and k else '') for a, k in zip(authors, inst_of)]
        blocks = []
        for k, inst in enumerate(insts, start=1):
            mails = [a['email'].strip() for a, i in zip(authors, inst_of) if i == k and (a.get('email') or '').strip()]
            block = text_line(inst)
            if mails:
                block += ' \\\\\n' + ', '.join(f'\\email{{{escape(m)}}}' for m in mails)
            blocks.append(block)
        if len(authors) == 1:
            running = _short_name(authors[0]['name'])
        elif len(authors) == 2:
            running = f"{_short_name(authors[0]['name'])} and {_short_name(authors[1]['name'])}"
        else:
            running = f"{_short_name(authors[0]['name'])} et al."
        return ('\\author{' + ' \\and\n'.join(names) + '}\n'
                f'\\authorrunning{{{text_line(running)}}}\n'
                '\\institute{' + '\n\\and\n'.join(blocks or ['']) + '}')

    # --------------------------------------------------------------- back matter

    @staticmethod
    def bibitem(ref):
        if ref.get('source') == 'manual':           # written by the author in the LaTeX editor: as written
            return f"\\bibitem{{{cite_key(ref['position'])}}} {text_line(citation_text(ref))}"
        f = springer_fields(ref)
        out = ''
        if f['authors']:
            names = ', '.join(f['authors'])
            out += text_line(names).rstrip('.') + '.: ' if names.endswith('.') else text_line(names) + ': '
        out += text_line(f['title']) + '.'
        if f['venue']:
            out += ' ' + text_line(f['venue'])
            if f['volume']:
                out += f" \\textbf{{{escape(f['volume'])}}}"
                if f['issue']:
                    out += f"({escape(f['issue'])})"
            if f['pages']:
                out += ', ' + escape(f['pages']).replace('\u2013', '--')
        if f['year']:
            out += f" ({escape(f['year'])})"
        out = out.rstrip('.') + '.'
        if f['doi']:
            out += f" https://doi.org/{escape(f['doi'])}"
        elif f['url']:
            out += ' ' + escape(f['url'])
        return f"\\bibitem{{{cite_key(ref['position'])}}} {out}"

    def bibliography(self, references):
        if not references:
            return ''
        items = '\n'.join(self.bibitem(r) for r in references)
        return f'\\begin{{thebibliography}}{{{len(references)}}}\n{items}\n\\end{{thebibliography}}'

    # ----------------------------------------------------------------- document

    def abstract_block(self, body, bundle):
        kw = getattr(self, '_keywords', '')
        joined = ' \\and '.join(escape(k.strip()) for k in kw.split(',') if k.strip())
        keywords = '\n\n\\keywords{' + joined + '}' if joined else ''
        return f'\\begin{{abstract}}\n{body}{keywords}\n\\end{{abstract}}'

    def keywords_block(self, keywords):
        return ''           # llncs sets \keywords inside the abstract

    def render(self, bundle):
        from core.text_cleanup import clean_keywords
        kw = bundle.section('keywords')
        self._keywords = clean_keywords(kw['content']) if kw else ''
        rendered = super().render(bundle)
        rendered.sections.pop('keywords', None)
        return rendered

    def document(self, bundle, fragments, order):
        title = self.title(bundle)
        running = title if len(title) <= 70 else title[:70].rsplit(' ', 1)[0] + '\\ldots{}'
        return (
            PREAMBLE + '\n\\begin{document}\n\n'
            f'\\title{{{title}}}\n\\titlerunning{{{running}}}\n\n{self.front_matter(bundle.authors)}\n\n\\maketitle\n\n'
            + '\n\n'.join(fragments[k] for k in order if fragments.get(k))
            + '\n\n\\end{document}\n'
        )
