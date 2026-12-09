"""
Model III's figures and tables in LaTeX.

Section text carries [[FIGURE id]] / [[TABLE id]] marker lines and inline
[[ref:id]] tokens (core/figures/markers.py). In LaTeX the markers become float
environments (a TikZ flowchart, a tabular) with \\label{fig:id} / \\label{tab:id},
and the tokens become "Fig.~\\ref{fig:id}" / "Table~\\ref{tab:id}", so LaTeX
numbers them itself. Floats are emitted in the same order the PDF typesetter
numbers them, so both outputs agree (IEEEtran prints table numbers in Roman).
"""

import re

from core.figures.flowchart import layout as flow_layout, tikz
from core.figures.markers import FLOAT_ANY, FLOAT_LINE, REF, number_floats
from core.figures.placement import drop_citing_sentence
from core.figures.planner import capitalize_label

_SENTENCE_START = re.compile(r'(?:^|[.!?]["\u201d\')\]]?\s+|\n\s*)$')


class FloatContext:
    """What body_to_latex needs to set the floats of one paper."""

    def __init__(self, items, body_sections, mode, column_width_bp=252.0, escape_inline=None):
        self.items = {it['id']: it for it in items or []}
        self.mode = mode
        self.column_width_bp = column_width_bp
        self.numbers = number_floats(body_sections, list(self.items.values()))
        marked = {m.group(2) for _, t in body_sections for m in FLOAT_ANY.finditer(t or '')}
        self.markerless = {fid for fid in self.numbers if fid not in marked}
        self.emitted = set()
        self.inline = escape_inline          # (text) -> LaTeX, set by the caller

    # ----------------------------------------------------------------- text

    def prepare(self, text):
        """Drop sentences that cite missing floats; give marker-less floats a marker line."""
        text = text or ''
        for m in reversed(list(REF.finditer(text))):
            if m.group(1) not in self.numbers:
                text = drop_citing_sentence(text, m.start())
        for m in reversed(list(FLOAT_LINE.finditer(text))):
            if m.group(2) not in self.numbers or m.group(2) in self.emitted:
                text = text[:m.start()] + text[m.end():]
        for fid in sorted(self.markerless):
            if fid in self.emitted:
                continue
            m = re.search(r'\[\[ref:' + re.escape(fid) + r'\]\]', text)
            if m:
                end = text.find('\n', m.end())
                end = len(text) if end < 0 else end
                text = text[:end] + f"\n\n[[{'TABLE' if self.items[fid]['kind'] == 'table' else 'FIGURE'} {fid}]]\n\n" + text[end:]
        return text

    def ref(self, fid, before):
        info = self.numbers.get(fid)
        if not info:
            return ''
        if info['kind'] == 'figure':
            start = bool(_SENTENCE_START.search(before[-4:])) or not before.strip()
            word = 'Figure' if (start and self.mode != 'IEEE') else 'Fig.'
            return f'{word}~\\ref{{fig:{fid}}}'
        return f'Table~\\ref{{tab:{fid}}}'

    # --------------------------------------------------------------- floats

    def environment(self, fid):
        if fid in self.emitted or fid not in self.numbers:
            return ''
        self.emitted.add(fid)
        item = self.items[fid]
        caption = (item.get('caption') or '').strip().rstrip('.')
        cap = self.inline(caption) if self.inline else caption
        fit = '\\resizebox{\\ifdim\\width>\\columnwidth\\columnwidth\\else\\width\\fi}{!}{%\n'
        if item['kind'] == 'figure':
            diagram = flow_layout(item['flowchart'], min(self.column_width_bp, 300.0) - 4)
            return ('\\begin{figure}[!t]\n\\centering\n' + fit + tikz(diagram) + '}\n'
                    f'\\caption{{{cap}.}}\n\\label{{fig:{fid}}}\n\\end{{figure}}')
        table = item['table']
        cols, rows = table['columns'], table['rows']
        align = table.get('align') or ['left'] * len(cols)
        spec = ''.join('l' if j == 0 or a != 'right' else 'c' for j, a in enumerate(align))
        cell = self.inline if self.inline else (lambda s: s)
        head = ' & '.join(f'\\textbf{{{cell(c)}}}' for c in cols) + ' \\\\'
        body = [' & '.join(cell(capitalize_label(c) if j == 0 else c) for j, c in enumerate(r)) + ' \\\\'
                for r in rows]
        if self.mode == 'IEEE':
            spec = '|' + '|'.join(spec) + '|'
            tab = (f'\\begin{{tabular}}{{{spec}}}\n\\hline\n{head}\n\\hline\n' +
                   '\n'.join(b + '\n\\hline' for b in body) + '\n\\end{tabular}')
            # IEEEtran sets "TABLE I" and the title in small caps above the table.
            return (f'\\begin{{table}}[!t]\n\\caption{{{cap}}}\n\\label{{tab:{fid}}}\n\\centering\n'
                    + fit + tab + '}\n\\end{table}')
        tab = (f'\\begin{{tabular}}{{{spec}}}\n\\toprule\n{head}\n\\midrule\n' + '\n'.join(body) +
               '\n\\bottomrule\n\\end{tabular}')
        return (f'\\begin{{table}}[!t]\n\\caption{{{cap}.}}\\label{{tab:{fid}}}\n\\centering\n'
                + fit + tab + '}\n\\end{table}')
