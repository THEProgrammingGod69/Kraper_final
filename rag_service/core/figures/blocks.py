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
        if not stripped:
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
                for j in range(i + 1, min(i + 8, len(lines))):
                    joined += ' ' + lines[j][2].strip()
                    if closer in lines[j][2]:
                        body_end = j
                        break
            if body_end is not None:
                dm = DISPLAY_MATH.fullmatch(joined)
                if dm:
                    blocks.append(Block('equation', s, lines[body_end][1], (dm.group(1) or dm.group(2)).strip(),
                                        items=[dm.group(3)] if dm.group(3) else []))
                    i = body_end + 1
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


def paragraphs(text):
    return [b for b in parse(text) if b.kind == 'para']


def word_count(text):
    return len(re.findall(r'[A-Za-z0-9]+', text or ''))
