"""
Where each figure and table goes in the text.

Model III plans the floats while the sections are being written, so it cannot
know the final paragraphs. Once Model I is done, this step reads the text and
anchors every float to the paragraph that discusses it:

1. Clean-up. Old "[IMAGE SUGGESTION: ...]" lines are removed. Numbered
   mentions the generator wrote on its own ("as shown in Fig. 3", "Table II")
   point at floats that may not exist: they are re-pointed at a planned float
   of the same kind in that section, or removed. A markdown pipe table in the
   text becomes a real table if its numbers are in the researcher's data,
   otherwise it is dropped (a table of invented results must not reach print).

2. Scoring. For every float and every candidate paragraph (body paragraphs of
   at least MIN_ANCHOR_WORDS words in a section where that kind of float
   belongs) the score is
       semantic similarity (embedding cosine of the float's caption and labels
                            against the paragraph; word overlap without an embedder)
     + section prior     (1.0 in the section Model III chose, 0.45 in a related one)
     + position prior    (up to 0.06 for paragraphs early in their section, so
                          a figure tends to appear where the topic is introduced)

3. Assignment. The anchors are chosen jointly to maximise the total score with
   at most one float per paragraph and a per-section cap (half the section's
   paragraphs, at least one), so floats spread out instead of piling up. With
   at most six floats and the top candidates per float this is an exact
   branch-and-bound search, not a greedy pass.

4. Insertion. A sentence citing the float ("Fig. 1 illustrates the workflow of
   the proposed approach.") is appended to its anchor paragraph and the float
   marker goes on its own line right after that paragraph. The typesetter then
   floats it to the top of that column or the next, as LaTeX would.
"""

import logging
import re

from config.sections import SECTIONS_BY_KEY
from core.figures import blocks as blk
from core.figures.markers import LEGACY_IMAGE, float_marker, ref_token
from core.figures.planner import _grounded, clean_caption, numbers_in, validate_table

logger = logging.getLogger(__name__)

MIN_ANCHOR_WORDS = 18
TOP_CANDIDATES = 6
BODY = ('introduction', 'related_work', 'problem_formulation', 'methodology', 'experimental_setup',
        'system_architecture', 'results_and_discussion', 'limitations_and_future_scope', 'conclusion')
RELATED = {
    'figure': {
        'methodology': ('system_architecture', 'problem_formulation', 'experimental_setup'),
        'system_architecture': ('methodology', 'experimental_setup'),
        'experimental_setup': ('methodology', 'results_and_discussion'),
        'problem_formulation': ('methodology',),
        'related_work': ('introduction', 'methodology'),
        'results_and_discussion': ('experimental_setup',),
    },
    'table': {
        'results_and_discussion': ('experimental_setup', 'conclusion'),
        'experimental_setup': ('results_and_discussion', 'methodology'),
        'related_work': ('introduction', 'results_and_discussion'),
        'methodology': ('experimental_setup', 'system_architecture'),
        'problem_formulation': ('methodology',),
        'system_architecture': ('methodology',),
    },
}

_STOP = set('''a an the of for in on to and or with by from as at is are was were be been being this that these
those it its into via using use used which their there than then such can may will would should could has have
had not no also more most other over under each per our we they paper proposed approach method system model'''.split())

_NUMBERED = r'(?:Fig(?:ure)?s?\.?|Tables?)\s*(?:\d+|[IVXLC]+)\b(?:\s*(?:and|,|–|-)\s*(?:\d+|[IVXLC]+)\b)*'
_PAREN_MENTION = re.compile(r'\s*\((?:see\s+|cf\.\s+|as\s+(?:shown|illustrated)\s+in\s+)?' + _NUMBERED + r'\)', re.I)
_LEAD_MENTION = re.compile(r'(^|(?<=[.!?]\s))(?:As|as)\s+(?:shown|illustrated|depicted|presented|summari[sz]ed|'
                           r'listed|seen|reported|given|described)\s+in\s+' + _NUMBERED + r'\s*,\s*([a-z])?', re.M)
_ANY_MENTION = re.compile(r'\b(Fig(?:ure)?s?\.?|Tables?)\s*(\d+[a-z]?|[IVXLC]+)\b(?!\s*\])')
_SENTENCE = re.compile(r'[^.!?]*(?:[.!?](?=\s|$)|$)')


# ---------------------------------------------------------------------------
# Item description (what the float is about)
# ---------------------------------------------------------------------------

def describe(item):
    if item['kind'] == 'figure':
        nodes = item['flowchart']['nodes']
        parts = [n['label'] + (f" ({n['detail']})" if n.get('detail') else '') for n in nodes]
        return f"{item['caption']}. " + ', '.join(parts)
    t = item['table']
    cells = [r[0] for r in t['rows']]
    return f"{item['caption']}. {', '.join(t['columns'])}. {', '.join(cells)}"


def _content_words(text):
    return {w for w in re.findall(r'[a-z][a-z0-9-]{2,}', (text or '').lower()) if w not in _STOP}


def _lexical(query, texts):
    q = _content_words(query)
    out = []
    for t in texts:
        w = _content_words(t)
        out.append(len(q & w) / (len(q | w) ** 0.5 * max(1, len(q)) ** 0.5) if q and w else 0.0)
    return out


# ---------------------------------------------------------------------------
# Clean-up of what Model I wrote
# ---------------------------------------------------------------------------

def _caption_from_line(line):
    m = re.match(r'^\s*\**\s*(?:Table|TABLE)\s*[\dIVX]*\s*[:.\-–—]\s*(.+?)\**\s*$', line or '')
    return m.group(1).strip() if m else ''


def _parse_pipe_table(rows):
    cells = []
    for row in rows:
        parts = [c.strip() for c in row.strip().strip('|').split('|')]
        if all(re.fullmatch(r':?-{2,}:?', c) or not c for c in parts):
            continue                     # separator row
        cells.append(parts)
    if len(cells) < 3:
        return None, None
    return cells[0], cells[1:]


def extract_pipe_tables(key, text, known_numbers, hypothetical, next_index):
    """Markdown tables in the text -> (new text, [table items]). Ungrounded tables are dropped."""
    out_items = []
    parsed = blk.parse(text)
    pieces, cursor = [], 0
    for i, b in enumerate(parsed):
        if b.kind != 'table_md':
            continue
        columns, rows = _parse_pipe_table(b.items)
        caption = ''
        # A caption line right above ("Table I: ...") is consumed with the table.
        start = b.start
        if i > 0 and parsed[i - 1].kind == 'para' and _caption_from_line(parsed[i - 1].text):
            caption = _caption_from_line(parsed[i - 1].text)
            start = parsed[i - 1].start
        elif i + 1 < len(parsed) and parsed[i + 1].kind == 'para' and _caption_from_line(parsed[i + 1].text):
            caption = _caption_from_line(parsed[i + 1].text)
        item = None
        if columns:
            item = validate_table({'section': key, 'caption': caption or 'Summary of results',
                                   'columns': columns, 'rows': rows},
                                  next_index + len(out_items), known_numbers, hypothetical)
        pieces.append(text[cursor:start])
        if item and not item.get('dropped_rows'):
            item['section_key'] = key
            item['source'] = 'text'
            out_items.append(item)
            pieces.append(float_marker(item))
        else:
            logger.info("Dropped a markdown table in %s: its numbers are not in the research data", key)
        cursor = b.end
    pieces.append(text[cursor:])
    new = ''.join(pieces)
    # Drop caption lines left below a converted table.
    new = re.sub(r'(\[\[TABLE [a-z0-9_]+\]\])\s*\n\s*\**\s*(?:Table|TABLE)\s*[\dIVX]*\s*[:.\-–—][^\n]*', r'\1', new)
    return new, out_items


def _remove_sentence_with(text, pos):
    """Remove the sentence containing character `pos` (keeps the rest of the paragraph)."""
    line_start = text.rfind('\n', 0, pos) + 1
    line_end = text.find('\n', pos)
    line_end = len(text) if line_end < 0 else line_end
    line = text[line_start:line_end]
    rel = pos - line_start
    offset = 0
    for m in _SENTENCE.finditer(line):
        if not m.group().strip():
            continue
        if m.start() <= rel < m.end():
            sentences_left = len([x for x in _SENTENCE.findall(line) if x.strip()]) - 1
            if sentences_left < 1:
                return text, False
            new_line = (line[:m.start()] + line[m.end():]).strip()
            new_line = re.sub(r'\s{2,}', ' ', new_line)
            return text[:line_start] + new_line + text[line_end:], True
    return text, False


def drop_citing_sentence(text, pos):
    """
    Remove the sentence at `pos` (one that cites a float that does not exist).
    When it is the only sentence of its paragraph the paragraph goes with it,
    rather than printing a sentence with a hole where the label was.
    """
    text, removed = _remove_sentence_with(text, pos)
    if removed:
        return text
    start = text.rfind('\n', 0, pos) + 1
    end = text.find('\n', pos)
    end = len(text) if end < 0 else end + 1
    return re.sub(r'\n{3,}', '\n\n', text[:start] + text[end:]).strip('\n')


def scrub_mentions(text):
    """Remove legacy placeholders and numbered float mentions that are only decoration."""
    text = LEGACY_IMAGE.sub('', text or '')
    text = _PAREN_MENTION.sub('', text)

    def lead(m):
        nxt = m.group(2) or ''
        return m.group(1) + nxt.upper()
    text = _LEAD_MENTION.sub(lead, text)
    text = re.sub(r'[ \t]{2,}', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def repoint_mentions(texts, items_by_section):
    """
    Numbered mentions still left ("are listed in Table II") are pointed at a
    planned float of that kind in the same section, otherwise their sentence
    is removed. Returns {item_id: section_key} of floats that are now referenced.
    """
    referenced = {}
    for key in list(texts):
        text = texts[key]
        guard = 0
        while guard < 20:
            guard += 1
            m = _ANY_MENTION.search(text)
            if not m:
                break
            kind = 'table' if m.group(1).lower().startswith('table') else 'figure'
            candidates = [it for it in items_by_section.get(key, []) if it['kind'] == kind]
            free = [it for it in candidates if it['id'] not in referenced] or candidates
            if free:
                referenced.setdefault(free[0]['id'], key)
                text = text[:m.start()] + ref_token(free[0]['id']) + text[m.end():]
            else:
                text, removed = _remove_sentence_with(text, m.start())
                if not removed:   # the only sentence of its paragraph: neutral wording instead
                    word = 'the table' if kind == 'table' else 'the figure'
                    text = text[:m.start()] + word + text[m.end():]
        texts[key] = text
    return referenced


# ---------------------------------------------------------------------------
# Reference sentences
# ---------------------------------------------------------------------------

def _phrase(caption):
    """Caption as a noun phrase after a verb: 'the workflow of the proposed approach'."""
    cap = caption.strip().rstrip('.')
    first = cap.split(' ', 1)[0]
    if not (first.isupper() or re.search(r'[A-Z].*[A-Z]|\d', first)):
        cap = cap[:1].lower() + cap[1:]
    if re.match(r'^(?:the|a|an)\b', cap, re.I):
        return cap
    return 'the ' + cap


def reference_sentence(item, ordinal):
    ref = ref_token(item['id'])
    cap = item['caption'].lower()
    phrase = _phrase(item['caption'])
    if item['kind'] == 'figure':
        if re.search(r'architect|framework|component|system|module', cap):
            verb = 'depicts'
        elif re.search(r'workflow|pipeline|procedure|process|flow|stage|step', cap):
            verb = 'illustrates'
        else:
            verb = ('shows', 'illustrates', 'presents')[ordinal % 3]
        return f'{ref} {verb} {phrase}.'
    if re.search(r'result|performance|accuracy|score|metric|evaluation', cap):
        verb = 'reports'
    elif re.search(r'dataset|setting|hyperparam|parameter|configuration|setup|notation|symbol', cap):
        verb = 'lists'
    else:
        verb = 'summarizes'
    return f'{ref} {verb} {phrase}.'


def _append_sentence(paragraph, sentence):
    p = paragraph.rstrip()
    if p.endswith(':'):
        # "... can be summarized as follows:" introduces what comes next (an equation or
        # a list): put the float's sentence before that lead-in, not after the colon.
        cut = max(p.rfind('. '), p.rfind('! '), p.rfind('? '))
        if cut < 0:
            return f'{sentence} {p}'
        return f'{p[:cut + 1]} {sentence} {p[cut + 2:]}'
    if not re.search(r'[.!?]["”\')\]]*$', p):
        p += '.'
    return f'{p} {sentence}'


# ---------------------------------------------------------------------------
# Assignment
# ---------------------------------------------------------------------------

def _candidates(item, texts):
    preferred = item['section_key']
    related = RELATED[item['kind']].get(preferred, ())
    out = []
    for key in (preferred,) + tuple(related):
        if key not in texts or key not in BODY:
            continue
        paras = [b for b in blk.parse(texts[key]) if b.kind == 'para' and blk.word_count(b.text) >= MIN_ANCHOR_WORDS]
        for idx, b in enumerate(paras):
            prior = 1.0 if key == preferred else 0.45
            if ref_token(item['id']) in b.text:      # the text already refers to it here
                prior += 1.5
            position = 0.06 * (1 - idx / max(1, len(paras) - 1)) if len(paras) > 1 else 0.06
            out.append({'key': key, 'block': b, 'index': idx, 'count': len(paras), 'prior': prior + position})
    return out


def _search(items, cands, caps):
    """Exact max-score assignment: one float per paragraph, per-section caps."""
    order = sorted(range(len(items)), key=lambda i: -max((c['score'] for c in cands[i]), default=0))
    best = {'score': float('-inf'), 'choice': None}
    upper = [max((c['score'] for c in cands[i]), default=0) for i in order]
    suffix = [sum(upper[k:]) for k in range(len(order) + 1)]

    def dfs(k, used, per_section, total, choice):
        if total + suffix[k] <= best['score']:
            return
        if k == len(order):
            best['score'], best['choice'] = total, dict(choice)
            return
        i = order[k]
        for c in cands[i]:
            slot = (c['key'], c['block'].start)
            if slot in used or per_section.get(c['key'], 0) >= caps.get(c['key'], 1):
                continue
            used.add(slot)
            per_section[c['key']] = per_section.get(c['key'], 0) + 1
            choice[i] = c
            dfs(k + 1, used, per_section, total + c['score'], choice)
            del choice[i]
            per_section[c['key']] -= 1
            used.discard(slot)
        # Leaving a float out costs more than any placement scores, so it only
        # happens when no paragraph is left for it.
        dfs(k + 1, used, per_section, total - 5, choice)

    dfs(0, set(), {}, 0.0, {})
    return best['choice'] or {}


def place(texts, items, relevance=None, source_text='', hypothetical=False):
    """
    Anchor `items` in `texts` ({section_key: content}, edited copy returned).
    Returns (new_texts, kept_items, report).
    """
    texts = {k: v for k, v in (texts or {}).items() if isinstance(v, str)}
    items = [dict(it) for it in items or []]
    known_numbers = numbers_in(source_text)

    # 1. Clean-up and tables that Model I wrote itself.
    text_tables = []
    for key in list(texts):
        if key not in BODY:
            texts[key] = LEGACY_IMAGE.sub('', texts[key]).strip()
            continue
        new, found = extract_pipe_tables(key, texts[key], known_numbers, hypothetical,
                                         sum(1 for it in items if it['kind'] == 'table') + len(text_tables) + 1)
        texts[key] = scrub_mentions(new)
        text_tables.extend(found)
    if text_tables:
        # A planned table that repeats one the text already has is dropped.
        for t in text_tables:
            items = [it for it in items if not (it['kind'] == 'table' and it['section_key'] == t['section_key']
                                                and set(map(str.lower, it['table']['columns'])) ==
                                                set(map(str.lower, t['table']['columns'])))]
        items.extend(text_tables)
    _renumber_ids(items, texts)

    by_section = {}
    for it in items:
        by_section.setdefault(it['section_key'], []).append(it)
    already = repoint_mentions(texts, by_section)
    preplaced = {it['id'] for it in text_tables}

    # 2. Candidates and scores.
    todo = [it for it in items if it['id'] not in preplaced]
    cands = []
    for it in todo:
        cs = _candidates(it, texts)
        if cs:
            query = describe(it)
            sims = None
            if relevance:
                try:
                    sims = relevance(query, [c['block'].text[:900] for c in cs])
                except Exception as e:
                    logger.warning("Embedding relevance failed, using word overlap: %s", e)
            if sims is None:
                sims = _lexical(query, [c['block'].text for c in cs])
            for c, s in zip(cs, sims):
                c['score'] = float(s) + c['prior']
            cs.sort(key=lambda c: -c['score'])
        cands.append(cs[:TOP_CANDIDATES])

    caps = {}
    for key in BODY:
        if key in texts:
            n = len([b for b in blk.parse(texts[key]) if b.kind == 'para' and blk.word_count(b.text) >= MIN_ANCHOR_WORDS])
            caps[key] = max(1, n // 2)
    choice = _search(todo, cands, caps)

    # 3. Insert, last position first so earlier offsets stay valid.
    inserts = {}
    kept, dropped = [], []
    for i, it in enumerate(todo):
        c = choice.get(i)
        if not c:
            dropped.append(it['id'])
            continue
        inserts.setdefault(c['key'], []).append((c['block'], it))
    for key, lst in inserts.items():
        text = texts[key]
        for b, it in sorted(lst, key=lambda x: -x[0].start):
            para = text[b.start:b.end]
            ordinal = sum(1 for x in items if x['kind'] == it['kind'] and items.index(x) < items.index(it))
            if it['id'] not in already:
                para = _append_sentence(para, reference_sentence(it, ordinal))
            text = text[:b.start] + para + '\n\n' + float_marker(it) + text[b.end:]
        texts[key] = re.sub(r'\n{3,}', '\n\n', text)
    kept_ids = {it['id'] for lst in inserts.values() for _, it in lst} | preplaced
    kept = [it for it in items if it['id'] in kept_ids]

    # Text tables: make sure each is cited once.
    for it in kept:
        if it['id'] in preplaced and it['id'] not in already:
            key = it['section_key']
            text = texts[key]
            marker = float_marker(it)
            pos = text.find(marker)
            paras = [b for b in blk.parse(text[:pos]) if b.kind == 'para']
            if paras:
                b = paras[-1]
                text = text[:b.start] + _append_sentence(text[b.start:b.end], reference_sentence(it, 0)) + text[b.end:]
                texts[key] = text

    report = {
        'placed': [{'id': it['id'], 'kind': it['kind'], 'section_key': _where(texts, it)} for it in kept],
        'dropped': dropped,
        'from_text': [it['id'] for it in text_tables],
    }
    return texts, kept, report


def _where(texts, item):
    marker = float_marker(item)
    for key, text in texts.items():
        if marker in text:
            return key
    return None


def _renumber_ids(items, texts):
    """Ids are fig1.. / tab1.. in list order (text tables were numbered separately)."""
    counters = {'figure': 0, 'table': 0}
    mapping = {}
    for it in items:
        counters[it['kind']] += 1
        new = f"{'fig' if it['kind'] == 'figure' else 'tab'}{counters[it['kind']]}"
        if new != it['id']:
            mapping[it['id']] = new
    if not mapping:
        return
    tmp = {old: f'__tmp{i}__' for i, old in enumerate(mapping)}
    for key in texts:
        t = texts[key]
        for old, tok in tmp.items():
            t = re.sub(r'(\[\[(?:FIGURE |TABLE |ref:))' + re.escape(old) + r'\]\]', r'\g<1>' + tok + ']]', t)
        for old, tok in tmp.items():
            t = t.replace(tok + ']]', mapping[old] + ']]')
        texts[key] = t
    for it in items:
        it['id'] = mapping.get(it['id'], it['id'])


def section_heading(key):
    s = SECTIONS_BY_KEY.get(key)
    return s.heading if s else key
