"""
Model III: the figure and table designer.

One LLM call, made at the start of a generation run on its own thread, so it
runs alongside the section writers and adds no time to the paper. It reads the
same research data the sections are written from and returns a plan: two or
three flowcharts (pipeline, architecture, training/evaluation procedure) and
one to three tables (setup, results, comparison of approaches), each tagged
with the section it belongs to.

Everything the model returns is validated before it can reach the paper:

  * flowcharts: 3-10 nodes with short labels, edges only between real nodes,
    no self-loops or duplicates, decision nodes need two exits, a chain is
    built if the model gave nodes but no edges;
  * tables: rectangular, 2-6 columns, 2-10 rows, short cells, and every number
    in a cell must occur in the researcher's own answers (rows that fail are
    dropped). A results table can never carry an invented metric;
  * captions: one sentence-case phrase, no "Fig."/"Table" prefix.

If the call fails or returns nothing usable, a workflow flowchart is built
deterministically from the researcher's workflow steps, so a paper with a
described method still gets its pipeline figure.
"""

import json
import logging
import re
import time

from config.prompts import is_hypothetical

logger = logging.getLogger(__name__)

FIGURE_SECTIONS = ('methodology', 'system_architecture', 'experimental_setup', 'problem_formulation',
                   'related_work', 'results_and_discussion')
TABLE_SECTIONS = ('results_and_discussion', 'experimental_setup', 'related_work', 'methodology',
                  'problem_formulation', 'system_architecture')
SHAPES = ('terminal', 'process', 'decision', 'data', 'store', 'model')

# What makes a node label something a yes/no diamond can branch on.
_QUESTION_START = frozenset('is are was were does do did has have had can could should will would if whether '
                            'any all more enough'.split())
_CONDITION_WORDS = frozenset('check checked converged convergence threshold reached met valid validated satisfied '
                             'exceeds exceeded complete completed done remaining acceptable ok passed pass found '
                             'match matched improved stop stopping criterion criteria'.split())


def is_question(label):
    """True for "Loss converged?", "Is data balanced", "Accuracy >= 90%", "Validation check"; not "Data Split"."""
    text = (label or '').strip()
    if text.endswith('?') or re.search(r'[<>=≤≥]', text):
        return True
    words = re.findall(r'[a-z]+', text.lower())
    return bool(words) and (words[0] in _QUESTION_START or any(w in _CONDITION_WORDS for w in words))

MAX_FIGURES = 3
MAX_TABLES = 3
MIN_NODES, MAX_NODES = 3, 10
MAX_LABEL, MAX_DETAIL = 44, 56
MAX_COLS, MAX_ROWS, MAX_CELL = 6, 10, 64

SYSTEM_PROMPT = """You design the figures and tables of an IEEE research paper.
You use only facts that appear in the research data you are given.
You reply with strict JSON and nothing else: no markdown fences, no commentary."""

_NUM = re.compile(r'(?<![\w.\-])[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?(?![\w-])|(?<![\w.\-])[-+]?\d+(?:\.\d+)?%?(?![\w-])')


def _field(q, key):
    v = q.get(key)
    if isinstance(v, str) and v.strip():
        return re.sub(r'\s+', ' ', v.strip())[:900]
    return 'not given'


def build_prompt(questionnaire):
    q = lambda k: _field(questionnaire, k)
    hypothetical = is_hypothetical(questionnaire)
    note = ('\n5. This work is not complete: the numbers in the data are expected outcomes. Captions of tables '
            'that hold results must say "expected".' if hypothetical else '')
    return f"""FIGURE AND TABLE PLAN

RESEARCH DATA (the only facts you may use):
Topic: {q('research_topic')}
Domain: {q('domain')}
Research type: {q('research_type')} ({q('completion_status')})
Problem: {q('specific_problem')}
Contribution: {q('key_contribution')}
Approach: {q('approach_overview')}
Workflow steps: {q('system_workflow')}
Algorithms: {q('algorithms')}
Architecture: {q('architecture_details')}
Dataset: {q('dataset_details')}
Tools: {q('tools_used')}
Validation: {q('validation_method')}
Baselines: {q('comparison_baselines')}
Related approaches: {q('related_approaches')}
Key results: {q('key_results')}
Quantitative results: {q('quantitative_results')}
Comparison: {q('comparison_analysis')}

SECTIONS AN ITEM CAN BELONG TO: related_work, problem_formulation, methodology, system_architecture, experimental_setup, results_and_discussion

DESIGN RULES:
1. Make 2 or 3 flowcharts. Good choices: the end-to-end pipeline of the proposed method (section methodology), the system architecture and how its components connect (system_architecture), the training and evaluation procedure (experimental_setup). Each flowchart has 4 to 9 nodes joined by edges in processing order. A node label is 2 to 5 words. A node detail is optional, up to 6 words, saying what the step does. Shapes: "terminal" (the input or the final output), "process" (a processing step), "decision" (a yes/no question, its label ending in "?", such as "Loss converged?"; label its two edges "Yes" and "No"), "data" (a dataset or document), "store" (a database or index), "model" (a trained model). Only edges leaving a decision node have a "label"; leave "label" out of every other edge, and leave "detail" out of a node that has none.
2. Make 1 to 3 tables. Good choices: dataset and experimental settings (experimental_setup), results of the proposed method against the baselines (results_and_discussion), a comparison of related approaches and their limitations (related_work). A table has 2 to 5 columns and 2 to 8 rows of short cells.
3. Copy every number exactly as it is written in the research data. Never invent a number, metric, score, dataset size or hyperparameter. If the data has no numbers for a table, make a qualitative table with words only, or leave the table out.
4. A caption is one short descriptive phrase in sentence case, without a "Figure" or "Table" prefix and without a final period.{note}

Reply with JSON in exactly this shape (replace the <...> parts):
{{"figures": [{{"section": "methodology", "caption": "<what the flowchart shows>", "nodes": [{{"id": "n1", "label": "<2-5 word name>", "detail": "<what it does>", "shape": "terminal"}}, {{"id": "n2", "label": "<2-5 word name>", "shape": "process"}}], "edges": [{{"from": "n1", "to": "n2"}}]}}],
 "tables": [{{"section": "results_and_discussion", "caption": "<what the table compares>", "columns": ["<column>", "<column>"], "rows": [["<cell>", "<cell>"], ["<cell>", "<cell>"]]}}]}}"""


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

_JSON_LITERAL = re.compile(r'-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null')
# A key of the plan whose closing quote and colon were both dropped, running
# straight into its value: `"label ""` or `"label "Yes"` (seen from Llama 3.1
# 8B). Only the plan's own keys, only at a key position, so ordinary text values
# are never touched. A key with no value at all (`"label "}`) is left to
# repair_json, which gives it null.
_PLAN_KEYS = 'figures|tables|section|caption|nodes|edges|id|label|detail|shape|from|to|columns|rows'
_KEY_SLIP = re.compile(r'([{,]\s*)"(' + _PLAN_KEYS + r')\s+"(?=[^\s,}\]:])')


def fix_key_slips(text):
    return _KEY_SLIP.sub(r'\1"\2": "', text)


def repair_json(text):
    """
    Put back the punctuation small models drop: a missing ':' after a key
    (`"label" ""`), a missing ',' between members or array items, and
    trailing or doubled commas. Walks the tokens with a small state machine,
    so it never touches the inside of a string.
    """
    out, stack, state = [], [], 'top'
    i, n = 0, len(text)

    def last_is(ch):
        for piece in reversed(out):
            if piece.strip():
                return piece == ch
        return False

    def drop_last_comma():
        for k in range(len(out) - 1, -1, -1):
            if out[k].strip():
                if out[k] == ',':
                    del out[k]
                return

    def value_done():
        return 'comma' if stack else 'end'

    while i < n:
        ch = text[i]
        if ch.isspace():
            out.append(ch)
            i += 1
            continue
        if ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == '\\' else 1
            tok, kind, i = text[i:j + 1], 'str', j + 1
        elif ch in '{}[]:,':
            tok, kind, i = ch, ch, i + 1
        else:
            m = _JSON_LITERAL.match(text, i)
            if not m:
                out.append(ch)          # stray character: leave it for json.loads to judge
                i += 1
                continue
            tok, kind, i = m.group(0), 'lit', m.end()

        in_obj = bool(stack) and stack[-1] == '{'
        if kind == ',':
            if state == 'comma':
                out.append(',')
                state = 'key' if in_obj else 'value'
            continue                    # a comma where none belongs is dropped
        if kind in '}]':
            if last_is(','):
                drop_last_comma()
            if in_obj and state in ('colon', 'value'):   # a key left without a value
                out.append(': null' if state == 'colon' else 'null')
            out.append(tok)
            if stack:
                stack.pop()
            state = value_done()
            continue
        if kind == ':':
            if in_obj and state == 'colon':
                out.append(':')
                state = 'value'
            continue
        # A value or a key.
        if in_obj:
            if state == 'comma':        # missing ',' between members
                out.append(',')
                state = 'key'
            if state == 'key':
                out.append(tok)
                state = 'colon'
                if kind in '{[':        # not a valid key; keep the structure anyway
                    stack.append(kind)
                    state = 'key' if kind == '{' else 'value'
                continue
            if state == 'colon':        # missing ':' after a key
                out.append(':')
        elif stack and state == 'comma':  # missing ',' between array items
            out.append(',')
        out.append(tok)
        if kind in '{[':
            stack.append(kind)
            state = 'key' if kind == '{' else 'value'
        else:
            state = value_done()
    return ''.join(out)


def parse_json(raw):
    """The outermost JSON object in a model reply, repairing the usual slips."""
    text = (raw or '').strip()
    text = re.sub(r'^```(?:json)?|```$', '', text, flags=re.M).strip()
    text = text.replace('“', '"').replace('”', '"').replace('’', "'")
    start = text.find('{')
    if start < 0:
        return None
    depth, end, in_str, esc = 0, None, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                end = i
                break
    body = text[start:end + 1] if end else text[start:]
    for attempt in (body, repair_json(body), repair_json(fix_key_slips(body))):
        try:
            data = json.loads(attempt)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            continue
    if end is None:          # cut off mid-way: close what is open and try once more
        closed = repair_json(fix_key_slips(body)).rstrip()
        if closed.count('"') % 2:
            closed += '"'
        closed = re.sub(r'[,:]\s*$', '', closed)
        closer = []
        for ch in re.sub(r'"(?:[^"\\]|\\.)*"', '', closed):
            if ch in '{[':
                closer.append('}' if ch == '{' else ']')
            elif ch in '}]' and closer:
                closer.pop()
        try:
            data = json.loads(repair_json(closed + ''.join(reversed(closer))))
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None
    return None


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _plain(value, limit):
    text = str(value if value is not None else '').strip()
    text = re.sub(r'[*_`#]+', '', text)
    text = re.sub(r'\s+', ' ', text).strip(' "\'')
    if '<' in text and '>' in text:          # an unfilled template slot
        return ''
    if len(text) > limit:
        cut = text[:limit].rsplit(' ', 1)[0].rstrip(',;:-')
        text = cut or text[:limit]
    return text


def clean_caption(text, fallback):
    text = _plain(text, 170)
    text = re.sub(r'^(?:fig(?:ure)?\.?|table)\s*[\dIVXivx]*\s*[:.\-–—]?\s*', '', text, flags=re.I)
    text = text.rstrip('. ')
    if not text:
        text = fallback
    return text[:1].upper() + text[1:]


def numbers_in(text):
    out = set()
    for m in _NUM.finditer(text or ''):
        tok = m.group().replace(',', '').lstrip('+')
        pct = tok.endswith('%')
        try:
            value = float(tok.rstrip('%'))
        except ValueError:
            continue
        out.add(round(value, 6))
        if pct:
            out.add(round(value / 100, 6))
        elif 0 < value <= 1:
            out.add(round(value * 100, 6))
    return out


def _cell_numbers(cell):
    vals = []
    for m in _NUM.finditer(cell or ''):
        tok = m.group().replace(',', '').lstrip('+')
        try:
            vals.append((round(float(tok.rstrip('%')), 6), tok.endswith('%')))
        except ValueError:
            pass
    return vals


def _grounded(cell, known):
    for value, pct in _cell_numbers(cell):
        if value in known or (pct and round(value / 100, 6) in known):
            continue
        return False
    return True


def validate_flowchart(raw, index):
    if not isinstance(raw, dict):
        return None
    nodes, ids, by_label = [], {}, {}
    for n in raw.get('nodes') or []:
        if not isinstance(n, dict):
            continue
        if ('from' in n or 'to' in n) and 'shape' not in n:
            continue                             # an edge filed among the nodes
        label = _plain(n.get('label'), MAX_LABEL)
        if not label or label.lower() in ('start', 'end', 'step', 'node') and len(raw.get('nodes') or []) > 6:
            continue
        rid = str(n.get('id') or f'n{len(nodes) + 1}').strip()
        key = label.lower()
        if key in by_label:                      # same step listed twice: merge
            ids[rid] = by_label[key]
            continue
        nid = f'n{len(nodes) + 1}'
        ids[rid] = nid
        by_label[key] = nid
        shape = str(n.get('shape') or 'process').strip().lower()
        nodes.append({'id': nid, 'label': label, 'detail': _plain(n.get('detail'), MAX_DETAIL),
                      'shape': shape if shape in SHAPES else 'process'})
    if len(nodes) < MIN_NODES:
        return None
    nodes = nodes[:MAX_NODES]
    keep = {n['id'] for n in nodes}

    edges, seen = [], set()
    for e in raw.get('edges') or []:
        if not isinstance(e, dict):
            continue
        a, b = ids.get(str(e.get('from', '')).strip()), ids.get(str(e.get('to', '')).strip())
        if not a or not b or a == b or a not in keep or b not in keep or (a, b) in seen:
            continue
        seen.add((a, b))
        edges.append({'from': a, 'to': b, 'label': _plain(e.get('label'), 14)})
    if not edges:
        edges = [{'from': nodes[i]['id'], 'to': nodes[i + 1]['id'], 'label': ''} for i in range(len(nodes) - 1)]

    # One drawing, one graph: keep the largest connected piece (nodes with no
    # edge at all, or a second chain the model left unjoined, would float apart).
    neighbours = {}
    for e in edges:
        neighbours.setdefault(e['from'], set()).add(e['to'])
        neighbours.setdefault(e['to'], set()).add(e['from'])
    best, seen_nodes = set(), set()
    for n in nodes:
        if n['id'] in seen_nodes or n['id'] not in neighbours:
            continue
        part, todo = set(), [n['id']]
        while todo:
            x = todo.pop()
            if x not in part:
                part.add(x)
                todo.extend(neighbours[x] - part)
        seen_nodes |= part
        if len(part) > len(best):
            best = part
    nodes = [n for n in nodes if n['id'] in best]
    edges = [e for e in edges if e['from'] in best and e['to'] in best]
    if len(nodes) < MIN_NODES:
        return None
    outdeg, labelled = {}, set()
    for e in edges:
        outdeg[e['from']] = outdeg.get(e['from'], 0) + 1
        if e['label']:
            labelled.add(e['from'])
    for n in nodes:
        # A diamond needs two exits, branch labels and a question to branch on ("Data Split"
        # with Yes/No exits was a live reply); otherwise it is a fork, drawn as a step.
        if n['shape'] == 'decision' and (outdeg.get(n['id'], 0) < 2 or n['id'] not in labelled
                                         or not is_question(n['label'])):
            n['shape'] = 'process'
    # Branch labels only make sense on decisions.
    decisions = {n['id'] for n in nodes if n['shape'] == 'decision'}
    for e in edges:
        if e['from'] not in decisions:
            e['label'] = ''

    section = str(raw.get('section') or '').strip().lower()
    return {
        'id': f'fig{index}', 'kind': 'figure', 'type': 'flowchart',
        'section_key': section if section in FIGURE_SECTIONS else 'methodology',
        'caption': clean_caption(raw.get('caption'), 'Workflow of the proposed approach'),
        'flowchart': {'nodes': nodes, 'edges': edges},
    }


def capitalize_label(cell):
    """Row labels start with a capital ("standalone LSTM" -> "Standalone LSTM"); "word2vec", "iOS" stay."""
    first = (cell or '').split(' ', 1)[0]
    if first.isalpha() and first.islower():
        return cell[:1].upper() + cell[1:]
    return cell


def validate_table(raw, index, known_numbers, hypothetical=False):
    if not isinstance(raw, dict):
        return None
    columns = [_plain(c, 40) for c in (raw.get('columns') or [])][:MAX_COLS]
    while columns and not columns[-1]:
        columns.pop()
    if len(columns) < 2 or not all(columns):
        return None
    rows, seen, dropped = [], set(), 0
    for r in raw.get('rows') or []:
        if isinstance(r, dict):
            r = [r.get(c, '') for c in columns]
        if not isinstance(r, (list, tuple)):
            continue
        cells = [_plain(c, MAX_CELL) for c in r][:len(columns)]
        cells += [''] * (len(columns) - len(cells))
        if not any(cells) or not cells[0]:
            continue
        cells[0] = capitalize_label(cells[0])
        if not all(_grounded(c, known_numbers) for c in cells):
            dropped += 1
            continue
        key = tuple(c.lower() for c in cells)
        if key in seen:
            continue
        seen.add(key)
        rows.append(cells)
    if len(rows) < 2:
        if dropped:
            logger.info("Table %d dropped: %d row(s) had numbers not found in the research data", index, dropped)
        return None
    rows = rows[:MAX_ROWS]
    numeric = any(_cell_numbers(c) for row in rows for c in row[1:])
    section = str(raw.get('section') or '').strip().lower()
    if section not in TABLE_SECTIONS:
        section = 'results_and_discussion' if numeric else 'related_work'
    caption = clean_caption(raw.get('caption'), 'Summary of ' + ('results' if numeric else 'compared approaches'))
    if hypothetical and numeric and not re.search(r'\b(expected|anticipated|target|projected)\b', caption, re.I):
        caption = 'Expected ' + caption[:1].lower() + caption[1:]
    # Right-align columns that are all numbers (header excluded).
    align = []
    for j in range(len(columns)):
        col = [row[j] for row in rows if row[j]]
        align.append('right' if j > 0 and col and all(re.fullmatch(r'[-+]?[\d.,]+%?|n/?a|-|–', c, re.I) for c in col)
                     else 'left')
    return {
        'id': f'tab{index}', 'kind': 'table', 'type': 'table', 'section_key': section,
        'caption': caption, 'table': {'columns': columns, 'rows': rows, 'align': align},
        'dropped_rows': dropped,
    }


def _similar_figure(a, b):
    la = {n['label'].lower() for n in a['flowchart']['nodes']}
    lb = {n['label'].lower() for n in b['flowchart']['nodes']}
    return len(la & lb) / max(1, min(len(la), len(lb))) > 0.6


def validate_plan(data, questionnaire, source_text):
    hypothetical = is_hypothetical(questionnaire)
    known = numbers_in(source_text)
    figures, tables = [], []
    for raw in (data or {}).get('figures') or []:
        fig = validate_flowchart(raw, len(figures) + 1)
        if fig and not any(_similar_figure(fig, f) for f in figures):
            figures.append(fig)
        if len(figures) >= MAX_FIGURES:
            break
    for raw in (data or {}).get('tables') or []:
        tab = validate_table(raw, len(tables) + 1, known, hypothetical)
        if tab and not any(t['table']['columns'] == tab['table']['columns'] and t['section_key'] == tab['section_key']
                           for t in tables):
            tables.append(tab)
        if len(tables) >= MAX_TABLES:
            break
    return figures, tables


# ---------------------------------------------------------------------------
# Deterministic fallback
# ---------------------------------------------------------------------------

def _steps_from(text):
    text = (text or '').strip()
    if not text:
        return []
    for line in sorted(text.splitlines(), key=len, reverse=True):
        parts = [p.strip(' .;:-*') for p in re.split(r'\s*(?:→|->|=>|⇒|⟶)\s*', line)]
        parts = [p for p in parts if p]
        if len(parts) >= 3:
            return parts
    bullets = [re.sub(r'^\s*(?:[-*•]|\d+[.)])\s*', '', ln).strip() for ln in text.splitlines()
               if re.match(r'^\s*(?:[-*•]|\d+[.)])\s+', ln)]
    return bullets if len(bullets) >= 3 else []


def _short_label(step):
    step = re.split(r'[,;:(]|\s—\s|\s-\s', step)[0].strip()
    words = step.split()
    if len(words) > 6:
        step = ' '.join(words[:6])
    return step[:1].upper() + step[1:]


def fallback_figures(questionnaire, raw_answers):
    for text in (questionnaire.get('system_workflow'), (raw_answers or {}).get('approach'),
                 questionnaire.get('approach_overview')):
        steps = _steps_from(text)
        if len(steps) >= 3:
            steps = steps[:MAX_NODES]
            nodes = []
            for i, s in enumerate(steps):
                shape = 'terminal' if i in (0, len(steps) - 1) else 'process'
                nodes.append({'id': f'n{i + 1}', 'label': _short_label(s), 'detail': '', 'shape': shape})
            fig = validate_flowchart({
                'section': 'methodology',
                'caption': 'Workflow of the proposed approach',
                'nodes': nodes,
                'edges': [{'from': f'n{i + 1}', 'to': f'n{i + 2}'} for i in range(len(nodes) - 1)],
            }, 1)
            return [fig] if fig else []
    return []


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def source_text_of(questionnaire, raw_answers=None):
    parts = []
    for blob in (questionnaire or {}, raw_answers or {}):
        for k, v in blob.items():
            if isinstance(v, str):
                parts.append(v)
            elif isinstance(v, dict) and k == 'expanded':
                parts.extend(str(x) for x in v.values() if isinstance(x, str))
    return '\n'.join(parts)


def plan_figures(client, questionnaire, raw_answers=None):
    """
    Run Model III. Never raises: returns
    {'items': [...], 'status': 'done'|'fallback'|'empty', 'error', 'model', 'duration_ms', 'tokens'}.
    """
    started = time.monotonic()
    source = source_text_of(questionnaire, raw_answers)
    status, error, tokens, figures, tables = 'done', None, {}, [], []
    try:
        result = client.complete(SYSTEM_PROMPT, build_prompt(questionnaire), max_tokens=1800, temperature=0.2)
        tokens = {'prompt': result.prompt_tokens, 'completion': result.completion_tokens}
        data = parse_json(result.text)
        if data is None:
            raise ValueError('the figure model did not return JSON')
        figures, tables = validate_plan(data, questionnaire, source)
    except Exception as e:
        logger.warning("Figure planning failed: %s", e)
        error = str(e)
    if not figures:
        figures = fallback_figures(questionnaire, raw_answers)
        if figures:
            status = 'fallback'
    if not figures and not tables:
        status = 'empty'
    items = figures + tables
    for it in items:
        it.setdefault('source', 'model' if status == 'done' else 'fallback')
    return {
        'items': items,
        'status': status,
        'error': error,
        'model': {'provider': getattr(client, 'provider', None), 'model': getattr(client, 'model_name', None)},
        'duration_ms': int((time.monotonic() - started) * 1000),
        'tokens': tokens,
    }
