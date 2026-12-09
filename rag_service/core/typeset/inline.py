"""
Section text (light markdown, LaTeX math, [n] citations, [[ref:id]] float
references) -> reportlab paragraph markup.

Every character that reaches the PDF is one the base-14 fonts can show:
Times (WinAnsi) first, then Symbol for Greek and math, otherwise its ASCII
decomposition, otherwise it is dropped. Nothing can render as a missing-glyph box.
"""

import re
import unicodedata

from core.figures.markers import REF, label as float_label
from core.typeset.mathtex import MathError, inline_markup

_MATH = re.compile(
    r'\$\$(?P<d1>.+?)\$\$'
    r'|\\\[(?P<d2>.+?)\\\]'
    r'|\\\((?P<i1>.+?)\\\)'
    r'|(?<![\\$\w])\$(?=[^\s$])(?P<i2>[^$\n]+?)(?<=[^\s\\])\$(?![\d$])',
    re.S,
)
_CODE = re.compile(r'`([^`\n]+)`')
_SENTENCE_START = re.compile(r'(?:^|[.!?]["\u201d\')\]]?\s+)$')

_REPLACE = {
    '\u2010': '-', '\u2011': '-', '\u2012': '\u2013', '\u2015': '\u2014', '\u00a0': ' ', '\u2009': '\u2009',
    '\u202f': ' ', '\u200b': '', '\ufeff': '', '\u2032': '\u2032', '\u2212': '\u2212', '\u2217': '*',
    '\u22c5': '\u00b7', '\u2219': '\u00b7', '\u2264': '\u2264', '\u2265': '\u2265', '\u2248': '\u2248',
    '\u2192': '\u2192', '\u2190': '\u2190', '\u2194': '\u2194', '\u21d2': '\u21d2', '\u2713': 'Yes',
    '\u2717': 'No', '\u2715': 'x', '\u2714': 'Yes', '\u2716': 'x', '\u2605': '*', '\u25cf': '\u2022',
    '\u2022': '\u2022', '\u2023': '\u2022', '\u25aa': '\u2022', '\u2043': '-', '\u2191': '\u2191',
    '\u2193': '\u2193', '\u00d7': '\u00d7',
}


def _encodable(ch):
    for enc in ('winansi', 'symbol'):
        try:
            ch.encode(enc)
            return True
        except UnicodeEncodeError:
            continue
    return False


def sanitize(text, keep_nul=False):
    """Text the base-14 fonts can show (see module docstring)."""
    out = []
    text = text or ''
    if not keep_nul:
        text = text.replace(chr(0), '')
    for ch in text:
        ch = _REPLACE.get(ch, ch)
        if not ch:
            continue
        if len(ch) > 1 or ch in '\n\t\x00' or _encodable(ch):
            out.append(ch)
            continue
        base = unicodedata.normalize('NFKD', ch)
        base = ''.join(c for c in base if _encodable(c) and not unicodedata.combining(c))
        out.append(base)
    return ''.join(out)


def esc(text, keep_nul=False):
    return sanitize(text, keep_nul).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def smart_quotes(text):
    text = re.sub(r'(^|[\s(\[{\u2014\u2013-])"', '\\1\u201c', text)
    text = text.replace('"', '\u201d')
    text = re.sub(r"(^|[\s(\[{\u2014\u2013-])'", '\\1\u2018', text)
    text = text.replace("'", '\u2019')
    text = re.sub(r'(?<!-)---(?!-)', '\u2014', text)
    text = re.sub(r'(?<![-!])--(?![->])', '\u2013', text)
    return text


_ROMAN_VALUES = {'I': 1, 'V': 5, 'X': 10, 'L': 50}
_SECTION_REF = re.compile(r'\b(Sections?|Sec\.)(\s+)([IVXL]{1,5}|\d{1,2})\b'
                          r'((?:\s*(?:,|and|or|to|–|-)\s*(?:[IVXL]{1,5}|\d{1,2})\b)*)')


def _from_roman(r):
    total = 0
    for a, b in zip(r, r[1:] + ' '):
        v = _ROMAN_VALUES[a]
        total += -v if b != ' ' and _ROMAN_VALUES.get(b, 0) > v else v
    return total


def _to_roman(n):
    from core.figures.markers import roman
    return roman(n)


def section_numerals(text, mode):
    """'Section II' (IEEE) <-> 'Section 2' (Springer), whichever the format uses."""
    def conv(tok):
        if mode == 'IEEE' and tok.isdigit():
            return _to_roman(int(tok))
        if mode != 'IEEE' and not tok.isdigit():
            return str(_from_roman(tok))
        return tok

    def sub(m):
        tail = re.sub(r'[IVXL]{1,5}|\d{1,2}', lambda t: conv(t.group(0)), m.group(4) or '')
        return f'{m.group(1)}{m.group(2)}{conv(m.group(3))}{tail}'
    return _SECTION_REF.sub(sub, text)


class Converter:
    """Converts runs of section text; one instance per document (keeps the numbering)."""

    def __init__(self, numbers, mode='IEEE', size=9.963):
        self.numbers = numbers or {}
        self.mode = mode
        self.size = size
        self.math_failed = 0

    def ref_label(self, item_id, sentence_start):
        info = self.numbers.get(item_id)
        if not info:
            return None
        return float_label(info['kind'], info['number'], self.mode, sentence_start=sentence_start)

    def __call__(self, text, size=None):
        size = size or self.size
        stash = []

        def put(markup):
            stash.append(markup)
            return f'\x00{len(stash) - 1}\x00'

        text = (text or '').replace('\x00', '')

        def math(m):
            body = next(g for g in m.groups() if g is not None).strip()
            try:
                return put(inline_markup(body, size))
            except (MathError, RecursionError, IndexError, TypeError):
                self.math_failed += 1
                plain = re.sub(r'\\([A-Za-z]+)', r'\1', body).replace('{', '').replace('}', '')
                return put(f'<i>{esc(plain)}</i>')
        text = _MATH.sub(math, text)
        text = _CODE.sub(lambda m: put(f'<font name="Courier" size="{round(size * 0.92, 2)}">{esc(m.group(1))}</font>'),
                         text)

        def ref(m):
            start = bool(_SENTENCE_START.search(text[max(0, m.start() - 4):m.start()])) or m.start() == 0
            lab = self.ref_label(m.group(1), start)
            return put(esc(lab)) if lab else ''
        text = REF.sub(ref, text)
        text = re.sub(r'[ \t]+([.,;:])(?=\s|$)', r'\1', text)

        text = section_numerals(text, self.mode)
        text = smart_quotes(text)
        out = esc(text, keep_nul=True)
        out = re.sub(r'\*\*(?=\S)(.+?)(?<=\S)\*\*', r'<b>\1</b>', out)
        out = re.sub(r'(?<![*\w])\*(?=[^\s*])([^*\n]+?)(?<=[^\s*])\*(?![*\w])', r'<i>\1</i>', out)
        out = re.sub(r'(?<![_\w])_(?=[^\s_])([^_\n]+?)(?<=[^\s_])_(?![_\w])', r'<i>\1</i>', out)
        out = out.replace('**', '')
        out = re.sub(r'\x00(\d+)\x00', lambda m: stash[int(m.group(1))], out)
        out = re.sub(r'[ \t]{2,}', ' ', out)
        return out.strip()


def small_caps(text, size, small=0.8):
    """Small capitals: capitals at full size, lower-case letters as smaller capitals."""
    out = []
    for word in re.split(r'(\s+)', sanitize(text)):
        if not word.strip():
            out.append(word)
            continue
        buf, mode = '', None
        for ch in word:
            m = 'small' if ch.islower() else 'big'
            if m != mode and buf:
                out.append(_sc_run(buf, mode, size, small))
                buf = ''
            mode = m
            buf += ch
        if buf:
            out.append(_sc_run(buf, mode, size, small))
    return ''.join(out)


def _sc_run(run, mode, size, small):
    run = run.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    if mode == 'small':
        return f'<font size="{round(size * small, 2)}">{run.upper()}</font>'
    return run
