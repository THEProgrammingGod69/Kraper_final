"""
Block structure of a section's text, shared by the figure placement step and
the typesetter so both see the same paragraphs.

Section text is light markdown as the generator writes it:
  * blocks are separated by blank lines; inside a block every line is its own
    paragraph (the review view renders it the same way);
  * "### Title", "## Title", "A. Title", "3.1 Title", "**Title**" or a short
    bare Title Case line followed by text is a subsection heading;
  * "- item", "* item", "1. item", "1) item" lines are list items;
  * a line that is only "$$ ... $$" (or "\\[ ... \\]") is a display equation;
  * a display equation may also span lines ("$$", "\\begin{aligned}", rows, "\\end{aligned}", "$$");
  * a line of only dashes, equals signs, underscores or asterisks is a markdown rule or a
    setext underline: it is dropped, and the short line it underlines becomes a heading;
  * "[[FIGURE id]]" / "[[TABLE id]]" alone on a line is a float marker.

Each block keeps its character span in the original text, so callers can
splice text in without disturbing anything else.
"""

import re
from dataclasses import dataclass, field

from core.figures.markers import FLOAT_LINE

HEADING = re.compile(r'^\s*(?:#{1,4}\s+(.+?)|([A-H])[.)]\s+([A-Z][^.\n]{2,80}?)|\d{1,2}(?:\.\d{1,2})+\.?\s+([A-Z][^.\n]{2,80}?))\s*:?\s*$')
_SMALL = {'a', 'an', 'the', 'and', 'but', 'or', 'nor', 'for', 'so', 'yet', 'as', 'at', 'by', 'in', 'of', 'off',
          'on', 'per', 'to', 'up', 'via', 'vs', 'vs.', 'with', 'from', 'into', 'over', 'under'}
BOLD_HEADING = re.compile(r'^\s*\*\*([^*\n]{3,80}?)\*\*\s*:?\s*$')
LIST_ITEM = re.compile(r'^\s*(?:[-*•]|\d{1,2}[.)])\s+')
ORDERED = re.compile(r'^\s*\d{1,2}[.)]\s+')
DISPLAY_MATH = re.compile(r'^\s*(?:\$\$(.+?)\$\$|\\\[(.+?)\\\])\s*(?:\((\d{1,3})\))?\s*[.,]?\s*$', re.S)
PIPE_ROW = re.compile(r'^\s*\|.*\|\s*$')
RULE = re.compile(r'^\s*([-=_*~])(?:\s*\1){2,}\s*$')        # ---  ===  ***  ___
MATH_SPAN = 40              # lines a multi-line $$ ... $$ block may span


@dataclass
class Block:
    kind: str                 # heading | para | list | equation | float | table_md
    start: int
    end: int
    text: str
    items: list = field(default_factory=list)     # list items / table rows
    ordered: bool = False
    level: int = 2            # heading level
    float_kind: str = ''      # FIGURE | TABLE
    float_id: str = ''


def plain_heading(line):
    """A short bare Title Case line ("Comparison Baselines") used as a subheading."""
    words = line.strip().split()
    if not 1 <= len(words) <= 7 or len(line.strip()) > 64:
        return False
    if re.search(r'[.,;:!?)\]"\'”]$', line.strip()) or re.search(r'[\x00$\[\]|=<>]', line):
        return False
    return words[0][:1].isupper() and all(w[:1].isupper() or w.lower() in _SMALL or not w[:1].isalpha()
                                          for w in words)


def _lines(text):
    pos = 0
    for line in text.split('\n'):
        yield pos, pos + len(line), line
        pos += len(line) + 1


def parse(text):
    """Blocks of `text` in order. Never raises."""
    text = text or ''
    blocks = []
    lines = list(_lines(text))
    i = 0
    while i < len(lines):
        s, e, line = lines[i]
        stripped = line.strip()
        if not stripped or RULE.fullmatch(line):
            i += 1
            continue

        m = FLOAT_LINE.fullmatch(line)
        if m:
            blocks.append(Block('float', s, e, stripped, float_kind=m.group(1), float_id=m.group(2)))
            i += 1
            continue

        # Display equation, possibly spread over several lines ($$ on its own line).
        if stripped.startswith(('$$', '\\[')):
            closer = '$$' if stripped.startswith('$$') else '\\]'
            joined, body_end = stripped, None
            if closer in stripped[2:]:
                body_end = i
            else:
                for j in range(i + 1, min(i + MATH_SPAN, len(lines))):
                    joined += ' ' + lines[j][2].strip()
                    if closer in lines[j][2]:
                        body_end = j
                        break
            if body_end is not None:
                dm = DISPLAY_MATH.fullmatch(joined)
                if dm:
                    tex = (dm.group(1) or dm.group(2)).strip()
                    grid = array_table(tex)
                    if grid:
                        # A table drawn as $$\begin{array}...$$: a markdown table, which
                        # placement turns into a numbered TABLE (or drops if ungrounded).
                        rows = [grid[0], ['---'] * len(grid[0])] + grid[1:]
                        pipe = ['| ' + ' | '.join(c.replace('|', '/') for c in r) + ' |' for r in rows]
                        blocks.append(Block('table_md', s, lines[body_end][1], '\n'.join(pipe), items=pipe))
                    else:
                        blocks.append(Block('equation', s, lines[body_end][1], tex,
                                            items=[dm.group(3)] if dm.group(3) else []))
                    i = body_end + 1
                    continue

        # Setext heading: a short line underlined with === or ---.
        if (i + 1 < len(lines) and RULE.fullmatch(lines[i + 1][2]) and lines[i + 1][2].strip()[0] in '=-'
                and len(stripped.split()) <= 12 and not re.search(r'[.;:,]$', stripped)
                and not LIST_ITEM.match(line) and not HEADING.fullmatch(line)):
            blocks.append(Block('heading', s, e, stripped.strip('#*').strip(), level=3))
            i += 2
            continue

        h = HEADING.fullmatch(line)
        if h:
            title = (h.group(1) or h.group(3) or h.group(4)).strip().strip('*').strip()
            level = 3 if line.lstrip().startswith('###') or h.group(2) or h.group(4) else 2
            if line.lstrip().startswith('####'):
                level = 4
            blocks.append(Block('heading', s, e, title, level=level))
            i += 1
            continue
        b = BOLD_HEADING.fullmatch(line)
        if b and len(b.group(1).split()) <= 9:
            blocks.append(Block('heading', s, e, b.group(1).strip(), level=3))
            i += 1
            continue

        nxt = next((ln for _, _, ln in lines[i + 1:] if ln.strip()), None)
        if nxt is not None and plain_heading(line) and not LIST_ITEM.match(line)                 and not FLOAT_LINE.fullmatch(nxt) and not plain_heading(nxt):
            blocks.append(Block('heading', s, e, stripped, level=3))
            i += 1
            continue

        if PIPE_ROW.match(line):
            j = i
            rows = []
            while j < len(lines) and PIPE_ROW.match(lines[j][2]):
                rows.append(lines[j][2])
                j += 1
            if len(rows) >= 2:
                blocks.append(Block('table_md', s, lines[j - 1][1], '\n'.join(rows), items=rows))
                i = j
                continue

        if LIST_ITEM.match(line):
            j = i
            items = []
            ordered = bool(ORDERED.match(line))
            while j < len(lines) and LIST_ITEM.match(lines[j][2]):
                items.append((lines[j][0] + len(LIST_ITEM.match(lines[j][2]).group(0)), lines[j][1]))
                j += 1
            blocks.append(Block('list', s, lines[j - 1][1], text[s:lines[j - 1][1]], items=items, ordered=ordered))
            i = j
            continue

        blocks.append(Block('para', s, e, line))
        i += 1
    return blocks


_ARRAY = re.compile(r'^\\begin\{(array|tabular)\}(?:\{[^{}]*\})?(.*)\\end\{\1\}$', re.S)
_RULES = re.compile(r'\\(?:hline|toprule|midrule|bottomrule|cline\{[^}]*\})')
_TEXTISH = re.compile(r'\\(?:text|textbf|textit|textrm|mathrm|mathbf|operatorname)\s*\{([^{}]*)\}')


_CELL_SYMBOLS = {'pm': '±', 'times': '×', 'leq': '≤', 'le': '≤', 'geq': '≥', 'ge': '≥', 'approx': '≈',
                 'sim': '~', 'cdot': '·', 'checkmark': '✓', 'uparrow': '↑', 'downarrow': '↓', 'infty': '∞'}


def _array_cell(cell):
    """One cell of an array table as plain text (table cells are set as text, not math)."""
    c = _TEXTISH.sub(r'\1', cell).replace('\\%', '%').replace('\\&', '&').replace('\\_', '_').replace('$', '')
    c = re.sub(r'\\[,;:! ]|~', ' ', c)
    c = re.sub(r'\\([A-Za-z]+)', lambda m: _CELL_SYMBOLS.get(m.group(1), ''), c)
    c = re.sub(r'[{}]', '', c)
    return re.sub(r'\s+', ' ', c).strip()


def array_table(tex):
    """
    [header, row, ...] when a display equation is really a table (\\begin{array} or
    \\begin{tabular} with at least two columns and two data rows), else None.
    """
    m = _ARRAY.match((tex or '').strip())
    if not m:
        return None
    rows = []
    for raw in re.split(r'\\\\(?:\s*\[[^\]]{0,12}\])?', _RULES.sub(' ', m.group(2))):
        if not raw.strip():
            continue
        rows.append([_array_cell(c) for c in raw.split('&')])
    width = max((len(r) for r in rows), default=0)
    if width < 2 or len(rows) < 3:
        return None
    return [r + [''] * (width - len(r)) for r in rows]


def paragraphs(text):
    return [b for b in parse(text) if b.kind == 'para']


def word_count(text):
    return len(re.findall(r'[A-Za-z0-9]+', text or ''))
