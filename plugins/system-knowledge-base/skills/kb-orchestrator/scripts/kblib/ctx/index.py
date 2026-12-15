"""Code index for one repository: files, symbols, references, calls, imports, markers and ranks.

The index is a JSON file kept outside the repository (a workspace folder or a user cache folder).
A refresh re-reads only files whose size or modification time changed."""

import hashlib
import math
import os
import re
import time
from collections import defaultdict

from ..common import file_language, git, now_iso, read_json, read_text, walk_repo, write_json
from ..insights import _cycles, _resolve_imports, _test_target
from . import symbols as S

INDEX_VERSION = 4  # bump whenever extraction changes, so cached entries are rebuilt
SYMBOL_LANGS = {"python", "java", "kotlin", "scala", "groovy", "javascript", "typescript", "vue", "svelte", "go", "csharp", "ruby", "php", "rust",
                "c", "cpp", "swift", "dart", "terraform", "sql", "shell", "markdown"}
S.PATTERNS["markdown"] = [("section", re.compile(r"^(#{1,4})[ \t]+(.+?)[ \t]*#*$", re.M))]
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec|specs|testing|it|e2e)(/|$)|(^|/)(test_[^/]+\.py|[^/]+_test\.(py|go|rb)|[^/]+(Test|Tests|IT|Spec)\.\w+|[^/]+\.(test|spec)\.\w+|conftest\.py)$")
ENTRY_NAMES = re.compile(r"(^|/)(main|app|server|index|cli|manage|wsgi|asgi|handler|lambda_function|application|program|startup|__main__)\.\w+$", re.I)
ENTRY_SYMS = {"main", "handler", "lambda_handler", "handle", "run", "create_app", "app", "Main", "Program", "Application"}

_TOKEN_RE = re.compile(r"[A-Za-z]+|[0-9]+|[^\sA-Za-z0-9]|\n[ \t]*")


def estimate_tokens(text):
    """Approximate token count for current subword tokenizers (letters split every ~6 chars, numbers every 3)."""
    n = 0
    for m in _TOKEN_RE.finditer(text):
        w = m.group(0)
        c = w[0]
        if c.isalpha():
            n += 1 + (len(w) - 1) // 6
        elif c.isdigit():
            n += 1 + (len(w) - 1) // 3
        elif c == "\n":
            n += 1 if len(w) > 1 else 0.5
        else:
            n += 1
    return int(math.ceil(n))


def is_test(rel):
    return bool(TEST_PATH.search(rel))


def default_cache(repo_path):
    base = os.environ.get("CONTEXT_TOOLKIT_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "context-toolkit")
    ap = os.path.abspath(repo_path)
    h = hashlib.sha1(ap.encode("utf-8")).hexdigest()[:10]
    return os.path.join(base, "%s-%s" % (re.sub(r"[^\w.-]+", "-", os.path.basename(ap))[:40], h), "index.json")


def _inside(child, parent):
    c, p = os.path.realpath(child), os.path.realpath(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def build_index(repo_path, name=None, cache_path=None, exclude_globs=(), max_file_bytes=600_000, refresh=True, log=None):
    """Build or refresh the index; returns the index dict (also saved to cache_path)."""
    repo_path = os.path.abspath(repo_path)
    cache_path = cache_path or default_cache(repo_path)
    if _inside(cache_path, repo_path):
        raise SystemExit("Refusing to write the index inside the repository (%s). Use --cache outside it." % cache_path)
    old = read_json(cache_path) if refresh else None
    if old and old.get("version") != INDEX_VERSION:
        old = None
    old_files = (old or {}).get("files", {})
    t0 = time.time()
    files, reread = {}, 0
    for rel, ap, size, skipped in walk_repo(repo_path, exclude_globs=exclude_globs, max_bytes=max_file_bytes):
        if skipped:
            continue
        lang = file_language(rel)
        try:
            mtime = int(os.path.getmtime(ap))
        except OSError:
            continue
        prev = old_files.get(rel)
        if prev and prev.get("bytes") == size and prev.get("mtime") == mtime:
            files[rel] = prev
            continue
        reread += 1
        text = read_text(ap)
        lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
        entry = {"lang": lang, "bytes": size, "mtime": mtime, "lines": lines, "tokens": estimate_tokens(text), "test": is_test(rel),
                 "symbols": [], "calls": [], "refs": {}, "doc": "", "precision": None, "markers": S.markers(text) if lang != "markdown" else []}
        if lang in SYMBOL_LANGS:
            ex = S.extract(rel, text, lang)
            entry.update({"symbols": ex["symbols"], "calls": [list(c) for c in ex["calls"]], "refs": ex["refs"], "doc": ex["doc"],
                          "precision": ex["precision"]})
            if lang == "markdown":
                entry["refs"] = {}
            if re.search(r"if\s+__name__\s*==\s*['\"]__main__['\"]", text):
                entry["main"] = True
        files[rel] = entry
    defined = defaultdict(set)
    for rel, f in files.items():
        for s in f["symbols"]:
            if f["lang"] != "markdown":
                defined[s["name"]].add(rel)
    # keep only references to names defined somewhere in the repository
    for rel, f in files.items():
        if f.get("refs"):
            f["refs"] = {k: v for k, v in f["refs"].items() if k in defined}
    # names that appeared since the last build: count them in unchanged files too
    if old:
        before = set(old.get("defined_names") or [])
        new_names = [n for n in defined if n not in before]
        if new_names and reread < len(files):
            rx = re.compile(r"\b(%s)\b" % "|".join(re.escape(n) for n in new_names[:2000]))
            for rel, f in files.items():
                if f is old_files.get(rel) and f["lang"] in SYMBOL_LANGS and f["lang"] != "markdown":
                    for m in rx.finditer(read_text(os.path.join(repo_path, rel))):
                        f["refs"][m.group(1)] = f["refs"].get(m.group(1), 0) + 1
    src = [(rel, f["lang"]) for rel, f in files.items() if f["lang"] in SYMBOL_LANGS]
    imports = {k: sorted(v) for k, v in _resolve_imports(repo_path, src).items()}
    idx = {"version": INDEX_VERSION, "name": name or os.path.basename(repo_path), "root": repo_path, "built_at": now_iso(),
           "commit": (git(repo_path, "rev-parse", "HEAD") or "").strip() or None, "files": files, "imports": imports,
           "defined_names": sorted(defined), "stats": {}}
    rank_files(idx)
    idx["stats"] = {"files": len(files), "reread": reread, "symbols": sum(len(f["symbols"]) for f in files.values()),
                    "tokens": sum(f["tokens"] for f in files.values()), "seconds": round(time.time() - t0, 2)}
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    write_json(cache_path, idx, indent=None)
    if log:
        log("index %s: %d files (%d re-read), %d symbols, ~%d tokens -> %s" % (idx["name"], len(files), reread, idx["stats"]["symbols"],
                                                                             idx["stats"]["tokens"], cache_path))
    return idx


def load_or_build(repo_path, cache_path=None, name=None, refresh=True, log=None):
    cache_path = cache_path or default_cache(repo_path)
    idx = read_json(cache_path)
    if idx and idx.get("version") == INDEX_VERSION and not refresh:
        return idx
    return build_index(repo_path, name=name, cache_path=cache_path, refresh=True, log=log)


# --------------------------------------------------------------------------
# graph and ranking
# --------------------------------------------------------------------------

def defs_by_name(idx):
    out = defaultdict(list)
    for rel, f in idx["files"].items():
        if f["lang"] == "markdown":
            continue
        for s in f["symbols"]:
            out[s["name"]].append((rel, s))
    return out


GENERIC = {"get", "set", "run", "add", "pop", "put", "append", "extend", "encode", "decode", "name", "type", "value", "values", "items", "keys", "close",
           "open", "read", "write", "send", "start", "stop", "update", "copy", "clear", "init", "load", "save", "parse", "format", "call", "apply", "next",
           "reset", "remove", "delete", "create", "find", "first", "last", "size", "length", "count", "join", "split", "map", "filter", "reduce", "toString",
           "equals", "hashCode", "compareTo", "valueOf", "main", "handle", "process", "execute", "data", "result", "error", "test", "setUp", "tearDown"}


def specificity(name):
    """How much a shared name says about a dependency: long, compound names do; short generic ones barely do."""
    if name.startswith("__") and name.endswith("__"):
        return 0.0
    if name in GENERIC:
        return 0.08
    w = 1.0 if (len(name) >= 8 or "_" in name.strip("_") or re.search(r"[a-z][A-Z]", name) or name[:1].isupper()) else 0.35
    return w * (0.3 if name.startswith("_") else 1.0)


def file_graph(idx):
    """Weighted file -> file edges: references to names defined elsewhere, plus imports."""
    owners = defaultdict(set)
    fam = {rel: S.LANG_FAMILY.get(f["lang"], f["lang"]) for rel, f in idx["files"].items()}
    for rel, f in idx["files"].items():
        if f["lang"] == "markdown":
            continue
        for s in f["symbols"]:
            owners[s["name"]].add(rel)
    edges = defaultdict(lambda: defaultdict(float))
    for rel, f in idx["files"].items():
        for name, cnt in (f.get("refs") or {}).items():
            # same language family only: a table or resource name that also appears in a package path is not a dependency
            tgt = {t for t in owners.get(name, ()) if fam[t] == fam[rel]}
            if not tgt or rel in tgt and len(tgt) == 1:
                continue
            w = specificity(name) * math.sqrt(cnt) / len(tgt)
            for t in tgt:
                if t != rel:
                    edges[rel][t] += w
        for t in idx.get("imports", {}).get(rel, []):
            edges[rel][t] += 1.0
    return edges


def pagerank(nodes, edges, personal=None, iters=40, d=0.85):
    """Weighted PageRank; personal is an optional {node: weight} restart distribution."""
    nodes = list(nodes)
    n = len(nodes)
    if not n:
        return {}
    if personal:
        tot = float(sum(personal.values())) or 1.0
        p = {x: personal.get(x, 0.0) / tot for x in nodes}
    else:
        p = {x: 1.0 / n for x in nodes}
    out_w = {x: sum(edges.get(x, {}).values()) for x in nodes}
    incoming = defaultdict(list)
    for a, bs in edges.items():
        for b, w in bs.items():
            incoming[b].append((a, w))
    rank = dict(p)
    for _ in range(iters):
        dangling = sum(rank[x] for x in nodes if not out_w[x])
        new = {}
        for x in nodes:
            s = sum(rank[a] * w / out_w[a] for a, w in incoming.get(x, ()) if out_w.get(a))
            new[x] = (1 - d) * p[x] + d * (s + dangling * p[x])
        rank = new
    return rank


def rank_files(idx, focus_files=(), focus_terms=()):
    """Rank files (and, from them, symbols). Stores the unpersonalised file rank in idx['rank']."""
    edges = file_graph(idx)
    nodes = list(idx["files"].keys())
    personal = None
    if focus_files or focus_terms:
        personal = {}
        terms = [t.lower() for t in focus_terms if t]
        for rel, f in idx["files"].items():
            w = 0.0
            if rel in focus_files or any(rel.endswith(x) for x in focus_files):
                w += 10.0
            if terms:
                low = rel.lower()
                w += sum(2.0 for t in terms if t in low)
                names = " ".join(s["name"].lower() for s in f["symbols"])
                w += sum(1.0 for t in terms if t in names)
            if w:
                personal[rel] = w
        if not personal:
            personal = None
    r = pagerank(nodes, edges, personal)
    if not focus_files and not focus_terms:
        idx["rank"] = {k: round(v, 8) for k, v in r.items()}
    return r


def rank_symbols(idx, file_rank):
    """Symbol score: rank of the files that reference it, shared across same-named definitions."""
    owners = defs_by_name(idx)
    fam = {rel: S.LANG_FAMILY.get(f["lang"], f["lang"]) for rel, f in idx["files"].items()}
    score = defaultdict(float)
    for rel, f in idx["files"].items():
        fr = file_rank.get(rel, 0.0)
        refs = f.get("refs") or {}
        total = float(sum(refs.values())) or 1.0
        for name, cnt in refs.items():
            ds = [d for d in owners.get(name) or [] if fam[d[0]] == fam[rel]]
            sp = specificity(name)
            for drel, s in ds:
                if drel == rel and len(ds) == 1:
                    continue
                score[(drel, s["qual"])] += fr * sp * math.sqrt(cnt) / math.sqrt(total) / len(ds)
    for rel, f in idx["files"].items():
        for s in f["symbols"]:
            k = (rel, s["qual"])
            score[k] += file_rank.get(rel, 0.0) * 0.05 * (1.5 if s["kind"] in ("class", "type", "resource") else 1.0)
    return score


def cycles(idx):
    imp = idx.get("imports", {})
    return _cycles(sorted(idx["files"].keys()), {k: set(v) for k, v in imp.items()})


def importers(idx):
    rev = defaultdict(set)
    for a, bs in idx.get("imports", {}).items():
        for b in bs:
            rev[b].add(a)
    return rev


def tests_for(idx, rel):
    """Test files that import, reference or are named after a file."""
    base = os.path.basename(rel)
    out = set()
    rev = importers(idx)
    for t in rev.get(rel, ()):
        if idx["files"].get(t, {}).get("test"):
            out.add(t)
    names = {s["name"] for s in idx["files"].get(rel, {}).get("symbols", []) if s.get("exported")}
    for trel, f in idx["files"].items():
        if not f.get("test"):
            continue
        if _test_target(trel) == base:
            out.add(trel)
        elif names and len(names & set((f.get("refs") or {}).keys())) >= max(1, min(2, len(names))):
            out.add(trel)
    return sorted(out)


def entry_points(idx):
    out = []
    for rel, f in idx["files"].items():
        if f.get("test"):
            continue
        why = []
        if f.get("main"):
            why.append("runs as a script")
        if ENTRY_NAMES.search(rel):
            why.append("entry-point file name")
        syms = [s["name"] for s in f["symbols"] if s["name"] in ENTRY_SYMS and not s.get("parent")]
        if syms:
            why.append("defines %s" % ", ".join(sorted(set(syms))))
        if any("route" in (d or "").lower() or d in ("get", "post", "put", "delete", "task", "dag", "app") for s in f["symbols"] for d in s.get("decorators") or []):
            why.append("route, task or DAG decorators")
        if why:
            out.append({"path": rel, "why": "; ".join(why), "rank": idx.get("rank", {}).get(rel, 0)})
    out.sort(key=lambda x: -x["rank"])
    return out


def symbol_id(rel, s):
    return "%s:%s" % (rel, s["qual"])


def find_symbols(idx, query, limit=30):
    """Exact name, qualified name, file:qual id, or a case-insensitive substring / glob."""
    q = query.strip()
    out = []
    if ":" in q and not q.startswith(":"):
        rel, qual = q.rsplit(":", 1)
        f = idx["files"].get(rel)
        if f:
            out = [(rel, s) for s in f["symbols"] if s["qual"] == qual or s["name"] == qual]
        if out:
            return out
    exact = [(rel, s) for rel, f in idx["files"].items() for s in f["symbols"] if s["name"] == q or s["qual"] == q or s["qual"].endswith("." + q)]
    if exact:
        exact.sort(key=lambda x: (x[1]["kind"] == "section", -idx.get("rank", {}).get(x[0], 0)))
        return exact[:limit]
    if any(c in q for c in "*?"):
        rx = re.compile("^" + re.escape(q).replace(r"\*", ".*").replace(r"\?", ".") + "$", re.I)
        hits = [(rel, s) for rel, f in idx["files"].items() for s in f["symbols"] if rx.match(s["name"]) or rx.match(s["qual"])]
    else:
        low = q.lower()
        hits = [(rel, s) for rel, f in idx["files"].items() for s in f["symbols"] if low in s["qual"].lower()]
    hits.sort(key=lambda x: (x[1]["kind"] == "section", len(x[1]["name"]), -idx.get("rank", {}).get(x[0], 0)))
    return hits[:limit]
