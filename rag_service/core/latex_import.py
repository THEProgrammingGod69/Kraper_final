"""
LaTeX source -> the paper: the reverse of core/formatting.

The LaTeX view of the paper page lets the author edit the whole .tex that the
IEEE / Springer templates produce, Overleaf style, and recompile. Recompiling
sends the source here. It is

  1. checked: braces, \\begin/\\end pairs, math delimiters, \\cite keys and
     \\ref labels, each problem with its line number (errors stop the save);
  2. split into its parts: title, authors, abstract, keywords, each \\section,
     the bibliography, and Model III's figures and tables inside the sections;
  3. compared part by part with what the stored paper renders to. A part that
     is unchanged keeps its stored text exactly; a changed part is converted
     back to the light markup the rest of the app uses (**bold**, *italic*,
     `code`, $math$, $$display$$ on its own line, [n] citations, - and 1.
     lists, ### subheadings, | pipe | tables |, [[ref:fig1]], [[FIGURE fig1]]).

So a recompile without edits changes nothing, and an edit to one paragraph
changes one section. Zero-argument \\newcommand / \\def macros are expanded;
the preamble is otherwise not used (the PDF is set by core/typeset).
"""

import difflib
import re
import unicodedata
from dataclasses import dataclass, field

from config.sections import SECTIONS, SECTIONS_BY_KEY

# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------


@dataclass
class Diagnostic:
    line: int
    message: str
    severity: str = 'warning'       # 'error' stops the save

    def as_dict(self):
        return {'line': self.line, 'message': self.message, 'severity': self.severity}


class LatexError(Exception):
    """The source has errors; nothing is saved."""

    def __init__(self, diagnostics):
        super().__init__('; '.join(d.message for d in diagnostics if d.severity == 'error'))
        self.diagnostics = diagnostics


def _line_at(src, index):
    return src.count('\n', 0, max(0, index)) + 1


# ---------------------------------------------------------------------------
# Low-level scanning
# ---------------------------------------------------------------------------

def strip_comments(src):
    """Remove % comments (not \\%), keeping every line so line numbers stay right."""
    out = []
    for line in src.split('\n'):
        m = re.search(r'(?<!\\)(?:\\\\)*%', line)
        out.append(line[:m.end() - 1] if m else line)
    return '\n'.join(out)


def _escaped(s, i):
    """True when s[i] is preceded by an odd number of backslashes."""
    n = 0
    while i - 1 - n >= 0 and s[i - 1 - n] == '\\':
        n += 1
    return n % 2 == 1


def match_brace(s, i, open_='{', close='}'):
    """Index of the bracket closing the one at s[i], or -1."""
    depth = 0
    for j in range(i, len(s)):
        ch = s[j]
        if ch in (open_, close) and _escaped(s, j):
            continue
        if ch == open_:
            depth += 1
        elif ch == close:
            depth -= 1
            if depth == 0:
                return j
    return -1


def _skip_ws(s, i):
    while i < len(s) and s[i] in ' \t\n':
        i += 1
    return i


def read_group(s, i):
    """({content}, index after it) for a brace group at or after whitespace at s[i]; (None, i) if none."""
    j = _skip_ws(s, i)
    if j < len(s) and s[j] == '{':
        k = match_brace(s, j)
        if k > 0:
            return s[j + 1:k], k + 1
    return None, i


def read_optional(s, i):
    """([content], index after it) for an optional argument, else (None, i)."""
    j = _skip_ws(s, i)
    if j < len(s) and s[j] == '[':
        k = match_brace(s, j, '[', ']')
        if k > 0:
            return s[j + 1:k], k + 1
    return None, i


def find_command(s, name, start=0):
    """Index of the next \\name (not \\namefoo), or -1."""
    for m in re.finditer(r'\\' + re.escape(name) + r'(?![A-Za-z])', s[start:]):
        return start + m.start()
    return -1


def command_arg(s, name):
    """Content of the first \\name{...}, or None."""
    i = find_command(s, name)
    if i < 0:
        return None
    _, after = read_optional(s, i + len(name) + 1)
    arg, _ = read_group(s, after)
    return arg


def find_env(s, names, start=0):
    """
    The next environment whose name is in `names` (a star variant included):
    (start, end, name, optional-arg, inner) with nesting of the same name handled; or None.
    """
    pattern = re.compile(r'\\begin\{(' + '|'.join(re.escape(n) for n in names) + r')(\*?)\}')
    m = pattern.search(s, start)
    if not m:
        return None
    name = m.group(1) + m.group(2)
    opt, body_start = read_optional(s, m.end())
    if name.rstrip('*') in ('tabular', 'array', 'thebibliography', 'tabularx'):
        _, body_start = read_group(s, body_start)        # column spec / widest label
        if name.rstrip('*') == 'tabularx':
            _, body_start = read_group(s, body_start)
    depth, i = 1, body_start
    token = re.compile(r'\\(begin|end)\{' + re.escape(name) + r'\}')
    while True:
        t = token.search(s, i)
        if not t:
            return None
        depth += 1 if t.group(1) == 'begin' else -1
        if depth == 0:
            return m.start(), t.end(), name, opt, s[body_start:t.start()]
        i = t.end()


def split_top(s, sep):
    """s split at `sep` outside braces (sep is '&' or '\\\\')."""
    parts, depth, start, i = [], 0, 0, 0
    while i < len(s):
        ch = s[i]
        if ch == '\\' and s.startswith(sep, i) and sep.startswith('\\'):
            if depth == 0:
                parts.append(s[start:i])
                i += len(sep)
                start = i
                continue
            i += len(sep)
            continue
        if ch == '\\':
            i += 2
            continue
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
        elif depth == 0 and s.startswith(sep, i):
            parts.append(s[start:i])
            i += len(sep)
            start = i
            continue
        i += 1
    parts.append(s[start:])
    return parts


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

_DISPLAY_ENVS = ('equation', 'align', 'alignat', 'gather', 'multline', 'eqnarray', 'displaymath', 'flalign')
_LIST_ENVS = ('itemize', 'enumerate', 'description')
_FLOAT_ENVS = ('figure', 'table')
_TABULAR_ENVS = ('tabular', 'tabularx', 'array')
_UNWRAP_ENVS = ('center', 'flushleft', 'flushright', 'quote', 'quotation', 'minipage', 'small', 'footnotesize',
                'scriptsize', 'normalsize', 'large', 'Large', 'raggedright', 'singlespace', 'spacing', 'IEEEproof',
                'proof', 'theorem', 'lemma', 'definition', 'remark', 'example', 'corollary', 'proposition')


def check(src):
    """Problems in the source, each with its line. Errors mean the source cannot be read."""
    diags = []
    text = strip_comments(src)

    # Braces.
    stack = []
    for i, ch in enumerate(text):
        if ch not in '{}' or _escaped(text, i):
            continue
        if ch == '{':
            stack.append(i)
        elif stack:
            stack.pop()
        else:
            diags.append(Diagnostic(_line_at(text, i), 'Unmatched "}": there is no "{" for it to close.', 'error'))
    for i in stack[:3]:
        diags.append(Diagnostic(_line_at(text, i), 'This "{" is never closed.', 'error'))

    # Environments.
    envs = []
    for m in re.finditer(r'\\(begin|end)\{([^{}]*)\}', text):
        line = _line_at(text, m.start())
        if m.group(1) == 'begin':
            envs.append((m.group(2), line))
        elif not envs:
            diags.append(Diagnostic(line, f'\\end{{{m.group(2)}}} has no matching \\begin{{{m.group(2)}}}.', 'error'))
        elif envs[-1][0] != m.group(2):
            name, opened = envs[-1]
            diags.append(Diagnostic(line, f'\\end{{{m.group(2)}}} closes \\begin{{{name}}} from line {opened}.',
                                    'error'))
            envs.pop()
        else:
            envs.pop()
    for name, line in envs[:3]:
        if name != 'document':
            diags.append(Diagnostic(line, f'\\begin{{{name}}} is never closed with \\end{{{name}}}.', 'error'))

    if not re.search(r'\\begin\{document\}', text):
        diags.append(Diagnostic(1, 'The source has no \\begin{document}.', 'error'))
    elif not re.search(r'\\end\{document\}', text):
        diags.append(Diagnostic(_line_at(text, len(text)), 'The source has no \\end{document}.', 'error'))

    # Display and inline math delimiters, per paragraph.
    for m in re.finditer(r'(?:[^\n]|\n(?!\s*\n))+', text):
        para = m.group(0)
        if para.count('\\[') != para.count('\\]'):
            diags.append(Diagnostic(_line_at(text, m.start()), 'A \\[ ... \\] display equation is not closed.', 'error'))
        if para.count('\\(') != para.count('\\)'):
            diags.append(Diagnostic(_line_at(text, m.start()), 'A \\( ... \\) math span is not closed.', 'error'))
        dollars = [i for i in range(len(para)) if para[i] == '$' and not _escaped(para, i)]
        singles, doubles, k = [], [], 0
        while k < len(dollars):
            if k + 1 < len(dollars) and dollars[k + 1] == dollars[k] + 1:
                doubles.append(dollars[k])          # $$
                k += 2
                continue
            singles.append(dollars[k])
            k += 1
        if len(singles) % 2 or len(doubles) % 2:
            at = (singles if len(singles) % 2 else doubles)[-1]
            diags.append(Diagnostic(_line_at(text, m.start() + at), 'This $ math span is not closed.', 'error'))
    return diags


# ---------------------------------------------------------------------------
# Macros
# ---------------------------------------------------------------------------

def expand_macros(src, diags):
    """Expand \\newcommand{\\x}{...} / \\def\\x{...} macros without arguments; drop their definitions."""
    macros = {}
    out, i = [], 0
    pat = re.compile(r'\\(?:(?:re)?newcommand\*?|providecommand\*?)\s*\{?\\([A-Za-z]+)\}?|\\def\\([A-Za-z]+)')
    while True:
        m = pat.search(src, i)
        if not m:
            break
        name = m.group(1) or m.group(2)
        nargs, after = read_optional(src, m.end())
        body, end = read_group(src, after)
        if body is None:
            i = m.end()
            continue
        out.append(src[i:m.start()])
        out.append('\n' * src.count('\n', m.start(), end))       # keep line numbers
        if nargs and nargs.strip() not in ('', '0'):
            diags.append(Diagnostic(_line_at(src, m.start()),
                                    f'\\{name} takes arguments, which are not expanded: its uses are kept as text.'))
        else:
            macros[name] = body
        i = end
    out.append(src[i:])
    text = ''.join(out)
    for _ in range(3):              # macros defined in terms of macros
        changed = False
        for name, body in macros.items():
            new = re.sub(r'\\' + name + r'(?![A-Za-z])\s?', lambda _m, b=body: b, text)
            if new != text:
                text, changed = new, True
        if not changed:
            break
    return text


# ---------------------------------------------------------------------------
# Inline LaTeX -> markup
# ---------------------------------------------------------------------------

_SYMBOLS = {
    'ldots': '…', 'dots': '…', 'textellipsis': '…', 'textbullet': '•', 'textdegree': '°', 'textcopyright': '©',
    'textregistered': '®', 'texttrademark': '™', 'textbackslash': '\\', 'textasciitilde': '~',
    'textasciicircum': '^', 'textendash': '–', 'textemdash': '—', 'textquoteleft': '‘', 'textquoteright': '’',
    'textquotedblleft': '“', 'textquotedblright': '”', 'S': '§', 'P': '¶', 'textunderscore': '_',
    'LaTeX': 'LaTeX', 'TeX': 'TeX', 'checkmark': '✓', 'textpm': '±', 'texttimes': '×', 'ss': 'ß', 'ae': 'æ',
    'oe': 'œ', 'o': 'ø', 'aa': 'å', 'AE': 'Æ', 'OE': 'Œ', 'O': 'Ø', 'AA': 'Å', 'l': 'ł', 'L': 'Ł', 'i': 'ı',
    'textless': '<', 'textgreater': '>', 'textbar': '|', 'euro': '€', 'pounds': '£',
}
_NOOP = {'noindent', 'centering', 'raggedright', 'raggedleft', 'par', 'newline', 'linebreak', 'pagebreak',
         'newpage', 'clearpage', 'cleardoublepage', 'bigskip', 'medskip', 'smallskip', 'indent', 'hfill', 'vfill',
         'protect', 'relax', 'maketitle', 'IEEEoverridecommandlockouts', 'normalfont', 'bfseries', 'itshape',
         'small', 'footnotesize', 'scriptsize', 'normalsize', 'large', 'Large', 'tiny', 'huge', 'Huge',
         'sloppy', 'fussy', 'allowbreak', 'nobreak', 'break', 'null', 'hline', 'toprule', 'midrule',
         'bottomrule', 'IEEEpeerreviewmaketitle', 'tableofcontents', 'appendix', 'item', 'nonumber', 'notag',
         'quad', 'qquad', 'xspace', 'unskip', 'ignorespaces', 'rmfamily', 'sffamily', 'ttfamily', 'upshape',
         'mdseries', 'scshape', 'em', 'it', 'bf', 'rm', 'sf', 'tt', 'sc'}
_DROP_ARG = {'vspace', 'hspace', 'IEEEpubid', 'thanks', 'markboth', 'pagestyle', 'thispagestyle',
             'bibliographystyle', 'setlength', 'addtolength', 'setcounter', 'addtocounter', 'label',
             'includegraphics', 'usepackage', 'documentclass', 'titlerunning', 'authorrunning', 'linespread',
             'renewcommand', 'newcommand', 'input', 'include', 'IEEEauthorrefmark', 'orcidID', 'inst',
             'phantom', 'hphantom', 'vphantom', 'nocite', 'index', 'graphicspath', 'pagenumbering', 'enlargethispage',
             'IEEEspecialpapernotice', 'resizebox', 'scalebox', 'fontsize', 'selectfont', 'color', 'definecolor',
             'tikzset', 'usetikzlibrary', 'rule'}
_KEEP_ARG = {'underline', 'textrm', 'textsf', 'textup', 'textmd', 'textnormal', 'mbox', 'hbox', 'textsc', 'uppercase',
             'MakeUppercase', 'MakeLowercase', 'lowercase', 'textsuperscript', 'textsubscript', 'textcolor', 'fbox',
             'framebox', 'makebox', 'colorbox', 'highlight', 'hl', 'text', 'IEEEauthorblockN', 'IEEEauthorblockA',
             'centerline', 'parbox', 'raisebox', 'smash'}
_ACCENTS = {"'": '\u0301', '`': '\u0300', '^': '\u0302', '"': '\u0308', '~': '\u0303', '=': '\u0304', '.': '\u0307',
            'c': '\u0327', 'u': '\u0306', 'v': '\u030c', 'H': '\u030b', 'r': '\u030a', 'k': '\u0328', 'd': '\u0323'}
_ESCAPES = {'%': '%', '&': '&', '#': '#', '_': '_', '{': '{', '}': '}', '$': '$', ' ': ' ', ',': ' ', ';': ' ',
            ':': ' ', '!': '', '@': '', '/': '', '-': '', '\\': ' '}


@dataclass
class Context:
    """What converting a section needs to know, and what it found."""
    cite_map: dict                      # \cite key -> citation number
    float_ids: dict                     # Model III item id -> 'figure' | 'table'
    labels: set = field(default_factory=set)
    diags: list = field(default_factory=list)
    line: int = 1                       # first line of the part being converted
    float_updates: dict = field(default_factory=dict)
    unknown: set = field(default_factory=set)

    def warn(self, message, line=None):
        self.diags.append(Diagnostic(line or self.line, message))


def _cite(keys, ctx):
    numbers, missing = [], []
    for key in (k.strip() for k in keys.split(',')):
        if not key:
            continue
        if key in ctx.cite_map:
            if ctx.cite_map[key] not in numbers:
                numbers.append(ctx.cite_map[key])
        else:
            missing.append(key)
    if missing:
        ctx.warn(f'\\cite{{{", ".join(missing)}}}: no \\bibitem with that key; the citation was left out.')
    return ', '.join(f'[{n}]' for n in numbers)


def _ref(label, ctx, word=''):
    m = re.fullmatch(r'(?:fig|tab|figure|table):(\w+)', label.strip())
    if m and m.group(1) in ctx.float_ids:
        return f'[[ref:{m.group(1)}]]'
    ctx.warn(f'\\ref{{{label}}} does not name a figure or table of this paper; it was left out.')
    return word.strip()


def convert_inline(tex, ctx):
    """One run of LaTeX text (no environments) -> markup."""
    out, i, n = [], 0, len(tex)
    while i < n:
        ch = tex[i]
        if ch == '\x00':                                  # a stashed block or math span
            j = tex.index('\x00', i + 1)
            out.append(tex[i:j + 1])
            i = j + 1
            continue
        if ch == '~':
            out.append(' ')
            i += 1
            continue
        if ch in '{}':
            i += 1
            continue
        if ch != '\\':
            out.append(ch)
            i += 1
            continue
        # A command.
        if i + 1 >= n:
            i += 1
            continue
        nxt = tex[i + 1]
        if not nxt.isalpha():
            if nxt in "'`^\"~=.":                          # accent: \'e or \'{e}
                arg, after = read_group(tex, i + 2)
                letter = convert_inline(arg, ctx).strip() if arg is not None else tex[i + 2:i + 3]
                after = after if arg is not None else i + 3
                letter = {'ı': 'i', 'ȷ': 'j'}.get((letter or '')[:1], (letter or '')[:1]) + (letter or '')[1:]
                out.append(unicodedata.normalize('NFC', letter[:1] + _ACCENTS[nxt]) + letter[1:])
                i = after
                continue
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
            if nxt == '\\':                                # \\[4pt] line break
                _, i = read_optional(tex, i)
            continue
        m = re.match(r'[A-Za-z]+\*?', tex[i + 1:])
        name = m.group(0)
        i += 1 + len(name)
        base = name.rstrip('*')
        if base in _ACCENTS and len(base) == 1:          # \c{c}, \v{s}, \u{a}
            arg, after = read_group(tex, i)
            if arg is not None:
                out.append(unicodedata.normalize('NFC', arg[:1] + _ACCENTS[base]) + arg[1:])
                i = after
                continue
        if base in ('textbf', 'textit', 'emph', 'textsl', 'texttt', 'url', 'footnote', 'IEEEPARstart', 'href',
                    'cite', 'citep', 'citet', 'parencite', 'citeauthor', 'ref', 'autoref', 'cref', 'Cref', 'eqref',
                    'pageref') or base in _KEEP_ARG or base in _DROP_ARG:
            opt, after = read_optional(tex, i)
            arg, after = read_group(tex, after)
            if arg is None:
                arg, after = '', i
            if base == 'textbf':
                inner = convert_inline(arg, ctx).strip()
                out.append(f'**{inner}**' if inner else '')
            elif base in ('textit', 'emph', 'textsl'):
                inner = convert_inline(arg, ctx).strip()
                out.append(f'*{inner}*' if inner else '')
            elif base == 'texttt':
                out.append(f'`{convert_inline(arg, ctx).strip()}`')
            elif base == 'url':
                out.append(arg)
            elif base == 'href':
                text_arg, after2 = read_group(tex, after)
                out.append(f'{convert_inline(text_arg or "", ctx)} ({arg})' if text_arg else arg)
                after = after2
            elif base == 'footnote':
                out.append(f' ({convert_inline(arg, ctx).strip()})')
            elif base == 'IEEEPARstart':
                rest, after2 = read_group(tex, after)
                out.append(convert_inline(arg, ctx) + convert_inline(rest or '', ctx))
                after = after2
            elif base.startswith(('cite', 'parencite')):
                out.append(_cite(arg, ctx))
            elif base in ('ref', 'autoref', 'cref', 'Cref', 'pageref'):
                out.append(_ref(arg, ctx))
            elif base == 'eqref':
                ctx.warn(f'\\eqref{{{arg}}}: equation numbers cannot be referred to here; it was left out.')
            elif base in _KEEP_ARG:
                if base == 'textcolor':                     # \textcolor{color}{text}
                    rest, after2 = read_group(tex, after)
                    out.append(convert_inline(rest or '', ctx))
                    after = after2
                elif base in ('parbox', 'makebox', 'framebox', 'raisebox'):
                    rest, after2 = read_group(tex, after)
                    out.append(convert_inline(rest if rest is not None else arg, ctx))
                    after = after2 if rest is not None else after
                else:
                    out.append(convert_inline(arg, ctx))
            elif base == 'resizebox':                       # \resizebox{w}{h}{content}
                _, after2 = read_group(tex, after)
                content, after3 = read_group(tex, after2)
                out.append(convert_inline(content or '', ctx))
                after = after3
            # _DROP_ARG: nothing
            i = after
            continue
        if base in _SYMBOLS:
            out.append(_SYMBOLS[base])
            if i < n and tex[i] == '{' and i + 1 < n and tex[i + 1] == '}':
                i += 2
            continue
        if base in _NOOP:
            out.append(' ')
            continue
        # Unknown: keep the argument text, if any.
        if base not in ctx.unknown:
            ctx.unknown.add(base)
            ctx.warn(f'\\{base} is not supported here; its text (if any) was kept without it.')
        arg, after = read_group(tex, i)
        if arg is not None:
            out.append(convert_inline(arg, ctx))
            i = after
    text = ''.join(out)
    text = text.replace('``', '“').replace("''", '”').replace('`', '‘')
    text = re.sub(r'(?<![\w\x00-])---(?!-)', '—', text)
    text = re.sub(r'(?<=\w)---(?=\w)', '—', text)
    text = text.replace('--', '–')
    return text


# ---------------------------------------------------------------------------
# Blocks
# ---------------------------------------------------------------------------

class _Stash:
    def __init__(self):
        self.items = []

    def put(self, markup, block=False):
        self.items.append(markup)
        token = f'\x00{len(self.items) - 1}\x00'
        return f'\n\n{token}\n\n' if block else token

    def restore(self, text):
        for _ in range(4):           # stashed text may hold tokens itself
            new = re.sub(r'\x00(\d+)\x00', lambda m: self.items[int(m.group(1))], text)
            if new == text:
                break
            text = new
        return text


def _clean_math(body):
    body = re.sub(r'\\(?:label|tag)\*?\{[^{}]*\}|\\(?:nonumber|notag)\b', ' ', body)
    return re.sub(r'\s+', ' ', body).strip()


def _display(name, body):
    base = name.rstrip('*')
    body = _clean_math(body)
    if base in ('align', 'flalign', 'eqnarray', 'alignat'):
        if base == 'alignat':
            body = re.sub(r'^\{\d+\}\s*', '', body)
        body = body.replace('&=&', '&=').replace('& = &', '&=')
        return f'\\begin{{aligned}} {body} \\end{{aligned}}' if '\\\\' in body or '&' in body else body
    if base == 'gather':
        return f'\\begin{{gathered}} {body} \\end{{gathered}}' if '\\\\' in body else body
    if base == 'multline':
        return body.replace('\\\\', ' ')
    return body.replace('\\begin{split}', '\\begin{aligned}').replace('\\end{split}', '\\end{aligned}')


def _tabular_rows(inner, ctx):
    inner = re.sub(r'\\(?:hline|toprule|midrule|bottomrule|cline\{[^}]*\}|cmidrule(?:\([^)]*\))?\{[^}]*\})', ' ', inner)
    rows = []
    for raw in split_top(inner, '\\\\'):
        raw = re.sub(r'^\s*\[[^\]]{0,12}\]', '', raw)
        if not raw.strip():
            continue
        cells = []
        for c in split_top(raw, '&'):
            c = re.sub(r'\\multicolumn\{\d+\}\{[^}]*\}', '', c)
            cells.append(re.sub(r'\s+', ' ', convert_inline(c, ctx)).strip())
        rows.append(cells)
    width = max((len(r) for r in rows), default=0)
    return [r + [''] * (width - len(r)) for r in rows]


def _pipe(rows):
    def cell(c):
        return c.replace('|', '/')
    lines = ['| ' + ' | '.join(cell(c) for c in rows[0]) + ' |', '| ' + ' | '.join('---' for _ in rows[0]) + ' |']
    lines += ['| ' + ' | '.join(cell(c) for c in r) + ' |' for r in rows[1:]]
    return '\n'.join(lines)


def _strip_bold(cell):
    return re.sub(r'^\*\*(.*)\*\*$', r'\1', cell.strip()).strip()


def _float(name, inner, ctx, stash):
    label = re.search(r'\\label\{(?:fig|tab|figure|table):(\w+)\}', inner)
    caption = command_arg(inner, 'caption')
    caption_md = re.sub(r'\s+', ' ', convert_inline(caption, ctx)).strip().rstrip('.') if caption else ''
    tab = find_env(inner, _TABULAR_ENVS)
    fid = label.group(1) if label else None
    if fid and fid in ctx.float_ids:
        kind = ctx.float_ids[fid]
        update = {}
        if caption is not None:
            update['caption'] = caption_md
        if kind == 'table' and tab:
            rows = _tabular_rows(tab[4], ctx)
            if len(rows) >= 2:
                update['columns'] = [_strip_bold(c) for c in rows[0]]
                update['rows'] = rows[1:]
        ctx.float_updates[fid] = update
        return stash.put(f"[[{'TABLE' if kind == 'table' else 'FIGURE'} {fid}]]", block=True)
    if tab:
        rows = _tabular_rows(tab[4], ctx)
        if rows and len(rows[0]) >= 2:
            lead = f'**Table:** {caption_md}.\n\n' if caption_md else ''
            return stash.put(lead + _pipe(rows), block=True)
    what = 'figure' if name.startswith('figure') else 'table'
    ctx.warn(f'A new {what} environment{f" ({caption_md})" if caption_md else ""} cannot be typeset here '
             '(only tables and the generated figures can); it was left out.')
    return '\n\n'


def _list(name, inner, ctx, stash, depth=0):
    ordered = name.startswith('enumerate')
    nested = []
    while True:                       # nested lists first, so their items stay theirs
        env = find_env(inner, _LIST_ENVS)
        if not env:
            break
        nested.append(_list(env[2], env[4], ctx, stash, depth + 1))
        inner = inner[:env[0]] + f'\x01{len(nested) - 1}\x01' + inner[env[1]:]
    parts = re.split(r'\\item(?![A-Za-z])', inner)
    lines = []
    lead = parts[0].strip()
    if lead:
        lines.append(re.sub(r'\s+', ' ', convert_inline(lead, ctx)).strip())
    for k, part in enumerate(parts[1:], start=1):
        label, after = read_optional(part, 0)
        pieces = re.sub(r'\s+', ' ', convert_inline(part[after:], ctx)).strip().split('\x01')
        head = pieces[0].strip()
        if label is not None and name.startswith('description'):
            head = f'**{convert_inline(label, ctx).strip()}** {head}'.strip()
        bullet = f'{k}.' if ordered else '-'
        lines.append('  ' * depth + f'{bullet} {head}')
        for n, piece in enumerate(pieces[1:], start=1):
            if n % 2:                 # odd pieces are nested-list indexes
                lines.append(nested[int(piece)])
            elif piece.strip():
                lines[-1] += ' ' + piece.strip()
    return '\n'.join(lines)


def convert_block_inline(tex, ctx, stash):
    """Inline conversion that keeps stash tokens; used inside list items."""
    return convert_inline(tex, ctx)


def convert_body(tex, ctx):
    """A section body (everything after its \\section line) -> section text in the app's markup."""
    stash = _Stash()
    t = tex.replace('\r\n', '\n')
    # "Fig.~\ref{fig:x}": the app writes the "Fig." / "Table" label itself.
    t = re.sub(r'\b(?:Fig(?:ure)?s?\.?|Tables?|Tab\.)\s*~?\s*(\\(?:ref|autoref|cref|Cref)\{(?:fig|tab|figure|table):)',
               r'\1', t)

    # Verbatim first: nothing inside is LaTeX.
    while True:
        env = find_env(t, ('verbatim', 'lstlisting', 'minted', 'Verbatim'))
        if not env:
            break
        code = '\n'.join(f'`{line}`' for line in env[4].strip('\n').split('\n') if line.strip())
        t = t[:env[0]] + stash.put(code, block=True) + t[env[1]:]

    # Floats (figure, table and their starred forms).
    while True:
        env = find_env(t, _FLOAT_ENVS)
        if not env:
            break
        t = t[:env[0]] + _float(env[2], env[4], ctx, stash) + t[env[1]:]

    # Display math.
    while True:
        env = find_env(t, _DISPLAY_ENVS)
        if not env:
            break
        t = t[:env[0]] + stash.put(f'$${_display(env[2], env[4])}$$', block=True) + t[env[1]:]
    t = re.sub(r'\\\[(.+?)\\\]', lambda m: stash.put(f'$${_clean_math(m.group(1))}$$', block=True), t, flags=re.S)
    t = re.sub(r'(?<!\\)\$\$(.+?)(?<!\\)\$\$', lambda m: stash.put(f'$${_clean_math(m.group(1))}$$', block=True), t,
               flags=re.S)
    # Inline math.
    t = re.sub(r'\\\((.+?)\\\)', lambda m: stash.put(f'${_clean_math(m.group(1))}$'), t, flags=re.S)
    t = re.sub(r'(?<![\\$])\$(?!\$)((?:[^$\\]|\\.)+?)(?<!\\)\$', lambda m: stash.put(f'${_clean_math(m.group(1))}$'),
               t, flags=re.S)

    # Tables written as a bare tabular.
    while True:
        env = find_env(t, _TABULAR_ENVS)
        if not env:
            break
        rows = _tabular_rows(env[4], ctx)
        t = t[:env[0]] + (stash.put(_pipe(rows), block=True) if rows and len(rows[0]) >= 2 else '') + t[env[1]:]

    # Lists.
    while True:
        env = find_env(t, _LIST_ENVS)
        if not env:
            break
        t = t[:env[0]] + stash.put(_list(env[2], env[4], ctx, stash), block=True) + t[env[1]:]

    # Environments that only group text.
    while True:
        m = re.search(r'\\(begin|end)\{([A-Za-z*]+)\}', t)
        if not m:
            break
        name = m.group(2)
        if m.group(1) == 'begin' and name.rstrip('*') not in _UNWRAP_ENVS and name not in ctx.unknown:
            ctx.unknown.add(name)
            ctx.warn(f'The {name} environment is not supported; its text was kept as plain paragraphs.')
        end = m.end()
        if m.group(1) == 'begin' and name in ('minipage', 'spacing', 'parbox'):
            _, end = read_optional(t, end)
            _, end = read_group(t, end)
        t = t[:m.start()] + '\n\n' + t[end:]

    # Sectioning inside a section.
    out, i = [], 0
    pattern = re.compile(r'\\(subsection|subsubsection|paragraph|subparagraph)\*?(?![A-Za-z])')
    while True:
        m = pattern.search(t, i)
        if not m:
            out.append(t[i:])
            break
        _, after = read_optional(t, m.end())
        title, after = read_group(t, after)
        if title is None:
            out.append(t[i:m.end()])
            i = m.end()
            continue
        out.append(t[i:m.start()])
        title_md = re.sub(r'\s+', ' ', convert_inline(title, ctx)).strip()
        if m.group(1) == 'subsection':
            out.append(stash.put(f'### {title_md}', block=True))
        elif m.group(1) == 'subsubsection':
            out.append(stash.put(f'#### {title_md}', block=True))
        else:                                        # \paragraph: a run-in bold lead
            out.append('\n\n' + f'**{title_md.rstrip(".")}.** ')
        i = after
    t = ''.join(out)

    t = convert_inline(t, ctx)

    # Paragraphs: blank lines separate them; lines inside one are joined.
    blocks = []
    for chunk in re.split(r'\n\s*\n', t):
        chunk = chunk.strip()
        if not chunk:
            continue
        pieces = re.split(r'(\x00\d+\x00)', chunk)
        para = []
        for piece in pieces:
            if re.fullmatch(r'\x00\d+\x00', piece) and _is_block(stash, piece):
                if para and ' '.join(para).strip():
                    blocks.append(re.sub(r'\s+', ' ', ' '.join(para)).strip())
                para = []
                blocks.append(piece)
            else:
                para.append(piece)
        if para and ' '.join(para).strip():
            blocks.append(re.sub(r'\s+', ' ', ' '.join(para)).strip())
    text = '\n\n'.join(stash.restore(b) for b in blocks)
    text = re.sub(r'[ \t]+([.,;:!?])', r'\1', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def _is_block(stash, token):
    item = stash.items[int(token.strip('\x00'))]
    return item.startswith(('$$', '[[', '|', '- ', '### ', '#### ', '`', '**Table:**')) or bool(
        re.match(r'^\s*(?:\d+\.|-)\s', item))


# ---------------------------------------------------------------------------
# Document structure
# ---------------------------------------------------------------------------

def _norm(s):
    return re.sub(r'\s+', ' ', strip_comments(s or '')).strip()


def _norm_heading(s):
    return re.sub(r'[^a-z0-9]+', ' ', (s or '').lower()).strip()


_HEADING_KEYS = {}
for _s in SECTIONS:
    _HEADING_KEYS[_norm_heading(_s.heading)] = _s.key
    _HEADING_KEYS[_norm_heading(_s.key.replace('_', ' '))] = _s.key
_HEADING_KEYS.update({'conclusions': 'conclusion', 'conclusion and future work': 'conclusion',
                      'literature review': 'related_work', 'background and related work': 'related_work',
                      'proposed method': 'methodology', 'proposed methodology': 'methodology',
                      'method': 'methodology', 'methods': 'methodology', 'results': 'results_and_discussion',
                      'experiments': 'experimental_setup', 'experimental results': 'results_and_discussion',
                      'limitations': 'limitations_and_future_scope', 'future work': 'limitations_and_future_scope',
                      'system design': 'system_architecture', 'architecture': 'system_architecture',
                      'problem statement': 'problem_formulation', 'problem definition': 'problem_formulation'})


def section_key_for(heading):
    h = _norm_heading(re.sub(r'\\[A-Za-z]+|[{}]', ' ', heading or ''))
    if h in _HEADING_KEYS:
        return _HEADING_KEYS[h]
    close = difflib.get_close_matches(h, list(_HEADING_KEYS), n=1, cutoff=0.82)
    if close:
        return _HEADING_KEYS[close[0]]
    hits = {key for stem, key in _HEADING_STEMS if stem in h}
    return hits.pop() if len(hits) == 1 else None


_HEADING_STEMS = (('introduc', 'introduction'), ('related', 'related_work'), ('literature', 'related_work'),
                  ('prior work', 'related_work'), ('problem', 'problem_formulation'), ('method', 'methodology'),
                  ('approach', 'methodology'), ('experiment', 'experimental_setup'), ('setup', 'experimental_setup'),
                  ('architect', 'system_architecture'), ('implementation', 'system_architecture'),
                  ('result', 'results_and_discussion'), ('discussion', 'results_and_discussion'),
                  ('evaluation', 'results_and_discussion'), ('limitation', 'limitations_and_future_scope'),
                  ('future', 'limitations_and_future_scope'), ('conclu', 'conclusion'), ('summary', 'conclusion'))


@dataclass
class Document:
    mode: str = None
    title: str = None
    title_line: int = 1
    authors: str = None                 # IEEE \author{...}, or Springer \author + \institute
    authors_line: int = 1
    institute: str = None
    abstract: str = None
    abstract_line: int = 1
    keywords: str = None
    keywords_line: int = 1
    sections: list = field(default_factory=list)       # [(heading, body, line)]
    bibliography: list = None                          # [(key, text, line)]
    bib_line: int = 1
    preamble_text: str = ''


def parse_document(src, diags):
    """Split the source into its parts (no conversion yet)."""
    doc = Document()
    text = strip_comments(src.replace('\r\n', '\n'))
    text = expand_macros(text, diags)
    cls = re.search(r'\\documentclass(?:\[[^\]]*\])?\{([^}]*)\}', text)
    if cls:
        name = cls.group(1).strip().lower()
        doc.mode = 'SPRINGER' if name in ('llncs', 'svjour3', 'svmult') else 'IEEE' if name.startswith('ieee') else None
        if doc.mode is None:
            diags.append(Diagnostic(_line_at(text, cls.start()),
                                    f'\\documentclass{{{cls.group(1)}}} is not one Kraper typesets; the paper keeps its '
                                    'current format.'))
    begin = re.search(r'\\begin\{document\}', text)
    end = re.search(r'\\end\{document\}', text)
    start = begin.end() if begin else 0
    stop = end.start() if end else len(text)
    pre = text[:begin.start()] if begin else ''
    doc.preamble_text = pre
    body = text[start:stop]

    def offset_line(i):
        return _line_at(text, start + i)

    # Title / authors may sit in the preamble or the body.
    for scope, base in ((body, start), (pre, 0)):
        i = find_command(scope, 'title')
        if doc.title is None and i >= 0:
            _, after = read_optional(scope, i + 6)
            doc.title, _ = read_group(scope, after)
            doc.title_line = _line_at(text, base + i)
        i = find_command(scope, 'author')
        if doc.authors is None and i >= 0:
            _, after = read_optional(scope, i + 7)
            doc.authors, _ = read_group(scope, after)
            doc.authors_line = _line_at(text, base + i)
        i = find_command(scope, 'institute')
        if doc.institute is None and i >= 0:
            doc.institute, _ = read_group(scope, i + 10)

    env = find_env(body, ('abstract',))
    if env:
        inner = env[4]
        k = find_command(inner, 'keywords')
        if k >= 0:                                   # llncs: \keywords{...} inside the abstract
            kw, after = read_group(inner, k + 9)
            doc.keywords = kw
            doc.keywords_line = offset_line(env[0])
            inner = inner[:k] + inner[after:]
        doc.abstract = inner
        doc.abstract_line = offset_line(env[0])
    env_kw = find_env(body, ('IEEEkeywords', 'keywords'))
    if env_kw:
        doc.keywords = env_kw[4]
        doc.keywords_line = offset_line(env_kw[0])
    elif doc.keywords is None:
        k = find_command(body, 'keywords')
        if k >= 0:
            doc.keywords, _ = read_group(body, k + 9)
            doc.keywords_line = offset_line(k)

    bib = find_env(body, ('thebibliography',))
    bib_start = bib[0] if bib else len(body)
    if bib:
        doc.bib_line = offset_line(bib[0])
        doc.bibliography = []
        inner = bib[4]
        marks = [m for m in re.finditer(r'\\bibitem(?![A-Za-z])', inner)]
        for n, m in enumerate(marks):
            _, after = read_optional(inner, m.end())
            key, after = read_group(inner, after)
            stop_at = marks[n + 1].start() if n + 1 < len(marks) else len(inner)
            doc.bibliography.append(((key or '').strip(), inner[after:stop_at].strip(),
                                     offset_line(bib[0] + m.start())))
    elif re.search(r'\\bibliography\{', body):
        diags.append(Diagnostic(offset_line(body.index('\\bibliography{')),
                                'A .bib file cannot be read here: write the references as \\bibitem entries in a '
                                'thebibliography environment.'))

    sec = list(re.finditer(r'\\section\*?(?![A-Za-z])', body[:bib_start]))
    for n, m in enumerate(sec):
        _, after = read_optional(body, m.end())
        heading, after = read_group(body, after)
        stop_at = sec[n + 1].start() if n + 1 < len(sec) else bib_start
        doc.sections.append((heading or '', body[after:stop_at], offset_line(m.start())))
    # Anything between \maketitle (or the front matter) and the first \section.
    first = sec[0].start() if sec else bib_start
    lead = body[:first]
    for cut in (env, env_kw):
        if cut:
            lead = lead.replace(body[cut[0]:cut[1]], ' ')
    lead = re.sub(r'\\(title|author|institute|titlerunning|authorrunning|date|thanks)\s*(\[[^\]]*\])?\s*', '\\\\drop ',
                  lead)
    lead_text = re.sub(r'\\drop\s*\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}', ' ', lead)
    lead_text = re.sub(r'\\(maketitle|IEEEpeerreviewmaketitle|IEEEoverridecommandlockouts)\b', ' ', lead_text)
    if re.sub(r'\\[A-Za-z]+\*?|[{}\s]', '', lead_text):
        diags.append(Diagnostic(offset_line(0), 'Text before the first \\section (other than the title, authors, '
                                                 'abstract and keywords) is not part of any section and was left out.'))
    return doc


# ---------------------------------------------------------------------------
# Front matter
# ---------------------------------------------------------------------------

def plain(tex, ctx):
    """LaTeX -> plain text (titles, names, keywords)."""
    md = convert_inline(re.sub(r'\\\\', ' ', tex or ''), ctx)
    md = re.sub(r'\x00\d+\x00', '', md)
    md = re.sub(r'\*\*|(?<!\w)\*|\*(?!\w)|`', '', md)
    return re.sub(r'\s+', ' ', md).strip()


def parse_ieee_authors(tex, ctx):
    authors = []
    for block in re.split(r'\\and(?![A-Za-z])', tex or ''):
        name = command_arg(block, 'IEEEauthorblockN')
        if name is None:
            name = re.sub(r'\\IEEEauthorblockA.*', '', block, flags=re.S)
        affil = command_arg(block, 'IEEEauthorblockA') or ''
        email = ''
        lines = []
        for line in split_top(affil, '\\\\'):
            mail = re.search(r'\\(?:texttt|email|url)\{([^{}]+)\}', line) or re.search(r'[\w.+-]+@[\w-]+\.[\w.]+', line)
            if mail:
                email = (mail.group(1) if mail.re.groups else mail.group(0)).replace('\\_', '_').strip()
                rest = plain(line.replace(mail.group(0), ''), ctx).strip(' ,;')
                if rest:
                    lines.append(rest)
                continue
            if plain(line, ctx):
                lines.append(plain(line, ctx))
        name = plain(name, ctx)
        if not name:
            continue
        a = {'name': name, 'email': email, 'department': '', 'institution': ''}
        if len(lines) >= 3:
            a['department'], a['institution'] = lines[0], ', '.join(lines[1:])
        elif len(lines) == 2:
            a['department'], a['institution'] = lines
        elif lines:
            a['institution'] = lines[0]
        authors.append(a)
    return authors


def parse_springer_authors(tex, institute, ctx):
    names = []
    for part in re.split(r'\\and(?![A-Za-z])', tex or ''):
        inst = re.search(r'\\inst\{([^}]*)\}', part)
        numbers = [int(x) for x in re.findall(r'\d+', inst.group(1))] if inst else []
        name = plain(re.sub(r'\\inst\{[^}]*\}|\\orcidID\{[^}]*\}', '', part), ctx)
        if name:
            names.append((name, numbers[0] if numbers else 1))
    insts = []
    for block in re.split(r'\\and(?![A-Za-z])', institute or ''):
        mails = [m.replace('\\_', '_') for m in re.findall(r'\\email\{([^{}]+)\}', block)]
        affil = plain(re.sub(r'\\email\{[^{}]*\}|\\url\{[^{}]*\}', '', block), ctx).strip(' ,;')
        insts.append((affil, mails))
    authors = []
    used = {}
    for name, k in names:
        affil, mails = insts[k - 1] if 0 < k <= len(insts) else ('', [])
        n = used.get(k, 0)
        used[k] = n + 1
        parts = [p.strip() for p in affil.split(',')] if affil else []
        a = {'name': name, 'email': mails[n] if n < len(mails) else '', 'department': '', 'institution': ''}
        if len(parts) >= 3:
            a['department'], a['institution'] = parts[0], ', '.join(parts[1:])
        elif len(parts) == 2:
            a['department'], a['institution'] = parts
        elif parts:
            a['institution'] = parts[0]
        authors.append(a)
    return authors


def keywords_text(tex, ctx):
    parts = re.split(r'\\and(?![A-Za-z])|[,;]', tex or '')
    return ', '.join(p for p in (plain(x, ctx) for x in parts) if p)


# ---------------------------------------------------------------------------
# Citations in stored text
# ---------------------------------------------------------------------------

_CITE_MARK = re.compile(r'\[(\d{1,3}(?:\s*(?:[,–—-])\s*\d{1,3})*)\]')


def renumber_citations(text, mapping):
    """Rewrite [n] markers through mapping (old -> new; a missing number is dropped)."""
    def rep(m):
        numbers = []
        for part in re.split(r'\s*,\s*', m.group(1)):
            r = re.split(r'\s*[–—-]\s*', part)
            if len(r) == 2 and r[0].isdigit() and r[1].isdigit() and int(r[0]) < int(r[1]) <= int(r[0]) + 50:
                numbers += list(range(int(r[0]), int(r[1]) + 1))
            elif part.strip().isdigit():
                numbers.append(int(part))
        new = []
        for n in numbers:
            if mapping.get(n) and mapping[n] not in new:
                new.append(mapping[n])
        return ', '.join(f'[{n}]' for n in new)
    out = _CITE_MARK.sub(rep, text or '')
    return re.sub(r'\s+([.,;:])', r'\1', re.sub(r'[ \t]{2,}', ' ', out))


# ---------------------------------------------------------------------------
# The whole import
# ---------------------------------------------------------------------------

_REF_COLUMNS = ('position', 'raw_citation', 'title', 'authors', 'venue', 'year', 'doi', 'url', 'source',
                'is_verified', 'verified_at', 'verification_note')


def _env_inner(fragment, names):
    env = find_env(fragment or '', names)
    return env[4] if env else None


def _body_of(fragment):
    """A rendered section fragment without its \\section line."""
    m = re.match(r'\s*\\section\*?\{', fragment or '')
    if not m:
        return fragment or ''
    end = match_brace(fragment, m.end() - 1)
    return fragment[end + 1:]


def _same(a, b):
    return _norm(a) == _norm(b)


def _mask_floats(body):
    """The body with each figure/table environment reduced to its label, so caption edits do not mark the text."""
    t = body or ''
    while True:
        env = find_env(t, _FLOAT_ENVS)
        if not env:
            return t
        label = re.search(r'\\label\{([^{}]+)\}', env[4])
        mark = f' [[float {label.group(1)}]] ' if label else f' [[float {_norm(env[4])}]] '
        t = t[:env[0]] + mark + t[env[1]:]


def _collect_floats(body, ctx):
    """Caption and cell edits of the figures and tables in an otherwise unchanged section."""
    t = body or ''
    while True:
        env = find_env(t, _FLOAT_ENVS)
        if not env:
            return
        _float(env[2], env[4], ctx, _Stash())
        t = t[env[1]:]


def import_latex(bundle, figure_items, src, current_mode):
    """
    The changes an edited LaTeX source makes to a stored paper.

    bundle: db.load_paper_bundle(); figure_items: Model III items (generation
    metadata figures.items). Raises LatexError when the source has errors.
    Returns a dict: mode, title, authors, sections {key: text}, references
    (rows) or None, figures (updated items) or None, changed (labels for the
    user), diagnostics (list of dicts).
    """
    from core import formatting                       # late: formatting imports the typesetter
    from core.formatting.latex import cite_key

    diags = check(src)
    if any(d.severity == 'error' for d in diags):
        raise LatexError(diags)
    doc = parse_document(src, diags)
    mode = doc.mode or current_mode
    template = formatting.get_template(mode)
    items = [dict(it) for it in (figure_items or [])]
    pb = formatting.PaperBundle(paper=bundle['paper'], authors=bundle['authors'], sections=bundle['sections'],
                                references=bundle['references'], assets=bundle.get('assets') or [], figures=items)
    base = template.render(pb)
    changed = []
    out = {'mode': mode, 'title': None, 'authors': None, 'sections': {}, 'references': None, 'figures': None}
    if mode != current_mode:
        changed.append(f'format: {mode}')

    # -- bibliography first: it decides the citation numbers.
    refs = sorted(bundle['references'] or [], key=lambda r: r.get('position') or 0)
    cite_map = {cite_key(r['position']): r['position'] for r in refs}
    renumber = None
    if doc.bibliography is not None:
        old_by_key = {cite_key(r['position']): r for r in refs}
        rows, new_map, edited = [], {}, False
        for key, text, line in doc.bibliography:
            if not key:
                diags.append(Diagnostic(line, 'A \\bibitem has no {key}; it was left out.'))
                continue
            if key in new_map:
                diags.append(Diagnostic(line, f'\\bibitem{{{key}}} appears twice; the second one was left out.'))
                continue
            position = len(rows) + 1
            old = old_by_key.get(key)
            if old and _same(f'\\bibitem{{{key}}} {text}', template.bibitem(old)):
                row = {k: old.get(k) for k in _REF_COLUMNS}
                row['position'] = position
                row['raw_citation'] = re.sub(r'^\s*\[\d+\]', f'[{position}]', row.get('raw_citation') or '')
            else:
                edited = True
                ctx = Context(cite_map={}, float_ids={}, diags=diags, line=line)
                citation = re.sub(r'\s+', ' ', plain(text, ctx)).strip()
                if not citation:
                    diags.append(Diagnostic(line, f'\\bibitem{{{key}}} is empty; it was left out.'))
                    continue
                doi = (old or {}).get('doi') or ''
                if not doi or doi.lower() not in citation.lower():
                    m = re.search(r'\b(10\.\d{4,9}/[^\s,;]+[^\s,;.])', citation)
                    doi = m.group(1) if m else ''
                url = ''
                m = re.search(r'https?://\S+[^\s.,;)]', citation)
                if m and not doi:
                    url = m.group(0)
                row = {'position': position, 'raw_citation': f'[{position}] {citation}', 'title': '', 'authors': '',
                       'venue': '', 'year': None, 'doi': doi, 'url': url, 'source': 'manual', 'is_verified': False,
                       'verified_at': None, 'verification_note': 'edited in the LaTeX editor'}
            rows.append(row)
            new_map[key] = position
        identical = not edited and list(new_map) == [cite_key(r['position']) for r in refs]
        if not identical:
            out['references'] = rows
            renumber = {r['position']: new_map.get(cite_key(r['position'])) for r in refs}
            changed.append('references')
        cite_map = new_map
    elif refs:
        diags.append(Diagnostic(1, 'The source has no thebibliography environment: the reference list was kept.'))

    # -- title and authors.
    if doc.title is not None and not _same(doc.title, template.title(pb)):
        ctx = Context(cite_map=cite_map, float_ids={}, diags=diags, line=doc.title_line)
        title = plain(doc.title, ctx)
        if title:
            out['title'] = title
            changed.append('title')
    if doc.authors is not None:
        if mode == 'SPRINGER':
            front = template.front_matter(bundle['authors'])
            same = _same(doc.authors, command_arg(front, 'author') or '') and _same(
                doc.institute or '', command_arg(front, 'institute') or '')
        else:
            same = _same(doc.authors, command_arg(template.author_block(bundle['authors']), 'author') or '')
        if not same:
            ctx = Context(cite_map=cite_map, float_ids={}, diags=diags, line=doc.authors_line)
            authors = (parse_springer_authors(doc.authors, doc.institute, ctx) if mode == 'SPRINGER'
                       else parse_ieee_authors(doc.authors, ctx))
            old = {a['name']: a for a in bundle['authors'] or []}
            for a in authors:                                   # keep what LaTeX does not show
                prev = old.get(a['name']) or {}
                a['orcid'] = prev.get('orcid')
                a['is_corresponding'] = prev.get('is_corresponding', False)
            out['authors'] = authors
            changed.append('authors')

    float_ids = {it['id']: it['kind'] for it in items}
    float_updates = {}

    # -- abstract and keywords.
    stored = {s['section_key']: s for s in bundle['sections']}
    if doc.abstract is not None:
        base_abs = _env_inner(base.sections.get('abstract', ''), ('abstract',)) or ''
        k = find_command(base_abs, 'keywords')
        if k >= 0:
            _, after = read_group(base_abs, k + 9)
            base_abs = base_abs[:k] + base_abs[after:]
        if not _same(doc.abstract, base_abs):
            ctx = Context(cite_map=cite_map, float_ids=float_ids, diags=diags, line=doc.abstract_line)
            out['sections']['abstract'] = convert_body(doc.abstract, ctx)
            changed.append('Abstract')
    if doc.keywords is not None:
        if mode == 'SPRINGER':
            base_abs = _env_inner(base.sections.get('abstract', ''), ('abstract',)) or ''
            base_kw = command_arg(base_abs, 'keywords') or ''
        else:
            base_kw = _env_inner(base.sections.get('keywords', ''), ('IEEEkeywords',)) or ''
        ctx = Context(cite_map=cite_map, float_ids={}, diags=diags, line=doc.keywords_line)
        if not _same(keywords_text(doc.keywords, ctx), keywords_text(base_kw, ctx)):
            out['sections']['keywords'] = keywords_text(doc.keywords, ctx)
            changed.append('Keywords')

    # -- body sections.
    seen, order, prev = {}, [], None
    for heading, body, line in doc.sections:
        key = section_key_for(heading)
        if key in ('abstract', 'keywords', 'references'):
            diags.append(Diagnostic(line, f'\\section{{{heading}}} is set from its own environment; this section '
                                          'was left out.'))
            continue
        if key is None or key in seen:
            target = prev
            why = 'is not one of the paper\'s sections' if key is None else 'repeats an earlier section'
            if target is None:
                diags.append(Diagnostic(line, f'\\section{{{heading}}} {why}; it was left out.'))
                continue
            diags.append(Diagnostic(line, f'\\section{{{heading}}} {why}: it was kept as a subsection of '
                                          f'{SECTIONS_BY_KEY[target].heading}.'))
            seen[target][1] += f'\n\n\\subsection{{{heading}}}\n{body}'
            continue
        if _norm_heading(heading) != _norm_heading(SECTIONS_BY_KEY[key].heading):
            diags.append(Diagnostic(line, f'Section titles are fixed: "{SECTIONS_BY_KEY[key].heading}" is kept '
                                          f'for \\section{{{heading}}}.'))
        seen[key] = [heading, body, line]
        order.append(key)
        prev = key
    for key in order:
        heading, body, line = seen[key]
        ctx = Context(cite_map=cite_map, float_ids=float_ids, diags=diags, line=line)
        if key in base.sections and _same(_mask_floats(body), _mask_floats(_body_of(base.sections[key]))):
            _collect_floats(body, ctx)
            float_updates.update(ctx.float_updates)
            continue
        text = convert_body(body, ctx)
        float_updates.update(ctx.float_updates)
        if key not in stored:
            diags.append(Diagnostic(line, f'{SECTIONS_BY_KEY[key].heading} is not part of this paper yet; '
                                          'generate it first.'))
            continue
        out['sections'][key] = text
        changed.append(SECTIONS_BY_KEY[key].heading)
    for s in bundle['sections']:
        k = s['section_key']
        if k in SECTIONS_BY_KEY and k not in ('abstract', 'keywords', 'references') and k not in seen \
                and (s.get('content') or '').strip() and k in base.sections:
            diags.append(Diagnostic(1, f'{SECTIONS_BY_KEY[k].heading} is not in the source; it was kept as it was '
                                       '(empty its \\section to clear it).'))

    # -- citations renumbered in the sections that were not edited.
    if renumber and any(old != new for old, new in renumber.items()):
        for s in bundle['sections']:
            k = s['section_key']
            if k in out['sections'] or not (s.get('content') or '').strip():
                continue
            new = renumber_citations(s['content'], renumber)
            if new != s['content']:
                out['sections'][k] = new

    # -- figures and tables.
    by_id = {it['id']: it for it in items}
    touched = False
    for fid, update in float_updates.items():
        it = by_id.get(fid)
        if not it:
            continue
        if 'caption' in update and _norm(update['caption']) != _norm((it.get('caption') or '').strip().rstrip('.')):
            it['caption'] = update['caption']
            touched = True
            changed.append(f'caption of {fid}')
        if it.get('kind') == 'table' and update.get('columns') and it.get('table'):
            table = dict(it['table'])
            cols, rows = update['columns'], update['rows']
            if [c.strip() for c in cols] != [str(c).strip() for c in table.get('columns') or []] or \
                    [[c.strip() for c in r] for r in rows] != [[str(c).strip() for c in r] for r in table.get('rows') or []]:
                width = len(cols)
                table['columns'] = cols
                table['rows'] = [(r + [''] * width)[:width] for r in rows]
                if table.get('align') and len(table['align']) != width:
                    table['align'] = (table['align'] + ['left'] * width)[:width]
                it['table'] = table
                touched = True
                changed.append(f'table {fid}')
    if touched:
        out['figures'] = items

    # A section whose converted text is what is stored already (an earlier edit saved again) is not written.
    for key in list(out['sections']):
        if key in stored and (stored[key].get('content') or '').strip() == out['sections'][key].strip():
            del out['sections'][key]
            changed = [c for c in changed if c != SECTIONS_BY_KEY[key].heading]

    out['changed'] = list(dict.fromkeys(changed))
    out['diagnostics'] = [d.as_dict() for d in diags]
    return out
