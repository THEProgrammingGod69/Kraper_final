"""
Print-ready PDF of a paper, typeset in IEEE conference or Springer LNCS format.

IEEE geometry, fonts and spacing were measured from a camera-ready IEEEtran
conference paper (US Letter, two 252 pt columns 18 pt apart, Times 10/11,
24 pt title, three-wide author grid, bold 9 pt abstract, small-caps section
heads with Roman numerals, italic lettered subsections, 8 pt captions and
references). LNCS follows Springer's llncs class (A4, 12.2 x 19.3 cm text
block, Times 10/12, bold numbered heads, indented 9 pt abstract, running heads).

Floats are placed the way LaTeX places them. The text carries an anchor after
the paragraph that introduces each figure/table; the document is laid out,
each float is then put at the top of the column holding its anchor (never
before the anchor's page, never above the abstract or title, at most two per
column and 80% of its height), the layout is repeated until nothing moves,
and any float still waiting is set before the References.
"""

import io
import logging
import re
from types import SimpleNamespace

from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import paragraph as _rlpara
from reportlab.platypus import BaseDocTemplate, Flowable, Frame, KeepTogether, PageTemplate, Paragraph, Table, TableStyle

from config.sections import SECTIONS
from core.figures import blocks as blk
from core.figures.flowchart import FlowchartFlowable, layout as flow_layout
from core.figures.markers import FLOAT_ANY, REF, number_floats, roman
from core.figures.placement import drop_citing_sentence
from core.figures.planner import capitalize_label
from core.text_cleanup import clean_abstract, clean_keywords, strip_chatter, title_case
from core.typeset.inline import Converter, esc, sanitize, small_caps
from core.typeset.mathtex import MathError, display_box, draw_box

logger = logging.getLogger(__name__)

MAX_PASSES = 7
TOP_FRACTION = 0.8
MAX_TOP_FLOATS = 2

IEEE = SimpleNamespace(
    mode='IEEE', page=(612.0, 792.0), columns=2, frame_x=(49.0, 319.0), col_w=252.0,
    top=57.1, frame_h=62 * 10.959 + 0.5,
    font='Times-Roman', bold='Times-Bold', italic='Times-Italic', bolditalic='Times-BoldItalic',
    body=9.963, leading=10.959, indent=14.4, para_gap=6.84, indent_first=True,
    title_size=23.91, title_leading=27.9, title_baseline=77.5, title_width=522.0,
    author_cell=174.0, author_gap_title=45.4, affil_first=12.0, affil_leading=10.96, email_gap=10.3,
    author_row_gap=25.5, abstract_gap=19.5,
    abstract_size=8.966, abstract_leading=9.963, abstract_indent=13.4, keywords_gap=17.0,
    h1_size=9.963, h1_before=21.44, h1_after=7.04, h2_before=16.44, h2_after=7.14,
    eq_before=10.8, eq_after=7.0,
    float_sep=17.0, intext_float_sep=12.0, caption_size=7.97, caption_leading=8.966, caption_gap=6.0,
    table_size=7.97, table_caption_gap=4.0,
    ref_size=7.97, ref_leading=8.966, ref_label_x=3.9, ref_text_x=21.2, ref_gap=2.5,
    ref_head_before=12.7, ref_head_after=5.5,
    list_indent=17.0, list_bullet_indent=6.5,
)

LNCS = SimpleNamespace(
    mode='SPRINGER', page=(595.28, 841.89), columns=1, frame_x=((595.28 - 345.83) / 2,), col_w=345.83,
    top=(841.89 - 547.09) / 2, frame_h=547.09 + 0.5,
    font='Times-Roman', bold='Times-Bold', italic='Times-Italic', bolditalic='Times-BoldItalic',
    body=9.963, leading=11.955, indent=14.94, para_gap=0.0, indent_first=False,
    title_size=14.35, title_leading=17.93,
    author_size=9.963, institute_size=8.966,
    abstract_size=8.966, abstract_leading=10.959, abstract_margin=28.35,
    h1_size=11.955, h1_before=17.93, h1_after=11.955, h2_size=9.963, h2_before=17.93, h2_after=7.97,
    h3_before=11.955, h3_after=5.0,
    eq_before=8.5, eq_after=8.5,
    float_sep=12.0, intext_float_sep=12.0, caption_size=8.966, caption_leading=9.963, caption_gap=6.0,
    table_size=8.966, table_caption_gap=4.0,
    ref_size=8.966, ref_leading=9.963, ref_gap=1.0, ref_head_before=17.93, ref_head_after=11.955,
    head_size=8.966,
    list_indent=17.0, list_bullet_indent=6.5,
)

SPECS = {'IEEE': IEEE, 'SPRINGER': LNCS}
BODY_KEYS = tuple(s.key for s in SECTIONS if s.key not in ('abstract', 'keywords', 'references'))
HEADINGS = {s.key: s.heading for s in SECTIONS}


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

# A word like "phishing/legitimate" or "precision/recall" has no break point for ReportLab,
# which hyphenates letters-only words and splits only URLs with a scheme at their slashes:
# a justified line before it is stretched into wide gaps. Offer a break after each slash, as
# LaTeX does with \slash, by treating such words like URLs (the same no-hyphen split path).
_SLASH_WORD = re.compile(r'^(?:[A-Za-z][A-Za-z0-9-]{1,}/)+[A-Za-z][A-Za-z0-9-]{1,}$')
_uri_split_pairs = _rlpara._uri_split_pairs


def _uri_or_slash_pairs(word):
    pairs = _uri_split_pairs(word)
    if pairs is None and _SLASH_WORD.match(word):
        parts = word.split('/')
        pairs = [('/'.join(parts[:i]) + '/', '/'.join(parts[i:])) for i in range(len(parts) - 1, 0, -1)]
    return pairs


_rlpara._uri_split_pairs = _uri_or_slash_pairs

try:
    import pyphen
    _PYPHEN = pyphen.Pyphen(lang='en_US')
except Exception:          # pragma: no cover - pyphen is in requirements.txt
    _PYPHEN = None


def _hyphenate(word):
    """
    pyphen's break points for ReportLab, minus one fault: for "short-term" pyphen offers
    ("short", "-term"), and ReportLab adds its own hyphen, setting "short-" / "-term".
    Such a break moves after the word's own hyphen, which ReportLab then does not repeat.
    """
    seen = set()
    for head, tail in (_PYPHEN.iterate(word) if _PYPHEN else ()):
        if tail.startswith('-'):
            head, tail = head + '-', tail[1:]
        if tail and (head, tail) not in seen:
            seen.add((head, tail))
            yield head, tail


HYPHENATE = _hyphenate if _PYPHEN else ''


def _style(name, spec, **kw):
    # uriWasteReduce: split a URL or slash word rather than leave more than 15% of a line empty.
    base = dict(fontName=spec.font, fontSize=spec.body, leading=spec.leading, alignment=TA_JUSTIFY,
                hyphenationLang=HYPHENATE, embeddedHyphenation=1, hyphenationMinWordLength=5,
                allowWidows=0, allowOrphans=0, splitLongWords=1, uriWasteReduce=0.15)
    base.update(kw)
    return ParagraphStyle(name, **base)


def styles_for(spec):
    st = SimpleNamespace()
    st.body = _style('body', spec, firstLineIndent=spec.indent, spaceBefore=spec.para_gap)
    st.body_noindent = _style('body0', spec, firstLineIndent=0, spaceBefore=spec.para_gap)
    st.list_item = _style('li', spec, leftIndent=spec.list_indent, bulletIndent=spec.list_bullet_indent,
                          spaceBefore=1.5, bulletFontName=spec.font, bulletFontSize=spec.body)
    st.caption = _style('cap', spec, fontSize=spec.caption_size, leading=spec.caption_leading,
                        firstLineIndent=0, hyphenationLang='')
    st.caption_center = _style('capc', spec, fontSize=spec.caption_size, leading=spec.caption_leading,
                               alignment=TA_CENTER, hyphenationLang='')
    st.cell = _style('cell', spec, fontSize=spec.table_size, leading=spec.table_size * 1.18,
                     alignment=TA_LEFT, hyphenationLang='', allowWidows=1, allowOrphans=1)
    st.cell_center = _style('cellc', spec, fontSize=spec.table_size, leading=spec.table_size * 1.18,
                            alignment=TA_CENTER, hyphenationLang='', allowWidows=1, allowOrphans=1)
    # uriWasteReduce: break a DOI/URL at its slashes, as LaTeX's url package does,
    # rather than stretching the line before it.
    st.ref = _style('ref', spec, fontSize=spec.ref_size, leading=spec.ref_leading, spaceBefore=spec.ref_gap,
                    hyphenationLang=HYPHENATE, allowWidows=1, allowOrphans=1, uriWasteReduce=0.05)
    if spec.mode == 'IEEE':
        st.h1 = _style('h1', spec, alignment=TA_CENTER, spaceBefore=spec.h1_before, spaceAfter=spec.h1_after,
                       keepWithNext=1, hyphenationLang='')
        st.h2 = _style('h2', spec, fontName=spec.italic, alignment=TA_LEFT, spaceBefore=spec.h2_before,
                       spaceAfter=spec.h2_after, keepWithNext=1, hyphenationLang='')
        st.h3 = _style('h3', spec, fontName=spec.italic, alignment=TA_LEFT, firstLineIndent=spec.indent,
                       spaceBefore=spec.para_gap + 2, spaceAfter=2, keepWithNext=1, hyphenationLang='')
        st.abstract = _style('abs', spec, fontName=spec.bold, fontSize=spec.abstract_size,
                             leading=spec.abstract_leading, firstLineIndent=spec.abstract_indent)
        st.keywords = _style('kw', spec, fontName=spec.bolditalic, fontSize=spec.abstract_size,
                             leading=spec.abstract_leading, firstLineIndent=spec.abstract_indent,
                             spaceBefore=spec.keywords_gap - spec.abstract_leading)
        st.ref_head = _style('rh', spec, alignment=TA_CENTER, spaceBefore=spec.ref_head_before,
                             spaceAfter=spec.ref_head_after, keepWithNext=1, hyphenationLang='')
    else:
        st.h1 = _style('h1', spec, fontName=spec.bold, fontSize=spec.h1_size, leading=spec.h1_size * 1.2,
                       alignment=TA_LEFT, spaceBefore=spec.h1_before, spaceAfter=spec.h1_after, keepWithNext=1,
                       hyphenationLang='')
        st.h2 = _style('h2', spec, fontName=spec.bold, fontSize=spec.h2_size, alignment=TA_LEFT,
                       spaceBefore=spec.h2_before, spaceAfter=spec.h2_after, keepWithNext=1, hyphenationLang='')
        st.h3 = _style('h3', spec, fontName=spec.bolditalic, alignment=TA_LEFT, spaceBefore=spec.h3_before,
                       spaceAfter=spec.h3_after, keepWithNext=1, hyphenationLang='')
        st.title = _style('title', spec, fontName=spec.bold, fontSize=spec.title_size, leading=spec.title_leading,
                          alignment=TA_CENTER, hyphenationLang='', spaceAfter=0)
        st.authors = _style('auth', spec, fontSize=spec.author_size, leading=spec.author_size * 1.2,
                            alignment=TA_CENTER, spaceBefore=11.0, hyphenationLang='')
        st.institute = _style('inst', spec, fontSize=spec.institute_size, leading=spec.institute_size * 1.2,
                              alignment=TA_CENTER, spaceBefore=6.0, hyphenationLang='')
        st.email = _style('mail', spec, fontName='Courier', fontSize=spec.institute_size * 0.95,
                          leading=spec.institute_size * 1.2, alignment=TA_CENTER, hyphenationLang='')
        st.abstract = _style('abs', spec, fontSize=spec.abstract_size, leading=spec.abstract_leading,
                             leftIndent=spec.abstract_margin, rightIndent=spec.abstract_margin, spaceBefore=22.0)
        st.keywords = _style('kw', spec, fontSize=spec.abstract_size, leading=spec.abstract_leading,
                             leftIndent=spec.abstract_margin, rightIndent=spec.abstract_margin, spaceBefore=5.5,
                             alignment=TA_LEFT)
        st.ref_head = st.h1
    return st


# ---------------------------------------------------------------------------
# Flowables
# ---------------------------------------------------------------------------

def fit_columns(natural, minimum, avail):
    """
    Column widths for a table that must fit `avail`: automatic table layout
    by water-filling. Columns narrower than a common cap keep their natural
    (one-line) width; the widest columns are cut to the cap and wrap. No
    column goes below `minimum` (its longest word) unless even that cannot
    fit, in which case those minimums are scaled down together.
    """
    natural = [max(n, m) for n, m in zip(natural, minimum)]
    if sum(natural) <= avail:
        return list(natural)
    if sum(minimum) >= avail:
        return [m * avail / sum(minimum) for m in minimum]

    def total(cap):
        return sum(min(n, max(cap, m)) for n, m in zip(natural, minimum))

    lo, hi = 0.0, max(natural)
    for _ in range(40):
        mid = (lo + hi) / 2
        if total(mid) > avail:
            hi = mid
        else:
            lo = mid
    return [min(n, max(lo, m)) for n, m in zip(natural, minimum)]


class KeepHeading(KeepTogether):
    """
    keepWithNext the way LaTeX does it. ReportLab's KeepTogether moves a
    heading together with the whole next paragraph to the next column when the
    pair does not fit, which can leave most of a column empty. A heading only
    needs room for itself and the first lines of what follows: two lines of a
    paragraph (paragraphs keep at least two lines at each end, so one of three
    lines or fewer moves whole), or all of anything that cannot split.
    """

    def wrap(self, aW, aH):
        W, H = super().wrap(aW, aH)
        last = self._content[-1]
        h_last = last.wrapOn(self.canv, aW, 0xfffffff)[1] if self._content else 0
        part = h_last
        if isinstance(last, Paragraph):
            lines = getattr(getattr(last, 'blPara', None), 'lines', None) or []
            if len(lines) > 3:
                part = 2 * last.style.leading + 1.0       # +1: rounding must not cost the split
        self._need = self._H - h_last + part
        return W, H

    def split(self, aW, aH):
        if getattr(self, '_wrapInfo', None) != (aW, aH):
            self.wrap(aW, aH)
        S = self._content[:]
        frame = getattr(self, '_frame', None)
        if self._need > aH + 1e-6 and not (frame and getattr(frame, '_atTop', False)):
            S.insert(0, self.FrameBreak())
        return S


class FloatAnchor(Flowable):
    """Zero-size marker for where a float is introduced; never drawn (see PaperDoc)."""

    def __init__(self, float_id):
        super().__init__()
        self.float_id = float_id

    def wrap(self, aw, ah):
        return 0, 0

    def draw(self):
        pass


class FloatBarrier(Flowable):
    """Every float not yet placed is set here (before References, and at the end)."""

    def wrap(self, aw, ah):
        return 0, 0

    def draw(self):
        pass


class Equation(Flowable):
    def __init__(self, box, number, spec, fallback=None):
        super().__init__()
        self.box = box
        self.number = number
        self.spec = spec
        self.fallback = fallback
        self.spaceBefore = spec.eq_before
        self.spaceAfter = spec.eq_after

    def wrap(self, aw, ah):
        self.aw = aw
        if self.box is None:
            self._p = self.fallback
            w, h = self._p.wrap(aw - 30, ah)
            self.h = h
            return aw, h
        num_w = stringWidth(f'({self.number})', self.spec.font, self.spec.body) + 10
        room = aw - 2 * num_w
        self.scale = min(1.0, room / self.box.width) if self.box.width > 0 else 1.0
        if self.scale < 0.999 and aw - num_w - 4 >= self.box.width:
            self.scale = 1.0            # fits when not centred on the full width
        self.h = (self.box.ascent + self.box.descent) * self.scale
        return aw, self.h

    def draw(self):
        c = self.canv
        label = f'({self.number})'
        if self.box is None:
            self._p.drawOn(c, 15, 0)
            c.setFont(self.spec.font, self.spec.body)
            c.drawRightString(self.aw, self.h - self.spec.body, label)
            return
        bw = self.box.width * self.scale
        num_w = stringWidth(label, self.spec.font, self.spec.body)
        x = (self.aw - bw) / 2
        if x + bw > self.aw - num_w - 4:
            x = max(0.0, self.aw - num_w - 6 - bw)
        baseline = self.box.descent * self.scale
        c.saveState()
        c.translate(x, baseline)
        c.scale(self.scale, self.scale)
        draw_box(c, self.box, 0, 0)
        c.restoreState()
        c.setFont(self.spec.font, self.spec.body)
        c.setFillColorRGB(0, 0, 0)
        # The number shares the equation's baseline, as with amsmath.
        c.drawRightString(self.aw, baseline, label)


# ---------------------------------------------------------------------------
# Display equations that are not one line of math
# ---------------------------------------------------------------------------

_ROW_ENVS = r'aligned|align\*?|gathered|gather\*?|split|eqnarray\*?|multline\*?|equation\*?'
_MATRIX_ENVS = re.compile(r'\\begin\{(?:cases|[pbvBV]?matrix|smallmatrix|array)\}')
_TEXT_CMD = re.compile(r'\\(?:text|textrm|textbf|textit|mathrm|operatorname)\s*\{([^{}]*)\}')
_ARROW = r'\\(?:rightarrow|to|Rightarrow|longrightarrow|Longrightarrow|implies|mapsto|leftarrow|leftrightarrow)'
_RELATIONS = ('\\approx', '\\leq', '\\geq', '\\le', '\\ge', '\\neq', '\\equiv', '\\propto', '\\sim',
              '\\Rightarrow', '\\rightarrow', '\\implies', '\\to', '=', '<', '>')
MIN_EQ_SCALE = 0.8          # below this a one-line equation is broken at its relations instead


def _strip_row_envs(tex):
    tex = re.sub(rf'\\(?:begin|end)\{{(?:{_ROW_ENVS})\}}', ' ', tex or '')
    return re.sub(r'\\tag\{[^}]*\}', ' ', tex)


def _split_top(tex, sep):
    """tex split at `sep` where it is outside braces and \\left...\\right."""
    parts, depth, start, i = [], 0, 0, 0
    while i < len(tex):
        if tex.startswith('\\left', i) and not tex[i + 5:i + 6].isalpha():
            depth += 1
            i += 5
            continue
        if tex.startswith('\\right', i) and not tex[i + 6:i + 7].isalpha():
            depth -= 1
            i += 6
            continue
        ch = tex[i]
        if ch == '\\' and not tex.startswith(sep, i):
            i += 2            # an escaped character or the start of a command
            continue
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
        elif depth == 0 and tex.startswith(sep, i):
            parts.append(tex[start:i])
            i += len(sep)
            start = i
            continue
        i += 1
    parts.append(tex[start:])
    return parts


def equation_prose(tex):
    """
    The words of a "display equation" that holds no math, or None. The generator
    sometimes wraps prose in $$: \\text{Future Work:}, or a pipeline written as
    \\text{Raw Email} \\rightarrow \\text{Parsing} \\rightarrow ... Set as math these
    become numbered equations, shrunk to fit; they read as text.
    """
    body = _strip_row_envs(tex)
    if not _TEXT_CMD.search(body):
        return None
    words = []
    marked = _TEXT_CMD.sub(lambda m: words.append(m.group(1)) or f' \x00{len(words) - 1}\x00 ', body)
    marked = re.sub(r'\\(?:quad|qquad|[,;:! ])|&|\\\\|~', ' ', marked)
    leftover = re.sub(rf'\x00\d+\x00|{_ARROW}|->|[,;:.\s]', '', marked)
    if leftover:
        return None
    prose = re.sub(r'\x00(\d+)\x00', lambda m: words[int(m.group(1))], marked)
    prose = re.sub(rf'{_ARROW}|->', ' $\\\\rightarrow$ ', prose)
    return re.sub(r'\s+', ' ', prose).strip(' ,;')


def equation_rows(tex):
    """[(left, right)] for a display equation of several rows (\\\\), aligned at &; else None."""
    if _MATRIX_ENVS.search(tex or ''):
        return None
    rows = []
    for part in _split_top(_strip_row_envs(tex), '\\\\'):
        part = re.sub(r'^\s*\[[^\]]{0,12}\]', '', part).strip()       # \\[4pt]
        if not part:
            continue
        cells = _split_top(part, '&')
        left, right = (cells[0], ' \\quad '.join(cells[1:])) if len(cells) > 1 else (None, part)
        rows.append(((left or '').strip() if left is not None else None, right.strip()))
    return rows if len(rows) > 1 else None


def break_at_relations(tex):
    """A one-line equation as rows broken before each top-level relation (=, \\leq, \\rightarrow ...)."""
    body = _strip_row_envs(tex).strip()
    cuts, depth, i = [], 0, 0
    while i < len(body):
        if body.startswith('\\left', i) and not body[i + 5:i + 6].isalpha():
            depth, i = depth + 1, i + 5
            continue
        if body.startswith('\\right', i) and not body[i + 6:i + 7].isalpha():
            depth, i = depth - 1, i + 6
            continue
        ch = body[i]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
        elif depth == 0 and i > 0:
            rel = next((r for r in _RELATIONS if body.startswith(r, i)
                        and not (r[0] == '\\' and body[i + len(r):i + len(r) + 1].isalpha())), None)
            if rel:
                cuts.append(i)
                i += len(rel)
                continue
        if ch == '\\':
            m = re.match(r'\\[A-Za-z]+|\\.', body[i:])
            i += len(m.group(0)) if m else 1
            continue
        i += 1
    if not cuts:
        return None
    pieces = [body[a:b].strip() for a, b in zip([0] + cuts, cuts + [len(body)])]
    rows = [(pieces[0], pieces[1])] + [('', p) for p in pieces[2:]]
    return rows if len(rows) > 1 else None


class AlignedEquation(Flowable):
    """Several rows of display math aligned at their relation, with one number (amsmath aligned)."""

    def __init__(self, rows, number, spec):
        super().__init__()
        self.rows = rows            # [(left box or None, right box, centred?)]
        self.number = number
        self.spec = spec
        self.spaceBefore = spec.eq_before
        self.spaceAfter = spec.eq_after
        self.gap = spec.body * 0.45

    def _metrics(self):
        max_l = max((l.width for l, r, c in self.rows if l is not None and not c), default=0.0)
        max_r = max((r.width for l, r, c in self.rows if not c), default=0.0)
        centred = max((r.width for l, r, c in self.rows if c), default=0.0)
        return max_l, max_r, max(max_l + max_r, centred)

    def wrap(self, aw, ah):
        self.aw = aw
        num_w = stringWidth(f'({self.number})', self.spec.font, self.spec.body) + 8
        _, _, total = self._metrics()
        room = aw - 2 * num_w
        if total > room:
            room = aw - num_w - 4        # not centred on the full width, as in fit for Equation
        self.scale = min(1.0, room / total) if total > 0 else 1.0
        self.h = 0.0
        for l, r, c in self.rows:
            asc = max(r.ascent, l.ascent if l is not None else 0.0)
            desc = max(r.descent, l.descent if l is not None else 0.0)
            self.h += (asc + desc) * self.scale
        self.h += self.gap * (len(self.rows) - 1)
        return aw, self.h

    def draw(self):
        c = self.canv
        s = self.scale
        max_l, _, total = self._metrics()
        label = f'({self.number})'
        num_w = stringWidth(label, self.spec.font, self.spec.body)
        x0 = (self.aw - total * s) / 2
        if x0 + total * s > self.aw - num_w - 4:
            x0 = max(0.0, self.aw - num_w - 6 - total * s)
        top = self.h
        for l, r, centred in self.rows:
            asc = max(r.ascent, l.ascent if l is not None else 0.0)
            desc = max(r.descent, l.descent if l is not None else 0.0)
            baseline = top - asc * s
            parts = ([(x0 + (total - r.width) * s / 2, r)] if centred else
                     [(x0 + max_l * s, r)] + ([(x0 + (max_l - l.width) * s, l)] if l is not None else []))
            for x, box in parts:
                c.saveState()
                c.translate(x, baseline)
                c.scale(s, s)
                draw_box(c, box, 0, 0)
                c.restoreState()
            top -= (asc + desc) * s + self.gap
        c.setFont(self.spec.font, self.spec.body)
        c.setFillColorRGB(0, 0, 0)
        c.drawRightString(self.aw, self.h / 2 - self.spec.body * 0.32, label)


def aligned_rows(rows, size):
    """[(left, right)] strings -> boxes for AlignedEquation; raises MathError like display_box."""
    has_left = any(l is not None for l, _ in rows)
    out = []
    for left, right in rows:
        if has_left and right and right.lstrip().startswith(_RELATIONS):
            right = '{}' + right       # as amsmath does after &: the relation keeps its space on the left
        rbox = display_box(right or '{}', size)
        if has_left and left is not None:
            lbox = display_box(left, size) if left.strip() else None
            out.append((lbox, rbox, False))
        elif has_left:
            out.append((None, rbox, False))
        else:
            out.append((None, rbox, True))
    return out


class FloatBox(Flowable):
    """A figure or table with its caption, drawn as one unit centred in the column."""

    def __init__(self, parts, spec, float_id, kind):
        super().__init__()
        self.parts = parts          # [(flowable, gap_after)]
        self.spec = spec
        self.float_id = float_id
        self.kind = kind
        self.spaceAfter = spec.float_sep
        self.spaceBefore = 0

    def as_intext(self):
        self.spaceBefore = self.spec.intext_float_sep
        self.spaceAfter = self.spec.intext_float_sep
        return self

    def wrap(self, aw, ah):
        self.aw = aw
        self.sizes = []
        h = 0.0
        for f, gap in self.parts:
            w, fh = f.wrap(aw, 10_000)
            self.sizes.append((w, fh))
            h += fh + gap
        self.height = h
        return aw, h

    def draw(self):
        self.drawn_page = self.canv.getPageNumber()
        y = self.height
        for (f, gap), (w, h) in zip(self.parts, self.sizes):
            y -= h
            f.drawOn(self.canv, (self.aw - w) / 2, y)
            y -= gap


class Caption(Flowable):
    """Centred when it fits on one line, otherwise justified across the column."""

    def __init__(self, markup, st, width_limit=None, always_center=False):
        super().__init__()
        self.markup = markup
        self.st = st
        self.width_limit = width_limit
        self.always_center = always_center

    def wrap(self, aw, ah):
        aw = min(aw, self.width_limit or aw)
        p = Paragraph(self.markup, self.st.caption_center)
        w, h = p.wrap(aw, ah)
        if len(p.blPara.lines) > 1 and not self.always_center:
            p = Paragraph(self.markup, self.st.caption)
            w, h = p.wrap(aw, ah)
        self.p, self.w, self.h = p, aw, h
        return aw, h

    def draw(self):
        self.p.drawOn(self.canv, 0, 0)


URL_BREAKS = '/.-_?&=#:'


def fit_markup(markup, width, make):
    """
    Markup whose lines all fit `width` once `make(markup)` is laid out.

    ReportLab cannot break inside a long URL or identifier after its URI
    splitter has used its one split, and lets the rest run past the margin.
    Such a token is cut with an explicit line break after its last '/', '.',
    '-', ... that fits (or after any character if none does), with no hyphen,
    as LaTeX's url package breaks a URL.
    """
    for _ in range(24):
        para = make(markup)
        para.wrap(width, 1e7)
        bl = para.blPara
        style = para.style
        font, size = style.fontName, style.fontSize
        # A justified line may run past the measure by what its spaces can shrink
        # (ReportLab's spaceShrinkage); only more than that is an overflow.
        shrink = (getattr(style, 'spaceShrinkage', 0) or 0) * stringWidth(' ', font, size)
        texts = [(''.join(getattr(f, 'text', '') for f in line.words) if bl.kind == 1 else ' '.join(line[1]))
                 for line in bl.lines]
        bad = None
        for n, line in enumerate(bl.lines):
            extra = line.extraSpace if bl.kind == 1 else line[0]
            if extra < -(0.5 + shrink * texts[n].strip().count(' ')):
                bad = n, extra
                break
        if bad is None:
            return markup
        n, extra = bad
        text = texts[n].rstrip()
        parts = text.rsplit(None, 1)
        token = parts[-1] if parts else ''
        if not token:
            return markup
        tw = stringWidth(token, font, size)
        room = tw + extra - 0.5            # what the line leaves for this token
        cut = 0
        for i in range(len(token) - 1, 0, -1):
            if token[i - 1] in URL_BREAKS and stringWidth(token[:i], font, size) <= room:
                cut = i
                break
        if not cut:
            for i in range(len(token) - 1, 0, -1):
                if stringWidth(token[:i], font, size) <= room:
                    cut = i
                    break
        # The same token may occur earlier: take the occurrence this line holds.
        before = ''.join(texts[:n]) + text[:len(text) - len(token)]
        nth = before.count(token)
        etoken = esc(token)
        at = -1
        for _k in range(nth + 1):
            at = markup.find(etoken, at + 1)
            if at < 0:
                return markup
        if cut:
            new = esc(token[:cut]) + '<br/>' + esc(token[cut:])
        elif len(parts) > 1:
            new = '<br/>' + etoken                 # start the token on a line of its own
        else:
            return markup
        markup = markup[:at] + new + markup[at + len(etoken):]
    return markup


class RefEntry(Flowable):
    """A numbered reference: label right-aligned in its box, text with a hanging indent."""

    def __init__(self, label_text, markup, style, label_right, text_x):
        super().__init__()
        self.label_text = label_text
        self.style = style
        self.label_right = label_right
        self.text_x = text_x
        self.markup = markup
        self.p = Paragraph(markup, style)
        self.fitted = None
        self.spaceBefore = style.spaceBefore

    def wrap(self, aw, ah):
        self.aw = aw
        width = aw - self.text_x
        if self.fitted != width:
            self.p = Paragraph(fit_markup(self.markup, width, lambda m: Paragraph(m, self.style)), self.style)
            self.fitted = width
        w, h = self.p.wrap(width, ah)
        self.h = h
        return aw, h

    def split(self, aw, ah):
        return []

    def draw(self):
        self.p.drawOn(self.canv, self.text_x, 0)
        c = self.canv
        c.setFont(self.style.fontName, self.style.fontSize)
        c.drawRightString(self.label_right, self.h - self.style.fontSize, self.label_text)


# ---------------------------------------------------------------------------
# Document template with float placement
# ---------------------------------------------------------------------------

class PaperDoc(BaseDocTemplate):
    def __init__(self, buf, spec, float_factory, order, targets, first_frame_top, title_drawer, header_drawer,
                 balance=None, **kw):
        super().__init__(buf, pagesize=spec.page, leftMargin=0, rightMargin=0, topMargin=0, bottomMargin=0,
                         keepTogetherClass=KeepHeading, **kw)
        self.spec = spec
        self.float_factory = float_factory
        self.order = order
        self.targets = targets
        self.anchor_frames = {}
        self.placed = {}
        self.frame_index = -1
        self.balance = balance          # (page number, column height) for the last page
        self.intext_boxes = {}          # floats the barrier set in the text, by id
        W, H = spec.page
        bottom = H - spec.top - spec.frame_h

        def frames(top_from_page_top, prefix):
            fs = []
            for i, x in enumerate(spec.frame_x):
                fs.append(Frame(x, bottom, spec.col_w, H - top_from_page_top - bottom, id=f'{prefix}{i}',
                                leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
                                overlapAttachedSpace=1, showBoundary=0))
            return fs

        first = PageTemplate('first', frames(first_frame_top, 'f'), onPage=title_drawer, autoNextPageTemplate='later')
        later = PageTemplate('later', frames(spec.top, 'l'), onPage=header_drawer)
        self.addPageTemplates([first, later])
        self.first_float_frame = 1 if spec.columns == 2 else 1

    def handle_pageBegin(self):
        if self.balance and self.page + 1 == self.balance[0]:
            # Same columns, cut to the balanced height from the top down.
            base, h = self.pageTemplate, self.balance[1]
            frames = []
            for f in base.frames:
                fh = min(h, f._height)
                frames.append(Frame(f._x1, f._y1 + f._height - fh, f._width, fh, id=f.id + 'b',
                                    leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
                                    overlapAttachedSpace=1, showBoundary=0))
            self.pageTemplate = PageTemplate('balanced', frames, onPage=base.onPage)
        super().handle_pageBegin()

    def handle_frameBegin(self, resume=0, pageTopFlowables=None):
        super().handle_frameBegin(resume, pageTopFlowables)
        self.frame_index += 1
        if self.frame_index < self.first_float_frame:
            return
        budget = self.frame._height * TOP_FRACTION
        used, count = 0.0, 0
        for fid in self.order:
            if fid in self.placed:
                continue
            target = self.targets.get(fid)
            if target is None or target > self.frame_index or count >= MAX_TOP_FLOATS:
                break
            fl = self.float_factory(fid)
            _, h = fl.wrap(self.frame._width, self.frame._height)
            h += fl.getSpaceAfter()
            if used + h > budget and count > 0:
                break
            if h > self.frame._height:
                break
            used += h
            count += 1
            self.placed[fid] = self.frame_index
            self._hanging.append(fl)

    def handle_flowable(self, flowables):
        f = flowables[0] if flowables else None
        if isinstance(f, FloatAnchor):
            del flowables[0]
            self.anchor_frames.setdefault(f.float_id, self.frame_index)
            return
        if isinstance(f, FloatBarrier):
            del flowables[0]
            pending = [fid for fid in self.order if fid not in self.placed]
            for fid in reversed(pending):
                box = self.float_factory(fid).as_intext()
                self.intext_boxes[fid] = box
                flowables.insert(0, box)
            for fid in pending:
                self.placed[fid] = ('text', self.frame_index)
            return
        super().handle_flowable(flowables)

    def page_of(self, frame_index):
        return frame_index // self.spec.columns


# ---------------------------------------------------------------------------
# Building the story
# ---------------------------------------------------------------------------

_LEAD_NUMBER = re.compile(r'^(?:[A-H][.)]|\d+(?:\.\d+)*[.)]?|[IVX]+\.)\s+(?=[A-Z0-9])')


class Builder:
    def __init__(self, bundle, figures, mode):
        self.spec = SPECS[mode]
        self.mode = mode
        self.st = styles_for(self.spec)
        self.paper = bundle.get('paper') or {}
        self.authors = [a for a in (bundle.get('authors') or []) if (a.get('name') or '').strip()]
        self.references = bundle.get('references') or []
        self.items = {it['id']: it for it in ((figures or {}).get('items') or [])}
        self.sections = {}
        for row in bundle.get('sections') or []:
            if (row.get('content') or '').strip() and row.get('status') != 'failed':
                self.sections[row['section_key']] = row['content']
        body = [(k, self.sections[k]) for k in BODY_KEYS if k in self.sections]
        self.numbers = number_floats(body, list(self.items.values()))
        marked = {m.group(2) for _, t in body for m in FLOAT_ANY.finditer(t)}
        self.markerless = {fid for fid in self.numbers if fid not in marked}
        self._anchored = set()
        self.conv = Converter(self.numbers, mode, self.spec.body)
        self.equation_no = 0
        self.warnings = []
        self.title = title_case(sanitize(re.sub(r'\s+', ' ', self.paper.get('title') or self.paper.get('research_topic')
                                                or 'Untitled Paper').strip()))
        self._float_cache = {}

    # ---------------------------------------------------------------- floats

    def float_flowable(self, fid):
        item = self.items[fid]
        info = self.numbers[fid]
        spec, st = self.spec, self.st
        col_w = spec.col_w
        caption = sanitize(item.get('caption') or '').strip().rstrip('.')
        if item['kind'] == 'figure':
            diagram = flow_layout(item['flowchart'], min(col_w, 300.0) - 4)
            max_h = spec.frame_h * 0.62
            fl = FlowchartFlowable(diagram)
            if diagram.height > max_h:
                fl = _Scaled(fl, max_h / diagram.height)
            lab = f'Fig. {info["number"]}.'
            markup = (f'{esc(lab)} {esc(caption)}.' if self.mode == 'IEEE'
                      else f'<b>{esc(lab)}</b> {esc(caption)}.')
            return FloatBox([(fl, spec.caption_gap), (Caption(markup, st), 0)], spec, fid, 'figure')
        # table
        n = info['number']
        if self.mode == 'IEEE':
            # IEEE: "TABLE IV." then the title in small capitals, major words capitalised.
            markup = f'TABLE {roman(n)}. ' + small_caps(_title_words(caption), spec.caption_size)
        else:
            markup = f'<b>Table {n}.</b> {esc(caption)}.'
        table = self.table_flowable(item['table'])
        return FloatBox([(Caption(markup, st, always_center=self.mode == 'IEEE'), spec.table_caption_gap), (table, 0)],
                        spec, fid, 'table')

    def table_flowable(self, data):
        spec, st = self.spec, self.st
        cols = data['columns']
        rows = data['rows']
        align = data.get('align') or ['left'] * len(cols)
        numeric = [j > 0 and a == 'right' for j, a in enumerate(align)]
        size = spec.table_size
        font, bold = spec.font, spec.bold
        pad = 3.0
        natural, longest_word = [], []
        for j in range(len(cols)):
            w = stringWidth(sanitize(cols[j]), bold, size)
            lw = max((stringWidth(x, bold, size) for x in sanitize(cols[j]).split()), default=0)
            for r in rows:
                cell = sanitize(r[j])
                w = max(w, stringWidth(cell, font, size))
                lw = max(lw, max((stringWidth(x, font, size) for x in cell.split()), default=0))
            natural.append(w + 2 * pad + 1)
            # Numbers never wrap; text may wrap, but not inside a word.
            longest_word.append(natural[-1] if numeric[j] else lw + 2 * pad + 1)
        widths = fit_columns(natural, longest_word, spec.col_w)
        head_style = ParagraphStyle('th', parent=st.cell_center, fontName=bold)
        cells = [[Paragraph(esc(c), head_style) for c in cols]]
        for r in rows:
            line = []
            r = [capitalize_label(c) if j == 0 else c for j, c in enumerate(r)]
            for j, c in enumerate(r):
                style = st.cell_center if numeric[j] or (self.mode == 'IEEE' and j > 0 and _short(c)) else st.cell
                line.append(Paragraph(esc(c), style))
            cells.append(line)
        t = Table(cells, colWidths=widths, hAlign='CENTER', repeatRows=1)
        cmds = [('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('LEFTPADDING', (0, 0), (-1, -1), pad), ('RIGHTPADDING', (0, 0), (-1, -1), pad),
                ('TOPPADDING', (0, 0), (-1, -1), 1.2), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.8)]
        if self.mode == 'IEEE':
            cmds.append(('GRID', (0, 0), (-1, -1), 0.4, (0, 0, 0)))
        else:
            cmds += [('LINEABOVE', (0, 0), (-1, 0), 0.8, (0, 0, 0)), ('LINEBELOW', (0, 0), (-1, 0), 0.5, (0, 0, 0)),
                     ('LINEBELOW', (0, -1), (-1, -1), 0.8, (0, 0, 0))]
        t.setStyle(TableStyle(cmds))
        return t

    def para(self, markup, style, bullet=None):
        """A text paragraph (full column width) with no line running past the margin."""
        def make(m):
            return Paragraph(m, style, bulletText=bullet)
        return make(fit_markup(markup, self.spec.col_w, make))

    # ------------------------------------------------------------- headings

    def section_heading(self, number, text, first=False):
        spec, st = self.spec, self.st
        if self.mode == 'IEEE':
            markup = f'{roman(number)}. ' + small_caps(text, spec.h1_size)
            return Paragraph(markup, st.h1)
        return Paragraph(f'{number} {esc(text)}', st.h1)

    def sub_heading(self, level, label, text, after_section):
        st = self.st
        text = _LEAD_NUMBER.sub('', sanitize(text).strip()).strip().rstrip(':').strip()
        text = re.sub(r'^\*+|\*+$', '', text).strip()
        markup = self.conv(text)
        if level <= 3:
            style = st.h2
            if after_section:
                style = ParagraphStyle('h2a', parent=st.h2, spaceBefore=0)
            return Paragraph(f'{esc(label)} {markup}' if label else markup, style)
        return Paragraph(f'{esc(label)} {markup}' if label else markup, st.h3)

    # ---------------------------------------------------------------- blocks

    def section_flowables(self, key, number):
        spec, st = self.spec, self.st
        heading = HEADINGS[key]
        text = strip_chatter(self.sections[key], heading)
        # Punctuation left where citations were dropped or merged: "[8],." -> "[8]."; and a
        # plain-text arrow ("A -> B") set as one.
        text = re.sub(r'(\])\s*[,;]\s*([.;:])', r'\1\2', text)
        text = re.sub(r'(?<=\S) -{1,2}> (?=\S)', ' → ', text)
        # A reference to a figure/table that no longer exists takes its sentence with it.
        for m in reversed(list(REF.finditer(text))):
            if m.group(1) not in self.numbers:
                text = drop_citing_sentence(text, m.start())
        out = [self.section_heading(number, heading)]
        prev = 'heading'
        sub_no = 0
        subsub_no = 0
        for b in blk.parse(text):
            if b.kind == 'heading':
                if b.level <= 3:
                    sub_no += 1
                    subsub_no = 0
                    label = f'{chr(64 + sub_no)}.' if self.mode == 'IEEE' else f'{number}.{sub_no}'
                    out.append(self.sub_heading(3, label, b.text, prev == 'heading'))
                else:
                    subsub_no += 1
                    label = f'{subsub_no})' if self.mode == 'IEEE' else ''
                    out.append(self.sub_heading(4, label, b.text, False))
                prev = 'heading'
                continue
            if b.kind == 'para':
                markup = self.conv(b.text)
                if not markup:
                    continue
                if self.mode == 'IEEE' or prev not in ('heading',):
                    style = st.body
                else:
                    style = st.body_noindent
                if prev == 'equation' and (b.text.strip()[:1].islower() or
                                           re.match(r'^(where|with|in which|here)\b', b.text.strip(), re.I)):
                    style = ParagraphStyle('cont', parent=style, firstLineIndent=0)
                out.append(self.para(markup, style))
                for m in REF.finditer(b.text):
                    fid = m.group(1)
                    if fid in self.markerless and fid not in self._anchored:
                        self._anchored.add(fid)
                        out.append(FloatAnchor(fid))
                prev = 'para'
                continue
            if b.kind == 'list':
                for n, (s, e) in enumerate(b.items, start=1):
                    markup = self.conv(text[s:e])
                    bullet = f'{n})' if b.ordered else '•'
                    out.append(self.para(markup, st.list_item, bullet))
                prev = 'list'
                continue
            if b.kind == 'equation':
                prose = equation_prose(b.text)
                if prose is not None:
                    # Words in $$ (a label, or a pipeline of \text{} steps): text, not a numbered equation.
                    if prose:
                        centred = '\\rightarrow' in prose
                        out.append(self.para(self.conv(prose), ParagraphStyle(
                            'eqprose', parent=st.body, firstLineIndent=0,
                            alignment=TA_CENTER if centred else st.body.alignment)))
                    prev = 'para'
                    continue
                self.equation_no += 1
                try:
                    rows = equation_rows(b.text)
                    if rows is None:
                        box = display_box(b.text, spec.body)
                        num_w = stringWidth(f'({self.equation_no})', spec.font, spec.body) + 10
                        if box.width * MIN_EQ_SCALE > spec.col_w - num_w - 4:
                            rows = break_at_relations(b.text)
                        if rows is None:
                            out.append(Equation(box, self.equation_no, spec))
                    if rows is not None:
                        out.append(AlignedEquation(aligned_rows(rows, spec.body), self.equation_no, spec))
                except (MathError, RecursionError, IndexError, TypeError, ValueError) as e:
                    self.warnings.append(f'equation {self.equation_no} set as text ({e})')
                    fallback = Paragraph(self.conv(f'${b.text}$'), ParagraphStyle('eqf', parent=st.body,
                                                                                    alignment=TA_CENTER,
                                                                                    firstLineIndent=0))
                    out.append(Equation(None, self.equation_no, spec, fallback))
                prev = 'equation'
                continue
            if b.kind == 'float':
                if b.float_id in self.numbers and b.float_id not in self._anchored:
                    self._anchored.add(b.float_id)
                    out.append(FloatAnchor(b.float_id))
                continue
            if b.kind == 'table_md':
                # Generation turns a markdown (or $$\begin{array}) table into a numbered float, or
                # drops it when its numbers are not in the research data. One still here was
                # typed in an edit, or predates that: set it as a table, not as raw text.
                grid = [[c.strip() for c in r.strip().strip('|').split('|')] for r in b.items]
                grid = [r for r in grid if not all(re.fullmatch(r':?-{2,}:?', c) or not c for c in r)]
                if len(grid) >= 2 and len(grid[0]) >= 2:
                    width = len(grid[0])
                    rows = [(r + [''] * width)[:width] for r in grid[1:]]
                    table = self.table_flowable({'columns': grid[0], 'rows': rows})
                    table.spaceBefore = table.spaceAfter = spec.eq_before
                    out.append(table)
                    prev = 'equation'
                continue
        return out

    def references_flowables(self):
        spec, st = self.spec, self.st
        refs = sorted(self.references, key=lambda r: r.get('position') or 0)
        if not refs:
            return []
        if self.mode == 'IEEE':
            out = [Paragraph(small_caps('References', spec.h1_size), st.ref_head)]
            widest = max(stringWidth(f"[{r.get('position')}]", spec.font, spec.ref_size) for r in refs)
            label_right = spec.ref_label_x + max(widest, stringWidth('[10]', spec.font, spec.ref_size))
            if len(refs) < 10:
                label_right = spec.ref_label_x + stringWidth('[1]', spec.font, spec.ref_size)
            text_x = max(spec.ref_text_x, label_right + 5.8)
            for i, r in enumerate(refs):
                style = st.ref if i else ParagraphStyle('ref0', parent=st.ref, spaceBefore=0)
                out.append(RefEntry(f"[{r.get('position')}]", ieee_reference_markup(r), style, label_right, text_x))
            return out
        out = [Paragraph('References', st.h1)]
        widest = max(stringWidth(f"{r.get('position')}.", spec.font, spec.ref_size) for r in refs)
        label_right = widest + 2
        text_x = label_right + 4.5
        for i, r in enumerate(refs):
            style = st.ref if i else ParagraphStyle('ref0', parent=st.ref, spaceBefore=0)
            out.append(RefEntry(f"{r.get('position')}.", springer_reference_markup(r), style, label_right, text_x))
        return out

    # ----------------------------------------------------------- front matter

    def abstract_flowables(self):
        spec, st = self.spec, self.st
        out = []
        abstract = clean_abstract(self.sections.get('abstract', ''))
        keywords = clean_keywords(self.sections.get('keywords', ''))
        if self.mode == 'IEEE':
            if abstract:
                out.append(self.para(f'<i>Abstract</i>—{self.conv(abstract, spec.abstract_size)}', st.abstract))
            if keywords:
                out.append(Paragraph(f'<i>Keywords</i>—{esc(keywords)}', st.keywords))
            return out
        if abstract:
            out.append(self.para(f'<b>Abstract.</b> {self.conv(abstract, spec.abstract_size)}', st.abstract))
        if keywords:
            kw = ' · '.join(k.strip() for k in keywords.split(',') if k.strip())
            out.append(Paragraph(f'<b>Keywords:</b> {esc(kw)}', st.keywords))
        return out

    def lncs_front(self):
        st = self.st
        out = [Paragraph(esc(self.title), st.title)]
        if self.authors:
            insts, inst_of = [], []
            for a in self.authors:
                affil = ', '.join(x for x in (sanitize(a.get('department') or '').strip(),
                                              sanitize(a.get('institution') or '').strip()) if x)
                if affil and affil not in insts:
                    insts.append(affil)
                inst_of.append(insts.index(affil) + 1 if affil else None)
            multi = len(insts) > 1
            names = []
            for a, k in zip(self.authors, inst_of):
                sup = f'<super rise="3" size="6.5">{k}</super>' if (multi and k) else ''
                # A name never breaks across lines (as `~` in LaTeX).
                names.append(esc(' '.join(a['name'].split())).replace(' ', '&nbsp;') + sup)
            out.append(Paragraph(_join_names(names), st.authors))
            for k, inst in enumerate(insts, start=1):
                lead = f'<super rise="3" size="6">{k}</super> ' if multi else ''
                out.append(Paragraph(lead + esc(inst), st.institute))
                mails = [a.get('email', '').strip() for a, i in zip(self.authors, inst_of) if i == k and a.get('email')]
                if mails:
                    out.append(Paragraph(esc(', '.join(mails)), st.email))
            orphan = [a.get('email', '').strip() for a, i in zip(self.authors, inst_of) if i is None and a.get('email')]
            if orphan:
                out.append(Paragraph(esc(', '.join(orphan)), st.email))
        return out

    # ----------------------------------------------------------------- story

    def story(self):
        self._anchored = set()
        self.equation_no = 0
        self.warnings = []
        self.conv.math_failed = 0
        out = []
        if self.mode == 'SPRINGER':
            out += self.lncs_front()
        out += self.abstract_flowables()
        number = 0
        for key in BODY_KEYS:
            if key in self.sections:
                number += 1
                out += self.section_flowables(key, number)
        out.append(FloatBarrier())
        out += self.references_flowables()
        out.append(FloatBarrier())
        return out

    # ------------------------------------------------------------- page art

    def ieee_title_layout(self):
        """Title lines and author cells, and where the columns start on page 1."""
        spec = self.spec
        lines = _wrap(self.title, spec.font, spec.title_size, spec.title_width)
        y = spec.title_baseline + spec.title_leading * (len(lines) - 1)
        cells = []
        if self.authors:
            y += spec.author_gap_title
            per_row = 3
            rows = [self.authors[i:i + per_row] for i in range(0, len(self.authors), per_row)]
            for r, row in enumerate(rows):
                if len(self.authors) <= 3:
                    x0 = spec.frame_x[0] + (spec.title_width - len(row) * spec.author_cell) / 2
                else:
                    x0 = spec.frame_x[0]
                bottoms = []
                for i, a in enumerate(row):
                    cx = x0 + spec.author_cell * (i + 0.5)
                    entries = [(sanitize(a['name'].strip()), spec.bold, y)]
                    yy = y + spec.affil_first - spec.affil_leading
                    for part in (a.get('department'), a.get('institution'), a.get('location') or a.get('city')):
                        part = sanitize((part or '').strip())
                        if not part:
                            continue
                        for ln in _even_wrap(part, spec.font, spec.body, spec.author_cell - 8):
                            yy += spec.affil_leading
                            entries.append((ln, spec.font, yy))
                    if a.get('email'):
                        yy += spec.email_gap
                        entries.append((sanitize(a['email'].strip()), 'Courier', yy))
                    cells.append((cx, entries))
                    bottoms.append(yy)
                y = max(bottoms)
                if r < len(rows) - 1:
                    y += spec.author_row_gap
        else:
            y += 10
        abstract_baseline = y + spec.abstract_gap
        frame_top = abstract_baseline - spec.abstract_size
        return lines, cells, frame_top

    def draw_ieee_title(self, canv, doc):
        spec = self.spec
        H = spec.page[1]
        lines, cells, _ = self._title_layout
        canv.saveState()
        canv.setFillColorRGB(0, 0, 0)
        canv.setFont(spec.font, spec.title_size)
        cx = spec.frame_x[0] + spec.title_width / 2
        for i, ln in enumerate(lines):
            canv.drawCentredString(cx, H - (spec.title_baseline + i * spec.title_leading), ln)
        for x, entries in cells:
            for text, font, y in entries:
                size = spec.body
                width = stringWidth(text, font, size)
                if width > spec.author_cell - 2:
                    size = size * (spec.author_cell - 2) / width
                canv.setFont(font, size)
                canv.drawCentredString(x, H - y, text)
        canv.restoreState()

    def draw_lncs_header(self, canv, doc):
        spec = self.spec
        W, H = spec.page
        page = doc.page
        x0 = spec.frame_x[0]
        y = H - spec.top + 24.0
        canv.saveState()
        canv.setFont(spec.font, spec.head_size)
        canv.setFillColorRGB(0, 0, 0)
        if page % 2 == 0:
            canv.drawString(x0, y, str(page))
            canv.drawString(x0 + 22, y, sanitize(_short_authors(self.authors)))
        else:
            title = sanitize(_short_title(self.title))
            canv.drawRightString(x0 + spec.col_w - 22, y, title)
            canv.drawRightString(x0 + spec.col_w, y, str(page))
        canv.restoreState()

    # ----------------------------------------------------------------- build

    def build(self):
        spec = self.spec
        if self.mode == 'IEEE':
            self._title_layout = self.ieee_title_layout()
            first_top = self._title_layout[2]
            title_drawer, header_drawer = self.draw_ieee_title, (lambda c, d: None)
        else:
            first_top = spec.top
            title_drawer, header_drawer = (lambda c, d: None), self.draw_lncs_header
        order = self._reading_order()
        targets = {}
        result, doc = None, None
        passes = 0

        def run(targets, balance=None):
            buf = io.BytesIO()
            d = PaperDoc(buf, spec, self.float_flowable, order, dict(targets), first_top, title_drawer,
                         header_drawer, balance=balance, title=self.title,
                         author=', '.join(a['name'] for a in self.authors),
                         creator='Kraper', subject=f'{self.mode} formatted paper')
            d.build(self.story())
            return d, buf.getvalue()

        for passes in range(1, MAX_PASSES + 1):
            doc, result = run(targets)
            new = self._next_targets(doc, order, targets)
            if new == targets:
                break
            targets = new
        if spec.columns == 2:
            doc, result = self._balance(run, targets, doc, result)
        placements = {}
        for fid in order:
            where = doc.placed.get(fid)
            if isinstance(where, tuple):
                box = doc.intext_boxes.get(fid)
                placements[fid] = {'page': getattr(box, 'drawn_page', None) or doc.page_of(where[1]) + 1,
                                   'position': 'in text'}
            elif where is not None:
                col = where % spec.columns
                placements[fid] = {'page': doc.page_of(where) + 1,
                                   'position': 'top of ' + (('left', 'right')[col] + ' column' if spec.columns == 2
                                                            else 'page')}
        report = {'pages': doc.page, 'passes': passes, 'floats': placements, 'warnings': self.warnings,
                  'math_inline_fallbacks': self.conv.math_failed}
        return result, report

    def _balance(self, run, targets, doc, result):
        """
        Even out the two columns of the last page (IEEE asks for it): the
        shortest column height that keeps the page count and every float where
        it was, found by bisection.
        """
        pages = doc.page
        last_frames = [i for i in range(pages * 2 - 2, pages * 2)]
        if doc.frame_index < last_frames[0] or doc.frame_index != last_frames[1] and doc.frame_index != last_frames[0]:
            return doc, result
        placed = dict(doc.placed)
        full = self.spec.frame_h if pages > 1 else self._title_frame_height()
        lo, hi = 2 * self.spec.leading, full
        best = None
        for _ in range(9):
            mid = (lo + hi) / 2
            try:
                d, r = run(targets, balance=(pages, mid))
                ok = d.page == pages and d.placed == placed
            except Exception:
                ok = False
            if ok:
                best, hi = (d, r), mid
            else:
                lo = mid
            if hi - lo < 1.0:
                break
        return best if best else (doc, result)

    def _title_frame_height(self):
        H = self.spec.page[1]
        bottom = H - self.spec.top - self.spec.frame_h
        return H - self._title_layout[2] - bottom

    def _reading_order(self):
        return [fid for fid, _ in sorted(self.numbers.items(), key=lambda kv: kv[1]['pos'])]

    def _next_targets(self, doc, order, targets):
        new = dict(targets)
        prev = 0
        for fid in order:
            anchor = doc.anchor_frames.get(fid)
            if anchor is None:
                continue
            want = max(anchor, doc.first_float_frame, prev)
            placed = doc.placed.get(fid)
            cur = new.get(fid)
            if cur is None:
                new[fid] = want
            elif isinstance(placed, int) and doc.page_of(placed) < doc.page_of(anchor):
                new[fid] = max(cur, anchor)            # never before the page that introduces it
            else:
                new[fid] = max(cur, prev)
            prev = new[fid]
        return new


class _Scaled(Flowable):
    def __init__(self, inner, scale):
        super().__init__()
        self.inner, self.scale = inner, scale

    def wrap(self, aw, ah):
        w, h = self.inner.wrap(aw / self.scale, ah / self.scale)
        self.w, self.h = w * self.scale, h * self.scale
        return self.w, self.h

    def draw(self):
        self.canv.saveState()
        self.canv.scale(self.scale, self.scale)
        self.inner.drawOn(self.canv, 0, 0)
        self.canv.restoreState()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SMALL = {'a', 'an', 'and', 'as', 'at', 'but', 'by', 'for', 'in', 'nor', 'of', 'on', 'or', 'the', 'to', 'vs',
          'via', 'with', 'from', 'into'}


def _title_words(text):
    words = text.split()
    out = []
    for i, w in enumerate(words):
        if i and w.lower() in _SMALL:
            out.append(w.lower())
        elif w[:1].islower():
            out.append(w[:1].upper() + w[1:])
        else:
            out.append(w)
    return ' '.join(out)


def _short(cell):
    return len(cell) <= 14


def _wrap(text, font, size, width):
    words = text.split()
    lines, cur = [], ''
    for w in words:
        trial = f'{cur} {w}'.strip()
        if stringWidth(trial, font, size) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    # Balance the last two lines a little, as a typesetter would.
    if len(lines) >= 2 and stringWidth(lines[-1], font, size) < width * 0.35:
        a, b = lines[-2].split(), lines[-1].split()
        while len(a) > 2 and stringWidth(' '.join([a[-1]] + b), font, size) < stringWidth(' '.join(a[:-1]), font, size):
            b.insert(0, a.pop())
        lines[-2], lines[-1] = ' '.join(a), ' '.join(b)
    return lines


def _even_wrap(text, font, size, width):
    """Fewest lines that fit, with the breaks chosen so the longest line is as short as possible."""
    words = text.split()
    n = len(_wrap(text, font, size, width))
    if n <= 1 or len(words) > 24:
        return _wrap(text, font, size, width)
    best, best_w = None, None

    def go(start, left, acc):
        nonlocal best, best_w
        if left == 1:
            line = ' '.join(words[start:])
            lines = acc + [line]
            widths = [stringWidth(l, font, size) for l in lines]
            if max(widths) > width:
                return
            # Prefer a top-heavy shape (each line no shorter than the next), then the narrowest.
            key = (any(a < b for a, b in zip(widths, widths[1:])), max(widths))
            if best_w is None or key < best_w:
                best, best_w = lines, key
            return
        for end in range(start + 1, len(words) - left + 2):
            line = ' '.join(words[start:end])
            if stringWidth(line, font, size) > width:
                break
            go(end, left - 1, acc + [line])
    go(0, n, [])
    return best or _wrap(text, font, size, width)


def _join_names(names):
    if len(names) <= 1:
        return ''.join(names)
    return ', '.join(names[:-1]) + ' and ' + names[-1] if len(names) == 2 else ', '.join(names[:-1]) + ', and ' + names[-1]


def _initials(given):
    """'Ming-Wei' -> 'M.-W.', 'John Ronald' -> 'J. R.'"""
    out = []
    for part in re.split(r'[\s.]+', given.strip()):
        pieces = [p for p in part.split('-') if p and p[0].isalpha()]
        if pieces:
            out.append('-'.join(p[0].upper() + '.' for p in pieces))
    return ' '.join(out)


def _short_authors(authors):
    if not authors:
        return ''
    def short(name):
        parts = name.strip().split()
        return f"{_initials(' '.join(parts[:-1]))} {parts[-1]}".strip() if len(parts) > 1 else name.strip()
    if len(authors) == 1:
        return short(authors[0]['name'])
    if len(authors) == 2:
        return f"{short(authors[0]['name'])} and {short(authors[1]['name'])}"
    return f"{short(authors[0]['name'])} et al."


def _short_title(title):
    if len(title) <= 70:
        return title
    cut = title[:70].rsplit(' ', 1)[0].rstrip(':,;')
    return cut + '…'


def _ref_parts(ref):
    raw = re.sub(r'^\s*\[\d+\]\s*', '', ref.get('raw_citation') or '').strip()
    return raw


def ieee_reference_markup(ref):
    """
    IEEE: the stored citation (already in IEEE order), venue in italics, "et al."
    in italics. An entry with no venue gets its DOI (or URL) so it can be traced.
    """
    raw = _ref_parts(ref)
    venue = (ref.get('venue') or '').strip()
    markup = esc(raw)
    markup = re.sub(r'"([^"]+)"', lambda m: '“' + m.group(1) + '”', markup)
    markup = re.sub(r'\bet al\.', '<i>et al.</i>', markup)
    if venue and esc(venue) in markup:
        markup = markup.replace(esc(venue), f'<i>{esc(venue)}</i>', 1)
    doi = (ref.get('doi') or '').strip()
    if not venue and doi and doi.lower() not in raw.lower():
        markup = markup.rstrip('.') + f', doi: {esc(doi)}.'
    elif not venue and not doi and ref.get('url') and ref['url'] not in raw:
        markup = (markup if markup.endswith('.') else markup + '.') + f' [Online]. Available: {esc(ref["url"])}'
    return markup


def springer_reference_markup(ref):
    """Springer LNCS (splncs04): Surname, I., Surname, I.: Title. Venue Vol(No), pages (Year). DOI"""
    raw = _ref_parts(ref)
    if ref.get('source') == 'manual':                # written by the author in the LaTeX editor
        return esc(raw)
    names = [n.strip() for n in (ref.get('authors') or '').split(';') if n.strip()]
    authors = []
    for n in names[:6]:
        parts = n.split()
        authors.append(f"{parts[-1]}, {_initials(' '.join(parts[:-1]))}" if len(parts) > 1 else parts[0])
    if len(names) > 6:
        author_text = ', '.join(authors[:3]) + ', et al.'
    else:
        author_text = ', '.join(authors)
    title = (ref.get('title') or '').strip().rstrip('.')
    if not title:
        m = re.search(r'"([^"]+?)[,.]?"', raw)
        title = m.group(1) if m else raw
    venue = (ref.get('venue') or '').strip()
    vol = re.search(r'vol\.\s*([\w-]+)', raw)
    no = re.search(r'no\.\s*([\w-]+)', raw)
    pages = re.search(r'pp\.\s*([\d–-]+)', raw)
    year = ref.get('year') or (re.search(r'\b(19|20)\d{2}\b', raw).group(0) if re.search(r'\b(19|20)\d{2}\b', raw) else '')
    out = ''
    if author_text:
        out += esc(author_text).rstrip('.') + '.: ' if author_text.endswith('.') else esc(author_text) + ': '
    out += esc(title) + '.'
    if venue:
        tail = f' {esc(venue)}'
        if vol:
            tail += f' <b>{esc(vol.group(1))}</b>'
            if no:
                tail += f'({esc(no.group(1))})'
        if pages:
            tail += f', {esc(pages.group(1))}'
        out += tail
    if year:
        out += f' ({esc(str(year))})'
    out = out.rstrip('.') + '.'
    doi = (ref.get('doi') or '').strip()
    if doi:
        out += f' https://doi.org/{esc(doi)}'
    elif ref.get('url'):
        out += f' {esc(ref["url"])}'
    return out


def render_pdf(bundle, figures=None, mode='IEEE'):
    """(pdf bytes, report). mode: 'IEEE' or 'SPRINGER'."""
    if mode not in SPECS:
        raise ValueError(f'unsupported format {mode!r}')
    return Builder(bundle, figures, mode).build()
