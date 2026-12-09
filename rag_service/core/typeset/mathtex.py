"""
A small TeX math typesetter for the base-14 PDF fonts.

The generator writes equations in LaTeX ($...$ inline, $$...$$ display). The
PDF has no TeX engine, so this module parses the subset research papers use
and lays it out the way TeX would, closely enough for print:

  fractions, binomials, sub/superscripts (also stacked), square/nth roots,
  big operators with limits (sum, prod, int, lim, max, argmin ...), \\left/\\right
  delimiters, accents (hat, bar, tilde, vec, dot), text/mathrm/mathbf/
  operatorname, Greek, the usual relations/binary operators/arrows, spacing.

Glyphs: letters in Times-Italic, digits and operators in Times-Roman, Greek
and math symbols from the Symbol font. TeX's spacing classes (ord, op, bin,
rel, open, close, punct) decide the gaps between atoms.

display_box(tex, size) -> Box     for a display equation (draw with draw_box)
inline_markup(tex, size) -> str   reportlab paragraph markup for inline math
Unknown commands raise MathError so the caller can fall back to plain text.
"""

import re
from dataclasses import dataclass, field

from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.rl_codecs import RL_Codecs

RL_Codecs.register()

ROMAN, ITALIC, BOLD, BOLDITALIC, SYMBOL = 'Times-Roman', 'Times-Italic', 'Times-Bold', 'Times-BoldItalic', 'Symbol'


class MathError(ValueError):
    pass


GREEK = {
    'alpha': 'α', 'beta': 'β', 'gamma': 'γ', 'delta': 'δ', 'epsilon': 'ε', 'varepsilon': 'ε', 'zeta': 'ζ',
    'eta': 'η', 'theta': 'θ', 'vartheta': 'ϑ', 'iota': 'ι', 'kappa': 'κ', 'lambda': 'λ', 'mu': 'μ',
    'nu': 'ν', 'xi': 'ξ', 'pi': 'π', 'varpi': 'ϖ', 'rho': 'ρ', 'varrho': 'ρ', 'sigma': 'σ',
    'varsigma': 'ς', 'tau': 'τ', 'upsilon': 'υ', 'phi': 'φ', 'varphi': 'ϕ', 'chi': 'χ', 'psi': 'ψ',
    'omega': 'ω', 'Gamma': 'Γ', 'Delta': 'Δ', 'Theta': 'Θ', 'Lambda': 'Λ', 'Xi': 'Ξ', 'Pi': 'Π',
    'Sigma': 'Σ', 'Upsilon': 'ϒ', 'Phi': 'Φ', 'Psi': 'Ψ', 'Omega': 'Ω',
}
# (glyph, class)
SYMBOLS = {
    'cdot': ('⋅', 'bin'), 'times': ('×', 'bin'), 'div': ('÷', 'bin'), 'pm': ('±', 'bin'), 'mp': ('±', 'bin'),
    'ast': ('∗', 'bin'), 'star': ('∗', 'bin'), 'circ': ('°', 'bin'), 'bullet': ('•', 'bin'),
    'oplus': ('⊕', 'bin'), 'otimes': ('⊗', 'bin'), 'cup': ('∪', 'bin'), 'cap': ('∩', 'bin'),
    'setminus': ('\\', 'bin'), 'wedge': ('∧', 'bin'), 'land': ('∧', 'bin'), 'vee': ('∨', 'bin'),
    'lor': ('∨', 'bin'),
    'leq': ('≤', 'rel'), 'le': ('≤', 'rel'), 'geq': ('≥', 'rel'), 'ge': ('≥', 'rel'), 'neq': ('≠', 'rel'),
    'ne': ('≠', 'rel'), 'approx': ('≈', 'rel'), 'equiv': ('≡', 'rel'), 'sim': ('∼', 'rel'), 'simeq': ('≅', 'rel'),
    'cong': ('≅', 'rel'), 'propto': ('∝', 'rel'), 'll': ('«', 'rel'), 'gg': ('»', 'rel'), 'in': ('∈', 'rel'),
    'notin': ('∉', 'rel'), 'ni': ('∋', 'rel'), 'subset': ('⊂', 'rel'), 'subseteq': ('⊆', 'rel'),
    'supset': ('⊃', 'rel'), 'supseteq': ('⊇', 'rel'), 'to': ('→', 'rel'), 'rightarrow': ('→', 'rel'),
    'leftarrow': ('←', 'rel'), 'gets': ('←', 'rel'), 'Rightarrow': ('⇒', 'rel'), 'Leftarrow': ('⇐', 'rel'),
    'leftrightarrow': ('↔', 'rel'), 'Leftrightarrow': ('⇔', 'rel'), 'iff': ('⇔', 'rel'), 'implies': ('⇒', 'rel'),
    'mapsto': ('→', 'rel'), 'uparrow': ('↑', 'rel'), 'downarrow': ('↓', 'rel'), 'perp': ('⊥', 'rel'),
    'mid': ('|', 'rel'), 'parallel': ('||', 'rel'),
    'infty': ('∞', 'ord'), 'partial': ('∂', 'ord'), 'nabla': ('∇', 'ord'), 'forall': ('∀', 'ord'),
    'exists': ('∃', 'ord'), 'emptyset': ('∅', 'ord'), 'varnothing': ('∅', 'ord'), 'neg': ('¬', 'ord'),
    'prime': ('′', 'ord'), 'ell': ('l', 'ord'), 'hbar': ('h', 'ord'), 'aleph': ('ℵ', 'ord'), 'top': ('T', 'ord'),
    'Re': ('ℜ', 'ord'), 'Im': ('ℑ', 'ord'), 'ldots': ('…', 'ord'), 'dots': ('…', 'ord'), 'cdots': ('⋅⋅⋅', 'ord'),
    'vdots': ('⋮', 'ord'), 'ddots': ('…', 'ord'), 'angle': ('∠', 'ord'),
    'langle': ('〈', 'open'), 'rangle': ('〉', 'close'), 'lceil': ('[', 'open'), 'rceil': (']', 'close'),
    'lfloor': ('[', 'open'), 'rfloor': (']', 'close'), 'lvert': ('|', 'open'), 'rvert': ('|', 'close'),
    'lVert': ('||', 'open'), 'rVert': ('||', 'close'), 'vert': ('|', 'ord'), 'Vert': ('||', 'ord'),
    '{': ('{', 'open'), '}': ('}', 'close'), '|': ('||', 'ord'), '%': ('%', 'ord'), '$': ('$', 'ord'),
    '#': ('#', 'ord'), '&': ('&', 'ord'), '_': ('_', 'ord'),
}
BIG_OPS = {'sum': '∑', 'prod': '∏', 'int': '∫', 'oint': '∫', 'bigcup': '∪', 'bigcap': '∩', 'coprod': '∐'}
FUNCTIONS = {'log', 'ln', 'exp', 'sin', 'cos', 'tan', 'sinh', 'cosh', 'tanh', 'arg', 'det', 'dim', 'ker',
             'Pr', 'deg', 'gcd', 'sec', 'csc', 'cot', 'arcsin', 'arccos', 'arctan', 'sgn', 'softmax', 'tr'}
LIMIT_FUNCS = {'lim', 'limsup', 'liminf', 'max', 'min', 'sup', 'inf', 'argmax', 'argmin'}
SPACES = {',': 0.167, ':': 0.222, '>': 0.222, ';': 0.278, '!': -0.167, ' ': 0.25, 'quad': 1.0, 'qquad': 2.0,
          'enspace': 0.5, 'thinspace': 0.167}
ACCENTS = {'hat', 'widehat', 'bar', 'overline', 'tilde', 'widetilde', 'vec', 'dot', 'ddot', 'underline',
           'check', 'breve'}
STYLE_CMDS = {'mathrm': ROMAN, 'textrm': ROMAN, 'text': ROMAN, 'mathbf': BOLD, 'textbf': BOLD,
              'mathit': ITALIC, 'textit': ITALIC, 'boldsymbol': BOLDITALIC, 'bm': BOLDITALIC,
              'mathcal': ITALIC, 'mathbb': BOLD, 'mathsf': ROMAN, 'mathtt': 'Courier', 'texttt': 'Courier',
              'operatorname': ROMAN}
IGNORED = {'displaystyle', 'textstyle', 'scriptstyle', 'limits', 'nolimits', 'big', 'Big', 'bigg', 'Bigg',
           'bigl', 'bigr', 'Bigl', 'Bigr', 'biggl', 'biggr', 'mathop', 'nonumber', 'notag', 'label'}
SIMPLE_CHARS = {'-': ('−', 'bin'), '+': ('+', 'bin'), '=': ('=', 'rel'), '<': ('<', 'rel'), '>': ('>', 'rel'),
                ',': (',', 'punct'), ';': (';', 'punct'), ':': (':', 'rel'), '(': ('(', 'open'), ')': (')', 'close'),
                '[': ('[', 'open'), ']': (']', 'close'), '|': ('|', 'ord'), '/': ('/', 'ord'), '!': ('!', 'close'),
                '*': ('∗', 'bin'), "'": ('′', 'ord'), '.': ('.', 'ord'), '?': ('?', 'close')}


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

_TOKEN = re.compile(r'\\([A-Za-z]+)\*?|\\(.)|(\s+)|(.)', re.S)


def tokenize(tex):
    out = []
    for m in _TOKEN.finditer(tex):
        if m.group(1):
            out.append(('cmd', m.group(1)))
        elif m.group(2) is not None:
            out.append(('cmd', m.group(2)))
        elif m.group(3):
            out.append(('space', ' '))
        else:
            out.append(('char', m.group(4)))
    return out


@dataclass
class Node:
    kind: str                         # sym | text | group | frac | sqrt | scripts | bigop | accent | delim | space
    value: object = None
    cls: str = 'ord'
    font: str = None
    children: list = field(default_factory=list)
    sup: object = None
    sub: object = None
    extra: object = None


class Parser:
    def __init__(self, tex, font=None):
        self.toks = tokenize(tex)
        self.i = 0
        self.font = font

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def skip_space(self):
        while self.peek() and self.peek()[0] == 'space':
            self.i += 1

    def parse(self, stop=None):
        items = []
        while True:
            tok = self.peek()
            if tok is None:
                if stop:
                    raise MathError(f'missing {stop}')
                break
            if tok == ('char', '}') and stop == '}':
                self.i += 1
                break
            if stop == 'right' and tok == ('cmd', 'right'):
                break
            if tok[0] == 'space':
                self.i += 1
                continue
            if tok in (('char', '^'), ('char', '_')):
                self.i += 1
                arg = self.argument()
                base = items.pop() if items and items[-1].kind != 'space' else Node('sym', '', 'ord')
                if base.kind != 'scripts':
                    base = Node('scripts', children=[base])
                if tok[1] == '^':
                    if base.sup is not None:
                        raise MathError('double superscript')
                    base.sup = arg
                else:
                    if base.sub is not None:
                        raise MathError('double subscript')
                    base.sub = arg
                items.append(base)
                continue
            if tok == ('char', '&') or tok == ('cmd', '\\'):
                self.i += 1
                items.append(Node('space', 1.0))
                continue
            items.append(self.atom())
        return Node('group', children=items)

    def argument(self):
        self.skip_space()
        tok = self.peek()
        if tok is None:
            raise MathError('missing argument')
        if tok == ('char', '{'):
            self.i += 1
            return self.parse('}')
        return self.atom()

    def optional(self):
        self.skip_space()
        if self.peek() == ('char', '['):
            self.i += 1
            items = []
            while self.peek() and self.peek() != ('char', ']'):
                items.append(self.atom())
            self.i += 1
            return Node('group', children=items)
        return None

    def raw_group(self):
        """{text} as a raw string (for \\text, \\operatorname)."""
        self.skip_space()
        if self.peek() != ('char', '{'):
            tok = self.take()
            return tok[1] if tok else ''
        self.i += 1
        depth, out = 1, ''
        while self.peek():
            kind, val = self.take()
            if (kind, val) == ('char', '{'):
                depth += 1
            elif (kind, val) == ('char', '}'):
                depth -= 1
                if depth == 0:
                    return out
            out += ('\\' + val + ' ' if kind == 'cmd' and len(val) > 1 else val)
        raise MathError('unclosed group')

    def atom(self):
        kind, val = self.take()
        if kind == 'char':
            if val == '{':
                return self.parse('}')
            if val == '}':
                raise MathError('unbalanced }')
            if val in SIMPLE_CHARS:
                glyph, cls = SIMPLE_CHARS[val]
                return Node('sym', glyph, cls, ROMAN)
            if val.isdigit():
                return Node('sym', val, 'ord', self.font or ROMAN)
            if val.isalpha():
                return Node('sym', val, 'ord', self.font or ITALIC)
            if val == '~':
                return Node('space', 0.33)
            return Node('sym', val, 'ord', ROMAN)
        # commands
        if val in SPACES:
            return Node('space', SPACES[val])
        if val in GREEK:
            return Node('sym', GREEK[val], 'ord', SYMBOL)
        if val in SYMBOLS:
            glyph, cls = SYMBOLS[val]
            return Node('sym', glyph, cls, ITALIC if val in ('ell', 'hbar') else None)
        if val in BIG_OPS:
            return Node('bigop', BIG_OPS[val], 'op', extra=('int' if val in ('int', 'oint') else 'limits'))
        if val in FUNCTIONS:
            return Node('text', val, 'op', ROMAN)
        if val in LIMIT_FUNCS:
            name = {'argmax': 'arg max', 'argmin': 'arg min', 'limsup': 'lim sup', 'liminf': 'lim inf'}.get(val, val)
            return Node('bigop', name, 'op', extra='textlimits')
        if val in ('frac', 'dfrac', 'tfrac', 'binom', 'choose'):
            num = self.argument()
            den = self.argument()
            return Node('frac', children=[num, den], extra='binom' if val in ('binom', 'choose') else val)
        if val == 'sqrt':
            index = self.optional()
            return Node('sqrt', children=[self.argument()], extra=index)
        if val in ACCENTS:
            return Node('accent', val, children=[self.argument()])
        if val in STYLE_CMDS:
            font = STYLE_CMDS[val]
            if val in ('text', 'textrm', 'textbf', 'textit', 'texttt', 'operatorname'):
                text = self.raw_group()
                text = re.sub(r'\\([%$&#_{}])', r'\1', text)
                return Node('text', text, 'op' if val == 'operatorname' else 'ord', font)
            inner = Parser('', font)
            inner.toks, inner.i = self.toks, self.i
            arg = inner.argument()
            self.i = inner.i
            return arg
        if val == 'left':
            self.skip_space()
            opener = self._delim()
            body = self.parse('right')
            self.take()              # \right
            self.skip_space()
            closer = self._delim()
            return Node('delim', children=[body], extra=(opener, closer))
        if val in IGNORED:
            if val == 'label':
                self.raw_group()
            return Node('space', 0)
        if val == 'right':
            raise MathError('\\right without \\left')
        raise MathError(f'unsupported command \\{val}')

    def _delim(self):
        tok = self.take()
        if tok is None:
            raise MathError('missing delimiter')
        kind, val = tok
        if kind == 'char':
            return '' if val == '.' else val
        if val in SYMBOLS:
            return SYMBOLS[val][0]
        if val in ('{', '}', '|'):
            return {'|': '||'}.get(val, val)
        raise MathError(f'bad delimiter \\{val}')


def parse(tex):
    return Parser(tex).parse()


# ---------------------------------------------------------------------------
# Glyphs and fonts
# ---------------------------------------------------------------------------

def font_for(ch, preferred):
    """A base-14 font that can show `ch`, preferring `preferred`."""
    if preferred in (ROMAN, ITALIC, BOLD, BOLDITALIC, 'Courier') or preferred is None:
        try:
            ch.encode('winansi')
            return preferred or ROMAN
        except UnicodeEncodeError:
            pass
    try:
        ch.encode('symbol')
        return SYMBOL
    except UnicodeEncodeError:
        return preferred or ROMAN


def glyph_runs(text, preferred):
    """[(text, font)] splitting `text` where the font has to change."""
    runs = []
    for ch in text:
        f = font_for(ch, preferred)
        if f == ROMAN and preferred not in (ROMAN, ITALIC, BOLD, BOLDITALIC, 'Courier', None):
            f = preferred
        try:
            ch.encode('symbol' if f == SYMBOL else 'winansi')
        except UnicodeEncodeError:
            ch = '?'
        if runs and runs[-1][1] == f:
            runs[-1] = (runs[-1][0] + ch, f)
        else:
            runs.append((ch, f))
    return runs


def width_of(text, font, size):
    return sum(stringWidth(t, f, size) for t, f in glyph_runs(text, font))


# Rough ink extents (fraction of font size) used for vertical metrics.
ASC, DESC = 0.70, 0.22


# ---------------------------------------------------------------------------
# Boxes
# ---------------------------------------------------------------------------

@dataclass
class Box:
    width: float
    ascent: float
    descent: float
    ops: list = field(default_factory=list)     # ('text', x, y, font, size, s) / ('line', x1, y1, x2, y2, w) / ('poly', pts, w)
    cls: str = 'ord'

    def shifted(self, dx, dy):
        out = []
        for op in self.ops:
            if op[0] == 'text':
                out.append(('text', op[1] + dx, op[2] + dy) + op[3:])
            elif op[0] == 'line':
                out.append(('line', op[1] + dx, op[2] + dy, op[3] + dx, op[4] + dy, op[5]))
            else:
                out.append(('poly', [(x + dx, y + dy) for x, y in op[1]], op[2]))
        return out


def text_box(text, font, size, cls='ord'):
    ops, x = [], 0.0
    for t, f in glyph_runs(text, font):
        ops.append(('text', x, 0.0, f, size, t))
        x += stringWidth(t, f, size)
    # Italic correction: a little room after an italic letter.
    if font in (ITALIC, BOLDITALIC) and text[-1:].isalpha():
        x += size * 0.04
    return Box(x, size * ASC, size * DESC, ops, cls)


def hbox(boxes, size):
    """Concatenate boxes with TeX inter-atom spacing."""
    ops, x, asc, desc = [], 0.0, 0.0, 0.0
    prev = None
    for b in boxes:
        if b is None:
            continue
        if prev is not None:
            x += _space(prev.cls, b.cls, size)
        ops += b.shifted(x, 0)
        x += b.width
        asc, desc = max(asc, b.ascent), max(desc, b.descent)
        prev = b
    return Box(x, asc or size * ASC, desc or size * DESC, ops)


def _space(left, right, size):
    if left == 'space' or right == 'space':
        return 0.0
    if 'rel' in (left, right) and not (left == 'open' or right == 'close' or left == 'rel' and right == 'rel'):
        return size * 0.278
    if 'bin' in (left, right):
        if left in ('open', 'bin', 'rel', 'op', 'punct', None) and right == 'bin':
            return 0.0                  # a unary minus/plus
        return size * 0.222
    if left == 'punct':
        return size * 0.167
    if left == 'op' and right in ('ord', 'open', 'op'):
        return size * 0.167
    if right == 'op' and left in ('ord', 'close'):
        return size * 0.167
    return 0.0


class Layout:
    def __init__(self, size, display=True):
        self.base = size
        self.display = display

    def build(self, node, size, display):
        k = node.kind
        if k == 'group':
            boxes = []
            prev_cls = None
            for child in node.children:
                b = self.build(child, size, display)
                # A binary operator at the start (or after an operator) is unary.
                if b.cls == 'bin' and prev_cls in (None, 'bin', 'rel', 'open', 'op', 'punct'):
                    b.cls = 'ord'
                boxes.append(b)
                if b.cls != 'space':
                    prev_cls = b.cls
            if boxes and boxes[-1].cls == 'bin':
                boxes[-1].cls = 'ord'
            box = hbox(boxes, size)
            box.cls = 'ord'
            return box
        if k == 'space':
            return Box(node.value * size, 0, 0, [], 'space')
        if k == 'sym':
            return text_box(node.value, node.font, size, node.cls)
        if k == 'text':
            return text_box(node.value, node.font, size, node.cls)
        if k == 'scripts':
            return self.scripts(node, size, display)
        if k == 'frac':
            return self.frac(node, size, display)
        if k == 'sqrt':
            return self.sqrt(node, size, display)
        if k == 'bigop':
            return self.bigop(node, None, None, size, display)
        if k == 'accent':
            return self.accent(node, size, display)
        if k == 'delim':
            return self.delim(node, size, display)
        raise MathError(f'unknown node {k}')

    def scripts(self, node, size, display):
        base = node.children[0]
        if base.kind == 'bigop':
            return self.bigop(base, node.sup, node.sub, size, display)
        bb = self.build(base, size, display)
        ss = max(size * 0.7, 5.0) if size > 7 else max(size * 0.8, 4.5)
        sup = self.build(node.sup, ss, False) if node.sup is not None else None
        sub = self.build(node.sub, ss, False) if node.sub is not None else None
        x = bb.width
        ops = list(bb.ops)
        asc, desc = bb.ascent, bb.descent
        w = 0.0
        up = max(size * 0.38, bb.ascent - ss * 0.35) if bb.ascent > size * ASC + 0.5 else size * 0.38
        down = max(size * 0.18, bb.descent - ss * 0.1) if bb.descent > size * DESC + 0.5 else size * 0.18
        if sup is not None and sub is not None:
            up, down = max(up, size * 0.42), max(down, size * 0.24)
            gap = (up - sup.descent) - (sub.ascent - down)
            if gap < size * 0.12:
                up += (size * 0.12 - gap) / 2
                down += (size * 0.12 - gap) / 2
        if sup is not None:
            ops += sup.shifted(x + size * 0.03, up)
            asc = max(asc, up + sup.ascent)
            w = max(w, sup.width + size * 0.03)
        if sub is not None:
            ops += sub.shifted(x, -down)
            desc = max(desc, down + sub.descent)
            w = max(w, sub.width)
        return Box(x + w + size * 0.04, asc, desc, ops, bb.cls if bb.cls != 'op' else 'op')

    def frac(self, node, size, display):
        inner = size if display and node.extra != 'tfrac' else max(size * 0.72, 5.0)
        if node.extra == 'dfrac':
            inner = size
        num = self.build(node.children[0], inner, False)
        den = self.build(node.children[1], inner, False)
        axis = size * 0.25
        rule = 0.0 if node.extra == 'binom' else max(0.4, size * 0.04)
        gap = size * 0.12 + rule
        w = max(num.width, den.width) + size * 0.24
        ops = num.shifted((w - num.width) / 2, axis + gap + num.descent)
        ops += den.shifted((w - den.width) / 2, axis - gap - den.ascent)
        if rule:
            ops.append(('line', size * 0.06, axis, w - size * 0.06, axis, rule))
        box = Box(w, axis + gap + num.descent + num.ascent, max(0.0, -(axis - gap - den.ascent - den.descent)), ops, 'ord')
        if node.extra == 'binom':
            return self._wrap_delims(box, '(', ')', size)
        return box

    def sqrt(self, node, size, display):
        body = self.build(node.children[0], size, display)
        pad = size * 0.12
        h_top = body.ascent + pad + 0.5
        h_bot = body.descent
        lw = max(0.4, size * 0.04)
        rw = size * 0.55
        pts = [(0, (h_top - h_bot) * 0.35 - h_bot + size * 0.02), (rw * 0.25, (h_top - h_bot) * 0.45 - h_bot),
               (rw * 0.55, -h_bot), (rw, h_top), (rw + body.width + pad, h_top)]
        ops = [('poly', pts, lw)] + body.shifted(rw + pad * 0.6, 0)
        if node.extra is not None:
            idx = self.build(node.extra, max(size * 0.55, 4.5), False)
            ops += idx.shifted(0, (h_top - h_bot) * 0.45 - h_bot + 1)
        return Box(rw + body.width + pad * 1.2, h_top + lw, h_bot, ops, 'ord')

    def bigop(self, node, sup, sub, size, display):
        ss = max(size * 0.7, 5.0)
        if node.extra == 'textlimits':
            op = text_box(node.value, ROMAN, size, 'op')
        else:
            big = size * (1.55 if display else 1.15)
            op = text_box(node.value, SYMBOL, big, 'op')
            # Centre the symbol's ink (about -0.12 to 0.80 of its size) on the math axis.
            dy = size * 0.25 - big * 0.34
            op = Box(op.width, big * 0.80 + dy, big * 0.12 - dy, op.shifted(0, dy), 'op')
        if sup is None and sub is None:
            return op
        sb = self.build(sup, ss, False) if sup is not None else None
        bb = self.build(sub, ss, False) if sub is not None else None
        limits = display and node.extra in ('limits', 'textlimits')
        if limits:
            w = max(op.width, sb.width if sb else 0, bb.width if bb else 0)
            ops = op.shifted((w - op.width) / 2, 0)
            asc, desc = op.ascent, op.descent
            gap = size * 0.15
            if sb:
                y = op.ascent + gap + sb.descent
                ops += sb.shifted((w - sb.width) / 2, y)
                asc = y + sb.ascent
            if bb:
                y = -(op.descent + gap + bb.ascent)
                ops += bb.shifted((w - bb.width) / 2, y)
                desc = -y + bb.descent
            return Box(w, asc, desc, ops, 'op')
        # Scripts beside the operator (inline, or integrals).
        ops = list(op.ops)
        x = op.width + size * 0.03
        w = 0.0
        asc, desc = op.ascent, op.descent
        if sb:
            y = op.ascent - sb.ascent * 0.6
            ops += sb.shifted(x + (size * 0.12 if node.extra == 'int' else 0), y)
            asc = max(asc, y + sb.ascent)
            w = max(w, sb.width)
        if bb:
            y = -op.descent + bb.descent * 0.2
            ops += bb.shifted(x - (size * 0.1 if node.extra == 'int' else 0), y)
            desc = max(desc, -y + bb.descent)
            w = max(w, bb.width)
        return Box(x + w, asc, desc, ops, 'op')

    def accent(self, node, size, display):
        body = self.build(node.children[0], size, display)
        lw = max(0.35, size * 0.035)
        top = body.ascent + size * 0.08
        ops = list(body.ops)
        inner = node.children[0]
        single = inner.kind == 'sym' or (inner.kind == 'group' and len(inner.children) == 1 and inner.children[0].kind == 'sym')
        italic = single and any(op[0] == 'text' and op[3] in (ITALIC, BOLDITALIC) for op in body.ops)
        slant = size * 0.13 if italic else 0
        cx = body.width / 2 + slant
        kind = node.value
        extra_h = size * 0.22
        if kind in ('bar', 'overline'):
            ops.append(('line', size * 0.05 + (slant if kind == 'bar' else 0), top + 0.6,
                        body.width - size * 0.02 + (slant if kind == 'bar' else 0), top + 0.6, lw))
            extra_h = size * 0.12
        elif kind == 'underline':
            ops.append(('line', 0, -body.descent - 1.0, body.width, -body.descent - 1.0, lw))
            return Box(body.width, body.ascent, body.descent + 1.5, ops, body.cls)
        elif kind in ('hat', 'widehat', 'check'):
            hw = min(body.width * 0.45, size * 0.28) if kind == 'hat' else body.width * 0.48
            y0, y1 = top + 0.3, top + size * 0.2
            if kind == 'check':
                y0, y1 = y1, y0
            ops.append(('poly', [(cx - hw, y0), (cx, y1), (cx + hw, y0)], lw))
        elif kind in ('tilde', 'widetilde'):
            hw = min(body.width * 0.45, size * 0.3) if kind == 'tilde' else body.width * 0.48
            y = top + size * 0.1
            pts = [(cx - hw + 2 * hw * t / 8, y + size * 0.07 * _wave(t / 8)) for t in range(9)]
            ops.append(('poly', pts, lw))
        elif kind == 'vec':
            hw = max(body.width * 0.42, size * 0.25)
            y = top + size * 0.12
            ops.append(('poly', [(cx - hw, y), (cx + hw, y)], lw))
            ops.append(('poly', [(cx + hw - size * 0.12, y + size * 0.07), (cx + hw, y), (cx + hw - size * 0.12, y - size * 0.07)], lw))
        elif kind in ('dot', 'ddot'):
            n = 1 if kind == 'dot' else 2
            for i in range(n):
                dx = 0 if n == 1 else (-size * 0.1 if i == 0 else size * 0.1)
                ops.append(('text', cx + dx - stringWidth('.', ROMAN, size) / 2, top - size * 0.05, ROMAN, size, '.'))
        elif kind == 'breve':
            hw = size * 0.2
            ops.append(('poly', [(cx - hw, top + size * 0.2), (cx, top + size * 0.05), (cx + hw, top + size * 0.2)], lw))
        return Box(body.width, top + extra_h, body.descent, ops, body.cls)

    def delim(self, node, size, display):
        body = self.build(node.children[0], size, display)
        opener, closer = node.extra
        return self._wrap_delims(body, opener, closer, size)

    def _wrap_delims(self, body, opener, closer, size):
        axis = size * 0.25
        half = max(body.ascent - axis, body.descent + axis) + size * 0.08
        dsize = max(size, 2 * half / (ASC + DESC) * 0.98)
        ops, x = [], 0.0
        boxes = []

        def glyph(ch):
            b = text_box(ch, ROMAN if ch in '()[]|/' else None, dsize, 'open')
            # Centre on the axis.
            dy = axis - (dsize * (ASC - DESC)) / 2 - dsize * 0.02
            return Box(b.width, dsize * ASC + dy, dsize * DESC - dy, b.shifted(0, dy), 'open')

        if opener:
            g = glyph(opener)
            boxes.append(g)
        boxes.append(body)
        if closer:
            g = glyph(closer)
            g.cls = 'close'
            boxes.append(g)
        for b in boxes:
            ops += b.shifted(x, 0)
            x += b.width + size * 0.03
        return Box(x, max(b.ascent for b in boxes), max(b.descent for b in boxes), ops, 'ord')


def _wave(t):
    import math
    return math.sin(t * 2 * math.pi) * -1


def display_box(tex, size):
    tex = _normalize(tex)
    return Layout(size).build(parse(tex), size, True)


def _normalize(tex):
    tex = (tex or '').strip()
    tex = re.sub(r'\\begin\{(?:aligned|align\*?|equation\*?|gathered|split)\}|\\end\{(?:aligned|align\*?|equation\*?|gathered|split)\}', '', tex)
    tex = re.sub(r'\\tag\{[^}]*\}', '', tex)
    tex = tex.replace('\\\\', ' \\quad ')
    return tex.strip().rstrip('.,').strip()


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def draw_box(canv, box, x, y):
    """Draw `box` with its baseline-left at (x, y) on a reportlab canvas."""
    canv.saveState()
    canv.setFillColorRGB(0, 0, 0)
    canv.setStrokeColorRGB(0, 0, 0)
    canv.setLineCap(0)
    canv.setLineJoin(0)
    for op in box.ops:
        if op[0] == 'text':
            _, tx, ty, font, size, s = op
            canv.setFont(font, size)
            canv.drawString(x + tx, y + ty, s)
        elif op[0] == 'line':
            _, x1, y1, x2, y2, w = op
            canv.setLineWidth(w)
            canv.line(x + x1, y + y1, x + x2, y + y2)
        else:
            _, pts, w = op
            canv.setLineWidth(w)
            p = canv.beginPath()
            p.moveTo(x + pts[0][0], y + pts[0][1])
            for px, py in pts[1:]:
                p.lineTo(x + px, y + py)
            canv.drawPath(p, stroke=1, fill=0)
    canv.restoreState()


# ---------------------------------------------------------------------------
# Inline math as paragraph markup
# ---------------------------------------------------------------------------

def _esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _font_tag(text, font):
    if font == ITALIC:
        return f'<i>{_esc(text)}</i>'
    if font == BOLD:
        return f'<b>{_esc(text)}</b>'
    if font == BOLDITALIC:
        return f'<b><i>{_esc(text)}</i></b>'
    if font == 'Courier':
        return f'<font name="Courier">{_esc(text)}</font>'
    return _esc(text)


class Inline:
    def __init__(self, size):
        self.size = size

    def render(self, node, size, top=True):
        k = node.kind
        if k == 'group':
            out, prev = [], None
            for child in node.children:
                piece, cls = self.render(child, size, False), _cls(child)
                if cls == 'bin' and prev in (None, 'bin', 'rel', 'open', 'op', 'punct'):
                    cls = 'ord'
                if prev is not None and cls in ('rel', 'bin') and piece.strip():
                    out.append(' ')
                elif prev in ('rel', 'bin') and piece.strip():
                    out.append(' ')
                elif prev == 'punct':
                    out.append(' ')
                elif prev == 'op' and cls in ('ord', 'op'):
                    out.append('\u2009')
                elif cls == 'op' and prev in ('ord', 'close'):
                    out.append('\u2009')
                out.append(piece)
                if cls != 'space':
                    prev = cls
            return ''.join(out)
        if k == 'space':
            return ' ' if node.value >= 0.25 else ('\u2009' if node.value > 0 else '')
        if k in ('sym', 'text'):
            return _font_tag(node.value, node.font)
        if k == 'scripts':
            base = self.render(node.children[0], size, False)
            ss = round(size * 0.7, 2)
            out = base
            if node.sub is not None:
                out += f'<sub rise="{round(size * 0.2, 2)}" size="{ss}">{self.render(node.sub, ss, False)}</sub>'
            if node.sup is not None:
                out += f'<super rise="{round(size * 0.36, 2)}" size="{ss}">{self.render(node.sup, ss, False)}</super>'
            return out
        if k == 'frac':
            num, den = (self.render(c, size, False) for c in node.children)
            wrap = lambda n, s: f'({s})' if _complex(n) else s
            if node.extra == 'binom':
                return f'C({num}, {den})'
            return f'{wrap(node.children[0], num)}/{wrap(node.children[1], den)}'
        if k == 'sqrt':
            body = self.render(node.children[0], size, False)
            return '√' + (f'({body})' if _complex(node.children[0]) else body)
        if k == 'bigop':
            return _font_tag(node.value, ROMAN if node.extra == 'textlimits' else None)
        if k == 'accent':
            body = self.render(node.children[0], size, False)
            mark = {'hat': '^', 'widehat': '^', 'tilde': '~', 'widetilde': '~', 'bar': '\u00af', 'overline': '\u00af',
                    'vec': '→', 'dot': '\u02d9', 'ddot': '\u00a8', 'check': 'ˇ', 'breve': '˘'}.get(node.value, '')
            if node.value == 'underline':
                return f'<u>{body}</u>'
            return f'{body}<super rise="{round(size * 0.42, 2)}" size="{round(size * 0.7, 2)}">{_esc(mark)}</super>'
        if k == 'delim':
            o, c = node.extra
            return f'{_esc(o)}{self.render(node.children[0], size, False)}{_esc(c)}'
        raise MathError(k)


def _cls(node):
    if node.kind in ('sym', 'text', 'bigop'):
        return node.cls
    if node.kind == 'space':
        return 'space'
    if node.kind == 'scripts':
        return _cls(node.children[0])
    return 'ord'


def _complex(node):
    if node.kind == 'group':
        real = [c for c in node.children if c.kind != 'space']
        return len(real) > 1
    return node.kind in ('frac',)


def inline_markup(tex, size):
    tex = _normalize(tex)
    return Inline(size).render(parse(tex), size)
