"""Knowledge-base packs for agents and people: overview, entity, search, ticket, feature, debug,
files and tests. Plus a Markdown export with a lookup table and an llms.txt index, and a check of
which knowledge is stale because the cited code changed."""

import json
import math
import os
import re
from collections import Counter, defaultdict

from ..common import git, read_json, write_json
from . import agentfiles as AF
from . import search as SR

TEXT_FIELDS = ("name", "description", "business_purpose", "statement", "purpose", "question", "does", "definition", "trigger", "outcome", "business_meaning",
               "summary", "path", "route", "channel", "table", "key", "decision", "consequences", "note", "data_exchanged", "error_handling")
TRUSTED = {"CONFIRMED", "CORROBORATED"}
FUNCTIONAL = ("capabilities", "processes", "screens", "rules", "apis", "integrations", "entities", "state_machines", "jobs", "reports", "roles", "configs",
              "glossary", "findings", "contexts", "decisions", "resources", "systems", "questions", "doc_claims", "jira")


def load(ws):
    return read_json(ws.p("kb", "kb.json")), read_json(ws.p("insights", "insights.json"))


def _label(e):
    return e.get("name") or e.get("statement") or e.get("question") or e.get("path") or e.get("key") or e["id"]


def _entities(kb, colls=FUNCTIONAL):
    for c in colls:
        for e in kb.get(c) or []:
            if isinstance(e, dict) and e.get("id"):
                yield c, e


def _text(e):
    parts = []
    for k in TEXT_FIELDS:
        v = e.get(k)
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, list):
            parts += [x for x in v if isinstance(x, str)]
    for st in e.get("steps") or []:
        if isinstance(st, dict):
            parts.append(" ".join(str(st.get(k) or "") for k in ("action", "description", "actor", "system")))
    return " ".join(parts)


def kb_search(kb, query, k=20, colls=FUNCTIONAL):
    q = [SR._stem(t) for t in SR.terms(query)]
    if not q:
        return []
    docs = [(c, e, Counter(SR._stem(t) for t in SR.terms(_text(e))) + Counter({SR._stem(t): 3 for t in SR.terms(_label(e))})) for c, e in _entities(kb, colls)]
    N = len(docs) or 1
    df = Counter(t for _c, _e, tf in docs for t in set(tf))
    avg = sum(sum(tf.values()) for _c, _e, tf in docs) / float(N) or 1.0
    scored = []
    for c, e, tf in docs:
        dl = sum(tf.values()) or 1
        s = 0.0
        hit = 0
        for t in set(q):
            if tf.get(t):
                hit += 1
                idf = math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * tf[t] * 2.2 / (tf[t] + 1.2 * (0.25 + 0.75 * dl / avg))
        if s:
            scored.append((s * (0.5 + hit / float(len(set(q)))), c, e))
    scored.sort(key=lambda x: -x[0])
    return [(c, e, round(s, 2)) for s, c, e in scored[:k]]


def _line(c, e, extra=""):
    st = e.get("status") or ""
    flag = "" if st in TRUSTED or not st else " (%s - confirm before relying on it)" % st.lower().replace("_", " ")
    desc = e.get("description") or e.get("statement") or e.get("business_purpose") or e.get("purpose") or e.get("does") or ""
    return "- [%s] %s%s%s%s" % (e["id"], _label(e), flag, (": " + desc[:220]) if desc and desc != _label(e) else "", extra)


def _ev(e, n=3):
    out = []
    for ev in (e.get("evidence") or [])[:n]:
        if isinstance(ev, dict) and ev.get("path"):
            ln = ev.get("lines") or []
            out.append("%s/%s%s" % (ev.get("repo") or ev.get("doc") or "", ev["path"], (":%s" % ln[0]) if ln else ""))
    return out


def _files_of(ents):
    files = Counter()
    for _c, e, *_ in ents:
        for ev in e.get("evidence") or []:
            if isinstance(ev, dict) and ev.get("type", "code") == "code" and ev.get("path") and ev.get("repo"):
                files["%s/%s" % (ev["repo"], ev["path"])] += 1
    return files


def overview(kb, insights=None):
    m = kb.get("meta", {})
    o = ["# %s" % (m.get("system_name") or "System"), ""]
    nar = kb.get("narrative") or {}
    if isinstance(nar, dict) and nar.get("executive_summary"):
        o += [nar["executive_summary"], ""]
    o += ["## Systems", ""] + ["- **%s** (%s%s): %s" % (s.get("name") or s["key"], s.get("role"), (", " + s["kind"]) if s.get("kind") else "",
                                                       s.get("business_purpose") or s.get("description") or "") for s in kb.get("systems") or []]
    for coll, title in (("capabilities", "Capabilities"), ("processes", "Business processes"), ("contexts", "Bounded contexts")):
        if kb.get(coll):
            o += ["", "## " + title, ""] + [_line(coll, e) for e in kb[coll][:40]]
    counts = {c: len(kb.get(c) or []) for c in FUNCTIONAL if kb.get(c)}
    o += ["", "## Size", "", ", ".join("%s %d" % kv for kv in counts.items())]
    risks = [f for f in kb.get("findings") or [] if str(f.get("label")).lower() in ("confirmed", "likely")]
    if risks:
        o += ["", "## Known risks", ""] + [_line("findings", f, " [%s, %s]" % (f.get("label"), f.get("impact"))) for f in risks[:15]]
    hq = [q for q in kb.get("questions") or [] if q.get("priority") == "high"]
    if hq:
        o += ["", "## Open questions (high priority)", ""] + ["- [%s] %s" % (q["id"], q.get("question")) for q in hq[:15]]
    if insights and insights.get("hotspots"):
        o += ["", "## Code hotspots", ""] + ["- %s/%s" % (h["repo"], h["path"]) for h in insights["hotspots"][:10]]
    return "\n".join(o) + "\n"


def entity(kb, eid):
    idx = {e["id"]: (c, e) for c, e in _entities(kb, tuple(k for k, v in kb.items() if isinstance(v, list)))}
    if eid not in idx:
        hits = [x for x in idx if x.lower() == eid.lower() or x.lower().endswith(eid.lower())]
        if not hits:
            return "No entity %s. Try the search pack." % eid
        eid = hits[0]
    c, e = idx[eid]
    o = ["# [%s] %s" % (eid, _label(e)), "", "Collection: %s; status: %s; verification: %s" % (c, e.get("status"), e.get("verification")), ""]
    for k, v in e.items():
        if k in ("id", "evidence", "sources", "key", "status", "verification") or v in (None, "", [], {}):
            continue
        if isinstance(v, (list, dict)):
            v = json.dumps(v, ensure_ascii=False)
            v = v if len(v) < 1500 else v[:1500] + " ..."
        o.append("- **%s**: %s" % (k, v))
    ev = _ev(e, 12)
    if ev:
        o += ["", "Evidence:"] + ["- `%s`" % x for x in ev]
    rel = []
    pat = re.compile(r"\b%s\b" % re.escape(eid))
    for oc, oe in idx.values():
        if oe is not e and pat.search(str({k: v for k, v in oe.items() if k not in ("evidence",)})):
            rel.append(_line(oc, oe))
    if rel:
        o += ["", "Referenced by:"] + rel[:30]
    return "\n".join(o) + "\n"


def search_pack(kb, query, k=20):
    hits = kb_search(kb, query, k)
    if not hits:
        return "Nothing in the knowledge base matches '%s'." % query
    o = ["# Knowledge base results for: %s" % query, ""]
    for c, e, s in hits:
        o.append(_line(c, e, "  _(%s; %s)_" % (c, ", ".join(_ev(e, 2)) or "no code evidence")))
    return "\n".join(o) + "\n"


def _group(hits):
    g = defaultdict(list)
    for c, e, s in hits:
        g[c].append((c, e, s))
    return g


def ticket(kb, text, insights=None, k=40):
    """Everything known about the area a ticket touches, with what is unconfirmed called out."""
    hits = kb_search(kb, text, k)
    g = _group(hits)
    o = ["# Context for ticket: %s" % text, ""]
    for coll, title in (("capabilities", "Capabilities involved"), ("processes", "Business processes"), ("rules", "Business rules that apply"),
                        ("screens", "Screens"), ("apis", "APIs"), ("integrations", "Integrations"), ("entities", "Data"), ("state_machines", "Lifecycles"),
                        ("jobs", "Jobs and pipelines"), ("configs", "Configuration and flags"), ("findings", "Known risks"), ("decisions", "Decisions to respect"),
                        ("jira", "Related Jira issues"), ("questions", "Open questions")):
        if g.get(coll):
            o += ["## " + title, ""] + [_line(c, e) for c, e, s in g[coll][:10]] + [""]
    files = _files_of(hits)
    if files:
        o += ["## Code to read", ""] + ["- `%s`" % f for f, _ in files.most_common(15)] + [""]
    unconf = [(c, e) for c, e, s in hits if e.get("status") and e.get("status") not in TRUSTED]
    if unconf:
        o += ["## Not confirmed in code - check before relying on it", ""] + ["- [%s] %s (%s)" % (e["id"], _label(e), e.get("status")) for c, e in unconf[:15]] + [""]
    if insights:
        hs = {"%s/%s" % (h["repo"], h["path"]) for h in insights.get("hotspots") or []}
        hot = [f for f in files if f in hs]
        if hot:
            o += ["## Hotspots in this area (change often, test well)", ""] + ["- `%s`" % f for f in hot] + [""]
    return "\n".join(o)


def feature(kb, text, insights=None):
    hits = kb_search(kb, text, 40)
    g = _group(hits)
    o = ["# Building: %s" % text, "", "Similar things that already exist (reuse their patterns):", ""]
    for coll in ("capabilities", "processes", "apis", "screens", "jobs"):
        o += [_line(c, e) + "  `" + ", ".join(_ev(e, 2)) + "`" for c, e, s in g.get(coll, [])[:5]]
    ints = g.get("integrations", [])
    if ints:
        o += ["", "Integration points nearby:", ""] + [_line(c, e) for c, e, s in ints[:8]]
    ents = g.get("entities", []) + g.get("state_machines", [])
    if ents:
        o += ["", "Data and lifecycles you may touch:", ""] + [_line(c, e) for c, e, s in ents[:8]]
    systems = Counter()
    for c, e, s in hits:
        for key in ([e.get("system")] if e.get("system") else []) + list(e.get("systems") or []):
            systems[key] += 1
    for skey, _n in systems.most_common(3):
        s = next((x for x in kb.get("systems") or [] if x.get("key") == skey or x.get("id") == skey), None)
        if s:
            for k, lab in (("conventions", "Conventions"), ("change_guide", "How changes are made"), ("extension_points", "Extension points"), ("testing", "Testing")):
                if s.get(k):
                    o += ["", "%s in %s:" % (lab, s.get("name") or skey)] + ["- %s" % x for x in (s[k] if isinstance(s[k], list) else [s[k]])]
    for coll, title in (("rules", "Rules the feature must respect"), ("decisions", "Decisions to respect"), ("findings", "Risks nearby")):
        if g.get(coll):
            o += ["", title + ":", ""] + [_line(c, e) for c, e, s in g[coll][:8]]
    return "\n".join(o) + "\n"


def debug(kb, symptom, insights=None):
    hits = kb_search(kb, symptom, 40)
    g = _group(hits)
    o = ["# Investigating: %s" % symptom, ""]
    if g.get("findings"):
        o += ["## Known failure modes that match", ""]
        for c, e, s in g["findings"][:6]:
            o.append(_line(c, e, " [%s]" % e.get("label")))
            for st in (e.get("sequence") or [])[:6]:
                if isinstance(st, dict):
                    o.append("    - %s %s" % (st.get("step") or st.get("action") or "", ("`%s`" % st["at"]) if st.get("at") else ""))
            if e.get("detect_in_prod"):
                o.append("    - detect in production: %s" % e["detect_in_prod"])
        o.append("")
    for coll, title in (("state_machines", "Lifecycles involved (check the current state and allowed transitions)"),
                        ("processes", "Flows that pass through this area"), ("integrations", "Calls to other systems (timeouts, retries, error handling)"),
                        ("jobs", "Scheduled work that could be involved"), ("configs", "Configuration and flags that change behaviour"),
                        ("rules", "Rules that could reject or alter the outcome")):
        if g.get(coll):
            o += ["## " + title, ""]
            for c, e, s in g[coll][:6]:
                extra = ""
                if coll == "integrations" and e.get("error_handling"):
                    extra = " - error handling: %s" % e["error_handling"]
                if coll == "jobs" and (e.get("schedule_human") or e.get("schedule")):
                    extra = " - runs %s" % (e.get("schedule_human") or e.get("schedule"))
                o.append(_line(c, e, extra))
            o.append("")
    files = _files_of(hits)
    if files:
        o += ["## Where to look in the code", ""] + ["- `%s`" % f for f, _ in files.most_common(15)]
    return "\n".join(o) + "\n"


def files_pack(kb, paths, insights=None):
    """What a set of files means functionally (who depends on them, what they implement)."""
    want = set(p.strip().lstrip("./") for p in paths)
    o = ["# What these files implement", ""]
    for c, e in _entities(kb):
        for ev in e.get("evidence") or []:
            if isinstance(ev, dict) and ev.get("path") and (ev["path"] in want or "%s/%s" % (ev.get("repo"), ev["path"]) in want):
                o.append(_line(c, e, "  _(%s, %s:%s)_" % (c, ev["path"], (ev.get("lines") or ["?"])[0])))
                break
    if insights:
        for repo, ri in (insights.get("repos") or {}).items():
            for cc in ri.get("co_change") or []:
                if cc["a"] in want or cc["b"] in want or "%s/%s" % (repo, cc["a"]) in want:
                    o.append("- usually changes together: `%s` + `%s` (%d times)" % (cc["a"], cc["b"], cc["together"]))
    return "\n".join(o) + "\n"


def tests_pack(kb, target, insights=None):
    o = ["# Testing: %s" % target, ""]
    if insights:
        for repo, ri in (insights.get("repos") or {}).items():
            if target in (repo, "all") or target.startswith(repo + "/") or any(target in x["path"] for x in ri.get("start_here") or []):
                o += ["## %s" % repo, "", "%s test files for %s source files; frameworks: %s." % (ri.get("test_files"), ri.get("source_files"), ", ".join(ri.get("test_frameworks") or []) or "unknown")]
                if ri.get("untested_important"):
                    o += ["Important files without a named test: " + ", ".join("`%s`" % x for x in ri["untested_important"])]
                o.append("")
    regs = [f for f in kb.get("findings") or [] if f.get("regression_test") and (target in str(f.get("system")) or target.lower() in _text(f).lower() or target == "all")]
    if regs:
        o += ["## Regression tests that would catch known risks", ""] + ["- [%s] %s" % (f["id"], f["regression_test"]) for f in regs]
    rules = [e for e in kb.get("rules") or [] if target.lower() in _text(e).lower()]
    if rules:
        o += ["", "## Rules worth a test each", ""] + [_line("rules", r) for r in rules[:20]]
    return "\n".join(o) + "\n"


PACKS = {"overview": "Systems, capabilities, processes, risks and open questions.", "entity": "One entity with its fields, evidence and what refers to it.",
         "search": "Entities matching words.", "ticket": "Everything known about the area a ticket touches.",
         "feature": "Existing patterns, integration points, data and rules for a new feature.", "debug": "Known failure modes, flows, lifecycles and code for a symptom.",
         "files": "What given files implement and what changes with them.", "tests": "Test landscape, regression tests for known risks, rules worth testing."}


def ask(kb, pack, arg="", insights=None):
    if pack == "overview":
        return overview(kb, insights)
    if pack == "entity":
        return entity(kb, arg)
    if pack == "search":
        return search_pack(kb, arg)
    if pack == "ticket":
        return ticket(kb, arg, insights)
    if pack == "feature":
        return feature(kb, arg, insights)
    if pack == "debug":
        return debug(kb, arg, insights)
    if pack == "files":
        return files_pack(kb, re.split(r"[,\s]+", arg), insights)
    if pack == "tests":
        return tests_pack(kb, arg or "all", insights)
    raise SystemExit("Unknown pack %s; choose from %s" % (pack, ", ".join(PACKS)))


# --------------------------------------------------------------------------
# export and staleness
# --------------------------------------------------------------------------

def export(kb, out_dir, insights=None):
    os.makedirs(out_dir, exist_ok=True)
    lookup = {"by_id": {}, "by_name": {}, "by_file": defaultdict(list)}
    written = []
    entries = []
    for coll in FUNCTIONAL:
        items = kb.get(coll) or []
        if not items:
            continue
        lines = ["# %s" % coll.replace("_", " ").title(), "", "%d entries. Status words: CONFIRMED and CORROBORATED are backed by code; anything else needs a check." % len(items), ""]
        for e in items:
            lines += ["## [%s] %s" % (e["id"], _label(e)), ""]
            for k, v in e.items():
                if k in ("id", "evidence", "sources", "key") or v in (None, "", [], {}):
                    continue
                if isinstance(v, list) and all(isinstance(x, str) for x in v):
                    v = ", ".join(v)
                elif isinstance(v, (list, dict)):
                    v = json.dumps(v, ensure_ascii=False)[:1200]
                lines.append("- %s: %s" % (k, v))
            ev = _ev(e, 6)
            if ev:
                lines.append("- evidence: " + ", ".join("`%s`" % x for x in ev))
            lines.append("")
            lookup["by_id"][e["id"]] = {"collection": coll, "name": _label(e), "file": "%s.md" % coll, "status": e.get("status")}
            lookup["by_name"].setdefault(_label(e).lower(), []).append(e["id"])
            for ev in e.get("evidence") or []:
                if isinstance(ev, dict) and ev.get("repo") and ev.get("path"):
                    key = "%s/%s" % (ev["repo"], ev["path"])
                    if e["id"] not in lookup["by_file"][key]:
                        lookup["by_file"][key].append(e["id"])
        p = os.path.join(out_dir, "%s.md" % coll)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        written.append(p)
        entries.append((coll.replace("_", " ").title(), "%s.md" % coll, "%d entries" % len(items)))
    with open(os.path.join(out_dir, "overview.md"), "w", encoding="utf-8") as fh:
        fh.write(overview(kb, insights))
    write_json(os.path.join(out_dir, "lookup.json"), lookup)
    meta = kb.get("meta", {})
    with open(os.path.join(out_dir, "llms.txt"), "w", encoding="utf-8") as fh:
        fh.write(AF.llms_txt(meta.get("system_name") or "System knowledge base",
                             "Functional and technical knowledge of the estate, derived from code first. Every entry has a status and code evidence.",
                             [("Start here", [("Overview", "overview.md", "systems, capabilities, risks, open questions"), ("Lookup", "lookup.json", "id, name and file to entity")]),
                              ("Collections", entries)]))
    return written + [os.path.join(out_dir, x) for x in ("overview.md", "lookup.json", "llms.txt")]


def changed(kb, repos):
    """Entities whose cited files changed since the commit the knowledge base was built from."""
    built = {r["name"]: r.get("commit") for r in kb.get("meta", {}).get("repos", [])}
    out = {"repos": {}, "stale": []}
    by_file = defaultdict(list)
    for c, e in _entities(kb):
        for ev in e.get("evidence") or []:
            if isinstance(ev, dict) and ev.get("repo") and ev.get("path"):
                by_file[(ev["repo"], ev["path"])].append((c, e))
    for r in repos:
        base = built.get(r["name"])
        if not base:
            continue
        names = (git(r["path"], "diff", "--name-only", base) or "").split("\n") + (git(r["path"], "ls-files", "--others", "--exclude-standard") or "").split("\n")
        names = sorted(set(n.strip() for n in names if n.strip()))
        head = (git(r["path"], "rev-parse", "HEAD") or "").strip()
        out["repos"][r["name"]] = {"built_from": base[:12], "head": head[:12], "changed_files": len(names)}
        for n in names:
            for c, e in by_file.get((r["name"], n), []):
                out["stale"].append({"id": e["id"], "collection": c, "name": _label(e), "repo": r["name"], "file": n})
    seen, uniq = set(), []
    for x in out["stale"]:
        if x["id"] not in seen:
            seen.add(x["id"])
            uniq.append(x)
    out["stale"] = uniq
    return out
