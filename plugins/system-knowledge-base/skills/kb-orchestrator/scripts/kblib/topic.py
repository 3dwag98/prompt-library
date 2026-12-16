"""Topic and section deep-dives: footprint and impact of one subject across every repository.

A product owner asks about something ad hoc ("refund approval", "customer
address change", "the billing module of the monolith"). This module finds
everything that implements, uses or is affected by it, from code first:

  seeds      search over all code (ranked), symbol names, scanner facts (routes,
             channels, tables, jobs, config, constants, messages), knowledge-base
             entities, data-dictionary tables and columns, glossary synonyms and
             saved context; or an explicit path scope (`repo:glob`) for a section
  expansion  call graph (callers and callees, N hops), cross-repository links
             (HTTP, messaging, files, cloud wiring), shared tables and columns,
             jobs and DAG tasks that run the code, configuration it reads
  impact     upstream (who calls / triggers it), downstream (what it calls,
             publishes, writes), data consumers (other code reading the same
             columns), schedules, external parties; a blast-radius rating
  gaps       what could not be confirmed, to become open questions

Writes <workspace>/topics/<slug>/footprint.json and footprint.md, topic analyst
packets (phase "topic"), and the topic document (report/topics/<slug>.html).
"""

import fnmatch
import json
import math
import os
import re
from collections import Counter, defaultdict

from .codemap import CodeMap
from .common import now_iso, read_json, read_jsonl, slugify, write_json
from .datamodel import snake
from .scanner import load_facts

MAX_FUNCS = 600
FACT_KINDS = {
    "endpoint": "apis", "contract_op": "apis", "ui_route": "screens", "ui_elements": "screens", "job": "jobs", "dag": "jobs", "async_task": "jobs",
    "message_producer": "channels", "message_consumer": "channels", "http_client": "calls", "data_access": "tables", "data_table": "tables",
    "data_entity": "tables", "config_key": "configs", "env_var": "configs", "feature_flag": "configs", "business_constant": "rules",
    "validation": "rules", "business_exception": "rules", "security": "rules", "status_enum": "states", "status_transition": "states",
    "notification": "outputs", "report_export": "outputs", "file_transfer": "outputs", "aws_call": "cloud", "lambda_handler": "cloud",
}


SUFFIXES = ("ations", "ation", "ments", "ment", "ings", "ing", "als", "al", "ed", "es", "s")


def _variants(word):
    w = word.lower()
    out = {w}
    for suf in SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            root = w[:-len(suf)]
            out.add(root)
            if len(root) > 4 and root[-1] == root[-2] and root[-1] not in "aeiou":
                out.add(root[:-1])  # cancellation -> cancell -> cancel
            break
    if w.endswith("ies"):
        out.add(w[:-3] + "y")
    elif w.endswith("es") and len(w) > 4:
        out.add(w[:-2])
    elif w.endswith("s") and len(w) > 3:
        out.add(w[:-1])
    else:
        out.add(w + "s")
    return out


def topic_terms(ws, name, query, kb):
    base = re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", "%s %s" % (name, query or ""))
    stop = {"the", "and", "for", "with", "from", "into", "all", "how", "what", "when", "module", "section", "flow", "process", "system", "service"}
    words = [w.lower() for w in base if w.lower() not in stop]
    terms = set()
    for w in words:
        terms |= _variants(w)
    phrases = set()
    if len(words) > 1:
        phrases.add(" ".join(words))
        phrases.add("_".join(words))
        phrases.add("".join(words))
    syn = []
    for g in kb.get("glossary", []) or []:
        names = [str(g.get("name") or g.get("key") or "")] + [str(x) for x in (g.get("synonyms") or [])]
        if any(t in n.lower() for n in names for t in terms):
            for x in (g.get("synonyms") or []) + (g.get("code_identifiers") or []):
                syn.append(str(x))
    try:
        from .memory import Memory
        for r in Memory(ws).context():
            if r["kind"] in ("glossary", "topic") and any(t in r["text"].lower() for t in terms):
                syn += re.findall(r"`([^`]{3,40})`", r["text"])
    except Exception:
        pass
    syn_terms = set()
    for s in syn:
        for w in re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", s):
            if w.lower() not in words:
                syn_terms |= _variants(w.lower())
    return sorted(terms), sorted(phrases), words, sorted(syn_terms)


class Matcher(object):
    """Weighted matching of topic words: a word that appears in most files ("order" in an order system)
    counts for little, a rare one ("cancel") for a lot. `frac` is the share of the topic's total word
    weight that a text matches; 0.5 or more is a strong match."""
    STRONG = 0.5

    def __init__(self, words, phrases, syn_terms, idxs):
        self.groups = [(w, sorted(_variants(w), key=len)) for w in words]
        self.phrases = [p for p in phrases if p]
        self.syn = list(syn_terms)
        docs = []
        for idx in idxs.values():
            for rel, f in (idx.get("files") or {}).items():
                docs.append(self.norm(rel + " " + " ".join(x["name"] for x in f.get("symbols") or [])))
        n = max(1, len(docs))
        self.weights = {}
        for w, vs in self.groups:
            df = sum(1 for d in docs if any(v in d for v in vs))
            self.weights[w] = max(0.1, math.log((n + 1.0) / (df + 0.5)))
        self.total = sum(self.weights.values()) or 1.0

    @staticmethod
    def norm(text):
        t = str(text or "")
        return (t.lower() + " " + snake(t).lower()).replace("-", "_")

    def score(self, text):
        t = self.norm(text)
        got = sum(self.weights[w] for w, vs in self.groups if any(v in t for v in vs))
        if self.syn and any(v in t for v in self.syn):
            got = max(got, max(self.weights.values() or [1.0]))
        bonus = self.total if any(p in t for p in self.phrases) else 0.0
        frac = min(1.0, got / self.total) if self.groups else 0.0
        return got + bonus, frac

    def strong(self, text, thr=None):
        return self.score(text)[1] >= (self.STRONG if thr is None else thr)


def _scope_match(repo, path, includes, excludes):
    def m(spec):
        if ":" in spec:
            r, g = spec.split(":", 1)
            if r != repo:
                return False
        else:
            g = spec
            if "/" not in g and "*" not in g:
                return g == repo
        g = g.replace("**/", "*").replace("/**", "/*").replace("**", "*")
        return fnmatch.fnmatch(path, g)
    if includes and not any(m(s) for s in includes):
        return False
    return not any(m(s) for s in excludes)


class Footprint(object):
    def __init__(self):
        self.files = {}
        self.items = defaultdict(dict)

    def file(self, repo, path):
        k = (repo, path)
        if k not in self.files:
            self.files[k] = {"repo": repo, "path": path, "score": 0.0, "why": [], "functions": {}}
        return self.files[k]

    def func(self, repo, path, sym, score, why):
        f = self.file(repo, path)
        f["score"] += score
        if why not in f["why"] and len(f["why"]) < 6:
            f["why"].append(why)
        if sym:
            q = sym["qual"]
            fn = f["functions"].setdefault(q, {"qual": q, "kind": sym.get("kind"), "line": sym.get("line"), "end": sym.get("end"), "score": 0.0, "why": []})
            fn["score"] += score
            if why not in fn["why"] and len(fn["why"]) < 4:
                fn["why"].append(why)
        return f

    def item(self, kind, key, rec, score, why):
        cur = self.items[kind].get(key)
        if not cur:
            cur = dict(rec)
            cur.update({"score": 0.0, "why": []})
            self.items[kind][key] = cur
        cur["score"] += score
        if why not in cur["why"] and len(cur["why"]) < 5:
            cur["why"].append(why)
        return cur

    def nfuncs(self):
        return sum(len(f["functions"]) for f in self.files.values())


def run_topic(ws, name, query=None, includes=(), excludes=(), seeds=(), depth=2, plan=True, refresh=False):
    from .ctx.commands import Session
    from .ctx import search as SR
    from .ctx import query as Q
    slug = slugify(name, 40)
    st = ws.state()
    kb = read_json(ws.p("kb", "kb.json"), {}) or {}
    facts = load_facts(ws)
    dm = read_json(ws.p("insights", "data_model.json"), {}) or {}
    sms = (read_json(ws.p("insights", "state_machines.json"), {}) or {}).get("machines", [])
    stitch = read_json(ws.p("stitch", "links.json"), {}) or {}
    cm = CodeMap(ws)
    terms, phrases, words, syn_terms = topic_terms(ws, name, query, kb)
    section = bool(includes)
    fp = Footprint()
    sess = Session(str(ws.root), refresh=refresh, quiet=True)
    idxs = {i["name"]: i for i in sess.indexes()}
    qtext = " ".join(words) or name
    M = Matcher(words, phrases, syn_terms, idxs)

    # ---- 1. seeds
    for rname, idx in idxs.items():
        for rel, f in (idx.get("files") or {}).items():
            if f.get("test"):
                continue
            if section:
                if _scope_match(rname, rel, includes, excludes):
                    fp.func(rname, rel, None, 1.0, "in the requested scope")
                    for s in f.get("symbols") or []:
                        if s.get("kind") in ("function", "method", "class"):
                            fp.func(rname, rel, s, 0.5, "in the requested scope")
                continue
            if excludes and not _scope_match(rname, rel, (), excludes):
                continue
            for s in f.get("symbols") or []:
                sc, frac = M.score(s["name"])
                if frac >= M.STRONG:
                    fp.func(rname, rel, s, 2.0 * sc, "name matches '%s'" % s["name"])
            ps, pfrac = M.score(rel)
            if pfrac >= M.STRONG:
                fp.func(rname, rel, None, ps, "path matches")
        if not section:
            for hit in SR.search(idx, sess.search_data(idx), qtext, k=30, tests=False):
                sym = None
                for ln in range(hit["start"], min(hit["end"], hit["start"] + 4) + 1):
                    sym = cm.enclosing(rname, hit["path"], ln)
                    if sym:
                        break
                if excludes and not _scope_match(rname, hit["path"], (), excludes):
                    continue
                if not M.strong(" ".join(hit["matched"]) + " " + (hit.get("title") or "")):
                    continue
                fp.func(rname, hit["path"], sym, min(6.0, hit["score"]), "code search: %s" % ", ".join(hit["matched"][:4]))
    for sd in seeds:
        for rname, idx in idxs.items():
            for rel, f in (idx.get("files") or {}).items():
                for s in f.get("symbols") or []:
                    if s["name"] == sd or s.get("qual") == sd:
                        fp.func(rname, rel, s, 8.0, "seed %s" % sd)

    in_scope = lambda repo, path: (not section or _scope_match(repo, path, includes, excludes))
    # facts
    for f in facts:
        blob = json.dumps(f["data"]) + " " + f.get("snippet", "")
        sc = 0.0
        if section:
            sc = 1.0 if in_scope(f["repo"], f["path"]) else 0.0
        else:
            fsc, frac = M.score(blob)
            sc = fsc if frac >= M.STRONG else 0.0
        if any(sd.lower() in blob.lower() for sd in seeds):
            sc += 4
        if idxs.get(f["repo"], {}).get("files", {}).get(f["path"], {}).get("test") or f["category"] == "test_spec":
            if sc > 0:
                fp.item("tests", "%s|%s" % (f["repo"], f["path"]), {"system": f["repo"], "path": f["path"], "function": None}, sc, "test mentions the topic")
            continue
        sym = cm.enclosing(f["repo"], f["path"], f["line"])
        if not sc and sym and f["category"] in FACT_KINDS and sym["qual"] in (fp.files.get((f["repo"], f["path"])) or {}).get("functions", {}):
            sc = 0.5  # a fact inside a function that is already part of the footprint
        if sc <= 0:
            continue
        fp.func(f["repo"], f["path"], sym, sc, "%s %s" % (f["category"], _fact_label(f)))
        kind = FACT_KINDS.get(f["category"])
        if kind:
            fp.item(kind, "%s|%s|%s" % (f["repo"], f["category"], _fact_label(f)), {
                "system": f["repo"], "category": f["category"], "label": _fact_label(f), "path": f["path"], "line": f["line"],
                "function": sym["qual"] if sym else None, "data": {k: v for k, v in f["data"].items() if k in (
                    "method", "path", "channel", "broker", "table", "op", "columns", "where", "set_values", "name", "schedule", "key", "value",
                    "target", "message", "constraint", "dag_id", "url", "entity")}}, sc, "fact")

    # ---- 2. expansion over the call graph
    edges, rev = {}, {}
    for rname, idx in idxs.items():
        e, defined = Q._call_edges(idx)
        edges[rname] = (e, defined)
        r = defaultdict(list)
        for (rel, caller), cs in e.items():
            for callee, line in cs:
                r[callee].append((rel, caller, line))
        rev[rname] = r
    frontier = [(f["repo"], f["path"], q) for f in list(fp.files.values()) for q in list(f["functions"])]
    for hop in range(1, max(0, depth) + 1):
        nxt = []
        for repo, rel, qual in frontier:
            if fp.nfuncs() > MAX_FUNCS:
                break
            e, defined = edges.get(repo, ({}, {}))
            short = qual.split(".")[-1]
            for callee, line in e.get((rel, qual), [])[:25]:
                for drel, d in defined.get(callee, [])[:2]:
                    if section and not in_scope(repo, drel):
                        fp.item("boundary", "%s|%s" % (repo, d["qual"]), {"system": repo, "path": drel, "function": d["qual"], "direction": "calls out of the section"},
                                1.0, "called by %s" % short)
                        continue
                    if idxs[repo]["files"].get(drel, {}).get("test"):
                        continue
                    if d["qual"] not in fp.file(repo, drel)["functions"]:
                        nxt.append((repo, drel, d["qual"]))
                    fp.func(repo, drel, d, 1.5 / hop, "called by %s" % short)
            for crel, caller, line in rev.get(repo, {}).get(short, [])[:25]:
                if idxs[repo]["files"].get(crel, {}).get("test"):
                    fp.item("tests", "%s|%s" % (repo, crel), {"system": repo, "path": crel, "function": caller}, 1.0, "tests %s" % short)
                    continue
                sym = next((s for s in idxs[repo]["files"].get(crel, {}).get("symbols", []) if s.get("qual") == caller), None)
                if section and not in_scope(repo, crel):
                    fp.item("boundary", "%s|%s" % (repo, caller), {"system": repo, "path": crel, "function": caller, "direction": "calls into the section"},
                            1.0, "calls %s" % short)
                    continue
                if sym and caller not in fp.file(repo, crel)["functions"]:
                    nxt.append((repo, crel, caller))
                fp.func(repo, crel, sym, 1.2 / hop, "calls %s" % short)
        frontier = nxt

    # ---- 3. rank and prune: keep files and functions that carry the topic
    files = sorted(fp.files.values(), key=lambda f: -f["score"])
    if not section:
        cut = max(1.0, files[0]["score"] * 0.04) if files else 0
        files = [f for f in files if f["score"] >= cut][:400]
    STRONG_WHY = ("name matches", "seed", "in the requested scope")
    for f in files:
        fns = sorted(f["functions"].values(), key=lambda x: -x["score"])
        top = fns[0]["score"] if fns else 0
        keep = [x for x in fns if x["score"] >= 0.25 * top or any(w.startswith(STRONG_WHY) for w in x["why"])]
        quals = {x["qual"] for x in keep}
        # a class is listed only when none of its methods is: the methods say more
        f["functions"] = [x for x in keep if not (x.get("kind") == "class" and any(q.startswith(x["qual"] + ".") for q in quals))][:30]
        f["score"] = round(f["score"], 2)
        for fn in f["functions"]:
            fn["score"] = round(fn["score"], 2)
    # a data-access function the kept code calls directly (a repository query, a DAO method) is part
    # of the topic even when its own name says nothing: without it the data story stops one step short
    data_fns = set()
    for t in dm.get("tables", []):
        for c in t.get("columns", []):
            for kind in ("read_by", "written_by", "filtered_by"):
                for u in c.get(kind) or []:
                    if u.get("function"):
                        data_fns.add((u["system"], u["path"], u["function"]))
        for u in t.get("table_level_uses") or []:
            if u.get("function"):
                data_fns.add((u["system"], u["path"], u["function"]))
    kept = {(f["repo"], f["path"]): f for f in files}
    for f in list(files):
        e, defined = edges.get(f["repo"], ({}, {}))
        for fn in list(f["functions"]):
            for callee, line in e.get((f["path"], fn["qual"]), [])[:25]:
                for drel, d in defined.get(callee, [])[:2]:
                    key = (f["repo"], drel, d["qual"])
                    if key not in data_fns or (section and not in_scope(f["repo"], drel)):
                        continue
                    tgt = kept.get((f["repo"], drel))
                    if tgt is None:
                        tgt = {"repo": f["repo"], "path": drel, "score": 1.0, "why": ["data access called by %s" % fn["qual"].split(".")[-1]], "functions": []}
                        kept[(f["repo"], drel)] = tgt
                        files.append(tgt)
                    if not any(x["qual"] == d["qual"] for x in tgt["functions"]):
                        tgt["functions"].append({"qual": d["qual"], "kind": d.get("kind"), "line": d.get("line"), "end": d.get("end"), "score": 1.0,
                                                 "why": ["data access called by %s" % fn["qual"].split(".")[-1]]})
    FS = {(f["repo"], f["path"]) for f in files}
    FN = {(f["repo"], f["path"], fn["qual"]) for f in files for fn in f["functions"]}
    FN_BY_FILE = defaultdict(set)
    for r_, p_, q_ in FN:
        FN_BY_FILE[(r_, p_)].add(q_)

    def in_fp(repo, path, line=None, function=None):
        if (repo, path) not in FS:
            return False
        if not FN_BY_FILE.get((repo, path)):
            return True  # file-level member (config, SQL, template)
        q = function
        if q is None and line:
            q = cm.function_at(repo, path, line)
        if q is None:
            return True
        mine = FN_BY_FILE[(repo, path)]
        # exact function, or a line in a class body whose class is in the footprint as a whole
        return q in mine or (q.split(".")[0] in mine and "." not in q)

    # ---- 4. cross-repository links, data and schedules
    upstream, downstream, internal = {}, {}, {}
    for l in stitch.get("links", []):
        fr_in = any(in_fp(x["repo"], x["path"], x.get("line")) for x in l.get("from_facts", []))
        to_in = any(in_fp(x["repo"], x["path"], x.get("line")) for x in l.get("to_facts", []))
        lab = "%s %s" % (l.get("method") or l.get("kind"), l.get("path") or l.get("channel") or "")
        dk = ("ch:" + l["channel"]) if l.get("channel") else lab  # a channel is one entry however it was found
        if fr_in and to_in:
            internal["%s|%s|%s" % (l["from_system"], l["to_system"], lab)] = {"from": l["from_system"], "to": l["to_system"], "via": l["kind"], "what": lab.strip(),
                                                                              "link": l["id"], "confidence": l.get("confidence")}
            continue
        if to_in:
            for x in l.get("from_facts", []):
                sym = cm.enclosing(x["repo"], x["path"], x["line"])
                upstream["%s|%s" % (l["from_system"], dk)] = {"system": l["from_system"], "via": l["kind"], "what": lab.strip(), "path": x["path"], "line": x["line"],
                                                              "function": sym["qual"] if sym else None, "link": l["id"], "confidence": l.get("confidence")}
        if fr_in:
            for x in l.get("to_facts", []):
                sym = cm.enclosing(x["repo"], x["path"], x["line"])
                downstream["%s|%s" % (l["to_system"], dk)] = {"system": l["to_system"], "via": l["kind"], "what": lab.strip(), "path": x["path"], "line": x["line"],
                                                              "function": sym["qual"] if sym else None, "link": l["id"], "confidence": l.get("confidence")}
    for ch in stitch.get("channels", []):
        lab = "%s %s" % (ch["broker"], ch["channel"])
        p_in = any(in_fp(x["repo"], x["path"], x.get("line")) for x in ch.get("producers", []))
        c_in = any(in_fp(x["repo"], x["path"], x.get("line")) for x in ch.get("consumers", []))
        if p_in:
            for x in ch.get("consumers", []):
                if not in_fp(x["repo"], x["path"], x.get("line")):
                    downstream.setdefault("%s|ch:%s" % (x["repo"], ch["channel"]), {"system": x["repo"], "via": "message", "what": lab, "path": x["path"], "line": x["line"],
                                                                      "function": cm.function_at(x["repo"], x["path"], x["line"])})
        if c_in:
            for x in ch.get("producers", []):
                if not in_fp(x["repo"], x["path"], x.get("line")):
                    upstream.setdefault("%s|ch:%s" % (x["repo"], ch["channel"]), {"system": x["repo"], "via": "message", "what": lab, "path": x["path"], "line": x["line"],
                                                                    "function": cm.function_at(x["repo"], x["path"], x["line"])})
    # data touched by the footprint, and who else uses the same columns
    tables, data_consumers = {}, {}
    for t in dm.get("tables", []):
        touched = {}
        for c in t.get("columns", []):
            for kind in ("read_by", "written_by", "filtered_by"):
                for u in c.get(kind) or []:
                    if in_fp(u["system"], u["path"], u.get("line"), u.get("function")):
                        touched.setdefault(c["name"], set()).add(kind.split("_")[0])
        tl = [u for u in (t.get("table_level_uses") or []) if in_fp(u["system"], u["path"], u.get("line"), u.get("function"))]
        name_hit = (not section) and M.strong(t["name"] + " " + " ".join(e.get("name") or "" for e in t.get("entities", [])))
        if touched or tl or name_hit:
            tables[t["key"]] = {"table": t["name"], "systems": t.get("systems"), "columns": {c: sorted(k) for c, k in touched.items()},
                                "writers": t.get("writers"), "readers": t.get("readers"), "shared_write": t.get("shared_write"),
                                "why": "used by footprint code" if touched or tl else "name matches"}
            for c in t.get("columns", []):
                if touched and c["name"] not in touched:
                    continue
                for kind in ("read_by", "written_by", "filtered_by"):
                    for u in c.get(kind) or []:
                        if not in_fp(u["system"], u["path"], u.get("line"), u.get("function")):
                            data_consumers["%s|%s|%s" % (u["system"], t["name"], c["name"])] = {
                                "system": u["system"], "table": t["name"], "column": c["name"], "use": kind.split("_")[0], "path": u["path"],
                                "line": u["line"], "function": u.get("function")}
    machines = []
    for m in sms:
        trig_hit = any(in_fp(ev.get("repo"), ev.get("path"), (ev.get("lines") or [None])[0]) for tr in m["transitions"] for ev in tr.get("evidence", []))
        tnames = set(tables) | {t["table"] for t in tables.values()}
        if trig_hit or m.get("entity") in tnames or (not section and M.strong(m["name"])):
            machines.append(m)
    jobs = []
    for j in kb.get("jobs", []) or []:
        evs = [(e.get("repo"), e.get("path")) for e in j.get("evidence", []) if isinstance(e, dict)]
        callables = [t.get("callable") for t in j.get("tasks") or [] if t.get("callable")]
        shorts = {q.split(".")[-1] for (_, _, q) in FN}
        hit = any(k in FS for k in evs) or any(c and c.split(".")[-1] in shorts for c in callables + [j.get("handler")])
        if hit or (not section and M.strong(j.get("name", "") + " " + str(j.get("does") or ""))):
            jobs.append({"id": j["id"], "name": j.get("name"), "system": j.get("system"), "schedule": j.get("schedule_human") or j.get("schedule")})

    # ---- 5. knowledge-base entities touched
    kb_hits = defaultdict(list)
    for coll in ("capabilities", "processes", "screens", "apis", "integrations", "rules", "entities", "jobs", "state_machines", "findings",
                 "configs", "reports", "resources", "doc_claims", "jira", "questions", "glossary", "contexts", "decisions"):
        for e in kb.get(coll, []) or []:
            by_code = any(isinstance(x, dict) and x.get("repo") and in_fp(x.get("repo"), x.get("path"), (x.get("lines") or [None])[0])
                          for x in e.get("evidence") or [])
            label = " ".join(str(e.get(k) or "") for k in ("name", "statement", "question", "key", "description"))
            by_name = (not section) and M.strong(label)
            if by_code or by_name:
                kb_hits[coll].append({"id": e["id"], "name": e.get("name") or e.get("statement") or e.get("question") or e.get("key"),
                                      "status": e.get("status"), "system": e.get("system"), "why": "cites footprint code" if by_code else "name matches"})
    docs = []
    for d in (read_json(ws.p("docs", "index.json"), {}) or {}).get("documents", []):
        for s in d.get("sections", []):
            if M.strong(s.get("title", "")) or (section and any(t.lower() in (s.get("title") or "").lower() for t in words)):
                docs.append({"doc": d["id"], "section": s["id"], "title": s.get("title"), "path": d.get("path")})
    jira = []
    for it in (read_json(ws.p("jira", "issues.json"), {}) or {}).get("issues", []):
        if M.strong((it.get("summary") or "") + " " + (it.get("description") or "")[:500], 0.6):
            jira.append({"key": it["key"], "summary": (it.get("summary") or "")[:160], "status": it.get("status"), "type": it.get("type")})

    # ---- 6. summarise
    systems = Counter()
    for f in files:
        systems[f["repo"]] += f["score"]
    roles = {r["name"]: r.get("role") for r in ws.repos()}
    up = sorted(upstream.values(), key=lambda x: x["system"])
    down = sorted(downstream.values(), key=lambda x: x["system"])
    consumers = sorted(data_consumers.values(), key=lambda x: (x["system"], x["table"], x["column"]))
    other_sys = {x["system"] for x in up + down + consumers} - set(systems)
    externals = [s for s in kb.get("systems", []) or [] if s.get("role") == "external" and any(s.get("name") in (x["system"], x.get("what", "")) for x in down)]
    score = len(systems) * 2 + len(other_sys) * 3 + len(consumers) + len(jobs) * 2 + sum(1 for t in tables.values() if t.get("shared_write")) * 4 + len(externals) * 3
    blast = "high" if score >= 25 else ("medium" if score >= 10 else "low")
    gaps = []
    for coll in ("processes", "rules", "integrations", "capabilities"):
        for e in kb_hits.get(coll, []):
            if e.get("status") in ("INFERRED", "DOC_ONLY", "CONFLICT", "UNRESOLVED"):
                gaps.append({"id": e["id"], "name": e["name"], "status": e["status"]})
    for m in machines:
        for a in m.get("anomalies", []):
            gaps.append({"id": m["key"], "name": m["name"], "status": "STATE", "detail": a})
    if not files:
        gaps.append({"id": "-", "name": "No code matched the topic. Add --query words, a --seed (function, table, route) or an --include scope.", "status": "UNRESOLVED"})
    nxt = []
    for t in tables.values():
        if t.get("shared_write"):
            nxt.append({"name": "%s data ownership" % t["table"], "why": "written by %s" % ", ".join(t.get("writers") or [])})
    for s in sorted(other_sys)[:4]:
        nxt.append({"name": "%s integration" % s, "why": "connected to this topic"})
    commits = {r["name"]: r.get("commit") for r in st.get("repos", [])}
    out = {
        "name": name, "slug": slug, "query": query, "terms": terms, "word_weights": {w: round(v, 2) for w, v in M.weights.items()}, "scope": {"include": list(includes), "exclude": list(excludes)}, "mode": "section" if section else "topic",
        "seeds": list(seeds), "depth": depth, "generated_at": now_iso(), "commits": {s: commits.get(s) for s in list(systems) + sorted(other_sys)},
        "branches": {r["name"]: r.get("ref") for r in st.get("repos", [])},
        "systems": [{"name": s, "role": roles.get(s), "score": round(v, 1), "files": sum(1 for f in files if f["repo"] == s),
                     "functions": sum(len(f["functions"]) for f in files if f["repo"] == s)} for s, v in systems.most_common()],
        "code": files, "facts": {k: sorted(v.values(), key=lambda x: -x["score"])[:120] for k, v in fp.items.items()},
        "tables": sorted(tables.values(), key=lambda t: t["table"]), "state_machines": [{"key": m["key"], "name": m["name"], "states": [s["name"] for s in m["states"]],
                                                                                         "transitions": len(m["transitions"]), "anomalies": m.get("anomalies", [])} for m in machines],
        "jobs": jobs, "kb": dict(kb_hits), "docs": docs[:40], "jira": jira[:40],
        "flows": sorted(internal.values(), key=lambda x: (x["from"], x["to"])),
        "impact": {"upstream": up, "downstream": down, "data_consumers": consumers[:200], "schedules": jobs, "external": [s.get("name") for s in externals],
                   "other_systems": sorted(other_sys), "blast_radius": blast, "score": score,
                   "summary": "%d system(s) implement it, %d other system(s) connect to it, %d place(s) elsewhere read or write the same data, %d schedule(s) run it." % (
                       len(systems), len(other_sys), len(consumers), len(jobs))},
        "gaps": gaps, "next_topics": nxt[:6],
    }
    d = ws.p("topics", slug)
    write_json(d / "footprint.json", out, indent=1)
    (d / "footprint.md").write_text(footprint_md(out), encoding="utf-8")
    idx = read_json(ws.p("topics", "index.json"), {"topics": []}) or {"topics": []}
    idx["topics"] = [t for t in idx["topics"] if t["slug"] != slug] + [{"name": name, "slug": slug, "mode": out["mode"], "generated_at": out["generated_at"],
                                                                          "commits": out["commits"], "systems": [s["name"] for s in out["systems"]],
                                                                          "blast_radius": blast, "next_topics": out["next_topics"]}]
    write_json(ws.p("topics", "index.json"), idx)
    try:
        from .memory import Memory
        Memory(ws).remember("topic", "Topic analysed: %s%s" % (name, (" (scope %s)" % ", ".join(includes)) if includes else ""), about=[slug], source="tool", quiet=True)
    except SystemExit:
        pass
    packets = plan_topic_packets(ws, out) if plan else []
    return out, packets


def _fact_label(f):
    d = f["data"]
    if f["category"] in ("endpoint", "contract_op", "http_client"):
        return "%s %s" % (d.get("method", ""), d.get("path") or d.get("url") or "")
    for k in ("channel", "table", "dag_id", "name", "key", "path", "target", "message", "constraint", "entity"):
        if d.get(k):
            return str(d[k])[:120]
    return f["category"]


def footprint_md(fp):
    L = ["# Topic: %s" % fp["name"], "", "Mode: %s. Generated %s on branches: %s." % (fp["mode"], fp["generated_at"][:19],
                                                                                    ", ".join("%s=%s" % kv for kv in fp["branches"].items() if kv[1])), "",
         "## Impact", "", fp["impact"]["summary"] + " Blast radius: **%s**." % fp["impact"]["blast_radius"], ""]
    L += ["## Systems", ""] + ["* %s (%s): %d files, %d functions" % (s["name"], s.get("role"), s["files"], s["functions"]) for s in fp["systems"]] + [""]
    L += ["## Code (top 40 files)", ""]
    for f in fp["code"][:40]:
        L.append("* `%s:%s` - %s" % (f["repo"], f["path"], "; ".join(f["why"][:3])))
        for fn in f["functions"][:5]:
            L.append("  * `%s` L%s-%s" % (fn["qual"], fn.get("line"), fn.get("end")))
    L += ["", "## Data", ""] + ["* %s: %s (writers %s)" % (t["table"], ", ".join("%s[%s]" % (c, "/".join(k)) for c, k in t["columns"].items()) or "table level",
                                                            ", ".join(t.get("writers") or []) or "-") for t in fp["tables"]] + [""]
    for title, key in (("Upstream (calls or triggers it)", "upstream"), ("Downstream (it calls, publishes or writes)", "downstream")):
        L += ["## " + title, ""] + (["* %s via %s: %s (`%s:%s`)" % (x["system"], x["via"], x["what"], x["path"], x["line"]) for x in fp["impact"][key]]
                                    or ["* none found in code"]) + [""]
    L += ["## Other code using the same data", ""] + ["* %s %s %s.%s at `%s:%s`" % (x["system"], x["use"], x["table"], x["column"], x["path"], x["line"])
                                                       for x in fp["impact"]["data_consumers"][:60]] + [""]
    if fp["state_machines"]:
        L += ["## State machines", ""] + ["* %s: states %s; %d transitions" % (m["name"], ", ".join(m["states"]), m["transitions"]) for m in fp["state_machines"]] + [""]
    if fp["gaps"]:
        L += ["## Not confirmed / to verify", ""] + ["* %s %s (%s)%s" % (g["id"], g["name"], g["status"], (" - " + g["detail"]) if g.get("detail") else "") for g in fp["gaps"]] + [""]
    return "\n".join(L) + "\n"


def plan_topic_packets(ws, fp, target_funcs=40):
    from .packets import BRIEFS, _packet_md, _register, KBTOOL
    from .common import write_jsonl
    phase = "topic"
    d = ws.p("packets", phase)
    d.mkdir(parents=True, exist_ok=True)
    by_repo = defaultdict(list)
    for f in fp["code"]:
        by_repo[f["repo"]].append(f)
    packets = []
    for repo, files in by_repo.items():
        chunk, n, part = [], 0, 1
        groups = []
        for f in files:
            chunk.append(f)
            n += max(1, len(f["functions"]))
            if n >= target_funcs:
                groups.append(chunk)
                chunk, n = [], 0
        if chunk:
            groups.append(chunk)
        for gi, g in enumerate(groups, 1):
            pid = "topic-%s-%s-%02d" % (fp["slug"], slugify(repo, 24), gi)
            out_path = str(ws.p("raw", phase, pid + ".json"))
            listing = "\n".join("* `%s` (%s)\n%s" % (f["path"], "; ".join(f["why"][:2]),
                                                     "\n".join("  * `%s` lines %s-%s" % (fn["qual"], fn.get("line"), fn.get("end")) for fn in f["functions"][:12]))
                                for f in g)
            tables = "\n".join("* %s: %s" % (t["table"], ", ".join("%s (%s)" % (c, "/".join(k)) for c, k in t["columns"].items()) or "table level")
                               for t in fp["tables"]) or "none found by the scan"
            imp = fp["impact"]
            sections = [
                ("Topic", "**%s** (%s mode). Your slice: repository `%s`, part %d of %d.\n\nFootprint file: `%s`" % (
                    fp["name"], fp["mode"], repo, gi, len(groups), ws.p("topics", fp["slug"], "footprint.json"))),
                ("Code to read (ranked; follow calls out of it when needed)", listing),
                ("Data the scan saw this topic touch", tables),
                ("Impact found by the scan", "Upstream: %s\n\nDownstream: %s\n\nOther code using the same data: %d places\n\nBlast radius: %s" % (
                    ", ".join(sorted({x["system"] + " (" + x["via"] + ")" for x in imp["upstream"]})) or "none found",
                    ", ".join(sorted({x["system"] + " (" + x["via"] + ")" for x in imp["downstream"]})) or "none found",
                    len(imp["data_consumers"]), imp["blast_radius"])),
                ("Toolkit", "`python3 %s --workspace %s facts --repo %s --grep <word>`; code navigation: `ctx.py --workspace %s outline|callers|callees|trace ...`" % (
                    KBTOOL, ws.root, repo, ws.root)),
            ]
            md = _packet_md(ws, phase, pid, "Topic %s - %s" % (fp["name"], repo), sections, out_path, brief_key="topic")
            (d / (pid + ".md")).write_text(md, encoding="utf-8")
            packets.append({"id": pid, "title": "Topic %s - %s part %d" % (fp["name"], repo, gi), "brief": str(d / (pid + ".md")), "output": out_path,
                            "repo": repo, "fingerprint": "%s:%s" % (fp["slug"], ",".join(sorted(f["path"] for f in g))), "size": sum(len(f["functions"]) for f in g),
                            "topic": fp["slug"]})
    st = ws.state()
    old = (st.get("phases", {}).get(phase, {}) or {}).get("packets", {})
    keep = [dict(v, id=k) for k, v in old.items() if not k.startswith("topic-%s-" % fp["slug"])]
    _register(ws, phase, [dict(p) for p in keep] + packets)
    return packets
