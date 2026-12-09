"""
Markers that tie figures and tables to the section text.

Two tokens live in a section's content, both written by core/figures/placement.py
and both editable by the user like any other text:

    [[FIGURE fig1]]     on a line of its own: the float belongs right after
    [[TABLE tab1]]      the paragraph above it (the typesetter decides the
                        final position: top of that column or the next one)

    [[ref:fig1]]        inline, where the text refers to it. Rendered as
                        "Fig. 1", "TABLE I" style labels depend on the format.

Numbers are never stored. They are assigned at render time in reading order,
so moving a marker or switching IEEE <-> Springer renumbers everything
consistently (IEEE: Fig. 1, Table I; Springer: Fig. 1, Table 1).

The same rules are implemented in frontend/lib/figures.ts; keep them in step.
"""

import re

FLOAT_LINE = re.compile(r'^\s*\[\[(FIGURE|TABLE)\s+([a-z][a-z0-9_]{0,23})\]\]\s*$', re.M)
FLOAT_ANY = re.compile(r'\[\[(FIGURE|TABLE)\s+([a-z][a-z0-9_]{0,23})\]\]')
REF = re.compile(r'\[\[ref:([a-z][a-z0-9_]{0,23})\]\]')
ANY_TOKEN = re.compile(r'\[\[(?:FIGURE |TABLE |ref:)[a-z][a-z0-9_]{0,23}\]\]')

# Legacy placeholder emitted by older prompts; rendered as an empty figure frame.
LEGACY_IMAGE = re.compile(r'\*{0,2}[ \t]*`?\[[ \t]*IMAGE\s+SUGGESTION\s*:\s*([^\]\n]+?)\]`?[ \t]*\*{0,2}', re.I)

_ROMAN = [(1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'), (100, 'C'), (90, 'XC'),
          (50, 'L'), (40, 'XL'), (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I')]


def roman(n):
    out = ''
    for value, numeral in _ROMAN:
        while n >= value:
            out += numeral
            n -= value
    return out


def float_marker(item):
    return f"[[{'TABLE' if item['kind'] == 'table' else 'FIGURE'} {item['id']}]]"


def ref_token(item_id):
    return f'[[ref:{item_id}]]'


def strip_tokens(text):
    """Text without any figure tokens (for word counts, plain exports)."""
    text = FLOAT_LINE.sub('', text or '')
    return REF.sub('', text)


def number_floats(sections, items):
    """
    Assign numbers in the order the floats stand in the text.

    sections: [(section_key, content)] in display order.
    items: figure store items ({id, kind, ...}).
    Returns {id: {'kind', 'number', 'section_key', 'pos'}} for every item that
    appears in the text. An item stands where its [[FIGURE id]] / [[TABLE id]]
    marker is; one without a marker stands after the paragraph of its first
    [[ref:id]] (the typesetter anchors it there); one with neither is not part
    of the paper. Numbering by position means floats, which keep their order
    on the page, are always numbered 1, 2, 3 down the paper.
    """
    known = {it['id']: it for it in items or []}
    where = {}
    for si, (key, content) in enumerate(sections):
        for m in FLOAT_ANY.finditer(content or ''):
            if m.group(2) in known and m.group(2) not in where:
                where[m.group(2)] = ((si, m.start(), 0), key)
    for si, (key, content) in enumerate(sections):
        for m in REF.finditer(content or ''):
            if m.group(1) in known and m.group(1) not in where:
                end = (content or '').find('\n', m.end())
                where[m.group(1)] = ((si, len(content) if end < 0 else end, 1), key)
    counters = {'figure': 0, 'table': 0}
    numbers = {}
    for item_id, (pos, key) in sorted(where.items(), key=lambda kv: kv[1][0]):
        kind = known[item_id]['kind']
        counters[kind] += 1
        numbers[item_id] = {'kind': kind, 'number': counters[kind], 'section_key': key, 'pos': list(pos)}
    return numbers


def label(kind, number, mode='IEEE', in_text=True, sentence_start=False):
    """
    'Fig. 3' / 'Table IV' (IEEE text) / 'TABLE IV' (IEEE caption) / 'Table 4'
    (Springer). IEEE keeps "Fig." even at the start of a sentence; Springer
    spells out "Figure" there.
    """
    if kind == 'figure':
        return f'Figure {number}' if (sentence_start and mode != 'IEEE') else f'Fig. {number}'
    if mode == 'IEEE':
        return f"{'Table' if in_text else 'TABLE'} {roman(number)}"
    return f'Table {number}'


_SENTENCE_START = re.compile(r'(?:^|[.!?]["”\')\]]?\s+|\n\s*)$')


def resolve_refs(text, numbers, mode='IEEE', missing='?'):
    """Replace [[ref:id]] with its label; unknown ids become 'Fig. ?'-style text."""
    text = text or ''

    def sub(m):
        info = numbers.get(m.group(1))
        if not info:
            kind = 'table' if m.group(1).startswith('tab') else 'figure'
            return ('Table ' if kind == 'table' else 'Fig. ') + missing
        start = bool(_SENTENCE_START.search(text[max(0, m.start() - 4):m.start()])) or m.start() == 0
        return label(info['kind'], info['number'], mode, sentence_start=start)
    return REF.sub(sub, text)
