"""Topic document: one offline HTML page for an ad hoc topic or a section of the estate.

Built from topics/<slug>/footprint.json (code-first, always available), the knowledge base
when it exists, and topics/<slug>/analysis.json (walk-throughs and impact notes written by
topic analysts, merged by `kbtool merge`). Sections go from the summary and architecture down
to functions, lines of code, tables and columns.
"""

import json
from collections import defaultdict
from pathlib import Path

from ..common import read_json, slugify
from . import diagrams as D
from .build import ASSETS, COLL_LABEL, Report
from .diagrams import esc

TOPIC_SECTIONS = [
    ("t-summary", "Summary"), ("t-arch", "Architecture"), ("t-how", "How it works"), ("t-code", "Code footprint"), ("t-data", "Data touched"),
    ("t-states", "States"), ("t-impact", "Impact"), ("t-related", "Related knowledge"), ("t-gaps", "To confirm"), ("t-method", "Method"),
]


class TopicReport(Report):
    def __init__(self, ws, kb, validation, stitch, fp, analysis):
        Report.__init__(self, ws, kb, validation, stitch)
        self.fp = fp
        self.an = analysis or {}
        self.used = set()
        self.fsys = [s["name"] for s in fp.get("systems") or []]

    def ref(self, eid, text=None, cls="ref"):
        if eid in self.index:
            self.used.add(eid)
        return Report.ref(self, eid, text, cls)

    def sec(self, sid, title, body, lead=None):
        return '<section id="%s" class="sec"><header class="sec-h"><h1>%s</h1>%s</header>%s</section>' % (
            sid, esc(title), ('<p class="lead">%s</p>' % esc(lead)) if lead else "", body)

    # ------------------------------------------------------------------ sections
    def t_summary(self):
        fp, imp = self.fp, self.fp["impact"]
        tiles = [("Systems implementing it", len(fp["systems"])), ("Functions", sum(len(f["functions"]) for f in fp["code"])),
                 ("Tables", len(fp["tables"])), ("State machines", len(fp["state_machines"])), ("Schedules", len(fp["jobs"])),
                 ("Connected systems", len(imp["other_systems"])), ("Other code on the same data", len(imp["data_consumers"]))]
        k = '<div class="kpis">%s<div class="kpi"><span class="kpi-l">Blast radius</span><span class="kpi-v"><span class="blast %s">%s</span></span></div></div>' % (
            "".join('<div class="kpi"><span class="kpi-l">%s</span><span class="kpi-v">%d</span></div>' % (esc(a), b) for a, b in tiles),
            esc(imp["blast_radius"]), esc(imp["blast_radius"]))
        scope = ""
        if fp.get("mode") == "section":
            scope = '<p><b>Section:</b> %s%s</p>' % (", ".join("<code>%s</code>" % esc(x) for x in fp["scope"]["include"]),
                                                    (" excluding " + ", ".join("<code>%s</code>" % esc(x) for x in fp["scope"]["exclude"])) if fp["scope"]["exclude"] else "")
        summ = "".join('<p>%s</p>' % self.linkify(x["text"]) for x in self.an.get("summaries") or [])
        sys_rows = "".join('<tr><td>%s</td><td>%s</td><td class="num">%d</td><td class="num">%d</td></tr>' % (
            self.sys_ref(s["name"]), esc(s.get("role") or ""), s["files"], s["functions"]) for s in fp["systems"])
        return self.sec("t-summary", "Summary", k + scope + '<div class="intro"><p>%s</p></div>' % esc(imp["summary"]) + summ +
                        ('<h2>Where it lives</h2><table class="mini wide"><thead><tr><th>System</th><th>Role</th><th>Files</th><th>Functions</th></tr></thead><tbody>%s</tbody></table>' % sys_rows
                         if sys_rows else '<p class="empty">No code matched. See To confirm.</p>'))

    def flow_svg(self):
        """Topic flow as columns: who calls in, the systems in scope (by layer), the data they
        touch, and who is downstream or reads the same data. One arrow per pair, labels combined."""
        fp, imp = self.fp, self.fp["impact"]
        from .deep import LANES
        tier_ix = {k: i for i, (k, _) in enumerate(LANES)}
        tier_title = dict(LANES)
        focus_ids, nodes, edges, rank_of = [], {}, [], {}

        def sid(name):
            return self.resolve("systems", name) or ("x:" + str(name))

        def sysnode(name, focus):
            i = sid(name)
            if i not in nodes:
                e = self.get(i)
                n = self.sys_node(e, w=176, h=54) if e else D.Node(i, label=name, sub="system", cls="n-adjacent", w=176, h=54)
                if not focus:
                    n.cls += " n-dim"
                nodes[i] = n
            return i
        tiers = {}
        for s_ in self.fsys:
            i = sysnode(s_, True)
            focus_ids.append(i)
            e = self.get(i)
            tiers[i] = (self.tier_of(e) if e else None) or "svc"
        focus_cols = sorted(set(tiers.values()), key=lambda t: tier_ix.get(t, 3))
        lanes = ["Calls in"] + ["In scope: " + tier_title.get(t, t) for t in focus_cols] + ["Data", "Downstream & readers"]
        for i in focus_ids:
            rank_of[i] = 1 + focus_cols.index(tiers[i])
        data_col, down_col = 1 + len(focus_cols), 2 + len(focus_cols)
        for f in fp.get("flows") or []:
            edges.append({"src": sysnode(f["from"], True), "dst": sysnode(f["to"], True), "label": f["what"]})
        first = focus_ids[0] if focus_ids else None
        for x in imp["upstream"][:20]:
            i = sysnode(x["system"], x["system"] in self.fsys)
            rank_of.setdefault(i, 0)
            tgt = first
            for fid in focus_ids:  # the in-scope system the call lands in
                if self.get(fid) and x.get("link") and fid in (self.links_of(x["link"]) or []):
                    tgt = fid
            edges.append({"src": i, "dst": tgt, "label": x["what"]})
        for x in imp["downstream"][:20]:
            i = sysnode(x["system"], x["system"] in self.fsys)
            rank_of.setdefault(i, down_col)
            edges.append({"src": first, "dst": i, "label": x["what"]})
        for t in fp["tables"][:12]:
            tid = "t:" + t["table"]
            nodes[tid] = D.Node(tid, label=t["table"], sub="table", cls="n-store", w=150, h=44, title="table " + t["table"])
            rank_of[tid] = data_col
            written = [c for c, k in t["columns"].items() if "written" in k]
            for s_ in self.fsys:
                if s_ in (t.get("writers") or []):
                    edges.append({"src": sid(s_), "dst": tid, "label": ("writes " + ", ".join(written))[:40] if written else "writes"})
                elif s_ in (t.get("readers") or []):
                    edges.append({"src": sid(s_), "dst": tid, "label": "reads"})
        for c in sorted({(x["system"], x["table"]) for x in imp["data_consumers"]}):
            tid = "t:" + c[1]
            if tid not in nodes:
                continue
            if c[0] in self.fsys:
                edges.append({"src": sid(c[0]), "dst": tid, "label": "reads"})
                continue
            i = sysnode(c[0], False)
            rank_of.setdefault(i, down_col)
            edges.append({"src": tid, "dst": i, "label": "read by", "dashed": True})
        edges = [e for e in edges if e.get("src") in nodes and e.get("dst") in nodes]
        if not edges and len(nodes) < 2:
            return ""
        used = sorted(set(rank_of.get(i, 1) for i in nodes))
        remap = {r: k for k, r in enumerate(used)}
        return D.render_lanes(list(nodes.values()), edges, [lanes[r] for r in used], {i: remap[rank_of.get(i, 1)] for i in nodes},
                              "How %s travels across systems" % fp["name"], kind="land", col_gap=150, node_gap=18,
                              desc="Columns left to right: callers, the systems in scope, the data they touch, downstream systems and other readers.")

    def links_of(self, link_id):
        """System ids at the receiving end of a stitched link."""
        for l in self.stitch.get("links", []) if isinstance(self.stitch, dict) else []:
            if l.get("id") == link_id:
                return [self.resolve("systems", l.get("to_system"))]
        return []

    def t_arch(self):
        connected = self.fp["impact"]["other_systems"]
        svg = self.arch_svg(scope=self.fsys + connected, neighbours=False, focus=self.fsys, title="Architecture around %s" % self.fp["name"])
        out = [self.figure(svg, "Systems that implement the topic (bright) and the systems connected to it (faded), by architectural layer.", fid="t-arch-main")]
        fl = self.flow_svg()
        if fl:
            out.append(self.figure(fl, "Flow of this topic: calls, events and data between systems. Dashed: other systems reading the same data.", fid="t-flow"))
        for s in self.fsys[:6]:
            e = self.get(self.resolve("systems", s))
            if e:
                sv = self.subsystem_svg(e)
                if sv:
                    out.append('<details class="er sub"><summary>Inside %s</summary>%s</details>' % (esc(self.label(e)), self.figure(sv, "Entry points, modules and dependencies.")))
        return self.sec("t-arch", "Architecture", "".join(out))

    def _entry_points(self):
        """KB entry points (APIs, screens, jobs) whose code sits inside the footprint."""
        fn = {(f["repo"], f["path"]): {x.get("qual") for x in f.get("functions") or []} for f in self.fp["code"]}
        section = self.fp.get("mode") == "section"
        tr = self.tracer()
        cm = tr.cm if tr else None

        def inside(x):
            """The entry's own handler is one of the footprint's functions (a whole file only
            when the footprint keeps no function list for it, or for a section)."""
            if not isinstance(x, dict) or (x.get("repo"), x.get("path")) not in fn:
                return False
            quals = fn[(x["repo"], x["path"])]
            if section or not quals or cm is None:
                return True
            line = (x.get("lines") or [None])[0]
            q = cm.function_at(x["repo"], x["path"], line) if line else None
            return q in quals if q else False
        def component_inside(e):
            """A screen whose component (not only its route line) is footprint code."""
            comp = e.get("component")
            if not comp or cm is None:
                return False
            for x in e.get("evidence") or []:
                if not isinstance(x, dict) or not x.get("repo"):
                    continue
                for rel, f in ((cm.index(x["repo"]) or {}).get("files") or {}).items():
                    if (x["repo"], rel) not in fn:
                        continue
                    quals = fn[(x["repo"], rel)]
                    for sy in f.get("symbols") or []:
                        if sy.get("name") == comp and (section or not quals or sy.get("qual") in quals or
                                                       any(q.startswith(comp + ".") for q in quals if q)):
                            return True
            return False
        out = []
        for coll in ("screens", "apis", "jobs"):
            for e in self.items(coll):
                if any(inside(x) for x in e.get("evidence") or []) or (coll == "screens" and component_inside(e)):
                    out.append((coll, e))
        if not out:  # no knowledge base yet: start from the facts the scanner saw in footprint code
            for kind in ("screens", "apis", "jobs"):
                for it in (self.fp.get("facts") or {}).get(kind, [])[:20]:
                    out.append((kind, {"id": "F:%s:%s:%s" % (it["system"], it["path"], it["line"]), "name": it["label"], "system": it["system"],
                                       "evidence": [{"type": "code", "repo": it["system"], "path": it["path"], "lines": [it["line"]]}]}))
        return out

    def t_how(self):
        out = []
        for w in self.an.get("walkthrough") or []:
            parts, order, msgs = [], [], []
            prev = None
            for st in w.get("steps") or []:
                pid = (st.get("system") or "?") + ":" + (st.get("layer") or "")
                if pid not in order:
                    order.append(pid)
                    parts.append({"id": pid, "label": self.sys_label(st.get("system")) if st.get("system") else "?", "sub": st.get("layer") or "",
                                  "cls": "n-core", "ref": self.resolve("systems", st.get("system"))})
                msgs.append({"src": prev or pid, "dst": pid, "label": (st.get("action") or "")[:70], "dashed": st.get("status") in ("INFERRED", "UNRESOLVED")})
                prev = pid
            seq = D.render_sequence(parts, msgs, w["name"]) if len(parts) > 1 else ""
            def fn_html(f):  # break only after a dot, never inside a name
                return ('<code class="fn">%s</code>' % "<wbr>".join(esc(x) + ("." if k < len(f.split(".")) - 1 else "") for k, x in enumerate(f.split(".")))) if f else ""

            def note_html(st):
                bits = [('<div class="snote">%s</div>' % esc(st["note"])) if st.get("note") else "",
                        ('<div class="snote"><b>Open question:</b> %s</div>' % esc(st["question"])) if st.get("question") else ""]
                return "".join(bits)
            rows = "".join('<tr><td class="num">%d</td><td>%s%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s %s</td></tr>' % (
                i + 1, self.linkify(st.get("action") or ""), note_html(st),
                esc(st.get("layer") or ""), self.sys_ref(st.get("system")) if st.get("system") else "", fn_html(st.get("function") or ""),
                "<br>".join("<code>%s</code> %s <span class=\"muted\">%s</span>" % (esc(d.get("table")), esc(", ".join(d.get("columns") or [])), esc(d.get("op") or ""))
                            for d in st.get("data") or []),
                self.badge(st.get("status"), True), self.cites(st.get("evidence"), 2)) for i, st in enumerate(w.get("steps") or []))
            out.append('<div class="card"><h3>%s %s</h3>%s%s<table class="steps"><thead><tr><th>#</th><th>What happens</th><th>Layer</th><th>System</th><th>Function</th>'
                       '<th>Data</th><th>Evidence</th></tr></thead><tbody>%s</tbody></table></div>' % (
                           esc(w["name"]), self.badge(w.get("status"), True), ('<p><b>Trigger:</b> %s</p>' % self.linkify(w["trigger"])) if w.get("trigger") else "",
                           self.figure(seq, "Sequence of the steps across systems and layers.") if seq else "", rows))
        eps = self._entry_points()
        if eps:
            blocks = []
            for coll, e in eps[:60]:
                tr = self.entry_trace(e, coll, depth=5, max_nodes=16)
                head = esc(self.label(e)) if coll != "apis" else '<span class="meth m-%s">%s</span> %s' % (
                    esc((e.get("method") or "").lower()), esc(e.get("method") or ""), esc(e.get("path") or self.label(e)))
                blocks.append('<details class="xep"%s><summary><span class="chip">%s</span> %s <span class="muted">%s</span></summary>%s</details>' % (
                    " open" if not blocks else "", esc(COLL_LABEL.get(coll, coll)), head, esc(self.sys_label(e.get("system"))), self.trace_html(tr)))
            out.append('<h2>Entry points, traced through the code</h2><p class="muted">Each entry point opens into the chain of functions it runs, with the code, '
                       'the data it touches and the calls it makes to other systems.</p><div class="xtools"><button class="xall" data-open="1">Expand all</button>'
                       '<button class="xall" data-open="0">Collapse all</button></div>' + "".join(blocks))
        if not out:
            out.append('<p class="empty">No entry point was found in the footprint. Dispatch the topic analyst packets for a walk-through.</p>')
        return self.sec("t-how", "How it works", "".join(out), "From the trigger down to the line of code that does the work.")

    def t_code(self):
        by_sys = defaultdict(list)
        for f in self.fp["code"]:
            by_sys[f["repo"]].append(f)
        tr = self.tracer()
        out = []
        for s, files in by_sys.items():
            fl = []
            for f in files[:80]:
                fns = []
                for fn in f["functions"][:15]:
                    code = ""
                    if tr:
                        code = self.code_block({"system": s, "path": f["path"], "start": fn.get("line") or 1, "end": fn.get("end") or fn.get("line") or 1,
                                                "excerpt": tr.cm.excerpt(s, f["path"], fn.get("line") or 1, fn.get("end") or fn.get("line") or 1, 40)})
                    fns.append('<details class="xp"><summary><code class="fn">%s</code> <span class="muted">lines %s-%s</span> <span class="why">%s</span></summary>%s</details>' % (
                        esc(fn["qual"]), fn.get("line"), fn.get("end"), esc("; ".join(fn.get("why") or [])[:160]), code))
                fl.append('<details class="xep"><summary><code>%s</code> <span class="why">%s</span></summary><div style="padding:0 12px 8px">%s</div></details>' % (
                    esc(f["path"]), esc("; ".join(f["why"][:3])), "".join(fns) or '<p class="muted">File-level member (configuration, SQL or template).</p>'))
            out.append('<details class="xsys" open><summary><span class="xs-name">%s</span> <span class="muted">%d files</span></summary><div class="xbody">%s</div></details>' % (
                self.sys_ref(s), len(files), "".join(fl)))
        return self.sec("t-code", "Code footprint", ('<div class="xtools"><input class="xfilter" type="search" placeholder="Filter files and functions...">'
                                                     '<button class="xall" data-open="1">Expand all</button><button class="xall" data-open="0">Collapse all</button></div>' + "".join(out))
                        if out else '<p class="empty">No code matched.</p>', "Every file and function in scope, ranked, with the reason it is included.")

    def t_data(self):
        fp = self.fp
        dm = {t["name"]: t for t in self.deep()["dm"].get("tables") or []}
        out = []
        for t in fp["tables"]:
            full = dm.get(t["table"]) or {}
            rows = []
            for c in full.get("columns") or []:
                touched = t["columns"].get(c["name"])
                if t["columns"] and not touched:
                    continue
                users = (c.get("written_by") or []) + (c.get("read_by") or []) + (c.get("filtered_by") or [])
                rows.append('<tr><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                    esc(c["name"]), esc(c.get("type") or ""), esc("/".join(touched or [])), esc(", ".join(c.get("enum_values") or c.get("values_seen") or [])[:120]),
                    esc(c.get("fk") or ""), "".join('<span class="chip fnc" title="%s:%s">%s <span class="muted">%s</span></span>' % (
                        esc(u["path"]), u["line"], esc((u.get("function") or "").split(".")[-1] or u["path"].rsplit("/", 1)[-1]), esc(u["system"])) for u in users[:6])))
            out.append('<div class="card"><h3><code>%s</code> %s</h3><p class="muted">Systems: %s; written by %s; read by %s.</p>%s</div>' % (
                esc(t["table"]), '<span class="chip warn">written by several systems</span>' if t.get("shared_write") else "",
                esc(", ".join(t.get("systems") or [])), esc(", ".join(t.get("writers") or []) or "-"), esc(", ".join(t.get("readers") or []) or "-"),
                ('<table class="mini dict"><thead><tr><th>Column</th><th>Type</th><th>Topic code</th><th>Values</th><th>References</th><th>All code using it</th></tr></thead><tbody>%s</tbody></table>' % "".join(rows))
                if rows else '<p class="muted">Used at table level (no column detail in the code).</p>'))
        dc = self.fp["impact"]["data_consumers"]
        if dc:
            out.append('<h2>Other code using the same data</h2><table class="mini wide"><thead><tr><th>System</th><th>Table.column</th><th>Use</th><th>Function</th><th>Where</th></tr></thead><tbody>%s</tbody></table>' % "".join(
                '<tr><td>%s</td><td><code>%s.%s</code></td><td>%s</td><td><code>%s</code></td><td>%s</td></tr>' % (
                    self.sys_ref(x["system"]), esc(x["table"]), esc(x["column"]), esc(x["use"]), esc(x.get("function") or ""),
                    self.cite({"type": "code", "repo": x["system"], "path": x["path"], "lines": [x["line"]]})) for x in dc))
        return self.sec("t-data", "Data touched", "".join(out) or '<p class="empty">No table use was found in the footprint code.</p>',
                        "Tables and columns the topic reads and writes, and who else depends on them.")

    def t_states(self):
        out = []
        mined = {m["key"]: m for m in (read_json(self.ws.p("insights", "state_machines.json"), {}) or {}).get("machines", [])}
        for m in self.fp["state_machines"]:
            sid = self.resolve("state_machines", m["key"])
            sm = self.get(sid) if sid else mined.get(m["key"])
            if not sm:
                continue
            svg = self.state_svg(sm)
            trs = "".join('<tr><td>%s</td><td>%s</td><td><code>%s</code></td><td>%s</td><td>%s</td></tr>' % (
                esc(t.get("from") or ""), esc(t.get("to") or ""), esc(t.get("trigger") or ""), esc(t.get("guard") or t.get("guard_enforcement") or ""),
                self.cites(t.get("evidence"), 2)) for t in sm.get("transitions") or [])
            gaps = "".join("<li>%s</li>" % esc(a) for a in m.get("anomalies") or [])
            out.append('<div class="card"><h3>%s</h3>%s%s<table class="mini wide"><thead><tr><th>From</th><th>To</th><th>Changed by</th><th>Current state checked</th><th>Where</th></tr></thead><tbody>%s</tbody></table></div>' % (
                self.ref(sid, m["name"]) if sid else esc(m["name"]), self.figure(svg, "Dot: creation. Double border: final. 'any state': not checked by the code."),
                ('<h4>Needs a decision</h4><ul class="inv">%s</ul>' % gaps) if gaps else "", trs))
        return self.sec("t-states", "States", "".join(out) or '<p class="empty">No status field is changed by the footprint code.</p>',
                        "Lifecycles the topic moves, reconstructed from assignments, guards and queries in code.")

    def t_impact(self):
        imp = self.fp["impact"]

        def card(title, rows, empty):
            body = "".join("<li>%s</li>" % r for r in rows) or '<li class="muted">%s</li>' % esc(empty)
            return '<div class="card"><h3>%s</h3><ul class="plain">%s</ul></div>' % (esc(title), body)

        def where(x):
            return self.cite({"type": "code", "repo": x["system"], "path": x["path"], "lines": [x["line"]]}) if x.get("path") else ""
        up = ["%s <span class=\"muted\">%s</span> %s %s" % (self.sys_ref(x["system"]), esc(x["via"]), esc(x["what"]), where(x)) for x in imp["upstream"]]
        down = ["%s <span class=\"muted\">%s</span> %s %s" % (self.sys_ref(x["system"]), esc(x["via"]), esc(x["what"]), where(x)) for x in imp["downstream"]]
        dc = ["%s %s <code>%s.%s</code> %s" % (self.sys_ref(x["system"]), esc(x["use"]), esc(x["table"]), esc(x["column"]), where(x)) for x in imp["data_consumers"][:40]]
        jobs = ["%s <span class=\"muted\">%s</span>" % (self.ref(j["id"], j.get("name")) if j["id"] in self.index else esc(j.get("name")), esc(j.get("schedule") or ""))
                for j in imp["schedules"]]
        notes = ["%s: %s %s %s" % (esc(n.get("change") or "Change"), self.linkify(n.get("affected") or ""), ('<div class="qdet">%s</div>' % esc(n["why"])) if n.get("why") else "",
                                    self.cites(n.get("evidence"), 2)) for n in self.an.get("impact") or []]
        head = '<p>Blast radius <span class="blast %s">%s</span> (score %d): %s</p>' % (esc(imp["blast_radius"]), esc(imp["blast_radius"]), imp["score"], esc(imp["summary"]))
        grid = '<div class="impact-grid">%s%s%s%s%s</div>' % (
            card("Upstream: calls or triggers it", up, "Nothing outside the topic calls it (entry is a screen, a schedule or a person)."),
            card("Downstream: it calls, publishes or writes", down, "No outbound calls or events found."),
            card("Other code using the same data", dc, "No other code uses the same columns."),
            card("Schedules that run it", jobs, "Not scheduled."),
            card("External parties", [esc(x) for x in imp["external"]], "None."))
        return self.sec("t-impact", "Impact", head + grid + (('<h2>Analyst impact notes</h2><ul>%s</ul>' % "".join("<li>%s</li>" % n for n in notes)) if notes else ""),
                        "What else moves when this topic changes.")

    def t_related(self):
        out = []
        for coll, items in sorted((self.fp.get("kb") or {}).items()):
            rows = "".join('<li>%s %s <span class="why">%s</span></li>' % (self.ref(x["id"], x.get("name")), self.badge(x.get("status"), True), esc(x.get("why") or ""))
                           for x in items[:40])
            out.append('<div class="card"><h3>%s <span class="muted">%d</span></h3><ul class="plain">%s</ul></div>' % (esc(COLL_LABEL.get(coll, coll)), len(items), rows))
        if self.fp.get("docs"):
            out.append('<div class="card"><h3>Documents</h3><ul class="plain">%s</ul></div>' % "".join(
                "<li>%s <span class=\"muted\">%s</span></li>" % (esc(d.get("title") or d["section"]), esc(d.get("path") or d["doc"])) for d in self.fp["docs"]))
        if self.fp.get("jira"):
            out.append('<div class="card"><h3>Jira</h3><ul class="plain">%s</ul></div>' % "".join(
                "<li>%s %s <span class=\"muted\">%s</span></li>" % (self.ref(j["key"], j["key"]) if j["key"] in self.index else esc(j["key"]), esc(j.get("summary") or ""),
                                                                   esc(j.get("status") or "")) for j in self.fp["jira"]))
        return self.sec("t-related", "Related knowledge", '<div class="impact-grid">%s</div>' % "".join(out) if out else
                        '<p class="empty">No knowledge-base entries cite this code yet. Run merge after the analyst phases.</p>')

    def t_gaps(self):
        g = self.fp.get("gaps") or []
        rows = "".join('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % (self.ref(x["id"]) if x["id"] in self.index else esc(x["id"]), self.linkify(x["name"] + (": " + x["detail"] if x.get("detail") else "")),
                                                                     self.badge(x["status"], True) if x["status"] in ("INFERRED", "DOC_ONLY", "CONFLICT", "UNRESOLVED") else esc(x["status"]))
                       for x in g)
        qs = [q for q in (self.fp.get("kb") or {}).get("questions", [])]
        nxt = "".join("<li><b>%s</b> <span class=\"muted\">%s</span></li>" % (esc(n["name"]), esc(n["why"])) for n in self.fp.get("next_topics") or [])
        return self.sec("t-gaps", "To confirm", (('<table class="mini wide"><thead><tr><th>Item</th><th>What is not confirmed</th><th>Status</th></tr></thead><tbody>%s</tbody></table>' % rows) if rows else
                                                 '<p class="muted">Nothing flagged.</p>') +
                        (('<h2>Open questions</h2><ul class="plain">%s</ul>' % "".join("<li>%s</li>" % self.ref(q["id"], q["name"]) for q in qs)) if qs else "") +
                        (('<h2>Suggested next topics</h2><ul class="plain">%s</ul>' % nxt) if nxt else ""),
                        "Statements the code did not confirm, and where to look next.")

    def t_method(self):
        fp = self.fp
        w = fp.get("word_weights") or {}
        return self.sec("t-method", "Method", (
            '<dl class="pmeta"><dt>Mode</dt><dd>%s</dd><dt>Words and weight</dt><dd>%s</dd><dt>Search terms</dt><dd>%s</dd><dt>Seeds</dt><dd>%s</dd>'
            '<dt>Call-graph depth</dt><dd>%s</dd><dt>Analysed commits</dt><dd>%s</dd><dt>Generated</dt><dd>%s</dd></dl>'
            '<p class="muted">Code first: the footprint comes from a ranked search over all code, symbol names, scanner facts, the data dictionary and the call graph, '
            'then cross-repository links, shared data and schedules. Rare words weigh more than common ones. Statements that the code does not confirm are listed '
            'under To confirm. Re-run the topic command after the analysis branch moves; this page reports the commits it was built from.</p>') % (
            esc(fp["mode"]), esc(", ".join("%s (%s)" % kv for kv in w.items())), esc(", ".join(fp["terms"])), esc(", ".join(fp["seeds"]) or "-"), fp["depth"],
            "".join("<code>%s %s</code> " % (esc(k), esc((v or "")[:10])) for k, v in fp["commits"].items()), esc(fp["generated_at"][:16].replace("T", " "))))

    # ------------------------------------------------------------------ page
    def render_topic(self):
        sections = [self.t_summary(), self.t_arch(), self.t_how(), self.t_code(), self.t_data(), self.t_states(), self.t_impact(), self.t_related(),
                    self.t_gaps(), self.t_method()]
        nav = '<div class="ng">Topic</div><ul>%s</ul>' % "".join('<li><a href="#%s">%s</a></li>' % (sid, esc(t)) for sid, t in TOPIC_SECTIONS)
        main_name = slugify(self.meta.get("system_name") or "system")
        back = ""
        if self.ws.p("report", "%s-knowledge-base.html" % main_name).exists():
            back = '<div class="ng">Estate</div><ul><li><a href="../%s-knowledge-base.html">Full knowledge base</a></li></ul>' % esc(main_name)
        templates = ""
        done = set()
        while True:  # detail panels for every entity referenced, including those referenced from panels
            todo = [e for e in self.used if e not in done]
            if not todo:
                break
            for eid in todo:
                done.add(eid)
                coll, e = self.index[eid]
                templates += self.detail(coll, e)
        sidx = json.dumps([r for r in self.search_index() if r[0] in done], ensure_ascii=False).replace("</", "<\\/")
        css = (ASSETS / "report.css").read_text(encoding="utf-8")
        js = (ASSETS / "report.js").read_text(encoding="utf-8")
        fp = self.fp
        name = self.meta.get("system_name") or "System"
        return """<!DOCTYPE html>
<html lang="en" data-depth="technical">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="generator" content="system-knowledge-base">
<title>{title}</title><style>{css}</style></head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="top">
  <button class="navtoggle" aria-label="Toggle navigation">&#9776;</button>
  <div class="brand"><span class="b-name">{tname}</span><span class="b-sub">Topic deep-dive · {name}</span></div>
  <div class="search"><input id="q" type="search" placeholder="Search entries cited by this topic..." aria-label="Search" autocomplete="off"><div id="qres" role="listbox"></div></div>
  <div class="depth" role="group" aria-label="Level of detail"><button data-depth="business">Business</button><button data-depth="functional">Functional</button><button data-depth="technical">Technical</button></div>
  <button class="icon" id="theme" title="Switch light / dark" aria-label="Switch light or dark theme"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 0 0 16z" fill="currentColor"/></svg></button>
  <button class="icon" id="print" title="Print or save as PDF" aria-label="Print"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 9V4h10v5"/><rect x="4" y="9" width="16" height="7" rx="2"/><path d="M7 14h10v6H7z"/></svg></button>
</header>
<nav class="side" aria-label="Sections">{nav}{back}<div class="side-foot">Generated {gen}<br>{mode}</div></nav>
<main id="main">
<div class="cover"><div class="c-org">{name}</div><h1 class="c-title">{tname}</h1><div class="c-sub">{sub}</div>
<div class="c-meta"><span>Mode: {mode}</span><span>Generated: {gen}</span><span>Branches: {branches}</span></div></div>
{sections}
<footer class="foot">Built from source code at the commits listed under Method. Code is the source of truth; anything it does not confirm is listed under To confirm.</footer>
</main>
<aside id="drawer" aria-hidden="true" aria-label="Details"><div class="dr-bar"><button id="dr-back" aria-label="Back">&larr;</button><span class="dr-crumb"></span><button id="dr-close" aria-label="Close">&times;</button></div><div class="dr-body"></div></aside>
<div id="tip" role="tooltip"></div>
<div id="templates" hidden>{templates}</div>
<script id="search-index" type="application/json">{sidx}</script>
<script>{js}</script>
</body></html>
""".format(title=esc("%s - topic deep-dive" % fp["name"]), css=css, tname=esc(fp["name"]), name=esc(name), nav=nav, back=back,
           gen=esc(fp["generated_at"][:16].replace("T", " ")), mode=esc("section of the code" if fp["mode"] == "section" else "ad hoc topic"),
           sub=esc(fp["impact"]["summary"]), branches=esc(", ".join(sorted({v for v in fp.get("branches", {}).values() if v})) or "-"),
           sections="".join(sections), templates=templates, sidx=sidx, js=js)


def build_topic_report(ws, slug):
    fp = read_json(ws.p("topics", slug, "footprint.json"))
    if not fp:
        raise SystemExit("no footprint for topic %s - run the topic command first" % slug)
    kb = read_json(ws.p("kb", "kb.json")) or {"meta": {"system_name": ws.config().get("system_name") or "System"}}
    validation = read_json(ws.p("kb", "validation.json"), {}) or {}
    stitch = read_json(ws.p("stitch", "links.json"), {}) or {}
    rep = TopicReport(ws, kb, validation, stitch, fp, read_json(ws.p("topics", slug, "analysis.json"), {}) or {})
    html_text = rep.render_topic()
    out = ws.p("report", "topics", slug + ".html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html_text, encoding="utf-8")
    return out


def build_all_topics(ws):
    idx = read_json(ws.p("topics", "index.json"), {"topics": []}) or {"topics": []}
    return [build_topic_report(ws, t["slug"]) for t in idx.get("topics", []) if ws.p("topics", t["slug"], "footprint.json").exists()]
