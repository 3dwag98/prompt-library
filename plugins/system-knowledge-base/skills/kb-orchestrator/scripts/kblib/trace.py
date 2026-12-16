"""Code-level traces: from an entry point (API handler, screen, job task, message consumer) down
through the functions it calls, the lines that do the work, the tables and columns they touch,
the states they set and the calls they make to other systems - following those calls into the
connected repository when the target is known.

Used by the report's drill-down explorer and by topic documents. Everything comes from the
analysis-branch snapshot (code index, scanner facts, data dictionary, cross-repository links);
nothing is guessed: a call whose target was not resolved is shown as unresolved.
"""

from collections import defaultdict

from .codemap import CodeMap
from .common import read_json
from .scanner import load_facts

OUT_CATS = {
    "http_client": "calls", "message_producer": "publishes", "message_consumer": "consumes", "aws_call": "cloud", "file_transfer": "file",
    "notification": "notifies", "report_export": "exports", "status_transition": "state", "business_exception": "rejects",
    "validation": "validates", "feature_flag": "flag", "config_key": "config", "env_var": "config", "security": "access",
    "business_constant": "constant", "data_access": "data",
}


class Tracer(object):
    def __init__(self, ws, facts=None, data_model=None, stitch=None):
        self.ws = ws
        self.cm = CodeMap(ws)
        self._edges = {}
        facts = facts if facts is not None else load_facts(ws)
        self.by_file = defaultdict(list)
        for f in facts:
            if f["category"] in OUT_CATS:
                self.by_file[(f["repo"], f["path"])].append(f)
        for v in self.by_file.values():
            v.sort(key=lambda f: f["line"])
        dm = data_model if data_model is not None else (read_json(ws.p("insights", "data_model.json"), {}) or {})
        self.data_uses = defaultdict(list)
        self.table_of = {}  # entity / class name -> table, so a query on "Order" reads as the orders table
        for t in dm.get("tables", []):
            self.table_of[t["name"].lower()] = t["name"]
            for en in t.get("entities") or []:
                if isinstance(en, dict) and en.get("name"):
                    self.table_of.setdefault(en["name"].lower(), t["name"])
            for c in t.get("columns", []):
                for kind, op in (("written_by", "write"), ("read_by", "read"), ("filtered_by", "filter")):
                    for u in c.get(kind) or []:
                        self.data_uses[(u["system"], u["path"], u.get("function"))].append((t["name"], c["name"], op))
            for u in t.get("table_level_uses") or []:
                self.data_uses[(u["system"], u["path"], u.get("function"))].append((t["name"], "*", u.get("op") or "use"))
        st = stitch if stitch is not None else (read_json(ws.p("stitch", "links.json"), {}) or {})
        self.fact_links = defaultdict(list)
        for l in st.get("links", []):
            for x in l.get("from_facts", []):
                if x.get("fact"):
                    self.fact_links[x["fact"]].append(("to", l))
        for ch in st.get("channels", []):
            for x in ch.get("producers", []):
                if x.get("fact"):
                    self.fact_links[x["fact"]].append(("channel", ch))

    # ------------------------------------------------------------------ helpers
    def edges(self, repo):
        if repo not in self._edges:
            from .ctx.query import _call_edges
            idx = self.cm.index(repo)
            self._edges[repo] = _call_edges(idx) if idx else ({}, {})
        return self._edges[repo]

    def symbol(self, repo, path, qual):
        for s in self.cm.symbols(repo, path):
            if (s.get("qual") or s.get("name")) == qual:
                return s
        return None

    def facts_in(self, repo, path, lo, hi):
        return [f for f in self.by_file.get((repo, path), []) if lo <= f["line"] <= hi]

    def is_test(self, repo, path):
        idx = self.cm.index(repo) or {}
        return bool(((idx.get("files") or {}).get(path) or {}).get("test"))

    # ------------------------------------------------------------------ trace
    def trace(self, repo, path, line=None, qual=None, depth=3, max_nodes=14, cross_repo=1, excerpt_lines=36):
        """Call tree from one function, depth-first, as a flat list with a depth on each node."""
        qual = qual or (self.cm.function_at(repo, path, line) if line else None)
        nodes, seen = [], set()
        self._walk(repo, path, qual, line, 0, depth, max_nodes, cross_repo, excerpt_lines, nodes, seen, via=None)
        return nodes

    def _walk(self, repo, path, qual, line, d, depth, max_nodes, cross_repo, excerpt_lines, nodes, seen, via):
        if len(nodes) >= max_nodes or (repo, path, qual) in seen:
            return
        seen.add((repo, path, qual))
        sym = self.symbol(repo, path, qual) if qual else None
        lo = (sym or {}).get("line") or line or 1
        hi = (sym or {}).get("end") or lo
        if hi - lo > 400:  # a class or module: show the part around the line only
            lo, hi = max(1, (line or lo) - 5), (line or lo) + 25
        elif sym:  # include the annotations / decorators above a function: routes, queries, schedules
            ls = self.cm.lines(repo, path) or []
            while lo > 1 and lo - 1 <= len(ls) and ls[lo - 2].strip().startswith("@") and (sym.get("line") or lo) - lo < 8:
                lo -= 1
        node = {"system": repo, "path": path, "qual": qual or "(module level)", "start": lo, "end": hi, "depth": d, "via": via,
                "sig": (sym or {}).get("sig"), "doc": ((sym or {}).get("doc") or "")[:240],
                "excerpt": self.cm.excerpt(repo, path, lo, hi, excerpt_lines), "data": [], "actions": [], "calls": [], "hops": []}
        seen_data = set()
        for t in self.data_uses.get((repo, path, qual), []):
            if t not in seen_data:
                seen_data.add(t)
                node["data"].append({"table": t[0], "column": t[1], "op": t[2]})
        for f in self.facts_in(repo, path, lo, hi):
            kind = OUT_CATS[f["category"]]
            dd = f["data"]
            if kind == "data":
                raw = dd.get("table") or dd.get("entity") or "?"
                tbl = self.table_of.get(str(raw).split(".")[-1].lower(), raw)
                if not any(x["table"] == tbl for x in node["data"]):
                    node["data"].append({"table": tbl, "column": ", ".join((dd.get("columns") or [])[:6]) or "*",
                                         "op": dd.get("op") or "use"})
                continue
            label = _label(f)
            act = {"kind": kind, "label": label, "line": f["line"]}
            for how, l in self.fact_links.get(f["id"], []):
                if how == "to":
                    act["target"] = l["to_system"]
                    tf = (l.get("to_facts") or [None])[0]
                    if tf and cross_repo > 0 and len(nodes) < max_nodes:
                        node["hops"].append({"system": l["to_system"], "repo": tf["repo"], "path": tf["path"], "line": tf["line"], "label": label})
                elif how == "channel":
                    act["target"] = ", ".join(l.get("consumer_systems") or []) or None
                    for c in (l.get("consumers") or [])[:2]:
                        if cross_repo > 0:
                            node["hops"].append({"system": c["repo"], "repo": c["repo"], "path": c["path"], "line": c["line"], "label": "consumes " + label})
            node["actions"].append(act)
        nodes.append(node)
        if d >= depth:
            return
        e, defined = self.edges(repo)
        for callee, cline in (e.get((path, qual)) or [])[:12]:
            cands = [(drel, dsym) for drel, dsym in (defined.get(callee) or [])
                     if (dsym.get("qual") or callee) != qual and dsym.get("kind") in ("function", "method") and not self.is_test(repo, drel)]
            # same-named methods in several classes: prefer another file (controller -> service), then the first
            cands.sort(key=lambda c: (c[0] == path, c[0]))
            for drel, dsym in cands[:1]:
                q = dsym.get("qual") or callee
                if q not in node["calls"]:
                    node["calls"].append(q)
                self._walk(repo, drel, q, dsym.get("line"), d + 1, depth, max_nodes, cross_repo, excerpt_lines, nodes, seen, via="call")
        for h in node["hops"]:
            if len(nodes) >= max_nodes:
                break
            q = self.cm.function_at(h["repo"], h["path"], h["line"])
            self._walk(h["repo"], h["path"], q, h["line"], d + 1, depth, max_nodes, cross_repo - 1, excerpt_lines, nodes, seen,
                       via="%s -> %s" % (h["label"], h["system"]))


def _label(f):
    d = f["data"]
    c = f["category"]
    if c == "http_client":
        return ("%s %s" % (d.get("method", ""), d.get("path") or d.get("url") or "")).strip()
    if c in ("message_producer", "message_consumer"):
        return "%s %s" % (d.get("broker") or "", d.get("channel") or "")
    if c == "status_transition":
        return "%s = %s" % (d.get("target") or "status", d.get("value"))
    if c == "aws_call":
        return "%s %s %s" % (d.get("service") or "", d.get("op") or d.get("method") or "", d.get("resource") or d.get("name") or "")
    for k in ("message", "name", "key", "path", "target", "constraint", "value"):
        if d.get(k):
            return str(d[k])[:120]
    return c
