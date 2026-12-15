"""Structural questions over code indexes: definitions, references, callers, callees, call paths,
dependencies, possibly-unused code, change impact (blast radius) and task-focused context packs."""

import os
import re
from collections import defaultdict, deque

from ..common import git, read_text, redact_code
from . import index as I
from . import maps as M
from . import search as SR


def _loc(idx, rel, line=None):
    return "%s%s%s" % (idx.get("_prefix", ""), rel, (":%d" % line) if line else "")


def definitions(idxs, name, limit=20):
    out = []
    for idx in idxs:
        for rel, s in I.find_symbols(idx, name, limit):
            out.append({"repo": idx["name"], "path": rel, "line": s.get("def_line", s["line"]), "end": s.get("end"), "kind": s["kind"],
                        "qual": s["qual"], "sig": s["sig"], "doc": s.get("doc", "")})
    return out[:limit]


def references(idxs, name, limit=60):
    """Where a name is used (identifier match; definitions excluded)."""
    rx = re.compile(r"\b%s\b" % re.escape(name.split(".")[-1]))
    out = []
    for idx in idxs:
        for rel, f in idx["files"].items():
            if name.split(".")[-1] not in (f.get("refs") or {}):
                continue
            defs = {s.get("def_line", s["line"]) for s in f["symbols"] if s["name"] == name.split(".")[-1]}
            for i, ln in enumerate(read_text(os.path.join(idx["root"], rel)).split("\n"), 1):
                if i not in defs and rx.search(ln):
                    out.append({"repo": idx["name"], "path": rel, "line": i, "text": redact_code(ln.strip())[:200], "test": bool(f.get("test"))})
                    if len(out) >= limit:
                        return out
    return out


def _call_edges(idx):
    """caller (rel, qual) -> list of (callee name, line); restricted to names defined in the repository."""
    defined = I.defs_by_name(idx)
    out = defaultdict(list)
    for rel, f in idx["files"].items():
        for caller, callee, line in f.get("calls") or []:
            if callee in defined:
                out[(rel, caller)].append((callee, line))
    return out, defined


def callers(idxs, name, limit=60):
    short = name.split(".")[-1]
    out = []
    for idx in idxs:
        edges, _ = _call_edges(idx)
        for (rel, caller), cs in edges.items():
            for callee, line in cs:
                if callee == short:
                    out.append({"repo": idx["name"], "path": rel, "line": line, "caller": caller, "test": bool(idx["files"][rel].get("test"))})
    out.sort(key=lambda x: (x["test"], x["path"], x["line"]))
    return out[:limit]


def callees(idxs, name, limit=80):
    out = []
    for idx in idxs:
        edges, defined = _call_edges(idx)
        for rel, s in I.find_symbols(idx, name, 5):
            for callee, line in edges.get((rel, s["qual"]), []):
                for drel, d in defined.get(callee, [])[:3]:
                    out.append({"repo": idx["name"], "from": s["qual"], "line": line, "callee": d["qual"], "path": drel,
                                "def_line": d.get("def_line", d["line"]), "sig": d["sig"]})
    seen, uniq = set(), []
    for x in out:
        k = (x["callee"], x["path"])
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    return uniq[:limit]


def trace(idx, src, dst, max_depth=8):
    """Shortest call path from symbol src to symbol dst (by name; same-named methods may merge)."""
    edges, defined = _call_edges(idx)
    by_name = defaultdict(list)
    for (rel, caller), cs in edges.items():
        by_name[caller.split(".")[-1]].append((rel, caller, cs))
    start = src.split(".")[-1]
    goal = dst.split(".")[-1]
    prev = {start: None}
    q = deque([(start, 0)])
    hop = {}
    while q:
        cur, d = q.popleft()
        if cur == goal:
            break
        if d >= max_depth:
            continue
        for rel, caller, cs in by_name.get(cur, []):
            for callee, line in cs:
                if callee not in prev:
                    prev[callee] = cur
                    hop[callee] = (rel, caller, line)
                    q.append((callee, d + 1))
    if goal not in prev:
        return []
    path, cur = [], goal
    while prev[cur] is not None:
        rel, caller, line = hop[cur]
        path.append({"from": caller, "to": cur, "at": "%s:%d" % (rel, line)})
        cur = prev[cur]
    return list(reversed(path))


def deps(idx, rel):
    rev = I.importers(idx)
    return {"imports": idx.get("imports", {}).get(rel, []), "imported_by": sorted(rev.get(rel, ())), "tests": I.tests_for(idx, rel)}


def unused(idx, limit=80):
    """Definitions with no reference or call anywhere else in the repository (candidates only)."""
    used = defaultdict(int)
    for rel, f in idx["files"].items():
        for name, c in (f.get("refs") or {}).items():
            used[(name, rel)] += c
    totals = defaultdict(int)
    for (name, rel), c in used.items():
        totals[name] += c
    out = []
    for rel, f in idx["files"].items():
        if f.get("test") or f["lang"] in ("markdown", "sql", "terraform"):
            continue
        for s in f["symbols"]:
            if s["kind"] not in ("function", "method", "class") or s["name"].startswith("__") or s["name"] in I.ENTRY_SYMS:
                continue
            if s.get("decorators"):
                continue
            own = used.get((s["name"], rel), 0)
            if totals.get(s["name"], 0) - own <= 0 and own <= 1:
                out.append({"path": rel, "line": s.get("def_line", s["line"]), "qual": s["qual"], "kind": s["kind"]})
    out.sort(key=lambda x: (x["path"], x["line"]))
    return out[:limit]


# --------------------------------------------------------------------------
# change impact
# --------------------------------------------------------------------------

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)


def changed_files(repo, ref=None, staged=False):
    """Changed paths and changed line ranges (new side). Read-only git commands only."""
    args = ["diff", "--unified=0", "--no-color"]
    if staged:
        args.append("--cached")
    if ref:
        args.append(ref)
    out = git(repo, *args) or ""
    files = defaultdict(list)
    cur = None
    for ln in out.split("\n"):
        if ln.startswith("+++ "):
            p = ln[4:].strip()
            cur = p[2:] if p.startswith("b/") else (None if p == "/dev/null" else p)
        elif ln.startswith("@@") and cur:
            m = HUNK.match(ln)
            if m:
                a = int(m.group(1))
                n = int(m.group(2) or 1)
                files[cur].append((a, a + max(n, 1) - 1))
    if not ref and not staged:
        for ln in (git(repo, "ls-files", "--others", "--exclude-standard") or "").split("\n"):
            if ln.strip():
                files.setdefault(ln.strip(), [(1, 10 ** 6)])
    return dict(files)


def impact(idx, changes, kb=None, depth=2):
    """changes: {path: [(start, end), ...]} -> symbols touched, dependents, tests to run, knowledge-base entities affected."""
    files = idx["files"]
    rev = I.importers(idx)
    touched = []
    for rel, ranges in changes.items():
        f = files.get(rel)
        if not f:
            continue
        for s in f["symbols"]:
            a, b = s["line"], s.get("end") or s["line"]
            if any(x <= b and y >= a for x, y in ranges):
                touched.append((rel, s))
    names = {s["name"] for _r, s in touched if s["kind"] != "section"}
    dependents = {}
    frontier = set(changes)
    for d in range(1, depth + 1):
        nxt = set()
        for rel in frontier:
            for imp in rev.get(rel, ()):
                if imp not in dependents and imp not in changes:
                    dependents[imp] = "imports %s" % rel
                    nxt.add(imp)
        frontier = nxt
    for rel, f in files.items():
        if rel in changes or rel in dependents:
            continue
        hit = names & set((f.get("refs") or {}).keys())
        if hit:
            dependents[rel] = "uses " + ", ".join(sorted(hit)[:4])
    tests = set()
    for rel in list(changes) + list(dependents):
        if files.get(rel, {}).get("test"):
            tests.add(rel)
        else:
            tests.update(I.tests_for(idx, rel))
    affected = []
    if kb:
        paths = set(changes) | set(r for r, why in dependents.items() if why.startswith("imports"))
        for coll in ("capabilities", "processes", "apis", "integrations", "rules", "jobs", "screens", "state_machines", "findings", "entities", "reports"):
            for e in kb.get(coll) or []:
                for ev in e.get("evidence") or []:
                    if isinstance(ev, dict) and ev.get("repo") in (idx["name"], None) and ev.get("path") in paths:
                        affected.append({"id": e["id"], "collection": coll, "name": e.get("name") or e.get("key"), "via": ev.get("path"),
                                         "status": e.get("status")})
                        break
    return {"changed": sorted(changes), "symbols": [{"path": r, "qual": s["qual"], "kind": s["kind"], "line": s.get("def_line", s["line"])} for r, s in touched],
            "dependents": [{"path": r, "why": w, "test": bool(files.get(r, {}).get("test"))} for r, w in sorted(dependents.items())],
            "tests": sorted(tests), "kb": affected}


# --------------------------------------------------------------------------
# task-focused pack
# --------------------------------------------------------------------------

def task_pack(idx, sdata, task, budget=8000, kb=None, full_files=3):
    """Everything an agent needs to start a task: relevant code, neighbours, tests, docs, markers, knowledge-base context."""
    hits = SR.search(idx, sdata, task, k=25)
    file_score = defaultdict(float)
    why = defaultdict(list)
    for i, h in enumerate(hits):
        file_score[h["path"]] += h["score"] / (1 + i * 0.15)
        why[h["path"]].append("%s (%s)" % (h["title"], ", ".join(h["matched"][:4])))
    terms = [t for t in SR.terms(task) if len(t) > 3]
    for rel, s in [(rel, s) for t in terms for rel, s in I.find_symbols(idx, t, 6)]:
        file_score[rel] += 2.0
        why[rel].append("defines %s" % s["qual"])
    seeds = [r for r, _ in sorted(file_score.items(), key=lambda x: -x[1])][:8]
    rev = I.importers(idx)
    neighbours = []
    for r in seeds[:4]:
        for n in list(idx.get("imports", {}).get(r, [])) + sorted(rev.get(r, ())):
            if n not in seeds and n not in neighbours and not idx["files"].get(n, {}).get("test"):
                neighbours.append(n)
    tests = []
    for r in seeds[:5]:
        for t in I.tests_for(idx, r):
            if t not in tests:
                tests.append(t)
    docs = [r for r in seeds if idx["files"][r]["lang"] in ("markdown", "rst", "asciidoc")]
    out = ["# Context for: %s" % task, "", "Repository: %s%s" % (idx["name"], (" @ " + idx["commit"][:12]) if idx.get("commit") else ""), ""]
    out += ["## Most relevant files", ""]
    for r in seeds:
        out.append("- `%s`: %s" % (r, "; ".join(dict.fromkeys(why[r]))[:300]))
    if neighbours:
        out += ["", "## Connected files (imports and importers)", ""] + ["- `%s`" % n for n in neighbours[:12]]
    if tests:
        out += ["", "## Tests to read and run", ""] + ["- `%s`" % t for t in tests[:12]]
    marks = [(r, m) for r in seeds + neighbours[:6] for m in idx["files"][r].get("markers") or []
             if m["kind"] in ("INVARIANT", "CONTRACT", "SECURITY", "SAFETY", "FIXME", "HACK", "BUG", "DEPRECATED", "WARNING", "TODO")]
    if marks:
        out += ["", "## Notes left in the code", ""] + ["- `%s:%d` %s: %s" % (r, m["line"], m["kind"], m["text"]) for r, m in marks[:20]]
    if kb:
        rel_ents = []
        seedset = set(seeds)
        for coll in ("capabilities", "processes", "rules", "apis", "integrations", "state_machines", "findings", "questions"):
            for e in kb.get(coll) or []:
                if any(isinstance(ev, dict) and ev.get("repo") == idx["name"] and ev.get("path") in seedset for ev in e.get("evidence") or []):
                    rel_ents.append("- [%s] %s (%s)%s" % (e["id"], e.get("name") or e.get("statement") or e.get("question") or e.get("key"), e.get("status"),
                                                           (": " + str(e.get("description") or e.get("statement") or ""))[:200] if coll != "questions" else ""))
        if rel_ents:
            out += ["", "## What the knowledge base says about this area", ""] + rel_ents[:25]
    head = "\n".join(out)
    used = I.estimate_tokens(head)
    body = ["", "## Code"]
    for i, r in enumerate(seeds):
        f = idx["files"][r]
        txt = None
        mode = "full"
        if i < full_files and f["tokens"] + used < budget * 0.8:
            txt = redact_code(read_text(os.path.join(idx["root"], r)))
        else:
            txt = M.compressed(idx, r)
            mode = "signatures only"
        if not txt:
            continue
        tok = I.estimate_tokens(txt)
        if used + tok > budget:
            body.append("\n`%s` left out: budget reached." % r)
            continue
        used += tok
        fence = "`" * max(3, max((len(m) for m in re.findall(r"`{3,}", txt)), default=0) + 1)
        body += ["", "### %s (%s)" % (r, mode), "", fence + f["lang"], txt, fence]
    for n in neighbours[:8]:
        txt = M.compressed(idx, n)
        if not txt:
            continue
        tok = I.estimate_tokens(txt)
        if used + tok > budget:
            break
        used += tok
        body += ["", "### %s (signatures only)" % n, "", "```" + idx["files"][n]["lang"], txt, "```"]
    if docs:
        body += ["", "Documentation that matched: " + ", ".join("`%s`" % d for d in docs)]
    return head + "\n".join(body) + "\n\n_~%d tokens._\n" % used
