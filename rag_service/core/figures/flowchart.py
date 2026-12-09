"""
Flowchart layout and drawing.

layout(flowchart, max_width) computes one geometry in PostScript points
(origin top-left, y down) and three backends draw that same geometry:
  svg(diagram)        the review view in the browser
  FlowchartFlowable   the typeset PDF (reportlab)
  tikz(diagram)       the LaTeX export

Layout is a small Sugiyama pipeline:
  1. back edges (loops) are found with a DFS and set aside;
  2. layers by longest path, so every forward edge points down;
  3. edges spanning several layers get dummy waypoints;
  4. node order inside each layer by barycentre sweeps (fewer crossings);
  5. coordinates: layers stacked top-down and centred, or, for a long simple
     chain, a two- or three-column serpentine that keeps the figure inside a
     single IEEE column without making it very tall.
Edges are routed orthogonally; loops run down the left or right margin.

Text is measured with the real font metrics (Helvetica, as in most IEEE
figures), and every label is wrapped to fit inside its shape, so nothing can
overflow the column.
"""

import math
from dataclasses import dataclass, field
from xml.sax.saxutils import escape as xml_escape

from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Flowable

FONT, FONT_DETAIL = 'Helvetica', 'Helvetica-Oblique'
FS, LEAD = 7.0, 8.4             # label size / leading
DFS, DLEAD = 6.0, 7.2           # detail size / leading
PAD_X, PAD_Y = 5.0, 4.0
V_GAP, H_GAP = 14.0, 12.0       # between layers / between nodes in a layer
SNAKE_GAP = 16.0                # horizontal gap in a serpentine row (room for an arrow)
LOOP_GAP = 9.0                  # spacing between loop channels
ARROW_LEN, ARROW_HALF = 4.2, 1.9
STROKE = 0.6
MARGIN = 2.0
STORE_RY = 3.2                  # half-height of a store cylinder's end

FILL = {'terminal': '#EDEDED', 'process': '#FFFFFF', 'decision': '#FFFFFF', 'data': '#FFFFFF',
        'store': '#F4F4F4', 'model': '#E4E4E4'}


@dataclass
class Shape:
    id: str
    kind: str
    x: float
    y: float
    w: float
    h: float
    lines: list
    detail: list = field(default_factory=list)

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2


@dataclass
class Edge:
    points: list                 # [(x, y), ...]; arrowhead at the last point
    label: str = ''
    label_at: tuple = None       # (x, y, anchor) anchor: 'start' | 'middle' | 'end'


@dataclass
class Diagram:
    width: float
    height: float
    shapes: list
    edges: list
    mode: str


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------

def text_width(text, font=FONT, size=FS):
    return stringWidth(text, font, size)


def wrap(text, width, font=FONT, size=FS, max_lines=3):
    words = (text or '').split()
    lines, cur = [], ''
    for w in words:
        trial = f'{cur} {w}'.strip()
        if text_width(trial, font, size) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    # A single word wider than the box is shrunk by hyphen-free truncation.
    out = []
    for line in lines:
        while text_width(line, font, size) > width and len(line) > 3:
            line = line[:-2] + '…' if not line.endswith('…') else line[:-2] + '…'
        out.append(line)
    if len(out) > max_lines:
        out = out[:max_lines]
        last = out[-1]
        while text_width(last + '…', font, size) > width and len(last) > 1:
            last = last[:-1]
        out[-1] = last.rstrip() + '…'
    return out


def _measure(node, text_w):
    lines = wrap(node['label'], text_w)
    detail = wrap(node.get('detail', ''), text_w, FONT_DETAIL, DFS, 2) if node.get('detail') else []
    tw = max([text_width(l) for l in lines] + [text_width(l, FONT_DETAIL, DFS) for l in detail] + [10])
    th = len(lines) * LEAD + len(detail) * DLEAD
    return lines, detail, tw, th


def _size(kind, tw, th, box_w):
    """Outer size of a shape holding a tw x th text block, at most box_w wide."""
    if kind == 'decision':
        # Text rectangle (a, b half-sizes) inside a diamond: a/(W/2) + b/(H/2) <= 1.
        t = 0.38
        w = (tw / 2 + 2) / (1 - t) * 2
        h = (th / 2 + 1.5) / t * 2
        return min(max(w, 40), box_w * 1.15), max(h, 24)
    if kind == 'data':
        return box_w, th + 2 * PAD_Y
    if kind == 'store':
        return box_w, th + 2 * PAD_Y + STORE_RY * 2.2
    return box_w, th + 2 * PAD_Y


# ---------------------------------------------------------------------------
# Graph structure
# ---------------------------------------------------------------------------

def _structure(nodes, edges):
    ids = [n['id'] for n in nodes]
    out = {i: [] for i in ids}
    for e in edges:
        out[e['from']].append(e['to'])
    indeg = {i: 0 for i in ids}
    for e in edges:
        indeg[e['to']] += 1
    roots = [i for i in ids if indeg[i] == 0] or ids[:1]

    back, state = set(), {}

    def dfs(u):
        state[u] = 1
        for v in out[u]:
            if state.get(v) == 1:
                back.add((u, v))
            elif v not in state:
                dfs(v)
        state[u] = 2

    for r in roots + ids:
        if r not in state:
            dfs(r)

    forward = [e for e in edges if (e['from'], e['to']) not in back]
    layer = {i: 0 for i in ids}
    for _ in range(len(ids)):
        changed = False
        for e in forward:
            if layer[e['to']] < layer[e['from']] + 1:
                layer[e['to']] = layer[e['from']] + 1
                changed = True
        if not changed:
            break
    return forward, [e for e in edges if (e['from'], e['to']) in back], layer


def _order(ids, forward, layer):
    """Layers as ordered lists, with dummy nodes ('~a~b~k') on long edges."""
    n_layers = max(layer.values()) + 1
    layers = [[] for _ in range(n_layers)]
    for i in ids:
        layers[layer[i]].append(i)
    segs = []
    for e in forward:
        a, b = e['from'], e['to']
        prev = a
        for k in range(layer[a] + 1, layer[b]):
            d = f"~{a}~{b}~{k}"
            layers[k].append(d)
            layer[d] = k
            segs.append((prev, d))
            prev = d
        segs.append((prev, b))
    up = {}
    down = {}
    for a, b in segs:
        down.setdefault(a, []).append(b)
        up.setdefault(b, []).append(a)
    for sweep in range(6):
        rng = range(1, n_layers) if sweep % 2 == 0 else range(n_layers - 2, -1, -1)
        for k in rng:
            ref = layers[k - 1] if sweep % 2 == 0 else layers[k + 1]
            pos = {v: i for i, v in enumerate(ref)}
            nb = up if sweep % 2 == 0 else down
            def bary(v, i):
                ps = [pos[p] for p in nb.get(v, []) if p in pos]
                return (sum(ps) / len(ps) if ps else i, i)
            layers[k] = [v for _, v in sorted(((bary(v, i), v) for i, v in enumerate(layers[k])),
                                              key=lambda t: t[0])]
    return layers, segs


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

def layout(flowchart, max_width=240.0):
    nodes = flowchart['nodes']
    edges = flowchart['edges']
    byid = {n['id']: n for n in nodes}
    forward, back, layer = _structure(nodes, edges)
    out_deg = {n['id']: 0 for n in nodes}
    in_deg = {n['id']: 0 for n in nodes}
    for e in edges:
        out_deg[e['from']] += 1
        in_deg[e['to']] += 1
    chain = (not back and all(out_deg[i] <= 1 and in_deg[i] <= 1 for i in byid) and len(forward) == len(nodes) - 1)
    if chain and len(nodes) >= 6:
        return _serpentine(nodes, forward, max_width)
    return _layered(nodes, forward, back, layer, max_width)


def _labels_for(edges):
    return {(e['from'], e['to']): e.get('label', '') for e in edges}


def _serpentine(nodes, forward, max_width):
    order, nxt = [], {e['from']: e['to'] for e in forward}
    start = next(n['id'] for n in nodes if n['id'] not in set(nxt.values()))
    while start:
        order.append(start)
        start = nxt.get(start)
    byid = {n['id']: n for n in nodes}
    widest = max(text_width(w) for n in nodes for w in n['label'].split())
    longest = max(text_width(n['label']) for n in nodes)
    cols = 3 if (longest <= 2.2 * 62 and widest <= 58 and len(order) not in (4,)) else 2
    if len(order) in (6, 9) and cols == 2 and longest <= 150:
        cols = 3 if widest <= 64 else 2
    usable = max_width - 2 * MARGIN
    box_w = min(118.0, (usable - (cols - 1) * SNAKE_GAP) / cols)
    text_w = box_w - 2 * PAD_X
    measured = {i: _measure(byid[i], text_w) for i in order}
    rows = [order[r:r + cols] for r in range(0, len(order), cols)]
    shapes, y = {}, MARGIN
    total_w = cols * box_w + (cols - 1) * SNAKE_GAP
    x0 = MARGIN + (usable - total_w) / 2
    for r, row in enumerate(rows):
        hs = {}
        for i in row:
            lines, detail, tw, th = measured[i]
            w, h = _size(byid[i]['shape'], tw, th, box_w)
            hs[i] = (w, h, lines, detail)
        row_h = max(h for _, h, _, _ in hs.values())
        for c, i in enumerate(row):
            col = c if r % 2 == 0 else cols - 1 - c
            w, h, lines, detail = hs[i]
            cx = x0 + col * (box_w + SNAKE_GAP) + box_w / 2
            shapes[i] = Shape(i, byid[i]['shape'], cx - w / 2, y + (row_h - h) / 2, w, h, lines, detail)
        y += row_h + V_GAP + 2
    height = y - V_GAP - 2 + MARGIN
    labels = _labels_for(forward)
    edge_list = []
    for a, b in zip(order, order[1:]):
        sa, sb = shapes[a], shapes[b]
        if abs(sa.cy - sb.cy) < 1:      # same row
            if sb.cx > sa.cx:
                pts = [(sa.x + sa.w, sa.cy), (sb.x, sb.cy)]
            else:
                pts = [(sa.x, sa.cy), (sb.x + sb.w, sb.cy)]
        else:
            pts = [(sa.cx, sa.y + sa.h), (sb.cx, sb.y)]
        edge_list.append(Edge(_trim(pts, shapes[b]), labels.get((a, b), '')))
    return _finish(list(shapes.values()), edge_list, max_width, height, 'serpentine')


def _layered(nodes, forward, back, layer, max_width):
    byid = {n['id']: n for n in nodes}
    layers, segs = _order([n['id'] for n in nodes], forward, layer)
    usable = max_width - 2 * MARGIN
    loop_room = (len(back) and (LOOP_GAP * len(back) + 4)) or 0
    widest_layer = max(len([v for v in L if not v.startswith('~')]) for L in layers)
    dummies_max = max(len([v for v in L if v.startswith('~')]) for L in layers)
    avail = usable - loop_room - dummies_max * 8
    box_single = min(124.0, avail * 0.62)
    shapes, dummies = {}, {}
    y = MARGIN
    rows = []
    for L in layers:
        real = [v for v in L if not v.startswith('~')]
        k = max(1, len(real))
        box_w = min(box_single, (avail - (k - 1) * H_GAP) / k)
        items = []
        for v in L:
            if v.startswith('~'):
                items.append((v, 6.0, 0.0, None))
                continue
            lines, detail, tw, th = _measure(byid[v], (box_w if byid[v]['shape'] != 'decision' else box_w * 0.62) - 2 * PAD_X)
            w, h = _size(byid[v]['shape'], tw, th, box_w)
            items.append((v, w, h, (lines, detail)))
        row_h = max([h for _, _, h, _ in items] + [10])
        total = sum(w for _, w, _, _ in items) + H_GAP * (len(items) - 1)
        rows.append((items, row_h, total, y))
        y += row_h + V_GAP
    height = y - V_GAP + MARGIN
    content_w = max(r[2] for r in rows)
    left = MARGIN + (usable - loop_room - content_w) / 2
    # Loops on the left need their room on the left.
    for items, row_h, total, ry in rows:
        x = left + (content_w - total) / 2
        for v, w, h, extra in items:
            if extra is None:
                dummies[v] = (x + w / 2, ry, ry + row_h)
            else:
                shapes[v] = Shape(v, byid[v]['shape'], x, ry + (row_h - h) / 2, w, h, extra[0], extra[1])
            x += w + H_GAP

    labels = _labels_for(forward + back)
    edge_list = []
    row_of = {}
    for idx, (items, row_h, total, ry) in enumerate(rows):
        for v, *_ in items:
            row_of[v] = idx
    # Forward edges. Each runs down one vertical channel: the target's centre
    # line when it is free, otherwise the free x closest to both ends
    # (candidates include the slots the dummy nodes reserved in each layer).
    gap_below = lambda r: rows[r][3] + rows[r][1] + V_GAP / 2
    def free(x, r0, r1):
        for r in range(r0, r1):
            for v, *_ in rows[r][0]:
                if v in shapes:
                    sh = shapes[v]
                    if sh.x - 3 <= x <= sh.x + sh.w + 3:
                        return False
        return True
    out_edges = {}
    for e in forward:
        out_edges.setdefault(e['from'], []).append(e['to'])
    channels = []          # vertical runs of long edges: (x, y_top, y_bottom)
    # Short edges first is irrelevant; long edges are routed in order of span so
    # the shortest take the channels nearest the nodes.
    forward = sorted(forward, key=lambda e: row_of[e['to']] - row_of[e['from']])
    for e in forward:
        a, b = e['from'], e['to']
        sa, sb = shapes[a], shapes[b]
        ra, rb = row_of[a], row_of[b]
        # A decision keeps its bottom vertex for the branch most nearly below it;
        # the other branches leave from the side vertices.
        side_exit = None
        if sa.kind == 'decision' and len(out_edges[a]) > 1:
            main = min(out_edges[a], key=lambda t: (row_of[t] - ra, abs(shapes[t].cx - sa.cx)))
            if b != main:
                side_exit = 'right' if sb.cx >= sa.cx else 'left'
        if rb == ra + 1:
            xc = sb.cx
        else:
            cands = [sb.cx, sa.cx] + [dummies[v][0] for v in dummies if v.startswith(f'~{a}~{b}~')]
            lo = min(sh.x for sh in shapes.values()) - LOOP_GAP
            hi = max(sh.x + sh.w for sh in shapes.values()) + LOOP_GAP
            cands += [hi + k * LOOP_GAP for k in range(4)] + [lo - k * LOOP_GAP for k in range(4)]
            y0, y1 = gap_below(ra), gap_below(rb - 1)
            ok = [x for x in cands if free(x, ra + 1, rb) and
                  all(abs(x - cx) >= LOOP_GAP - 1 or c1 < y0 or c0 > y1 for cx, c0, c1 in channels)]
            xc = min(ok or [hi + 4 * LOOP_GAP], key=lambda x: abs(x - sa.cx) + abs(x - sb.cx))
            channels.append((xc, y0, y1))
        if side_exit:
            sx = sa.x + sa.w if side_exit == 'right' else sa.x
            step = 8 if side_exit == 'right' else -8
            if sa.x - 4 <= xc <= sa.x + sa.w + 4:     # channel under the diamond: step out first
                pts = [(sx, sa.cy), (sx + step, sa.cy), (sx + step, gap_below(ra)), (xc, gap_below(ra))]
            else:
                pts = [(sx, sa.cy), (xc, sa.cy)]
        else:
            pts = [(sa.cx, sa.y + sa.h)]
            if abs(xc - sa.cx) > 0.5:
                pts += [(sa.cx, gap_below(ra)), (xc, gap_below(ra))]
        if abs(xc - sb.cx) > 0.5:
            pts += [(xc, gap_below(rb - 1)), (sb.cx, gap_below(rb - 1))]
        pts.append((sb.cx, sb.y))
        pts = _simplify(pts)
        edge_list.append(Edge(_trim(pts, sb), labels.get((a, b), '')))
    # Back edges: down the side margin.
    xs_left = min(s.x for s in shapes.values())
    xs_right = max(s.x + s.w for s in shapes.values())
    nl = nr = 0
    for e in back:
        a, b = e['from'], e['to']
        sa, sb = shapes[a], shapes[b]
        row_a = [v for v, *_ in rows[row_of[a]][0] if not v.startswith('~')]
        row_b = [v for v, *_ in rows[row_of[b]][0] if not v.startswith('~')]
        side = 'left' if row_a[0] == a else 'right'
        if side == 'left':
            nl += 1
            xc = xs_left - LOOP_GAP * nl
            start = (sa.x + _side_inset(sa), sa.cy)
            if row_b[0] == b:
                pts = [start, (xc, sa.cy), (xc, sb.cy), (sb.x + _side_inset(sb), sb.cy)]
            else:
                ytop = sb.y - V_GAP / 2
                pts = [start, (xc, sa.cy), (xc, ytop), (sb.x + 6, ytop), (sb.x + 6, sb.y)]
        else:
            nr += 1
            xc = xs_right + LOOP_GAP * nr
            start = (sa.x + sa.w - _side_inset(sa), sa.cy)
            if row_b[-1] == b:
                pts = [start, (xc, sa.cy), (xc, sb.cy), (sb.x + sb.w - _side_inset(sb), sb.cy)]
            else:
                ytop = sb.y - V_GAP / 2
                pts = [start, (xc, sa.cy), (xc, ytop), (sb.x + sb.w - 6, ytop), (sb.x + sb.w - 6, sb.y)]
        edge_list.append(Edge(pts, labels.get((a, b), '')))
    return _finish(list(shapes.values()), edge_list, max_width, height, 'layered')


def _side_inset(shape):
    """Where a horizontal line meets the outline, measured from the bounding box side."""
    if shape.kind == 'data':
        return 4.0
    return 0.0


def _simplify(pts):
    out = []
    for p in pts:
        if out and abs(out[-1][0] - p[0]) < 0.01 and abs(out[-1][1] - p[1]) < 0.01:
            continue
        out.append(p)
    # Drop collinear middle points.
    res = []
    for p in out:
        if len(res) >= 2:
            a, b = res[-2], res[-1]
            if (abs(a[0] - b[0]) < 0.01 and abs(b[0] - p[0]) < 0.01) or (abs(a[1] - b[1]) < 0.01 and abs(b[1] - p[1]) < 0.01):
                res[-1] = p
                continue
        res.append(p)
    return res


def _trim(pts, target):
    """End the last segment on the target's outline (diamonds and parallelograms included)."""
    if len(pts) < 2:
        return pts
    (x0, y0), (x1, y1) = pts[-2], pts[-1]
    if target.kind == 'decision' and abs(x0 - x1) < 0.01 and abs(x1 - target.cx) < 0.5:
        pts = pts[:-1] + [(x1, target.y if y0 < y1 else target.y + target.h)]
    elif target.kind == 'decision' and abs(y0 - y1) < 0.01:
        pts = pts[:-1] + [(target.x if x0 < x1 else target.x + target.w, y1)]
    elif target.kind == 'data' and abs(y0 - y1) < 0.01:
        inset = 4.0
        pts = pts[:-1] + [(target.x + inset if x0 < x1 else target.x + target.w - inset, y1)]
    return pts


def _finish(shapes, edges, max_width, height, mode):
    # Decision edge labels next to where the edge leaves its node.
    for e in edges:
        if not e.label:
            continue
        (x0, y0), (x1, y1) = e.points[0], e.points[1]
        if abs(x0 - x1) < 0.01:                 # leaves through the bottom (or top)
            e.label_at = (x0 + 2.5, y0 + (6.8 if y1 > y0 else -2.5), 'start')
        elif x1 > x0:                           # leaves to the right
            e.label_at = (x0 + 2.5, y0 - 2.4, 'start')
        else:                                   # leaves to the left
            e.label_at = (x0 - 2.5, y0 - 2.4, 'end')
    xs = [s.x for s in shapes] + [p[0] for e in edges for p in e.points]
    xe = [s.x + s.w for s in shapes] + [p[0] for e in edges for p in e.points]
    for e in edges:
        if e.label_at:
            w = text_width(e.label, FONT, DFS)
            lx = e.label_at[0] - {'middle': w / 2, 'end': w}.get(e.label_at[2], 0)
            xs.append(lx)
            xe.append(lx + w)
    min_x, max_x = min(xs) - MARGIN, max(xe) + MARGIN
    width = max_x - min_x
    shift = -min_x
    if width > max_width:            # cannot happen by construction; keep it safe anyway
        shift = -min_x
    for s in shapes:
        s.x += shift
    for e in edges:
        e.points = [(x + shift, y) for x, y in e.points]
        if e.label_at:
            e.label_at = (e.label_at[0] + shift, e.label_at[1], e.label_at[2])
    return Diagram(round(width, 2), round(height, 2), shapes, edges, mode)


# ---------------------------------------------------------------------------
# Shape outlines (shared by all backends, y down)
# ---------------------------------------------------------------------------

def outline(s):
    """('path', [ops]) with ops ('M'|'L', x, y) / ('C', x1, y1, x2, y2, x, y) / ('Z',)."""
    x, y, w, h = s.x, s.y, s.w, s.h
    if s.kind == 'decision':
        return [('M', s.cx, y), ('L', x + w, s.cy), ('L', s.cx, y + h), ('L', x, s.cy), ('Z',)]
    if s.kind == 'data':
        k = 5.0
        return [('M', x + k, y), ('L', x + w, y), ('L', x + w - k, y + h), ('L', x, y + h), ('Z',)]
    if s.kind == 'terminal':
        r = min(h / 2, 9.0)
        return _rounded(x, y, w, h, r)
    if s.kind == 'model':
        return _rounded(x, y, w, h, 2.5)
    if s.kind == 'store':
        ry, k = STORE_RY, 0.5523
        rx, cx = w / 2, x + w / 2
        top, bot = y + ry, y + h - ry
        return [('M', x, top),
                ('C', x, top - k * ry, cx - k * rx, y, cx, y),
                ('C', cx + k * rx, y, x + w, top - k * ry, x + w, top),
                ('L', x + w, bot),
                ('C', x + w, bot + k * ry, cx + k * rx, y + h, cx, y + h),
                ('C', cx - k * rx, y + h, x, bot + k * ry, x, bot),
                ('Z',)]
    return [('M', x, y), ('L', x + w, y), ('L', x + w, y + h), ('L', x, y + h), ('Z',)]


def _rounded(x, y, w, h, r):
    k = 0.5523 * r
    return [('M', x + r, y), ('L', x + w - r, y), ('C', x + w - r + k, y, x + w, y + r - k, x + w, y + r),
            ('L', x + w, y + h - r), ('C', x + w, y + h - r + k, x + w - r + k, y + h, x + w - r, y + h),
            ('L', x + r, y + h), ('C', x + r - k, y + h, x, y + h - r + k, x, y + h - r),
            ('L', x, y + r), ('C', x, y + r - k, x + r - k, y, x + r, y), ('Z',)]


def store_extra(s):
    """Front rim of the cylinder's top (path ops, drawn unfilled)."""
    ry, k = STORE_RY, 0.5523
    rx, cx, top = s.w / 2, s.x + s.w / 2, s.y + STORE_RY
    return [('M', s.x, top),
            ('C', s.x, top + k * ry, cx - k * rx, top + ry, cx, top + ry),
            ('C', cx + k * rx, top + ry, s.x + s.w, top + k * ry, s.x + s.w, top)]


def text_lines(s):
    """[(text, x_center, baseline_y, font, size)] centred in the shape."""
    total = len(s.lines) * LEAD + len(s.detail) * DLEAD
    top = s.cy - total / 2 + (STORE_RY * 0.9 if s.kind == 'store' else 0)
    out = []
    y = top
    for line in s.lines:
        out.append((line, s.cx, y + LEAD * 0.5 + FS * 0.35, FONT, FS))
        y += LEAD
    for line in s.detail:
        out.append((line, s.cx, y + DLEAD * 0.5 + DFS * 0.35, FONT_DETAIL, DFS))
        y += DLEAD
    return out


def arrow_head(points):
    (x0, y0), (x1, y1) = points[-2], points[-1]
    ang = math.atan2(y1 - y0, x1 - x0)
    bx, by = x1 - ARROW_LEN * math.cos(ang), y1 - ARROW_LEN * math.sin(ang)
    px, py = -math.sin(ang) * ARROW_HALF, math.cos(ang) * ARROW_HALF
    return [(x1, y1), (bx + px, by + py), (bx - px, by - py)]


def _shaft(points):
    """Polyline shortened so it ends under the arrowhead's base."""
    (x0, y0), (x1, y1) = points[-2], points[-1]
    d = math.hypot(x1 - x0, y1 - y0) or 1
    k = (ARROW_LEN - 0.4) / d
    return points[:-1] + [(x1 - (x1 - x0) * k, y1 - (y1 - y0) * k)]


# ---------------------------------------------------------------------------
# SVG
# ---------------------------------------------------------------------------

def _svg_path(ops):
    parts = []
    for op in ops:
        if op[0] == 'Z':
            parts.append('Z')
        else:
            parts.append(op[0] + ' ' + ' '.join(f'{v:.2f}' for v in op[1:]))
    return ' '.join(parts)


def svg(d, scale=1.0):
    w, h = d.width, d.height
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.2f} {h:.2f}" '
           f'width="{w * scale:.1f}" height="{h * scale:.1f}" font-family="Helvetica, Arial, sans-serif" '
           f'role="img">']
    for e in d.edges:
        pts = _shaft(e.points)
        out.append('<polyline fill="none" stroke="#000" stroke-width="%.2f" stroke-linejoin="miter" points="%s"/>'
                   % (STROKE, ' '.join(f'{x:.2f},{y:.2f}' for x, y in pts)))
        head = arrow_head(e.points)
        out.append('<polygon fill="#000" points="%s"/>' % ' '.join(f'{x:.2f},{y:.2f}' for x, y in head))
    for s in d.shapes:
        out.append(f'<path d="{_svg_path(outline(s))}" fill="{FILL.get(s.kind, "#fff")}" stroke="#000" '
                   f'stroke-width="{STROKE:.2f}"/>')
        if s.kind == 'store':
            out.append(f'<path d="{_svg_path(store_extra(s))}" fill="none" stroke="#000" '
                       f'stroke-width="{STROKE:.2f}"/>')
        for text, cx, by, font, size in text_lines(s):
            style = ' font-style="italic"' if font == FONT_DETAIL else ''
            out.append(f'<text x="{cx:.2f}" y="{by:.2f}" font-size="{size}" text-anchor="middle"{style}>'
                       f'{xml_escape(text)}</text>')
    for e in d.edges:
        if e.label and e.label_at:
            x, y, anchor = e.label_at
            out.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{DFS}" text-anchor="{anchor}" '
                       f'font-style="italic">{xml_escape(e.label)}</text>')
    out.append('</svg>')
    return ''.join(out)


# ---------------------------------------------------------------------------
# reportlab
# ---------------------------------------------------------------------------

class FlowchartFlowable(Flowable):
    """Draws a Diagram at its natural size, centred in the available width."""

    def __init__(self, diagram):
        super().__init__()
        self.d = diagram
        self.width = diagram.width
        self.height = diagram.height

    def wrap(self, avail_w, avail_h):
        self._avail = avail_w
        return self.d.width, self.d.height

    def draw(self):
        c = self.canv
        H = self.d.height
        Y = lambda y: H - y
        c.saveState()
        c.setLineWidth(STROKE)
        c.setLineJoin(0)
        c.setStrokeColorRGB(0, 0, 0)
        for e in self.d.edges:
            pts = _shaft(e.points)
            p = c.beginPath()
            p.moveTo(pts[0][0], Y(pts[0][1]))
            for x, y in pts[1:]:
                p.lineTo(x, Y(y))
            c.drawPath(p, stroke=1, fill=0)
            head = arrow_head(e.points)
            p = c.beginPath()
            p.moveTo(head[0][0], Y(head[0][1]))
            for x, y in head[1:]:
                p.lineTo(x, Y(y))
            p.close()
            c.setFillColorRGB(0, 0, 0)
            c.drawPath(p, stroke=0, fill=1)
        for s in self.d.shapes:
            p = c.beginPath()
            for op in outline(s):
                if op[0] == 'M':
                    p.moveTo(op[1], Y(op[2]))
                elif op[0] == 'L':
                    p.lineTo(op[1], Y(op[2]))
                elif op[0] == 'C':
                    p.curveTo(op[1], Y(op[2]), op[3], Y(op[4]), op[5], Y(op[6]))
                else:
                    p.close()
            c.setFillColor(FILL.get(s.kind, '#FFFFFF'))
            c.drawPath(p, stroke=1, fill=1)
            if s.kind == 'store':
                p = c.beginPath()
                for op in store_extra(s):
                    if op[0] == 'M':
                        p.moveTo(op[1], Y(op[2]))
                    else:
                        p.curveTo(op[1], Y(op[2]), op[3], Y(op[4]), op[5], Y(op[6]))
                c.drawPath(p, stroke=1, fill=0)
            c.setFillColorRGB(0, 0, 0)
            for text, cx, by, font, size in text_lines(s):
                c.setFont(font, size)
                c.drawCentredString(cx, Y(by), text)
        for e in self.d.edges:
            if e.label and e.label_at:
                x, y, anchor = e.label_at
                c.setFont(FONT_DETAIL, DFS)
                if anchor == 'middle':
                    c.drawCentredString(x, Y(y), e.label)
                else:
                    c.drawString(x, Y(y), e.label)
        c.restoreState()


# ---------------------------------------------------------------------------
# TikZ
# ---------------------------------------------------------------------------

_TEX = {'\\': r'\textbackslash{}', '&': r'\&', '%': r'\%', '$': r'\$', '#': r'\#', '_': r'\_',
        '{': r'\{', '}': r'\}', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}', '…': r'\ldots{}'}


def tex_escape(text):
    return ''.join(_TEX.get(ch, ch) for ch in text or '')


def _tikz_path(ops):
    parts = []
    for op in ops:
        if op[0] == 'M':
            parts.append(f'({op[1]:.2f},{op[2]:.2f})')
        elif op[0] == 'L':
            parts.append(f'-- ({op[1]:.2f},{op[2]:.2f})')
        elif op[0] == 'C':
            parts.append(f'.. controls ({op[1]:.2f},{op[2]:.2f}) and ({op[3]:.2f},{op[4]:.2f}) .. ({op[5]:.2f},{op[6]:.2f})')
        else:
            parts.append('-- cycle')
    return ' '.join(parts)


def tikz(d):
    """A tikzpicture (needs \\usepackage{tikz} and \\usetikzlibrary{arrows.meta})."""
    colors = {'#FFFFFF': 'white', '#EDEDED': 'black!7', '#F4F4F4': 'black!4', '#E4E4E4': 'black!11'}
    out = [r'\begin{tikzpicture}[x=1bp,y=-1bp,line width=0.6bp,'
           r'every node/.style={inner sep=0pt,outer sep=0pt}]']
    for s in d.shapes:
        out.append(f"\\filldraw[fill={colors.get(FILL.get(s.kind, '#FFFFFF'), 'white')}] {_tikz_path(outline(s))};")
        if s.kind == 'store':
            out.append(f'\\draw {_tikz_path(store_extra(s))};')
        for text, cx, by, font, size in text_lines(s):
            shape = r'\itshape' if font == FONT_DETAIL else ''
            lead = LEAD if font == FONT else DLEAD
            out.append(f'\\node[anchor=base] at ({cx:.2f},{by:.2f}) '
                       f'{{\\sffamily{shape}\\fontsize{{{size}}}{{{lead}}}\\selectfont {tex_escape(text)}}};')
    for e in d.edges:
        pts = ' -- '.join(f'({x:.2f},{y:.2f})' for x, y in e.points)
        out.append(f'\\draw[-{{Stealth[length={ARROW_LEN}bp,width={2 * ARROW_HALF}bp]}}] {pts};')
        if e.label and e.label_at:
            x, y, anchor = e.label_at
            a = {'start': 'base west', 'middle': 'base', 'end': 'base east'}[anchor]
            out.append(f'\\node[anchor={a}] at ({x:.2f},{y:.2f}) '
                       f'{{\\sffamily\\itshape\\fontsize{{{DFS}}}{{{DLEAD}}}\\selectfont {tex_escape(e.label)}}};')
    out.append(r'\end{tikzpicture}')
    return '\n'.join(out)
