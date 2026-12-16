"""Engineering insights (deterministic, read-only).

For each repository:
  * change history from git (no author names are read or stored): commits per
    file over a window, last change, files that change together (coupling);
  * the import graph between source files, folded into modules, with
    dependency cycles (Tarjan) and a "start here" reading list ranked by
    PageRank over the file graph, entry points first;
  * the test landscape: test files, frameworks, which source files have a test
    named after them, and which important files have none;
  * state signals per file (status writes, locks, retries, idempotency keys,
    timers) from the scan.

Across the estate:
  * hotspots: files where change frequency, functional weight (facts found)
    and state signals meet - where defects and change risk concentrate.

Output: <workspace>/insights/insights.json, merged into the knowledge base as
`context.engineering` and used to plan the lifecycle audit.
"""

import os
import re
from collections import Counter, defaultdict

from .common import git, is_git_repo, now_iso, read_json, read_jsonl, write_json
from .snapshot import git_source
from .rules import TEST_PATH_RE
from .scanner import load_facts

SOURCE_LANGS = {"python", "java", "kotlin", "scala", "groovy", "javascript", "typescript", "go", "csharp", "ruby", "php"}
WINDOW_DAYS = 365
MAX_FILES_PER_COMMIT = 40

PY_IMPORT = re.compile(r"(?m)^[ \t]*(?:from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+([\w*, ()]+)|import[ \t]+([\w.]+))")
JS_IMPORT = re.compile(r"""(?:import\s[^'"]*?from\s*|import\s*\(\s*|require\s*\(\s*|export\s[^'"]*?from\s*)['"](\.{1,2}/[^'"]+)['"]""")
JVM_IMPORT = re.compile(r"(?m)^\s*import\s+(?:static\s+)?([\w.]+?)(?:\.\*)?\s*;?\s*$")
CS_USING = re.compile(r"(?m)^\s*using\s+([\w.]+)\s*;")
GO_IMPORT = re.compile(r'"([\w.\-]+/[\w./\-]+)"')


def _churn(repo_path, files, ref="HEAD"):
    if not is_git_repo(repo_path):
        return None
    out = git(repo_path, "log", ref, "--since=%d.days" % WINDOW_DAYS, "--no-merges", "--name-only", "--format=@@%ct", timeout=300)
    if out is None:
        return None
    known = set(files)
    counts, last = Counter(), {}
    pairs = Counter()
    commits = 0
    cur_ts, cur = None, []

    def flush():
        if cur_ts is None:
            return
        touched = sorted(set(f for f in cur if f in known))
        for f in touched:
            counts[f] += 1
            last[f] = max(last.get(f, 0), cur_ts)
        if 1 < len(touched) <= MAX_FILES_PER_COMMIT:
            for i, a in enumerate(touched):
                for b in touched[i + 1:]:
                    pairs[(a, b)] += 1

    for line in out.splitlines():
        if line.startswith("@@"):
            flush()
            commits += 1
            try:
                cur_ts = int(line[2:].strip())
            except ValueError:
                cur_ts = 0
            cur = []
        elif line.strip():
            cur.append(line.strip())
    flush()
    co = []
    for (a, b), n in pairs.most_common(400):
        if n < 2:
            break
        support = n / float(min(counts[a], counts[b]) or 1)
        if support >= 0.5:
            co.append({"a": a, "b": b, "together": n, "support": round(support, 2)})
    return {"commits": commits, "per_file": counts, "last": last, "co_change": co[:60]}


def _module_root(paths):
    dirs = [p.split("/")[:-1] for p in paths]
    if not dirs:
        return []
    pre = dirs[0]
    for d in dirs[1:]:
        k = 0
        while k < len(pre) and k < len(d) and pre[k] == d[k]:
            k += 1
        pre = pre[:k]
    return pre


def _module_of(path, root_len):
    parts = path.split("/")[:-1][root_len:]
    return parts[0] if parts else "(root)"


def _resolve_imports(repo_path, files):
    """File -> set(imported files) within one repository."""
    by_lang = defaultdict(list)
    for rel, lang in files:
        by_lang[lang].append(rel)
    fileset = set(rel for rel, _ in files)
    edges = defaultdict(set)
    py_mods = {}
    for rel in by_lang.get("python", []):
        mod = rel[:-3].replace("/", ".")
        if mod.endswith(".__init__"):
            mod = mod[: -len(".__init__")]
        py_mods[mod] = rel
        # also allow imports relative to a src/ root
        if mod.startswith("src."):
            py_mods.setdefault(mod[4:], rel)
    jvm_cls = {}
    for lang in ("java", "kotlin", "scala", "groovy"):
        for rel in by_lang.get(lang, []):
            m = re.search(r"(?:^|/)(?:src/\w+/(?:java|kotlin|scala|groovy)/)(.+)\.\w+$", rel)
            jvm_cls[(m.group(1) if m else rel.rsplit(".", 1)[0]).replace("/", ".")] = rel

    def read(rel):
        try:
            with open(os.path.join(repo_path, rel), "r", encoding="utf-8", errors="replace") as fh:
                return fh.read(400_000)
        except OSError:
            return ""

    for rel, lang in files:
        if lang not in SOURCE_LANGS:
            continue
        t = read(rel)
        if lang == "python":
            pkg = rel[:-3].replace("/", ".").rsplit(".", 1)[0] if "/" in rel else ""
            for m in PY_IMPORT.finditer(t):
                base = m.group(1) if m.group(1) is not None else m.group(3)
                names = [n.strip(" ()") for n in (m.group(2) or "").split(",") if n.strip(" ()") and n.strip(" ()") != "*"]
                if base and base.startswith("."):
                    dots = len(base) - len(base.lstrip("."))
                    parent = pkg.split(".")
                    parent = parent[: len(parent) - (dots - 1)] if dots > 1 else parent
                    base = ".".join([p for p in parent if p] + ([base.lstrip(".")] if base.lstrip(".") else []))
                cands = [base] + ["%s.%s" % (base, n) for n in names] if base else ["%s" % n for n in names]
                for c in cands:
                    c = c.strip(".")
                    while c:
                        if c in py_mods and py_mods[c] != rel:
                            edges[rel].add(py_mods[c])
                            break
                        if "." not in c:
                            break
                        c = c.rsplit(".", 1)[0]
        elif lang in ("javascript", "typescript"):
            d = os.path.dirname(rel)
            for m in JS_IMPORT.finditer(t):
                target = os.path.normpath(os.path.join(d, m.group(1))).replace("\\", "/")
                for ext in ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", "/index.ts", "/index.tsx", "/index.js"):
                    if target + ext in fileset:
                        if target + ext != rel:
                            edges[rel].add(target + ext)
                        break
        elif lang in ("java", "kotlin", "scala", "groovy"):
            for m in JVM_IMPORT.finditer(t):
                c = m.group(1)
                while c:
                    if c in jvm_cls:
                        if jvm_cls[c] != rel:
                            edges[rel].add(jvm_cls[c])
                        break
                    if "." not in c:
                        break
                    c = c.rsplit(".", 1)[0]
            # same-package references are implicit in JVM languages: link by simple class name use
            pkgdir = os.path.dirname(rel)
            for other in by_lang.get(lang, []):
                if other != rel and os.path.dirname(other) == pkgdir:
                    cls = os.path.basename(other).rsplit(".", 1)[0]
                    if re.search(r"\b%s\b" % re.escape(cls), t):
                        edges[rel].add(other)
    return edges


def _pagerank(nodes, edges, iters=30, d=0.85):
    n = len(nodes)
    if not n:
        return {}
    rank = {x: 1.0 / n for x in nodes}
    out_deg = {x: len(edges.get(x, ())) for x in nodes}
    incoming = defaultdict(list)
    for a, bs in edges.items():
        for b in bs:
            incoming[b].append(a)
    for _ in range(iters):
        dangling = sum(rank[x] for x in nodes if out_deg[x] == 0)
        new = {}
        for x in nodes:
            s = sum(rank[a] / out_deg[a] for a in incoming.get(x, []) if out_deg[a])
            new[x] = (1 - d) / n + d * (s + dangling / n)
        rank = new
    return rank


def _cycles(nodes, edges):
    """Strongly connected components with more than one member (Tarjan, iterative)."""
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = [0]
    for start in nodes:
        if start in index:
            continue
        work = [(start, iter(sorted(edges.get(start, ()))))]
        index[start] = low[start] = counter[0]
        counter[0] += 1
        stack.append(start)
        on.add(start)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(edges.get(w, ())))))
                    advanced = True
                    break
                elif w in on:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    out.append(sorted(comp))
    return out


def _test_target(test_path):
    b = os.path.basename(test_path)
    for rx, rep in ((r"^test_(.+)\.py$", r"\1.py"), (r"^(.+)_test\.(py|go|rb)$", r"\1.\2"), (r"^(.+?)(Test|Tests|IT|Spec)\.(java|kt|scala|groovy|cs)$", r"\1.\3"),
                    (r"^(.+)\.(test|spec)\.(js|jsx|ts|tsx|mjs)$", r"\1.\3")):
        if re.match(rx, b):
            return re.sub(rx, rep, b)
    return None


STATE_FACTS = {"status_transition": "status write", "status_enum": "state enumeration", "state_signal": None, "job": "timer / schedule",
               "message_consumer": "event handler", "lambda_handler": "event handler", "dag_task": "pipeline task"}


def run_insights(ws):
    repos = ws.repos()
    facts = load_facts(ws)
    fact_count = Counter((f["repo"], f["path"]) for f in facts)
    signals = defaultdict(Counter)
    for f in facts:
        kind = STATE_FACTS.get(f["category"], "")
        if f["category"] == "state_signal":
            kind = f["data"].get("kind")
        if kind:
            signals[(f["repo"], f["path"])][kind] += int(f["data"].get("count") or 1) if f["category"] == "state_signal" else 1
    out = {"generated_at": now_iso(), "window_days": WINDOW_DAYS, "repos": {}, "hotspots": []}
    all_hot = []
    for r in repos:
        rows = read_jsonl(ws.p("census", "files", r["name"] + ".jsonl"))
        prof = read_json(ws.p("census", "repos", r["name"] + ".json"), {}) or {}
        src = [(x["path"], x["lang"]) for x in rows if x.get("lang") in SOURCE_LANGS]
        tests = [p for p, _l in src if TEST_PATH_RE.search(p)]
        prod = [p for p, _l in src if not TEST_PATH_RE.search(p)]
        git_path, git_ref = git_source(r)
        ch = _churn(git_path, [x["path"] for x in rows], ref=git_ref)
        edges = _resolve_imports(r["path"], [(p, l) for p, l in src if p in set(prod)])
        root = _module_root(prod)
        root_len = len(root)
        mod_edges = Counter()
        for a, bs in edges.items():
            for b in bs:
                ma, mb = _module_of(a, root_len), _module_of(b, root_len)
                if ma != mb:
                    mod_edges[(ma, mb)] += 1
        modules = Counter(_module_of(p, root_len) for p in prod)
        mod_graph = defaultdict(set)
        for (a, b) in mod_edges:
            mod_graph[a].add(b)
        cycles = _cycles(sorted(modules), mod_graph)
        file_cycles = [c for c in _cycles(sorted(prod), edges) if len(c) <= 12][:10]
        pr = _pagerank(prod, edges)
        entry = [e["path"] for e in prof.get("entry_points", []) if e.get("path")]
        ranked = sorted(prod, key=lambda p: -pr.get(p, 0))
        start = []
        for p in entry + ranked:
            if p not in start:
                start.append(p)
        # tests
        targets = Counter()
        for t in tests:
            tt = _test_target(t)
            if tt:
                targets[tt] += 1
        tested = [p for p in prod if os.path.basename(p) in targets]
        frameworks = sorted({x for x in prof.get("frameworks", []) if re.search(r"(?i)junit|pytest|jest|mocha|vitest|testng|spock|xunit|nunit|rspec|"
                                                                                  r"cypress|playwright|selenium|cucumber|unittest|karma|jasmine", x)})
        per_file = (ch or {}).get("per_file", Counter())
        last = (ch or {}).get("last", {})
        churn_top = [{"path": p, "commits": n, "last_change": last.get(p)} for p, n in per_file.most_common(15)]
        for p in prod:
            sig = signals.get((r["name"], p), Counter())
            n_facts = fact_count.get((r["name"], p), 0)
            commits = per_file.get(p, 0)
            score = (1 + commits) * (1 + n_facts) * (1 + sum(sig.values())) * (1 + 3 * pr.get(p, 0) * len(prod) / 10.0)
            if n_facts or sig or commits > 2:
                all_hot.append({"repo": r["name"], "path": p, "score": round(score, 2), "commits": commits, "facts": n_facts,
                                "signals": dict(sig), "importance": round(pr.get(p, 0) * len(prod), 2) if prod else 0,
                                "has_test": os.path.basename(p) in targets})
        out["repos"][r["name"]] = {
            "commits_in_window": (ch or {}).get("commits"), "history_available": ch is not None,
            "source_files": len(prod), "test_files": len(tests), "test_frameworks": frameworks,
            "files_with_named_test": len(tested), "named_test_ratio": round(len(tested) / float(len(prod)), 2) if prod else None,
            "modules": [{"name": m, "files": n} for m, n in modules.most_common(40)], "module_root": "/".join(root) or None,
            "module_edges": [{"from": a, "to": b, "imports": n} for (a, b), n in mod_edges.most_common(120)],
            "module_cycles": cycles[:10], "file_cycles": file_cycles,
            "start_here": [{"path": p, "why": "entry point" if p in entry else "imported by many files"} for p in start[:10]],
            "churn_top": churn_top, "co_change": (ch or {}).get("co_change", [])[:25],
            "untested_important": [p for p in ranked[:25] if os.path.basename(p) not in targets][:10],
        }
    all_hot.sort(key=lambda h: -h["score"])
    out["hotspots"] = all_hot[:40]
    write_json(ws.p("insights", "insights.json"), out, indent=1)
    from .codemap import CodeMap
    from .datamodel import build_data_model
    from .statemine import mine_state_machines
    cmap = CodeMap(ws)
    dm = build_data_model(ws, facts, cmap)
    sms = mine_state_machines(ws, facts, dm, cmap)
    print("insights: data dictionary %d tables, %d columns (%d with code usage); %d state machines mined (%d implicit)" % (
        dm["stats"]["tables"], dm["stats"]["columns"], dm["stats"]["columns_with_usage"], len(sms), sum(1 for m in sms if m["kind"] == "implicit")))
    ws.mark_phase("insights", "done", hotspots=len(out["hotspots"]), tables=dm["stats"]["tables"], state_machines=len(sms))
    print("insights: %d repositories; %d hotspots; module cycles in %d repositories; history available for %d" % (
        len(out["repos"]), len(out["hotspots"]), sum(1 for v in out["repos"].values() if v["module_cycles"]),
        sum(1 for v in out["repos"].values() if v["history_available"])))
    return out
