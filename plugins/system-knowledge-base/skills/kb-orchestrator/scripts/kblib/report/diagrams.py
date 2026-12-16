"""SVG diagram rendering for the HTML report.

Everything is computed here in plain Python and emitted as inline SVG, so the
report has no runtime dependency on any drawing library. Colours are not
hard-coded: elements carry CSS classes that the report stylesheet themes for
light and dark mode.

Diagrams:
  * layered directed graph (system landscape, integrations, state machines,
    entity relationships) - a compact layered layout: cycle breaking,
    longest-path ranking, dummy nodes for long edges, barycentric ordering and
    a relaxation pass for vertical placement
  * sequence diagram for traced business processes
"""

import html
import math
from collections import defaultdict

FONT = 12
CHAR_W = {"narrow": 0.32, "wide": 0.78, "upper": 0.66, "default": 0.56}


def esc(s):
    return html.escape("" if s is None else str(s), quote=True)


def text_width(s, size=FONT):
    w = 0.0
    for ch in str(s):
        if ch in "il.,:;|!'`()[]{} ":
            w += CHAR_W["narrow"]
        elif ch in "mwMW@%":
            w += CHAR_W["wide"]
        elif ch.isupper() or ch.isdigit():
            w += CHAR_W["upper"]
        else:
            w += CHAR_W["default"]
    return w * size


def wrap(s, max_px, size=FONT, max_lines=3):
    words = str(s or "").split()
    lines, cur = [], ""
    for w in words:
        while text_width(w, size) > max_px and len(w) > 4:  # break very long tokens (hosts, paths) at . / - _ where possible
            cut = max(4, int(len(w) * max_px / max(text_width(w, size), 1)) - 1)
            soft = max(w.rfind(ch, 0, cut) for ch in "./-_:")
            if soft >= cut // 2:
                cut = soft + 1
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(w[:cut])
            w = w[cut:]
        cand = (cur + " " + w).strip()
        if text_width(cand, size) <= max_px or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and text_width(last + "...", size) > max_px:
            last = last[:-1]
        lines[-1] = last.rstrip() + "..."
    return lines or [""]


def _tspans(lines, x, y0, lh, cls=None, anchor="middle"):
    c = ' class="%s"' % cls if cls else ""
    out = []
    for i, ln in enumerate(lines):
        out.append('<text x="%.1f" y="%.1f" text-anchor="%s"%s>%s</text>' % (x, y0 + i * lh, anchor, c, esc(ln)))
    return "".join(out)


# --------------------------------------------------------------------------
# Layered layout
# --------------------------------------------------------------------------


class Node(object):
    __slots__ = ("id", "label", "sub", "cls", "w", "h", "rows", "ref", "title", "rank", "order", "x", "y", "dummy", "badge")

    def __init__(self, nid, label="", sub="", cls="", w=170, h=54, rows=None, ref=None, title=None, dummy=False, badge=None):
        self.id, self.label, self.sub, self.cls, self.w, self.h = nid, label, sub, cls, w, h
        self.rows, self.ref, self.title, self.dummy, self.badge = rows, ref, title, dummy, badge
        self.rank = 0
        self.order = 0
        self.x = 0.0
        self.y = 0.0


def _break_cycles(ids, edges):
    """Return the set of edge indexes to reverse so that the graph is acyclic."""
    out = defaultdict(list)
    for i, (a, b) in enumerate(edges):
        out[a].append((b, i))
    state = {}
    rev = set()
    for root in ids:
        if root in state:
            continue
        stack = [(root, iter(out[root]))]
        state[root] = 1
        while stack:
            v, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[v] = 2
                stack.pop()
                continue
            w, i = nxt
            if w == v:
                continue
            s = state.get(w)
            if s == 1:
                rev.add(i)
            elif s is None:
                state[w] = 1
                stack.append((w, iter(out[w])))
    return rev


def layered_layout(nodes, edges, rank_gap=90, node_gap=26, fixed_rank=None, max_isolated_per_col=6, exact_rank=None):
    """nodes: list[Node]; edges: list of dicts {src, dst, ...}. Lays out left
    to right. With exact_rank (node id -> column) every node sits in its
    column (architecture lanes); edges inside one column are drawn as arcs.
    Returns (nodes_by_id, routed_edges, width, height)."""
    byid = {n.id: n for n in nodes}
    same = []
    if exact_rank is not None:
        same = [e for e in edges if e["src"] in byid and e["dst"] in byid and e["src"] != e["dst"]
                and exact_rank.get(e["src"], 0) == exact_rank.get(e["dst"], 0)]
        edges = [e for e in edges if e not in same]
    E = [(e["src"], e["dst"]) for e in edges if e["src"] in byid and e["dst"] in byid and e["src"] != e["dst"]]
    Eattr = [e for e in edges if e["src"] in byid and e["dst"] in byid and e["src"] != e["dst"]]
    selfloops = [e for e in edges if e["src"] == e["dst"] and e["src"] in byid]
    connected = set()
    for a, b in E:
        connected.add(a)
        connected.add(b)
    if exact_rank is not None:
        connected = set(byid)
    isolated = [n for n in nodes if n.id not in connected]
    main = [n for n in nodes if n.id in connected]
    ids = [n.id for n in main]
    if exact_rank is not None:
        rev = set(i for i, (a, b) in enumerate(E) if exact_rank.get(a, 0) > exact_rank.get(b, 0))
    else:
        rev = _break_cycles(ids, E)
    dag = [((b, a) if i in rev else (a, b)) for i, (a, b) in enumerate(E)]
    # longest-path ranking
    preds = defaultdict(set)
    succs = defaultdict(set)
    for a, b in dag:
        preds[b].add(a)
        succs[a].add(b)
    rank = {}
    indeg = {i: len(preds[i]) for i in ids}
    queue = [i for i in ids if indeg[i] == 0]
    for i in queue:
        rank[i] = (fixed_rank or {}).get(i, 0)
    while queue:
        v = queue.pop(0)
        for w in sorted(succs[v]):
            rank[w] = max(rank.get(w, 0), rank[v] + 1, (fixed_rank or {}).get(w, 0))
            indeg[w] -= 1
            if indeg[w] == 0:
                queue.append(w)
    for i in ids:
        rank.setdefault(i, 0)
    # pull sources towards their successors (avoid long first edges)
    for i in ids:
        if not preds[i] and succs[i] and not (fixed_rank and i in fixed_rank):
            rank[i] = max(rank[i], min(rank[s] for s in succs[i]) - 1)
    if exact_rank is not None:
        rank = {i: exact_rank.get(i, 0) for i in ids}
    # dummy nodes for long edges
    layers = defaultdict(list)
    allnodes = dict((n.id, n) for n in main)
    for i in ids:
        allnodes[i].rank = rank[i]
    chains = []
    dcount = 0
    for idx, (a, b) in enumerate(dag):
        ra, rb = rank[a], rank[b]
        chain = [a]
        for r in range(ra + 1, rb):
            dcount += 1
            d = Node("_d%d" % dcount, w=12, h=12, dummy=True)
            d.rank = r
            allnodes[d.id] = d
            chain.append(d.id)
        chain.append(b)
        chains.append((idx, chain))
    for n in allnodes.values():
        layers[n.rank].append(n.id)
    adj_up = defaultdict(list)
    adj_dn = defaultdict(list)
    for _, chain in chains:
        for u, v in zip(chain, chain[1:]):
            adj_dn[u].append(v)
            adj_up[v].append(u)
    nranks = (max(layers) + 1) if layers else 0
    for r in range(nranks):
        layers.setdefault(r, [])
    # initial order: DFS discovery order for stability
    pos = {}
    for r in range(nranks):
        for k, nid in enumerate(layers[r]):
            pos[nid] = k

    def sweep(down):
        rng = range(1, nranks) if down else range(nranks - 2, -1, -1)
        for r in rng:
            nb = adj_up if down else adj_dn
            bary = {}
            for nid in layers[r]:
                ns = nb[nid]
                bary[nid] = (sum(pos[x] for x in ns) / float(len(ns))) if ns else pos[nid]
            layers[r].sort(key=lambda i: (bary[i], pos[i]))
            for k, nid in enumerate(layers[r]):
                pos[nid] = k

    for _ in range(6):
        sweep(True)
        sweep(False)
    # coordinates: x by rank (column width = widest node), y stacked then relaxed
    col_w = [max([allnodes[i].w for i in layers[r]] or [0]) for r in range(nranks)]
    if exact_rank is not None:  # room for same-column arcs and lane headers
        col_w = [w + (40 if any(exact_rank.get(e["src"]) == r for e in same) else 0) for r, w in enumerate(col_w)]
    xs = []
    x = 0.0
    for r in range(nranks):
        xs.append(x)
        x += col_w[r] + rank_gap
    for r in range(nranks):
        y = 0.0
        for nid in layers[r]:
            n = allnodes[nid]
            n.x = xs[r] + (col_w[r] - n.w) / 2.0
            n.y = y
            y += n.h + (node_gap if not n.dummy else 10)

    def center(n):
        return n.y + n.h / 2.0

    for it in range(30):
        for r in list(range(nranks)) + list(range(nranks - 1, -1, -1)):
            # desired centers from neighbours
            for nid in layers[r]:
                n = allnodes[nid]
                ns = adj_up[nid] + adj_dn[nid]
                if ns:
                    target = sum(center(allnodes[m]) for m in ns) / float(len(ns))
                    n.y += (target - center(n)) * 0.5
            # enforce order and spacing
            prev_bottom = None
            for nid in layers[r]:
                n = allnodes[nid]
                gap = node_gap if not n.dummy else 10
                if prev_bottom is not None and n.y < prev_bottom + gap:
                    n.y = prev_bottom + gap
                prev_bottom = n.y + n.h
    miny = min([n.y for n in allnodes.values()] or [0])
    for n in allnodes.values():
        n.y -= miny
    width = (xs[-1] + col_w[-1]) if nranks else 0
    height = max([n.y + n.h for n in allnodes.values()] or [0])
    # isolated nodes: grid to the right
    if isolated:
        x0 = width + (rank_gap if width else 0)
        colw = max(n.w for n in isolated)
        per_col = max(max_isolated_per_col, int(max(height, 1) // (isolated[0].h + node_gap)) or 1)
        for k, n in enumerate(isolated):
            c, rr = divmod(k, per_col)
            n.x = x0 + c * (colw + 40)
            n.y = sum(isolated[j].h + node_gap for j in range(c * per_col, k))
            allnodes[n.id] = n
        width = max(n.x + n.w for n in allnodes.values())
        height = max(n.y + n.h for n in allnodes.values())
    # route edges
    routed = []
    for (idx, chain) in chains:
        e = Eattr[idx]
        reversed_ = idx in rev
        pts = []
        for k, nid in enumerate(chain):
            n = allnodes[nid]
            if n.dummy:
                pts.append((n.x + n.w / 2.0, n.y + n.h / 2.0))
            elif k == 0:
                pts.append((n.x + n.w, n.y + n.h / 2.0))
            else:
                pts.append((n.x, n.y + n.h / 2.0))
        if reversed_:
            pts = pts[::-1]
            # leave from left side of source, enter right side of target
            s, t = allnodes[e["src"]], allnodes[e["dst"]]
            pts[0] = (s.x, s.y + s.h / 2.0)
            pts[-1] = (t.x + t.w, t.y + t.h / 2.0)
        routed.append(dict(e, points=pts, back=reversed_))
    for e in selfloops:
        n = allnodes[e["src"]]
        routed.append(dict(e, points=[(n.x + n.w * 0.7, n.y), (n.x + n.w * 0.3, n.y)], loop=True))
    for e in same:
        a, b = allnodes[e["src"]], allnodes[e["dst"]]
        routed.append(dict(e, points=[(a.x + a.w, a.y + a.h / 2.0), (b.x + b.w, b.y + b.h / 2.0)], arc=True))
    return allnodes, routed, width, height


def _path_d(pts, back=False, loop=False, arc=False):
    if arc:
        (x1, y1), (x2, y2) = pts
        bulge = 26 + min(60, abs(y2 - y1) * 0.18)
        return "M%.1f,%.1f C%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (x1, y1, x1 + bulge, y1, x2 + bulge, y2, x2, y2)
    if loop:
        (x1, y1), (x2, y2) = pts
        return "M%.1f,%.1f C%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (x1, y1, x1 + 10, y1 - 42, x2 - 10, y2 - 42, x2, y2)
    d = "M%.1f,%.1f" % pts[0]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        dx = abs(x2 - x1) * 0.5
        if back:
            dx = max(dx, 60)
            c1 = (x1 - dx, y1) if x2 < x1 else (x1 + dx, y1)
            c2 = (x2 + dx, y2) if x2 < x1 else (x2 - dx, y2)
        else:
            c1 = (x1 + dx, y1)
            c2 = (x2 - dx, y2)
        d += " C%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (c1[0], c1[1], c2[0], c2[1], x2, y2)
    return d


def _midpoint(pts, loop=False, arc=False):
    if arc:
        (x1, y1), (x2, y2) = pts
        return max(x1, x2) + 22 + min(45, abs(y2 - y1) * 0.13), (y1 + y2) / 2.0
    return _midpoint_plain(pts, loop)


def _midpoint_plain(pts, loop=False):
    if loop:
        (x1, y1), (x2, y2) = pts
        return ((x1 + x2) / 2.0, y1 - 32)
    if len(pts) % 2 == 0:
        a, b = pts[len(pts) // 2 - 1], pts[len(pts) // 2]
        return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    return pts[len(pts) // 2]


def render_graph(nodes, edges, title, desc=None, kind="graph", rank_gap=110, node_gap=26, fixed_rank=None, legend=None, pad=24, lanes=None, exact_rank=None):
    """Render a layered graph to an SVG string. With `lanes` (one title per
    column) and `exact_rank`, columns are drawn as labelled architecture lanes."""
    if not nodes:
        return ""
    byid, routed, W, H = layered_layout(nodes, edges, rank_gap=rank_gap, node_gap=node_gap, fixed_rank=fixed_rank, exact_rank=exact_rank)
    head = 44 if lanes else 0
    if head:
        for n in byid.values():
            n.y += head
        for e in routed:
            e["points"] = [(x, y + head) for x, y in e["points"]]
        H += head
    W += pad * 2
    H += pad * 2 + 10
    out = ['<svg class="kbd kbd-%s" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" role="img" aria-label="%s">' % (
        kind, math.ceil(W), math.ceil(H), math.ceil(W), math.ceil(H), esc(title))]
    out.append("<title>%s</title>" % esc(title))
    if desc:
        out.append("<desc>%s</desc>" % esc(desc))
    out.append('<defs><marker id="arr-%s" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
               '<path d="M0,0 L10,5 L0,10 z" class="arrowhead"/></marker></defs>' % kind)
    out.append('<g transform="translate(%d,%d)">' % (pad, pad + 10))
    if lanes:
        cols = defaultdict(list)
        for n in byid.values():
            if not n.dummy:
                cols[n.rank].append(n)
        for r, ns in sorted(cols.items()):
            if r >= len(lanes) or not lanes[r]:
                continue
            x0 = min(n.x for n in ns) - 12
            x1 = max(n.x + n.w for n in ns) + 12
            out.append('<g class="lane"><rect class="lane-bg" x="%.1f" y="0" width="%.1f" height="%.1f" rx="10"/>%s</g>' % (
                x0, x1 - x0, H - pad * 2 - 10, _tspans(wrap(lanes[r], x1 - x0 - 12, 12, 2), (x0 + x1) / 2.0, 18, 14, "lane-t")))
    # edges first
    labels = []
    for e in routed:
        cls = "edge %s" % (e.get("cls") or "")
        if e.get("dashed"):
            cls += " dashed"
        attrs = ' data-src="%s" data-dst="%s"' % (esc(e["src"]), esc(e["dst"]))
        out.append('<path class="%s" d="%s" marker-end="url(#arr-%s)"%s>%s</path>' % (
            cls.strip(), _path_d(e["points"], e.get("back"), e.get("loop"), e.get("arc")), kind, attrs,
            ("<title>%s</title>" % esc(e.get("title") or e.get("label") or "")) if (e.get("title") or e.get("label")) else ""))
        if e.get("label"):
            mx, my = _midpoint(e["points"], e.get("loop"), e.get("arc"))
            lines = wrap(e["label"], e.get("label_w", 150), 11, e.get("label_lines", 2))
            lw = max(text_width(l, 11) for l in lines) + 10
            lh = 13 * len(lines) + 4
            labels.append('<g class="elabel"%s><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="4"/>%s</g>' % (
                attrs, mx - lw / 2.0, my - lh / 2.0, lw, lh, _tspans(lines, mx, my - lh / 2.0 + 12.5, 13)))
    out.extend(labels)
    for n in byid.values():
        if n.dummy:
            continue
        out.append(_render_node(n))
    out.append("</g></svg>")
    svg = "".join(out)
    if legend:
        svg += legend
    return svg


def _render_node(n):
    ref = ' data-ref="%s" tabindex="0"' % esc(n.ref) if n.ref else ""
    title = "<title>%s</title>" % esc(n.title or n.label)
    if n.rows is not None:  # entity box
        parts = ['<g class="node %s" data-node="%s"%s>%s' % (esc(n.cls), esc(n.id), ref, title)]
        parts.append('<rect class="nbox" x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="6"/>' % (n.x, n.y, n.w, n.h))
        parts.append('<rect class="nhead" x="%.1f" y="%.1f" width="%.1f" height="24" rx="6"/>' % (n.x, n.y, n.w))
        parts.append('<rect class="nhead" x="%.1f" y="%.1f" width="%.1f" height="8"/>' % (n.x, n.y + 16, n.w))
        parts.append('<text class="nlabel" x="%.1f" y="%.1f" text-anchor="middle">%s</text>' % (n.x + n.w / 2.0, n.y + 16, esc(wrap(n.label, n.w - 12, 12, 1)[0])))
        for i, (k, name, typ) in enumerate(n.rows):
            y = n.y + 24 + 16 * i + 12
            parts.append('<text class="nkey" x="%.1f" y="%.1f">%s</text>' % (n.x + 6, y, esc(k)))
            parts.append('<text class="nfield" x="%.1f" y="%.1f">%s</text>' % (n.x + 28, y, esc(wrap(name, n.w * 0.55, 11, 1)[0])))
            parts.append('<text class="ntype" x="%.1f" y="%.1f" text-anchor="end">%s</text>' % (n.x + n.w - 6, y, esc(wrap(typ, n.w * 0.32, 10, 1)[0])))
        parts.append("</g>")
        return "".join(parts)
    if "n-start" in n.cls:
        return '<g class="node %s" data-node="%s">%s<circle cx="%.1f" cy="%.1f" r="8"/></g>' % (esc(n.cls), esc(n.id), title, n.x + n.w / 2.0, n.y + n.h / 2.0)
    parts = ['<g class="node %s" data-node="%s"%s>%s' % (esc(n.cls), esc(n.id), ref, title)]
    parts.append('<rect class="nbox" x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%d"/>' % (n.x, n.y, n.w, n.h, 18 if "n-state" in n.cls else 8))
    if "n-state" not in n.cls:
        parts.append('<rect class="nstripe" x="%.1f" y="%.1f" width="5" height="%.1f" rx="2"/>' % (n.x, n.y, n.h))
    lines = wrap(n.label, n.w - 18, 12.5, 2)
    sub = wrap(n.sub, n.w - 18, 10.5, 1) if n.sub else []
    total = len(lines) * 15 + (len(sub) * 13 if sub else 0)
    y0 = n.y + (n.h - total) / 2.0 + 11.5
    parts.append(_tspans(lines, n.x + n.w / 2.0 + 2, y0, 15, "nlabel"))
    if sub:
        parts.append(_tspans(sub, n.x + n.w / 2.0 + 2, y0 + len(lines) * 15 + 0.5, 13, "nsub"))
    if n.badge:
        parts.append('<text class="nbadge" x="%.1f" y="%.1f" text-anchor="end">%s</text>' % (n.x + n.w - 6, n.y + 12, esc(n.badge)))
    parts.append("</g>")
    return "".join(parts)


def entity_node(nid, label, fields, ref=None, max_rows=10, w=210):
    rows = []
    for f in fields[:max_rows]:
        k = "PK" if f.get("key") == "PK" else ("FK" if f.get("relation") in ("FK", "ManyToOne", "OneToOne") or f.get("target") else "")
        rows.append((k, f.get("name", ""), f.get("type") or f.get("relation") or ""))
    if len(fields) > max_rows:
        rows.append(("", "+%d more" % (len(fields) - max_rows), ""))
    h = 24 + 16 * max(len(rows), 1) + 6
    return Node(nid, label=label, w=w, h=h, rows=rows, ref=ref, cls="n-entity", title=label)


# --------------------------------------------------------------------------
# Sequence diagram
# --------------------------------------------------------------------------


def render_sequence(participants, messages, title, lane_w=180, head_h=46, pad=20):
    """participants: list of dicts {id, label, sub, cls, ref}
    messages: list of dicts {src, dst, label, cls, dashed, ref, note(bool)}"""
    if not participants:
        return ""
    idx = {p["id"]: i for i, p in enumerate(participants)}
    n = len(participants)
    W = n * lane_w + pad * 2
    rows = []
    y = head_h + 26
    for m in messages:
        a, b = idx.get(m["src"]), idx.get(m["dst"], idx.get(m["src"]))
        if a is None:
            continue
        span = abs(b - a) * lane_w if a != b else lane_w * 0.92
        width = max(span - 16, 150)
        lines = wrap(m.get("label", ""), width, 11.5, 4)
        h = 15 * len(lines) + (18 if a != b else 22)
        rows.append((m, a, b, lines, y, h))
        y += h + 8
    H = y + 24
    cx = lambda i: pad + i * lane_w + lane_w / 2.0
    out = ['<svg class="kbd kbd-seq" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" role="img" aria-label="%s">' % (
        math.ceil(W), math.ceil(H), math.ceil(W), math.ceil(H), esc(title))]
    out.append("<title>%s</title>" % esc(title))
    out.append('<defs><marker id="arr-seq" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
               '<path d="M0,0 L10,5 L0,10 z" class="arrowhead"/></marker></defs>')
    for i, p in enumerate(participants):
        x = cx(i)
        out.append('<line class="lifeline" x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>' % (x, head_h + 8, x, H - 10))
        ref = ' data-ref="%s" tabindex="0"' % esc(p["ref"]) if p.get("ref") else ""
        bw = lane_w - 18
        out.append('<g class="node %s"%s><title>%s</title><rect class="nbox" x="%.1f" y="8" width="%.1f" height="%d" rx="8"/>' % (
            esc(p.get("cls", "")), ref, esc(p["label"]), x - bw / 2.0, bw, head_h - 4))
        out.append('<rect class="nstripe" x="%.1f" y="8" width="%.1f" height="4" rx="2"/>' % (x - bw / 2.0, bw))
        lab = wrap(p["label"], bw - 12, 12, 1)
        out.append(_tspans(lab, x, 30, 14, "nlabel"))
        if p.get("sub"):
            out.append(_tspans(wrap(p["sub"], bw - 12, 10.5, 1), x, 44, 12, "nsub"))
        out.append("</g>")
    for (m, a, b, lines, y, h) in rows:
        cls = "msg %s" % (m.get("cls") or "")
        ref = ' data-ref="%s" tabindex="0"' % esc(m["ref"]) if m.get("ref") else ""
        if a == b:
            x = cx(a)
            bw = lane_w * 0.92
            out.append('<g class="%s self"%s><rect class="act" x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="6"%s/>%s</g>' % (
                cls, ref, x - bw / 2.0, y, bw, h - 4, ' stroke-dasharray="5 4"' if m.get("dashed") else "",
                _tspans(lines, x, y + 15, 15, "mlabel")))
        else:
            x1, x2 = cx(a), cx(b)
            ly = y + 15 * len(lines) + 6
            out.append('<g class="%s"%s>%s<path class="marrow%s" d="M%.1f,%.1f L%.1f,%.1f" marker-end="url(#arr-seq)"/></g>' % (
                cls, ref, _tspans(lines, (x1 + x2) / 2.0, y + 12, 15, "mlabel"), " dashed" if m.get("dashed") else "",
                x1 + (4 if x2 > x1 else -4), ly, x2 + (-6 if x2 > x1 else 6), ly))
    out.append("</svg>")
    return "".join(out)


# --------------------------------------------------------------------------
# Lane diagram (architecture): fixed columns, compact stacking, side ports
# --------------------------------------------------------------------------


def _bez(p0, p1, p2, p3, t):
    u = 1 - t
    return (u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
            u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1])


def render_lanes(nodes, edges, lanes, rank, title, desc=None, kind="arch", col_gap=120, node_gap=16, pad=24, head=46, label_max=60):
    """Architecture-style diagram: one column per lane, nodes stacked compactly in each column and
    ordered to reduce crossings; edges leave and enter at spread ports on the box sides and are
    labelled in the gap next to their source, so long edges never hide labels behind boxes."""
    byid = {n.id: n for n in nodes}
    merged = {}
    for e in edges:  # one arrow per pair, labels combined
        if e.get("src") not in byid or e.get("dst") not in byid or e["src"] == e["dst"]:
            continue
        k = (e["src"], e["dst"])
        if k not in merged:
            merged[k] = dict(e, _labels=[])
        m = merged[k]
        if e.get("label") and e["label"] not in m["_labels"]:
            m["_labels"].append(e["label"])
        m["dashed"] = bool(m.get("dashed")) and bool(e.get("dashed"))
    edges = []
    for m in merged.values():
        m["label"] = " · ".join(m.pop("_labels"))[:label_max]
        edges.append(m)
    ncols = len(lanes)
    cols = [[n for n in nodes if rank.get(n.id, 0) == r] for r in range(ncols)]
    nb = defaultdict(list)
    for e in edges:
        nb[e["src"]].append(e["dst"])
        nb[e["dst"]].append(e["src"])
    pos = {}
    for c in cols:
        for i, n in enumerate(c):
            pos[n.id] = i / float(max(1, len(c) - 1)) if len(c) > 1 else 0.5
    for _ in range(8):  # barycentric ordering over all neighbours, columns left to right then back
        for r in list(range(ncols)) + list(range(ncols - 1, -1, -1)):
            c = cols[r]
            if len(c) < 2:
                continue
            bary = {n.id: (sum(pos[m] for m in nb[n.id]) / len(nb[n.id])) if nb[n.id] else pos[n.id] for n in c}
            c.sort(key=lambda n: (bary[n.id], pos[n.id]))
            for i, n in enumerate(c):
                pos[n.id] = i / float(len(c) - 1)
    heights = [sum(n.h for n in c) + node_gap * max(0, len(c) - 1) for c in cols]
    H = max(heights or [0])
    col_w = [max([n.w for n in c] or [0]) for c in cols]
    x = 0.0
    xs = []
    for r in range(ncols):
        xs.append(x)
        x += (col_w[r] or 60) + col_gap
    W = x - col_gap
    for r, c in enumerate(cols):
        y = (H - heights[r]) / 2.0
        for n in c:
            n.x = xs[r] + ((col_w[r] or 60) - n.w) / 2.0
            n.y = head + y
            y += n.h + node_gap
    # move each column as a block towards its neighbours, staying inside the tallest column's height
    for _ in range(6):
        for r, c in enumerate(cols):
            if not c or heights[r] >= H:
                continue
            d = [sum(byid[m].y + byid[m].h / 2.0 for m in nb[n.id]) / len(nb[n.id]) - (n.y + n.h / 2.0) for n in c if nb[n.id]]
            if not d:
                continue
            shift = sum(d) / len(d) * 0.6
            top = c[0].y + shift
            top = max(head, min(head + H - heights[r], top))
            delta = top - c[0].y
            for n in c:
                n.y += delta
    H = max([n.y + n.h for n in nodes] or [head]) + 8
    # ports: spread on the side, ordered by the other end's height
    side_edges = defaultdict(list)
    for i, e in enumerate(edges):
        a, b = byid[e["src"]], byid[e["dst"]]
        ra, rb = rank.get(a.id, 0), rank.get(b.id, 0)
        if ra == rb:
            sa, sb = "R", "R"
        elif ra < rb:
            sa, sb = "R", "L"
        else:
            sa, sb = "L", "R"
        side_edges[(a.id, sa)].append((i, b))
        side_edges[(b.id, sb)].append((i, a))
        e["_sides"] = (sa, sb)
    port = {}
    for (nid, side), lst in side_edges.items():
        n = byid[nid]
        lst.sort(key=lambda t: t[1].y + t[1].h / 2.0)
        k = len(lst)
        for j, (i, other) in enumerate(lst):
            off = (j + 1) / float(k + 1) if k > 1 else 0.5
            y = n.y + 6 + off * (n.h - 12)
            px = n.x + n.w if side == "R" else n.x
            port[(i, nid)] = (px, y)
    # edges that span several columns go round the boxes in between, through the nearest gap
    for i, e in enumerate(edges):
        a, b = byid[e["src"]], byid[e["dst"]]
        ra, rb = rank.get(a.id, 0), rank.get(b.id, 0)
        p0, p3 = port[(i, a.id)], port[(i, b.id)]
        pts = [p0]
        if e["_sides"][0] != e["_sides"][1] and abs(rb - ra) > 1:
            step = 1 if rb > ra else -1
            for r in range(ra + step, rb, step):
                c = sorted(cols[r], key=lambda n: n.y)
                if not c:
                    continue
                x0, x1 = xs[r] - 10, xs[r] + col_w[r] + 10
                mid = (x0 + x1) / 2.0
                t = (mid - p0[0]) / float(p3[0] - p0[0]) if p3[0] != p0[0] else 0.5
                ly = pts[-1][1] + (p3[1] - pts[-1][1]) * max(0.0, min(1.0, t))
                if not any(n.y - 6 <= ly <= n.y + n.h + 6 for n in c):
                    continue
                cands = [c[0].y - 12] + [(c[k].y + c[k].h + c[k + 1].y) / 2.0 for k in range(len(c) - 1)
                                         if c[k + 1].y - (c[k].y + c[k].h) >= 10] + [c[-1].y + c[-1].h + 12]
                gy = min(cands, key=lambda y: abs(y - ly))
                pts += [(x0, gy), (x1, gy)] if step > 0 else [(x1, gy), (x0, gy)]
                H = max(H, gy + 12)
        pts.append(p3)
        e["_pts"] = pts
    Wt, Ht = W + pad * 2, H + pad * 2
    out = ['<svg class="kbd kbd-%s" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" role="img" aria-label="%s">' % (
        kind, math.ceil(Wt), math.ceil(Ht), math.ceil(Wt), math.ceil(Ht), esc(title))]
    out.append("<title>%s</title>" % esc(title))
    if desc:
        out.append("<desc>%s</desc>" % esc(desc))
    out.append('<defs><marker id="arr-%s" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
               '<path d="M0,0 L10,5 L0,10 z" class="arrowhead"/></marker></defs>' % kind)
    out.append('<g transform="translate(%d,%d)">' % (pad, pad))
    for r in range(ncols):
        if not cols[r] or not lanes[r]:
            continue
        x0, x1 = xs[r] - 14, xs[r] + col_w[r] + 14
        out.append('<g class="lane"><rect class="lane-bg" x="%.1f" y="0" width="%.1f" height="%.1f" rx="10"/>%s</g>' % (
            x0, x1 - x0, H, _tspans(wrap(lanes[r], x1 - x0 - 12, 12, 2), (x0 + x1) / 2.0, 20, 14, "lane-t")))
    labels = []
    for i, e in enumerate(edges):
        a, b = byid[e["src"]], byid[e["dst"]]
        p0, p3 = port[(i, a.id)], port[(i, b.id)]
        sa, sb = e["_sides"]
        if sa == sb:  # same column: arc to the right
            bulge = 34 + min(70, abs(p3[1] - p0[1]) * 0.25)
            p1, p2 = (p0[0] + bulge, p0[1]), (p3[0] + bulge, p3[1])
        else:
            dx = max(50.0, abs(p3[0] - p0[0]) * 0.45)
            p1 = (p0[0] + (dx if sa == "R" else -dx), p0[1])
            p2 = (p3[0] + (-dx if sb == "L" else dx), p3[1])
        cls = "edge %s%s" % (e.get("cls") or "", " dashed" if e.get("dashed") else "")
        attrs = ' data-src="%s" data-dst="%s"' % (esc(e["src"]), esc(e["dst"]))
        pts = e.get("_pts") or [p0, p3]
        if len(pts) > 2:  # routed: smooth horizontal-tangent curves between the waypoints
            d = ["M%.1f,%.1f" % pts[0]]
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                if abs(ay - by) < 0.5:
                    d.append("L%.1f,%.1f" % (bx, by))
                else:
                    hx = (bx - ax) / 2.0
                    d.append("C%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (ax + hx, ay, bx - hx, by, bx, by))
            dstr = " ".join(d)
        else:
            dstr = "M%.1f,%.1f C%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (p0[0], p0[1], p1[0], p1[1], p2[0], p2[1], p3[0], p3[1])
        out.append('<path class="%s" d="%s" marker-end="url(#arr-%s)"%s><title>%s</title></path>' % (
            cls.strip(), dstr, kind, attrs, esc(e.get("title") or e.get("label") or "")))
        if e.get("label") and len(pts) > 2:  # label in the gap beside the source, on the first leg
            gx = (a.x + a.w + 6 + col_gap / 2.0) if sa == "R" else (a.x - col_gap / 2.0 - 6)
            my = (pts[0][1] + pts[1][1]) / 2.0
            lines = wrap(e["label"], e.get("label_w", col_gap - 14), 11.5, e.get("label_lines", 2))
            lw = max(text_width(l, 11.5) for l in lines) + 10
            lh = 13 * len(lines) + 4
            labels.append([gx, my, lw, lh, attrs, lines])
        elif e.get("label"):
            span = max(1, abs(rank.get(b.id, 0) - rank.get(a.id, 0)))
            t = 0.5 if span == 1 or sa == sb else min(0.5, 0.42 / span)
            mx, my = _bez(p0, p1, p2, p3, t)
            if sa != sb and span > 1:  # keep the label in the gap beside the source column
                gx = (a.x + a.w + 6 + col_gap / 2.0) if sa == "R" else (a.x - col_gap / 2.0 - 6)
                mx = gx
            lines = wrap(e["label"], e.get("label_w", col_gap - 14), 11.5, e.get("label_lines", 2))
            lw = max(text_width(l, 11.5) for l in lines) + 10
            lh = 13 * len(lines) + 4
            labels.append([mx, my, lw, lh, attrs, lines])
    # labels that would overlap (several edges leaving the same box) are pushed apart vertically
    labels.sort(key=lambda L: (L[1], L[0]))
    for _ in range(4):
        moved = False
        for i in range(len(labels)):
            for j in range(i + 1, len(labels)):
                A, B = labels[i], labels[j]
                if abs(A[0] - B[0]) * 2 < A[2] + B[2] and abs(A[1] - B[1]) * 2 < A[3] + B[3] + 4:
                    need = (A[3] + B[3]) / 2.0 + 3 - (B[1] - A[1])
                    A[1] -= need / 2.0
                    B[1] += need / 2.0
                    moved = True
        labels.sort(key=lambda L: (L[1], L[0]))
        if not moved:
            break
    for mx, my, lw, lh, attrs, lines in labels:
        out.append('<g class="elabel"%s><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="4"/>%s</g>' % (
            attrs, mx - lw / 2.0, my - lh / 2.0, lw, lh, _tspans(lines, mx, my - lh / 2.0 + 12.5, 13)))
    for n in nodes:
        out.append(_render_node(n))
    out.append("</g></svg>")
    return "".join(out)
