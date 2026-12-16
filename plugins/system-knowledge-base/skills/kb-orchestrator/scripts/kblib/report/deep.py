"""Architecture, drill-down and data views of the report.

* architecture: the whole estate as labelled lanes (people, front ends, edge, services,
  messaging, batch, data stores, external parties), and one diagram per subsystem
  (who uses it, its entry points, its modules, what it depends on)
* functional drill-down: system -> capability -> process -> entry point -> the chain of
  functions it runs -> the code lines -> the tables and columns they touch -> the next system
* data dictionary: every table and column with type, key, references, allowed values,
  values seen in code and the functions that read, write or filter it
* topics: the deep-dive documents produced for ad hoc topics and sections
* memory: saved context, lessons learned and suggestions for the next round
"""

import re
from collections import Counter, defaultdict

from ..common import read_json, slugify, web_url_for
from . import diagrams as D
from .diagrams import esc

TIER_OF_KIND = {
    "frontend-web-app": "front", "mobile-app": "front", "server-rendered-web-app": "front", "api-gateway": "edge",
    "backend-service": "svc", "application": "svc", "full-stack-application": "svc", "serverless-functions": "svc", "mainframe-application": "svc",
    "library": "svc", "batch-worker": "batch", "data-pipeline": "batch", "database": "data", "external-system": "ext",
}
LANES = [("people", "People & roles"), ("front", "Front ends"), ("edge", "Edge & gateway"), ("svc", "Services"), ("msg", "Messaging"),
         ("batch", "Batch & pipelines"), ("data", "Data stores"), ("ext", "External parties")]
SUB_LANES = ["Used by", "Entry points", "Inside (modules)", "Depends on"]
MAX_TRACES = 400


class DeepViews(object):
    # ------------------------------------------------------------------ shared data
    def deep(self):
        if getattr(self, "_deep", None) is None:
            ws = self.ws
            self._deep = {
                "dm": read_json(ws.p("insights", "data_model.json"), {}) or {},
                "ins": read_json(ws.p("insights", "insights.json"), {}) or {},
                "topics": (read_json(ws.p("topics", "index.json"), {}) or {}).get("topics", []),
            }
            self._traces_used = 0
        return self._deep

    def tracer(self):
        if getattr(self, "_tracer", None) is None:
            from ..trace import Tracer
            try:
                self._tracer = Tracer(self.ws, data_model=self.deep()["dm"], stitch=self.stitch)
            except Exception:  # traces are an enhancement: never block the report
                self._tracer = False
        return self._tracer

    def tier_of(self, s):
        kind = s.get("kind") or ""
        if s.get("role") == "external" or kind == "external-system":
            return "ext"
        if s.get("role") == "infrastructure" or kind in ("infrastructure", "documentation-or-config"):
            return None
        t = TIER_OF_KIND.get(kind, "svc")
        if t == "svc":
            key = s.get("key") or s.get("name")
            has_api = any(a.get("system") in (key, s.get("repo")) for a in self.items("apis"))
            has_job = any(j.get("system") in (key, s.get("repo")) for j in self.items("jobs"))
            if has_job and not has_api and kind not in ("serverless-functions",):
                t = "batch"
        return t

    # ------------------------------------------------------------------ architecture
    def arch_svg(self, scope=None, title="Architecture", neighbours=True, focus=None):
        """Lane diagram of the estate, or of the systems in `scope` plus their direct neighbours."""
        systems = [s for s in self.items("systems") if self.tier_of(s)]
        sid_of = {}
        for s in systems:
            for k in (s.get("key"), s.get("name"), s.get("repo"), s["id"]):
                if k:
                    sid_of[k] = s["id"]
        keep = None
        if scope:
            core = {sid_of.get(x) or self.resolve("systems", x) for x in scope}
            core.discard(None)
            keep = set(core)
            if neighbours:
                for i in self.items("integrations"):
                    a, b = self.resolve("systems", i.get("from")), self.resolve("systems", i.get("to"))
                    if a in core and b:
                        keep.add(b)
                    if b in core and a:
                        keep.add(a)
        nodes, tier, edges = [], {}, []
        for s in systems:
            if keep is not None and s["id"] not in keep:
                continue
            n = self.sys_node(s, w=172, h=58)
            dim_set = focus if focus is not None else (scope if neighbours else None)
            if keep is not None and dim_set and s["id"] not in {sid_of.get(x) or self.resolve("systems", x) for x in dim_set}:
                n.cls += " n-dim"
            nodes.append(n)
            tier[s["id"]] = self.tier_of(s)
        present = set(tier)
        pairs = defaultdict(Counter)
        for i in self.items("integrations"):
            kind = i.get("kind")
            if kind in ("message", "database"):
                continue
            a, b = self.resolve("systems", i.get("from")), self.resolve("systems", i.get("to"))
            via = self.resolve("systems", i.get("via_system")) if i.get("via_system") else None
            lab = {"http": "HTTP", "grpc": "gRPC", "file": "file", "invoke": "invokes", "soap": "SOAP", "dependency": "after"}.get(kind, kind or "uses")
            if a in present and b in present and via in present and via not in (a, b):
                pairs[(a, via)][lab] += 1
                pairs[(via, b)][lab] += 1
            elif a in present and b in present and a != b:
                pairs[(a, b)][lab] += 1
        for (a, b), c in pairs.items():
            edges.append({"src": a, "dst": b, "label": " · ".join(k + (" ×%d" % v if v > 1 else "") for k, v in c.most_common(2)),
                          "title": "%s → %s" % (self.label(self.get(a)), self.label(self.get(b)))})
        # messaging
        chans = [c for c in self.items("channels") if any(self.resolve("systems", p) in present for p in (c.get("producers") or []) + (c.get("consumers") or []))]
        for c in chans[:24]:
            nodes.append(D.Node(c["id"], label=c.get("name") or c["key"], sub=c.get("broker") or "channel", cls="n-channel", w=172, h=48, ref=c["id"]))
            tier[c["id"]] = "msg"
            for p in c.get("producers") or []:
                sp = self.resolve("systems", p)
                if sp in present:
                    edges.append({"src": sp, "dst": c["id"], "label": "", "title": "publishes"})
            for p in c.get("consumers") or []:
                sp = self.resolve("systems", p)
                if sp in present:
                    edges.append({"src": c["id"], "dst": sp, "label": "", "title": "delivers to"})
        # data stores: cloud stores plus each system's own database (tables it defines)
        stores = [d for d in self.stitch.get("data_stores") or [] if str(d.get("kind") or "").lower() not in ("table", "queue", "topic", "stream", "channel", "view")]
        for ds in stores[:20]:  # queues and topics are channels; SQL tables are grouped under each system's database below
            users = [self.resolve("systems", x) for x in (ds.get("writers") or []) + (ds.get("readers") or [])]
            if not any(u in present for u in users):
                continue
            did = "ds:" + ds["id"]
            nodes.append(D.Node(did, label=ds.get("name") or ds["id"], sub=ds.get("kind") or "store", cls="n-store", w=172, h=48,
                                title="%s (%s); written by %s" % (ds.get("name"), ds.get("kind"), ", ".join(ds.get("writers") or []) or "-")))
            tier[did] = "data"
            for w in ds.get("writers") or []:
                sw = self.resolve("systems", w)
                if sw in present:
                    edges.append({"src": sw, "dst": did, "label": "", "title": "writes"})
            for r in ds.get("readers") or []:
                sr = self.resolve("systems", r)
                if sr in present and r not in (ds.get("writers") or []):
                    edges.append({"src": sr, "dst": did, "label": "", "title": "reads", "dashed": True})
        by_owner = defaultdict(list)
        for t in self.deep()["dm"].get("tables", []):
            if t.get("orm") and t.get("systems"):
                owner = (t.get("writers") or t.get("systems"))[0]
                by_owner[owner].append(t)
        for owner, tabs in by_owner.items():
            so = self.resolve("systems", owner)
            if so not in present:
                continue
            did = "db:" + owner
            nodes.append(D.Node(did, label="%s database" % self.sys_label(owner), sub="%d tables" % len(tabs), cls="n-store", w=172, h=48,
                                title="Tables: " + ", ".join(t["name"] for t in tabs[:20])))
            tier[did] = "data"
            edges.append({"src": so, "dst": did, "label": "", "title": "owns"})
            readers = set()
            for t in tabs:
                readers |= set(t.get("readers") or []) | set(t.get("writers") or [])
            for r in sorted(readers - {owner}):
                sr = self.resolve("systems", r)
                if sr in present:
                    edges.append({"src": sr, "dst": did, "label": "", "title": "uses tables owned by another system", "dashed": True, "cls": "e-db"})
        # people
        fronts = [x for x in present if tier.get(x) == "front"]
        roles = self.items("roles")
        if roles:
            for r in roles[:10]:
                rid = "role:" + r["id"]
                targets = [self.resolve("systems", x) for x in r.get("systems") or []]
                targets = [t for t in targets if t in present]
                if not targets and not fronts:
                    continue
                nodes.append(D.Node(rid, label=self.label(r), sub="role", cls="n-actor", w=150, h=44, ref=r["id"]))
                tier[rid] = "people"
                for t in (fronts or targets)[:4]:
                    edges.append({"src": rid, "dst": t, "label": ""})
        elif fronts:
            nodes.append(D.Node("role:users", label="Users", sub="people", cls="n-actor", w=150, h=44))
            tier["role:users"] = "people"
            for t in fronts:
                edges.append({"src": "role:users", "dst": t, "label": ""})
        if not nodes:
            return ""
        order = [k for k, _ in LANES if k in set(tier.values())]
        rank = {nid: order.index(t) for nid, t in tier.items()}
        lanes = [dict(LANES)[k] for k in order]
        return D.render_lanes(nodes, edges, lanes, rank, title, col_gap=96, desc="Lanes left to right: people, front ends, edge, services, messaging, batch, data stores, external parties.")

    def module_of(self, repo, path):
        ins = (self.deep()["ins"].get("repos") or {}).get(repo) or {}
        root = ins.get("module_root")
        rel = path
        if root and rel.startswith(root.rstrip("/") + "/"):
            rel = rel[len(root.rstrip("/")) + 1:]
        seg = rel.split("/")[0] if "/" in rel else "(root)"
        names = {m["name"] for m in ins.get("modules") or []}
        return seg if (not names or seg in names) else "(root)"

    def subsystem_svg(self, s):
        """Who uses the system, its entry points, its modules and what it depends on."""
        key = s.get("key") or s.get("name")
        repo = s.get("repo") or key
        mine = lambda v: v in (key, repo, s.get("name"), s["id"])
        nodes, rank, edges = {}, {}, []

        def node(nid, label, sub, cls, r, ref=None, w=176, h=50, title=None):
            if nid not in nodes:
                nodes[nid] = D.Node(nid, label=label, sub=sub, cls=cls, w=w, h=h, ref=ref, title=title or label)
                rank[nid] = r
            return nid

        def ev_path(e):
            for x in e.get("evidence") or []:
                if isinstance(x, dict) and x.get("repo") == repo and x.get("path"):
                    return x["path"]
            return None

        def mod(path):
            if not path:
                return None
            m = self.module_of(repo, path)
            return node("m:" + m, m, "module", "n-module", 2)

        # entry points
        apis = [a for a in self.items("apis") if mine(a.get("system"))]
        groups = defaultdict(list)
        for a in apis:
            segs = [x for x in (a.get("path") or "/").split("/") if x and not x.startswith(("{", ":"))]
            groups["/" + "/".join(segs[:2])].append(a)
        api_node = {}
        for g, items in sorted(groups.items())[:14]:
            nid = node("api:" + g, g if g != "/" else "/ (root)", "%d API endpoint%s" % (len(items), "s" if len(items) > 1 else ""), "n-entry", 1,
                       ref=items[0]["id"] if len(items) == 1 else None, title="; ".join("%s %s" % (a.get("method", ""), a.get("path", "")) for a in items[:12]))
            for a in items:
                api_node[a["id"]] = nid
                m = mod(ev_path(a))
                if m:
                    edges.append({"src": nid, "dst": m, "label": ""})
        scr = [x for x in self.items("screens") if mine(x.get("system"))]
        if scr:
            for x in scr[:8] if len(scr) <= 8 else []:
                nid = node(x["id"], self.label(x), x.get("route") or "screen", "n-entry n-screen", 1, ref=x["id"])
                m = mod(ev_path(x))
                if m:
                    edges.append({"src": nid, "dst": m, "label": ""})
            if len(scr) > 8:
                nid = node("scr:all", "%d screens" % len(scr), "user interface", "n-entry n-screen", 1)
                for x in scr:
                    m = mod(ev_path(x))
                    if m:
                        edges.append({"src": nid, "dst": m, "label": ""})
        jobs = [j for j in self.items("jobs") if mine(j.get("system"))]
        for j in jobs[:8]:
            nid = node(j["id"], self.label(j), j.get("schedule_human") or j.get("schedule") or "scheduled", "n-entry n-job", 1, ref=j["id"])
            m = mod(ev_path(j))
            if m:
                edges.append({"src": nid, "dst": m, "label": ""})
            node("u:scheduler", "Scheduler", j.get("scheduler") or "time", "n-actor", 0, w=150, h=44)
            edges.append({"src": "u:scheduler", "dst": nid, "label": ""})
        for ch in self.stitch.get("channels") or []:
            cons = [x for x in ch.get("consumers") or [] if x.get("repo") == repo]
            if not cons:
                continue
            nid = node("c:" + ch["channel"], "consumes " + ch["channel"], ch.get("broker") or "message", "n-entry n-channel", 1)
            m = mod(cons[0]["path"])
            if m:
                edges.append({"src": nid, "dst": m, "label": ""})
            for p in ch.get("producer_systems") or []:
                if p != repo:
                    u = node("u:" + p, self.sys_label(p), "publishes", "n-adjacent", 0, ref=self.resolve("systems", p))
                    edges.append({"src": u, "dst": nid, "label": "event"})
        # used by
        for i in self.items("integrations"):
            if not mine(i.get("to")) or mine(i.get("from")) or i.get("kind") in ("message", "database"):
                continue
            u = node("u:" + str(i.get("from")), self.sys_label(i.get("from")), "calls it", "n-adjacent", 0, ref=self.resolve("systems", i.get("from")))
            tgt = None
            if i.get("path"):
                segs = [x for x in str(i["path"]).split("/") if x and not x.startswith(("{", ":"))]
                tgt = "api:" + "/" + "/".join(segs[:2])
            if tgt in nodes:
                edges.append({"src": u, "dst": tgt, "label": (i.get("method") or i.get("kind") or "")})
            elif api_node:
                edges.append({"src": u, "dst": sorted(set(api_node.values()))[0], "label": i.get("kind") or ""})
        for r in self.items("roles"):
            if any(mine(x) for x in r.get("systems") or []):
                u = node("role:" + r["id"], self.label(r), "role", "n-actor", 0, ref=r["id"], w=150, h=44)
                tg = [api_node[a["id"]] for a in apis if r.get("name") in (a.get("roles") or []) or r.get("key") in (a.get("roles") or [])]
                for t in sorted(set(tg))[:4] or ([n for n in nodes if n.startswith("scr")][:1]):
                    edges.append({"src": u, "dst": t, "label": ""})
        # inside -> depends on
        tr = self.tracer()
        facts_by_mod = defaultdict(list)
        if tr:
            for (r_, path), fs in tr.by_file.items():
                if r_ == repo:
                    facts_by_mod[self.module_of(repo, path)].extend(fs)
        for t in self.deep()["dm"].get("tables", []):
            if repo not in (t.get("systems") or []) and repo not in (t.get("readers") or []) + (t.get("writers") or []):
                continue
            tid = node("t:" + t["key"], t["name"], "table · %d columns" % len(t.get("columns") or []), "n-store", 3, w=170, h=46)
            used = set()
            for c in t.get("columns") or []:
                for k in ("written_by", "read_by", "filtered_by"):
                    for u in c.get(k) or []:
                        if u["system"] == repo:
                            used.add((self.module_of(repo, u["path"]), "writes" if k == "written_by" else "reads"))
            for e in t.get("entities") or []:
                if e.get("system") == repo:
                    used.add((self.module_of(repo, e["path"]), "maps"))
            for m, how in sorted(used):
                edges.append({"src": node("m:" + m, m, "module", "n-module", 2), "dst": tid, "label": how, "dashed": how == "reads"})
        for m, fs in facts_by_mod.items():
            for f in fs:
                d = f["data"]
                if f["category"] == "message_producer" and d.get("channel"):
                    cid = node("p:" + d["channel"], d["channel"], (d.get("broker") or "channel") + " · publishes", "n-channel", 3, w=170, h=46)
                    edges.append({"src": node("m:" + m, m, "module", "n-module", 2), "dst": cid, "label": "publishes"})
                elif f["category"] == "http_client":
                    for how, l in tr.fact_links.get(f["id"], []):
                        if how == "to" and l.get("to_system") and not mine(l["to_system"]):
                            ts = l["to_system"]
                            ext = ts.startswith("ext:")
                            sid = node("d:" + ts, self.sys_label(ts) if not ext else ts[4:], "external" if ext else "calls", "n-external" if ext else "n-adjacent", 3,
                                       ref=self.resolve("systems", ts))
                            edges.append({"src": node("m:" + m, m, "module", "n-module", 2), "dst": sid, "label": (d.get("method") or "HTTP")})
        if len(nodes) < 2:
            return ""
        seen, uniq = set(), []
        for e in edges:
            k = (e["src"], e["dst"], e.get("label"))
            if k not in seen and e["src"] in nodes and e["dst"] in nodes:
                seen.add(k)
                uniq.append(e)
        used_ranks = sorted(set(rank.values()))
        remap = {r: i for i, r in enumerate(used_ranks)}
        return D.render_lanes(list(nodes.values()), uniq, [SUB_LANES[r] for r in used_ranks], {k: remap[v] for k, v in rank.items()},
                              "Architecture of %s" % self.label(s), col_gap=130)

    def s_architecture(self):
        out = []
        svg = self.arch_svg(title="Estate architecture")
        lg = self.legend([("n-core", "Core system"), ("n-adjacent", "Adjacent / connected"), ("n-external", "External party"), ("n-channel", "Message channel"),
                          ("n-store", "Data store"), ("n-actor", "People / roles")])
        out.append(self.figure(svg, "The whole estate by architectural layer, from code. Arrows show who calls, publishes to or writes to whom; an arrow into a "
                                    "channel is a publish, out of a channel a delivery, into a data store a write; dashed: reads or uses data owned by another "
                                    "system. Click a box for details; hover to highlight its connections.", lg, fid="arch-main"))
        subs = [s for s in self.items("systems") if self.tier_of(s) not in (None, "ext")]
        subs.sort(key=lambda s: ({"core": 0}.get(s.get("role"), 1), self.label(s)))
        parts = []
        for s in subs:
            svg = self.subsystem_svg(s)
            if not svg:
                continue
            parts.append('<details class="er sub"%s><summary>%s <span class="muted">%s</span></summary>%s</details>' % (
                " open" if len(parts) == 0 else "", esc(self.label(s)), esc(s.get("kind") or s.get("role") or ""),
                self.figure(svg, "Left to right: who uses it, its entry points (screens, API groups, consumers, schedules), its modules, and the data, "
                                 "channels and systems it depends on.", fid="arch-" + slugify(s["id"], 40))))
        if parts:
            out.append("<h2>Subsystem architecture</h2><p class=\"muted\">One diagram per application. Open one to see how it is built and what it touches.</p>"
                       + "".join(parts))
        return self.sec("architecture", "Architecture", "".join(out),
                        "How the estate is put together: layers, systems, channels and data stores - and, for each application, its inside.")

    # ------------------------------------------------------------------ drill-down
    def code_block(self, node):
        if not node.get("excerpt"):
            return ""
        start = node.get("start") or 1
        lines = node["excerpt"].split("\n")
        body = "".join('<span class="cl"><span class="ln">%d</span>%s</span>' % (start + i, esc(l) or " ") for i, l in enumerate(lines))
        rm = self.repo_meta.get(node["system"]) or {}
        url = web_url_for(rm.get("remote"), rm.get("commit"), node["path"], [node["start"], node["end"]])
        link = (' <a href="%s" target="_blank" rel="noopener">open source</a>' % esc(url)) if url else ""
        more = ' <span class="muted">(first %d of %d lines)</span>' % (len(lines), node["end"] - start + 1) if node["end"] - start + 1 > len(lines) else ""
        return '<div class="codehead">%s:%d-%d%s%s</div><pre class="code"><code>%s</code></pre>' % (esc(node["path"]), start, node["end"], more, link, body)

    def trace_html(self, nodes):
        if not nodes:
            return '<p class="muted">The entry point could not be located in the indexed code.</p>'
        items = []
        for n in nodes:
            tags = []
            w = [d for d in n["data"] if d["op"] in ("write", "insert", "update", "delete", "merge")]
            r = [d for d in n["data"] if d not in w]
            if w:
                tags.append('<span class="tt t-w">writes %s</span>' % esc(", ".join(sorted({"%s.%s" % (d["table"], d["column"]) for d in w}))[:90]))
            if r:
                tags.append('<span class="tt">reads %s</span>' % esc(", ".join(sorted({"%s.%s" % (d["table"], d["column"]) for d in r}))[:90]))
            for a in n["actions"]:
                if a["kind"] in ("state", "rejects", "calls", "publishes", "cloud", "notifies", "file"):
                    cls = {"state": "t-s", "rejects": "t-x", "calls": "t-o", "publishes": "t-o"}.get(a["kind"], "")
                    tags.append('<span class="tt %s">%s %s%s</span>' % (cls, esc(a["kind"]), esc(a["label"][:70]),
                                                                       (" → " + esc(self.sys_label(a["target"]))) if a.get("target") else ""))
            via = ""
            if n.get("via") and n["via"] != "call":
                via = '<div class="tvia">↳ %s</div>' % esc(n["via"])
            acts = "".join('<li><span class="tk">%s</span> %s%s <span class="muted">line %d</span></li>' % (
                esc(a["kind"]), esc(a["label"]), (" → " + self.sys_ref(a["target"])) if a.get("target") else "", a["line"]) for a in n["actions"])
            data = "".join('<li><code>%s.%s</code> <span class="muted">%s</span></li>' % (esc(d["table"]), esc(d["column"]), esc(d["op"])) for d in n["data"])
            body = (('<p class="tdoc">%s</p>' % esc(n["doc"])) if n.get("doc") else "") + \
                   (('<div class="tcols"><div><h5>Does</h5><ul class="plain">%s</ul></div>' % acts) if acts else '<div class="tcols">') + \
                   (('<div><h5>Data</h5><ul class="plain">%s</ul></div>' % data) if data else "") + "</div>" + self.code_block(n)
            items.append('<li class="tn" style="--d:%d">%s<details><summary><code class="fn">%s</code> <span class="tsys">%s</span> %s</summary>'
                         '<div class="tb">%s</div></details></li>' % (
                             n["depth"], via, esc(n["qual"]), esc(self.sys_label(n["system"])), "".join(tags[:6]), body))
        return '<ol class="trace">%s</ol>' % "".join(items)

    def entry_trace(self, e, coll, depth=4, max_nodes=12):
        tr = self.tracer()
        if not tr or self._traces_used >= MAX_TRACES:
            return None
        ev = next((x for x in e.get("evidence") or [] if isinstance(x, dict) and x.get("type") in ("code", "config") and x.get("repo") and x.get("path")), None)
        if not ev:
            return None
        line = (ev.get("lines") or [1])[0]
        repo, path = ev["repo"], ev["path"]
        if coll == "jobs":
            # a DAG: trace the Python callables of its tasks
            nodes = []
            for t in e.get("tasks") or []:
                if t.get("callable"):
                    for s in tr.cm.symbols(repo, path):
                        if s.get("name") == t["callable"]:
                            nodes += tr.trace(repo, path, qual=s.get("qual"), depth=depth - 1, max_nodes=6)
            if nodes:
                self._traces_used += 1
                return nodes
        if coll == "screens" and e.get("component"):
            idx = tr.cm.index(repo) or {}
            for rel, f in (idx.get("files") or {}).items():
                for s in f.get("symbols") or []:
                    if s.get("name") == e["component"] and not f.get("test"):
                        repo_path = (rel, s)
                        self._traces_used += 1
                        return tr.trace(repo, repo_path[0], qual=s.get("qual"), depth=depth, max_nodes=max_nodes)
        self._traces_used += 1
        qual = tr.cm.function_at(repo, path, line)  # an annotation or decorator line starts at the function below it
        if qual:
            return tr.trace(repo, path, qual=qual, depth=depth, max_nodes=max_nodes)
        return tr.trace(repo, path, line=line, depth=depth, max_nodes=max_nodes)

    def s_explorer(self):
        systems = [s for s in self.items("systems") if self.tier_of(s) not in (None, "ext")]
        systems.sort(key=lambda s: ({"core": 0}.get(s.get("role"), 1), self.label(s)))
        out = ['<div class="xtools"><input class="xfilter" type="search" placeholder="Filter: system, screen, API, function, table..." aria-label="Filter the drill-down">'
               '<button class="xall" data-open="1">Expand all</button><button class="xall" data-open="0">Collapse all</button></div>']
        procs = self.items("processes")
        for s in systems:
            key = s.get("key") or s.get("name")
            mine = lambda v: v in (key, s.get("repo"), s.get("name"), s["id"])
            caps = [c for c in self.items("capabilities") if any(mine(x) for x in c.get("systems") or [])]
            ps = [p for p in procs if any(mine(x) for x in p.get("systems") or [])]
            entries = []
            for coll, lab in (("screens", "Screens"), ("apis", "API endpoints"), ("jobs", "Schedules & pipelines")):
                items = [e for e in self.items(coll) if mine(e.get("system"))]
                if items:
                    entries.append((coll, lab, items))
            cons = [ch for ch in self.stitch.get("channels") or [] if any(x.get("repo") == s.get("repo", key) for x in ch.get("consumers") or [])]
            if not (caps or ps or entries or cons):
                continue
            body = []
            purpose = s.get("business_purpose") or s.get("description")
            if purpose:
                body.append('<p>%s</p>' % self.linkify(purpose))
            if caps:
                body.append('<h4>Capabilities</h4><div>%s</div>' % "".join('<span class="chip">%s %s</span>' % (self.ref(c["id"]), self.badge(c.get("status"), True)) for c in caps))
            if ps:
                pl = []
                for p in ps:
                    steps = []
                    for st in p.get("steps") or []:
                        tgt = None
                        for f, coll in (("api", "apis"), ("screen", "screens"), ("job", "jobs")):
                            v = st.get(f)
                            if v:
                                tgt = self.resolve(coll, v[0] if isinstance(v, list) else v)
                                if tgt:
                                    break
                        steps.append('<li>%s%s %s</li>' % (self.linkify(st.get("action") or ""), (' <a class="xjump" href="#ep-%s">see code</a>' % esc(tgt)) if tgt else "",
                                                           self.badge(st.get("status"), True) if st.get("status") else ""))
                    pl.append('<details class="xp"><summary>%s %s</summary><ol class="seq">%s</ol></details>' % (
                        self.ref(p["id"]), self.badge(p.get("status"), True), "".join(steps) or "<li class=\"muted\">No steps recorded yet.</li>"))
                body.append('<h4>Processes</h4>' + "".join(pl))
            if entries or cons:
                body.append('<h4>Entry points - open one to follow the code</h4>')
            for coll, lab, items in entries:
                eps = []
                for e in items[:80]:
                    tr = self.entry_trace(e, coll)
                    head = self.label(e)
                    if coll == "apis":
                        head = '<span class="meth m-%s">%s</span> %s' % (esc((e.get("method") or "").lower()), esc(e.get("method") or ""), esc(e.get("path") or head))
                    elif coll == "screens":
                        head = "%s <span class=\"muted\">%s</span>" % (esc(head), esc(e.get("route") or ""))
                    else:
                        head = "%s <span class=\"muted\">%s</span>" % (esc(head), esc(e.get("schedule_human") or e.get("schedule") or ""))
                    eps.append('<details class="xep" id="ep-%s"><summary>%s %s <a class="xref" href="#e/%s" data-ref="%s">details</a></summary>%s</details>' % (
                        esc(e["id"]), head, self.badge(e.get("status"), True), esc(e["id"]), esc(e["id"]),
                        self.trace_html(tr) if tr is not None else '<p class="muted">Trace not expanded here. Cited at %s.</p>' % self.cites(e.get("evidence"), 1)))
                more = '<p class="muted">+%d more in the catalog.</p>' % (len(items) - 80) if len(items) > 80 else ""
                body.append('<div class="xgrp"><h5>%s <span class="muted">%d</span></h5>%s%s</div>' % (esc(lab), len(items), "".join(eps), more))
            if cons:
                eps = []
                tr = self.tracer()
                for ch in cons:
                    for x in [c for c in ch.get("consumers") or [] if c.get("repo") == s.get("repo", key)][:2]:
                        nodes = tr.trace(x["repo"], x["path"], line=x["line"], depth=3, max_nodes=10) if tr else None
                        eps.append('<details class="xep"><summary>%s <span class="muted">%s</span></summary>%s</details>' % (
                            esc(ch["channel"]), esc(ch.get("broker") or ""), self.trace_html(nodes) if nodes else ""))
                body.append('<div class="xgrp"><h5>Message consumers <span class="muted">%d</span></h5>%s</div>' % (len(cons), "".join(eps)))
            out.append('<details class="xsys"%s><summary><span class="xs-name">%s</span> <span class="chip">%s</span> <span class="muted">%d capabilities · %d processes · %d entry points</span></summary>'
                       '<div class="xbody">%s</div></details>' % (
                           " open" if len(out) == 1 else "", self.ref(s["id"]), esc(s.get("role") or ""), len(caps), len(ps),
                           sum(len(i) for _, _, i in entries) + len(cons), "".join(body)))
        if len(out) == 1:
            out.append('<p class="empty">No entry points were found to drill into.</p>')
        return self.sec("explorer", "Functional drill-down", "".join(out),
                        "From the business view down to the line of code: system, capability, process, entry point, the functions it runs, "
                        "the code itself, and the tables and columns it touches.")

    # ------------------------------------------------------------------ data dictionary
    def s_dictionary(self):
        dm = self.deep()["dm"]
        tables = dm.get("tables") or []
        if not tables:
            return self.sec("dictionary", "Data dictionary", '<p class="empty">No tables were found. Run the insights step to build the data dictionary.</p>')
        sms = {}
        for sm in self.items("state_machines"):
            if sm.get("entity") and sm.get("field"):
                sms[(str(sm["entity"]).lower(), str(sm["field"]).lower())] = sm["id"]
        out = ['<div class="xtools"><input class="xfilter" type="search" placeholder="Filter tables and columns..." aria-label="Filter the data dictionary">'
               '<button class="xall" data-open="1">Expand all</button><button class="xall" data-open="0">Collapse all</button></div>']
        st = dm.get("stats") or {}
        out.append('<p class="muted">%d tables, %d columns; %d columns are used in code that was analysed.</p>' % (
            st.get("tables", len(tables)), st.get("columns", 0), st.get("columns_with_usage", 0)))

        def uses(lst):
            if not lst:
                return '<span class="muted">-</span>'
            chips = "".join('<span class="chip fnc" title="%s:%s">%s <span class="muted">%s</span></span>' % (
                esc(u["path"]), u["line"], esc((u.get("function") or u["path"].rsplit("/", 1)[-1]).split(".")[-1]), esc(u["system"])) for u in lst[:4])
            return chips + ('<span class="more">+%d</span>' % (len(lst) - 4) if len(lst) > 4 else "")
        tables = sorted(tables, key=lambda t: (0 if t.get("columns") else 1, 0 if t.get("orm") else 1, t["name"].lower()))
        for t in tables:
            rows = []
            if not t.get("systems"):
                t = dict(t, systems=sorted(set((t.get("readers") or []) + (t.get("writers") or []))))
            for c in t.get("columns") or []:
                flags = []
                if c.get("seen_in_code_only"):
                    flags.append('<span class="chip warn" title="Used in code but not found in a table definition or entity">not defined</span>')
                smid = sms.get((t["key"].lower(), c["name"].lower())) or sms.get((t["name"].lower(), c["name"].lower()))
                if smid:
                    flags.append('<span class="chip">%s</span>' % self.ref(smid, "lifecycle"))
                allowed = c.get("enum_values") or []
                rows.append('<tr><td><code>%s</code>%s%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                    esc(c["name"]), (' <span class="muted">(%s)</span>' % esc(c["field"])) if c.get("field") and c["field"] != c["name"] else "", " ".join(flags),
                    esc(c.get("type") or ""), esc(c.get("key") or ""), "yes" if c.get("required") else "", esc(c.get("default") or ""),
                    esc(c.get("fk") or ""), esc(", ".join(allowed)[:140]), esc(", ".join(c.get("values_seen") or [])[:140]),
                    uses(c.get("written_by")), uses((c.get("read_by") or []) + (c.get("filtered_by") or []))))
            warn = '<span class="chip warn">written by %d systems</span>' % len(t.get("writers") or []) if t.get("shared_write") else ""
            defs = "".join(self.cite({"type": "code", "repo": e["system"], "path": e["path"], "lines": [e["line"]]}) for e in (t.get("entities") or [])[:3])
            tl = t.get("table_level_uses") or []
            out.append('<details class="er xtable" data-text="%s"><summary><code>%s</code> <span class="muted">%s · %d columns</span> %s</summary><div class="pbody">'
                       '<dl class="pmeta"><dt>Systems</dt><dd>%s</dd><dt>Written by</dt><dd>%s</dd><dt>Read by</dt><dd>%s</dd><dt>Defined by</dt><dd>%s %s</dd>%s</dl>'
                       '<div class="dt-scroll"><table class="mini dict"><thead><tr><th>Column</th><th>Type</th><th>Key</th><th>Required</th><th>Default</th><th>References</th>'
                       '<th>Allowed values</th><th>Values seen in code</th><th>Written by</th><th>Read / filtered by</th></tr></thead><tbody>%s</tbody></table></div></div></details>' % (
                           esc(" ".join([t["name"]] + [c["name"] for c in t.get("columns") or []])), esc(t["name"]), esc(", ".join(t.get("systems") or [])),
                           len(t.get("columns") or []), warn, self.sys_chips(t.get("systems")), self.sys_chips(t.get("writers")), self.sys_chips(t.get("readers")),
                           esc(", ".join(t.get("orm") or []) or "-"), defs,
                           ('<dt>Whole-table use</dt><dd>%s</dd>' % uses(tl)) if tl else "",
                           "".join(rows) or '<tr><td colspan="10" class="muted">No column detail in the code: a key-value or document store, or used only as a whole.</td></tr>'))
        um = dm.get("unmapped_access") or []
        if um:
            out.append('<p class="muted">%d data access(es) could not be tied to a known table (dynamic names or ORM calls without a mapped entity). '
                       'They are listed in the workspace file insights/data_model.json.</p>' % len(um))
        return self.sec("dictionary", "Data dictionary", "".join(out),
                        "Every table and column found in code: type, key, references, allowed values, and the functions that read, write or filter it.")

    # ------------------------------------------------------------------ topics and memory
    def s_topics(self):
        topics = self.deep()["topics"]
        if not topics:
            return self.sec("topics", "Topic deep-dives", '<p class="empty">No topic or section has been analysed yet. '
                                                          'Run the topic command for a subject (for example "refund approval") or a section of the code.</p>')
        cur = {r["name"]: r.get("commit") for r in self.ws.repos()}
        rows = []
        for t in topics:
            stale = [s for s, c in (t.get("commits") or {}).items() if c and cur.get(s) and cur[s] != c]
            link = '<a href="topics/%s.html">%s</a>' % (esc(t["slug"]), esc(t["name"]))
            rows.append('<tr><td>%s</td><td>%s</td><td>%s</td><td><span class="chip br-%s">%s</span></td><td>%s</td><td>%s</td></tr>' % (
                link, esc(t.get("mode") or "topic"), self.sys_chips(t.get("systems"), 6), esc(t.get("blast_radius") or "-"), esc(t.get("blast_radius") or "-"),
                esc((t.get("generated_at") or "")[:16].replace("T", " ")),
                ('<span class="chip warn">code changed in %s - re-run</span>' % esc(", ".join(stale))) if stale else '<span class="muted">current</span>'))
        return self.sec("topics", "Topic deep-dives", '<table class="mini wide"><thead><tr><th>Topic</th><th>Kind</th><th>Systems</th><th>Blast radius</th><th>Analysed</th>'
                                                       '<th>Freshness</th></tr></thead><tbody>%s</tbody></table>' % "".join(rows),
                        "In-depth documents for single subjects or sections of the estate: footprint, how it works, data, states and impact.")

    def s_memory(self):
        try:
            from ..memory import Memory
            m = Memory(self.ws)
            lessons = sorted(m.lessons(), key=lambda r: -r.get("count", 1))
            ctx = m.context()
            sug = read_json(m.p("suggestions.json"), {}) or {}
        except Exception:
            return self.sec("memory", "Saved context & lessons", '<p class="empty">No saved context.</p>')
        sug = sug.get("suggestions", []) if isinstance(sug, dict) else (sug or [])
        out = []
        kinds = Counter(r["kind"] for r in ctx)
        out.append('<div class="kpis small">%s</div>' % "".join('<div class="kpi"><span class="kpi-l">%s</span><span class="kpi-v">%d</span></div>' % (esc(k), v)
                                                                 for k, v in [("Context items", len(ctx)), ("Lessons learned", len(lessons)),
                                                                              ("Corrections from people", kinds.get("correction", 0)), ("Suggestions", len(sug))]))
        if sug:
            out.append("<h2>Suggested next steps</h2><ul class=\"plain\">%s</ul>" % "".join(
                '<li><span class="prio p-%s">%s</span> %s%s</li>' % (esc(s.get("priority", "low")), esc(s.get("priority", "low")), self.linkify(s.get("text") or ""),
                                                                     ('<div class="qdet">%s</div>' % esc(s["action"])) if s.get("action") else "") for s in sug[:25]))
        corr = [r for r in ctx if r["kind"] in ("correction", "fact", "decision", "instruction", "scope")]
        if corr:
            out.append("<h2>What people told us</h2><table class=\"mini wide\"><thead><tr><th>Kind</th><th>Statement</th><th>About</th><th>Recorded</th></tr></thead><tbody>%s</tbody></table>" % "".join(
                '<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (esc(r["kind"]), self.linkify(r["text"][:400]), esc(", ".join(r.get("about") or [])),
                                                                          esc((r.get("at") or "")[:10])) for r in corr[-60:]))
        if lessons:
            out.append("<h2>Lessons learned</h2><table class=\"mini wide\"><thead><tr><th>Area</th><th>Lesson</th><th>Seen</th><th>Phases</th></tr></thead><tbody>%s</tbody></table>" % "".join(
                '<tr><td>%s</td><td>%s</td><td class="num">%d</td><td>%s</td></tr>' % (esc(r["category"]), esc(r["lesson"]), r.get("count", 1), esc(", ".join(r.get("phases") or [])))
                for r in lessons[:40]))
        return self.sec("memory", "Saved context & lessons", "".join(out),
                        "Context people gave, corrections they made and what the analysis learned from its own mistakes - carried into every new run.")
