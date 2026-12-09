"""
LaTeX building blocks shared by every template.

Nothing from the user or the model reaches the output unescaped:
  * text is escaped character by character (the ten specials, plus Unicode
    mapped to LaTeX or dropped, so pdflatex never meets an unknown glyph);
  * math ($...$, $$...$$, \\(...\\), \\[...\\]) is kept only if it uses a
    whitelist of math commands and balanced braces, otherwise it is escaped
    as text. This is also what stops \\input, \\write18 and friends if the
    source is ever compiled server-side;
  * figure file names are generated, never taken from the upload.

The model writes light Markdown (**bold**, *italic*, `code`, #/##/### headings,
- / 1. lists, | tables |) which is converted here, and IEEE-style [n]
citation markers, which become \\cite{bn}.
"""

import re
import unicodedata

from core.figures.markers import FLOAT_LINE as _FLOAT_LINE, REF as _REF_TOKEN

# ---------------------------------------------------------------------------
# Escaping
# ---------------------------------------------------------------------------

_SPECIALS = {
    '\\': r'\textbackslash{}', '&': r'\&', '%': r'\%', '$': r'\$', '#': r'\#',
    '_': r'\_', '{': r'\{', '}': r'\}', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}',
}

_GREEK = {
    'α': 'alpha', 'β': 'beta', 'γ': 'gamma', 'δ': 'delta', 'ε': 'epsilon', 'ζ': 'zeta', 'η': 'eta',
    'θ': 'theta', 'ι': 'iota', 'κ': 'kappa', 'λ': 'lambda', 'μ': 'mu', 'ν': 'nu', 'ξ': 'xi',
    'π': 'pi', 'ρ': 'rho', 'σ': 'sigma', 'τ': 'tau', 'υ': 'upsilon', 'φ': 'phi', 'χ': 'chi',
    'ψ': 'psi', 'ω': 'omega', 'Γ': 'Gamma', 'Δ': 'Delta', 'Θ': 'Theta', 'Λ': 'Lambda', 'Ξ': 'Xi',
    'Π': 'Pi', 'Σ': 'Sigma', 'Φ': 'Phi', 'Ψ': 'Psi', 'Ω': 'Omega',
}

_UNICODE = {
    '\u2010': '-', '\u2011': '-', '\u2012': '-', '\u2212': '-', '\u2013': '--', '\u2014': '---',
    '\u2018': '`', '\u2019': "'", '\u201a': ',', '\u201c': '``', '\u201d': "''", '\u2032': "'",
    '\u2026': r'\ldots{}', '\u00a0': ' ', '\u2009': ' ', '\u202f': ' ', '\u200b': '', '\ufeff': '',
    '\u2022': r'\textbullet{}', '\u00b0': r'\textdegree{}', '\u00a9': r'\textcopyright{}',
    '\u00d7': r'$\times$', '\u00f7': r'$\div$', '\u00b1': r'$\pm$', '\u00b7': r'$\cdot$',
    '\u2264': r'$\leq$', '\u2265': r'$\geq$', '\u2260': r'$\neq$', '\u2248': r'$\approx$',
    '\u2192': r'$\rightarrow$', '\u2190': r'$\leftarrow$', '\u21d2': r'$\Rightarrow$',
    '\u2208': r'$\in$', '\u221e': r'$\infty$', '\u2211': r'$\sum$', '\u220f': r'$\prod$',
    '\u221a': r'$\surd$', '\u2202': r'$\partial$', '\u2207': r'$\nabla$', '\u2200': r'$\forall$',
    '\u2203': r'$\exists$', '\u2229': r'$\cap$', '\u222a': r'$\cup$', '\u2286': r'$\subseteq$',
    **{k: f'$\\{v}$' for k, v in _GREEK.items()},
}


def _char(ch):
    if ch in _SPECIALS:
        return _SPECIALS[ch]
    if ch in _UNICODE:
        return _UNICODE[ch]
    code = ord(ch)
    if code < 128:
        # \x00 only ever comes from _Protected placeholders (input NULs are stripped first).
        return ch if ch in '\n\t\x00' or code >= 32 else ''
    if code < 0x180:          # Latin-1 + Latin Extended-A: fine with T1 + utf8
        return ch
    # Anything else (CJK, emoji, rarer accents) would stop pdflatex; keep its ASCII base if any.
    return unicodedata.normalize('NFKD', ch).encode('ascii', 'ignore').decode()


def escape(text):
    """Escape arbitrary user/model text for use in a LaTeX paragraph."""
    return ''.join(_char(ch) for ch in (text or ''))


# ---------------------------------------------------------------------------
# Math: kept only when provably harmless
# ---------------------------------------------------------------------------

_MATH_COMMANDS = set('''
alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi
varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi
Pi Sigma Upsilon Phi Psi Omega
frac dfrac tfrac sqrt sum prod int oint lim limsup liminf log ln exp sin cos tan sinh cosh tanh
max min arg sup inf det dim ker Pr mathbf mathrm mathit mathcal mathbb mathsf boldsymbol text
textrm textbf textit operatorname hat bar tilde vec dot ddot overline underline widehat widetilde
cdot cdots ldots dots vdots ddots times div pm mp ast star circ bullet leq le geq ge neq ne approx
equiv sim simeq propto ll gg in notin ni subset subseteq supset supseteq cup cap setminus emptyset
forall exists neg land lor wedge vee oplus otimes infty partial nabla prime top perp mid parallel
to rightarrow leftarrow Rightarrow Leftarrow leftrightarrow Leftrightarrow mapsto uparrow downarrow
left right big Big bigg Bigg langle rangle lceil rceil lfloor rfloor lvert rvert lVert rVert vert
Vert quad qquad hbar ell Re Im aleph mathop limits nolimits displaystyle textstyle binom choose
'''.split())

_MATH_SPAN = re.compile(
    r'\$\$(?P<d1>.+?)\$\$'                          # $$ display $$
    r'|\\\[(?P<d2>.+?)\\\]'                         # \[ display \]
    r'|\\\((?P<i1>.+?)\\\)'                         # \( inline \)
    r'|(?<![\\$\w])\$(?=[^\s$])(?P<i2>[^$\n]+?)(?<=[^\s\\])\$(?![\d$])',   # $inline$ (pandoc rule: not "$5 and $10")
    re.S,
)


def _math_is_safe(body):
    if not body.strip() or len(body) > 800:
        return False
    if any(ord(ch) > 127 for ch in body) or re.search(r'(?<!\\)[%#&$]', body):
        return False
    for command in re.findall(r'\\([A-Za-z]+|.)', body):
        if command.isalpha() and command not in _MATH_COMMANDS:
            return False
    depth = 0
    for match in re.finditer(r'(?<!\\)[{}]', body):
        depth += 1 if match.group() == '{' else -1
        if depth < 0:
            return False
    return depth == 0


class _Protected:
    """Stash already-final LaTeX behind placeholders so later escaping skips it."""

    def __init__(self):
        self.items = []
        self.floats = set()     # tokens for figures, placed after their block

    def put(self, latex):
        self.items.append(latex)
        return f'\x00{len(self.items) - 1}\x00'

    def restore(self, text):
        return re.sub(r'\x00(\d+)\x00', lambda m: self.items[int(m.group(1))], text)


def _protect_math(text, protected, stats):
    def replace(match):
        display = match.group('d1') is not None or match.group('d2') is not None
        body = next(g for g in match.groups() if g is not None).strip()
        if not _math_is_safe(body):
            stats['math_escaped'] += 1
            return match.group(0)          # left in the text, so it gets escaped
        stats['math_kept'] += 1
        return protected.put(f'\\[ {body} \\]' if display else f'${body}$')
    return _MATH_SPAN.sub(replace, text)


# ---------------------------------------------------------------------------
# Inline Markdown and citations
# ---------------------------------------------------------------------------

_CITE = re.compile(r'\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]')


def cite_key(position):
    return f'b{position}'


def text_line(text):
    """Escaped text with typographic quotes; no Markdown (titles, names, affiliations)."""
    return re.sub(r'"([^"\n]*)"', r"``\1''", escape(text))


def inline(text, protected, citable=frozenset()):
    """One run of text -> LaTeX: `code`, then escape, **bold**, *italic*, "quotes", [n]."""
    # Code spans first, on the raw text: Unicode quote mapping produces backticks.
    text = re.sub(r'`([^`\n]+)`', lambda m: protected.put(f'\\texttt{{{escape(m.group(1))}}}'), text or '')
    out = escape(text)
    out = re.sub(r'\*\*(?=\S)(.+?)(?<=\S)\*\*', r'\\textbf{\1}', out)
    out = re.sub(r'(?<![*\w])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![*\w])', r'\\textit{\1}', out)
    out = out.replace('**', '')          # stray markers left by the model
    out = re.sub(r'"([^"\n]*)"', r"``\1''", out)

    def cite(match):
        numbers = [int(n) for n in re.split(r'\s*,\s*', match.group(1))]
        if citable and all(n in citable for n in numbers):
            return '\\cite{' + ','.join(cite_key(n) for n in numbers) + '}'
        return match.group(0)
    return _CITE.sub(cite, out)


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------

FIGURE_MARKER = re.compile(r'\**\s*`?\[\s*IMAGE\s+SUGGESTION\s*:\s*(.+?)\]`?\s*\**', re.I)
_COMPILABLE = {'image/png': '.png', 'image/jpeg': '.jpg', 'application/pdf': '.pdf'}


class FigureAllocator:
    """
    Matches [IMAGE SUGGESTION: ...] markers to uploaded paper_assets rows.

    Markers are taken in document order. Each one gets the next unused asset
    attached to its section (by display_order), otherwise the next unused
    paper-level asset (section_id NULL), otherwise a visible placeholder.
    """

    def __init__(self, assets, section_ids):
        self.by_section = {}
        self.unattached = []
        for asset in sorted(assets, key=lambda a: (a.get('display_order') or 0, a.get('created_at') or '')):
            if asset.get('section_id') in section_ids:
                self.by_section.setdefault(asset['section_id'], []).append(asset)
            else:
                self.unattached.append(asset)
        self.count = 0
        self.manifest = []       # uploaded figures the LaTeX expects next to it
        self.warnings = []

    def take(self, section_id):
        queue = self.by_section.get(section_id) or self.unattached
        return queue.pop(0) if queue else None

    def render(self, description, section_id, protected):
        """Returns a placeholder token; body_to_latex moves it after its paragraph."""
        self.count += 1
        label = f'fig:{self.count}'
        asset = self.take(section_id)
        caption_text = (asset or {}).get('caption') or description

        if asset and asset.get('mime_type') in _COMPILABLE:
            path = f"figures/fig{self.count}{_COMPILABLE[asset['mime_type']]}"
            self.manifest.append({'latex_path': path, 'asset_id': asset['id'], 'storage_path': asset['storage_path'],
                                  'file_name': asset['file_name'], 'mime_type': asset['mime_type']})
            body = f'\\includegraphics[width=\\columnwidth]{{{path}}}'
        else:
            if asset:
                self.warnings.append(f"figure {self.count}: {asset['file_name']} is {asset.get('mime_type')}, "
                                     'which pdflatex cannot include; upload PNG, JPEG or PDF')
            body = ('\\fbox{\\parbox[c][3.5cm][c]{0.9\\columnwidth}{\\centering\\textbf{Figure placeholder}'
                    f'\\\\[4pt]\\small {inline(description, protected)}}}}}')
        token = protected.put(
            '\\begin{figure}[htbp]\n\\centering\n' + body + '\n'
            f'\\caption{{{inline(caption_text, protected)}}}\n\\label{{{label}}}\n\\end{{figure}}'
        )
        protected.floats.add(token)
        return token


# ---------------------------------------------------------------------------
# Block structure: paragraphs, headings, lists, tables
# ---------------------------------------------------------------------------

_PREAMBLE_LINE = re.compile(r'^\s*(here\s+is|here\'s|below\s+is|the\s+following\s+is)\b.*:\s*$', re.I)
_BULLET = re.compile(r'^\s*[-*\u2022]\s+(.*)$')
_NUMBERED = re.compile(r'^\s*\d+[.)]\s+(.*)$')
_HEADING = re.compile(r'^\s*(#{1,4})\s+(.*?)\s*#*\s*$')
_BOLD_LINE = re.compile(r'^\s*\*\*([^*]{1,80})\*\*\s*:?\s*$')


_SMALL_WORDS = {'a', 'an', 'and', 'as', 'at', 'by', 'for', 'in', 'of', 'on', 'or', 'the', 'to', 'vs', 'via', 'with'}


def _plain_heading(line):
    """
    The model often writes subheadings as a bare Title Case line ("Comparison
    Baselines", "Key Results") directly above the text. Short, capitalised, no
    closing punctuation, and it starts a block.
    """
    words = line.strip().split()
    if not 1 <= len(words) <= 6 or len(line.strip()) > 60:
        return False
    if re.search(r'[.,;:!?)\]"\']$', line.strip()) or re.search(r'[\x00$\[\]|=]', line):
        return False
    return words[0][0].isupper() and all(w[0].isupper() or w.lower() in _SMALL_WORDS or not w[0].isalpha()
                                         for w in words)


def _norm(s):
    return re.sub(r'[^a-z0-9]+', ' ', (s or '').lower()).strip()


def strip_boilerplate(text, heading):
    """Drop model chatter ("Here is the Abstract section:") and a repeated section title."""
    lines = (text or '').strip().splitlines()
    while lines:
        first = lines[0].strip()
        bare = re.sub(r'^[#*\s]+|[*:\s]+$', '', first)
        if not first or _PREAMBLE_LINE.match(first) or _norm(bare) in (_norm(heading), _norm(heading + ' section')):
            lines.pop(0)
            continue
        break
    return '\n'.join(lines).strip()


def _table(rows, protected, citable):
    cells = [[c.strip() for c in r.strip().strip('|').split('|')] for r in rows]
    cells = [r for r in cells if not all(re.fullmatch(r':?-{2,}:?', c or '-') for c in r)]   # separator row
    if not cells:
        return ''
    width = max(len(r) for r in cells)
    lines = []
    for i, row in enumerate(cells):
        row = row + [''] * (width - len(row))
        lines.append(' & '.join(inline(c, protected, citable) for c in row) + ' \\\\')
        if i == 0:
            lines.append('\\hline')
    # Shrink a wide table to the column, never enlarge a narrow one.
    return ('\\begin{table}[htbp]\n\\centering\n\\resizebox{\\ifdim\\width>\\columnwidth\\columnwidth\\else\\width\\fi}{!}{%\n'
            f'\\begin{{tabular}}{{{"l" * width}}}\n\\hline\n' + '\n'.join(lines) +
            '\n\\hline\n\\end{tabular}}\n\\end{table}')


def body_to_latex(text, *, heading, section_id=None, figures=None, citable=frozenset(),
                  subsection='subsection', subsubsection='subsubsection', stats=None, floats=None):
    """
    Convert one section's model text to LaTeX body (no \\section line).
    `floats` (core/formatting/floats.FloatContext) sets Model III's figures and
    tables; without it their markers and references are dropped.
    """
    stats = stats if stats is not None else {'math_kept': 0, 'math_escaped': 0}
    protected = _Protected()
    text = strip_boilerplate((text or '').replace('\x00', ''), heading)
    if floats is not None:
        text = floats.prepare(text)
    text = _protect_math(text, protected, stats)
    if floats is not None:
        text = _REF_TOKEN.sub(lambda m: protected.put(floats.ref(m.group(1), m.string[:m.start()])), text)
        text = _FLOAT_LINE.sub(lambda m: (protected.put(env) if (env := floats.environment(m.group(2))) else ''), text)
    else:
        text = _FLOAT_LINE.sub('', text)
        text = _REF_TOKEN.sub('', text)
    if figures is not None:
        text = FIGURE_MARKER.sub(lambda m: ' ' + figures.render(m.group(1).strip(), section_id, protected) + ' ', text)
    else:
        text = FIGURE_MARKER.sub('', text)

    out, para, items, kind, table = [], [], [], None, []
    float_token = re.compile(r'\s*(\x00\d+\x00)\s*')

    def lift_floats(fragment, pending):
        """Remove figure tokens from running text (they are emitted after the block)."""
        def take(m):
            if m.group(1) in protected.floats:
                pending.append(m.group(1))
                return ' '
            return m.group(0)
        cleaned = float_token.sub(take, fragment)
        return re.sub(r'\s+([.,;:!?])', r'\1', cleaned).strip()

    def flush():
        nonlocal para, items, kind, table
        pending = []
        if para:
            text_ = lift_floats(' '.join(para), pending)
            if text_ and not re.fullmatch(r'[.,;:!?\s]*', text_):
                out.append(inline(text_, protected, citable))
            para = []
        if items:
            env = 'itemize' if kind == 'ul' else 'enumerate'
            rendered = [inline(lift_floats(i, pending), protected, citable) for i in items]
            out.append(f'\\begin{{{env}}}\n' + '\n'.join(f'\\item {r}' for r in rendered) + f'\n\\end{{{env}}}')
            items, kind = [], None
        if table:
            out.append(_table(table, protected, citable))
            table = []
        out.extend(pending)

    levels = sorted({len(m.group(1)) for m in map(_HEADING.match, text.splitlines()) if m})
    top = levels[0] if levels else 1

    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush()
            continue
        if re.fullmatch(r'\s*\x00\d+\x00\s*', line):          # a figure or display math on its own
            flush()
            out.append(line.strip())
            continue
        if line.lstrip().startswith('|'):
            if not table:
                flush()
            table.append(line)
            continue
        heading_match = _HEADING.match(line) or _BOLD_LINE.match(line)
        if heading_match:
            flush()
            title = heading_match.group(heading_match.lastindex)
            # The shallowest Markdown level used in this section maps to a subsection.
            level = len(heading_match.group(1)) if heading_match.re is _HEADING else top
            command = subsection if level <= top else subsubsection
            out.append(f'\\{command}{{{inline(title, protected)}}}')
            continue
        bullet, numbered = _BULLET.match(line), _NUMBERED.match(line)
        if bullet or numbered:
            this = 'ul' if bullet else 'ol'
            if para or table or (items and kind != this):
                flush()
            kind = this
            items.append((bullet or numbered).group(1))
            continue
        if items and raw.startswith((' ', '\t')):              # continuation of a list item
            items[-1] += ' ' + line.strip()
            continue
        if items or table:
            flush()
        if not para and _plain_heading(line):
            out.append(f'\\{subsection}{{{inline(line.strip(), protected)}}}')
            continue
        para.append(line.strip())
    flush()
    return protected.restore('\n\n'.join(b for b in out if b))


def inline_text(text, citable=frozenset()):
    """inline() for a standalone string (captions, table cells)."""
    protected = _Protected()
    return protected.restore(inline(text, protected, citable))


def plain_list(text, heading):
    """Keywords: 'a, b; c' / bullet lines -> 'a, b, c' (escaped)."""
    text = strip_boilerplate(text, heading)
    text = re.sub(r'^\s*(keywords|index terms)\s*[:\u2014-]*\s*', '', text, flags=re.I)
    parts = [re.sub(r'^[-*\u2022\d.)\s]+', '', p).strip(' .*') for p in re.split(r'[,;\n]', text)]
    return ', '.join(escape(p) for p in parts if p)
