"""Command layer shared by the command-line tool and the MCP server.

A Session points at either a knowledge-base workspace (all its repositories, its knowledge base
and insights) or at one or more repository folders. Indexes are cached outside the repositories
and refreshed incrementally on first use in a session."""

import json
import os
import re
import sys

from ..common import Workspace, read_json
from . import agentfiles as AF
from . import index as I
from . import kbpacks as KP
from . import maps as M
from . import pack as P
from . import query as Q
from . import search as SR


class Session(object):
    def __init__(self, workspace=None, repos=(), cache=None, refresh=True, quiet=False):
        self.ws = Workspace(workspace) if workspace else None
        self.cache = cache
        self.refresh = refresh
        self.quiet = quiet
        self._idx = {}
        self._search = {}
        self._kb = None
        self._ins = None
        self.repos = []
        if self.ws:
            for r in self.ws.repos():
                if r.get("path") and os.path.isdir(r["path"]):
                    self.repos.append({"name": r["name"], "path": r["path"], "source_path": r.get("source_path")})
        for p in repos or ():
            ap = os.path.abspath(p)
            if not os.path.isdir(ap):
                raise SystemExit("Not a folder: %s" % p)
            self.repos.append({"name": os.path.basename(ap.rstrip(os.sep)), "path": ap})
        if not self.repos:
            raise SystemExit("Give --workspace or at least one --repo.")

    def log(self, msg):
        if not self.quiet:
            sys.stderr.write(msg + "\n")

    def cache_dir(self, name, path):
        if self.ws:
            return str(self.ws.p("ctx", name))
        if self.cache:
            return os.path.join(self.cache, name)
        return os.path.dirname(I.default_cache(path))

    def index(self, name):
        if name not in self._idx:
            r = next(x for x in self.repos if x["name"] == name)
            d = self.cache_dir(name, r["path"])
            idx = I.load_or_build(r["path"], os.path.join(d, "index.json"), name=name, refresh=self.refresh, log=self.log)
            idx["_prefix"] = (name + "/") if len(self.repos) > 1 else ""
            self._idx[name] = idx
        return self._idx[name]

    def indexes(self, only=None):
        return [self.index(r["name"]) for r in self.repos if not only or r["name"] == only]

    def search_data(self, idx):
        if idx["name"] not in self._search:
            self._search[idx["name"]] = SR.build(idx, os.path.join(self.cache_dir(idx["name"], idx["root"]), "search.json"))
        return self._search[idx["name"]]

    @property
    def kb(self):
        if self._kb is None and self.ws:
            self._kb = read_json(self.ws.p("kb", "kb.json")) or {}
        return self._kb or None

    @property
    def insights(self):
        if self._ins is None and self.ws:
            self._ins = read_json(self.ws.p("insights", "insights.json")) or {}
        return self._ins or None

    def resolve_path(self, path):
        """'repo/rel' or 'rel' -> (idx, rel)."""
        path = path.strip().lstrip("./")
        for r in self.repos:
            if path.startswith(r["name"] + "/"):
                idx = self.index(r["name"])
                rel = path[len(r["name"]) + 1:]
                if rel in idx["files"]:
                    return idx, rel
        for idx in self.indexes():
            if path in idx["files"]:
                return idx, path
        for idx in self.indexes():
            hits = [f for f in idx["files"] if f.endswith("/" + path)]
            if len(hits) == 1:
                return idx, hits[0]
        raise SystemExit("File not found in the indexed repositories: %s" % path)

    def safe_out(self, path):
        ap = os.path.abspath(path)
        for r in self.repos:
            # the analysed copy and, when the analysis branch was exported, the working copy it came from
            for root in (r.get("path"), r.get("source_path")):
                if root and I._inside(ap, root):
                    raise SystemExit("Refusing to write inside an analysed repository (%s). Choose an output folder outside it." % ap)
        return ap


def _fmt(rows, cols):
    if not rows:
        return "(nothing found)"
    return "\n".join("  ".join(str(r.get(c, "")) for c in cols) for r in rows)


# --------------------------------------------------------------------------
# commands: each returns text
# --------------------------------------------------------------------------

def c_index(s, **_):
    out = []
    for idx in s.indexes():
        st = idx["stats"]
        out.append("%s: %d files, %d symbols, ~%d tokens, %d re-read (%.1fs)" % (idx["name"], st["files"], st["symbols"], st["tokens"], st.get("reread", 0), st.get("seconds", 0)))
    return "\n".join(out)


def c_overview(s, repo=None, **_):
    return "\n\n".join(M.overview(idx) for idx in s.indexes(repo))


def c_map(s, budget=1500, focus=(), repo=None, tests=False, docs=False, **_):
    focus = list(focus or [])
    idxs = s.indexes(repo)
    per = max(300, int(budget) // len(idxs))
    out = []
    for idx in idxs:
        ff = [f for f in focus if f in idx["files"] or any(k.endswith(f) for k in idx["files"])] if focus else []
        ff = [next((k for k in idx["files"] if k == f or k.endswith(f)), f) for f in ff]
        terms = [f for f in focus if f not in ff and "/" not in f and "." not in f]
        out.append(M.repo_map(idx, per, ff, terms, include_tests=tests, include_docs=docs))
    return "\n".join(out)


def c_tree(s, depth=4, repo=None, **_):
    return "\n\n".join(M.tree(idx, max_depth=int(depth)) for idx in s.indexes(repo))


def c_outline(s, path, **_):
    idx, rel = s.resolve_path(path)
    return M.file_outline(idx, rel)


def c_search(s, query, k=10, repo=None, tests=True, **_):
    out = []
    for idx in s.indexes(repo):
        data = s.search_data(idx)
        for h in SR.search(idx, data, query, int(k), tests=tests):
            out.append((h["score"], idx, h))
    out.sort(key=lambda x: -x[0])
    lines = []
    for sc, idx, h in out[: int(k)]:
        lines.append("%s%s:%d-%d  %s  (score %.2f; %s)" % (idx["_prefix"], h["path"], h["start"], h["end"], h["title"], sc, ", ".join(h["matched"])))
        for ln, txt in SR.snippet(idx, h, query, 4):
            lines.append("    %5d | %s" % (ln, txt[:180]))
    return "\n".join(lines) or "No matches for '%s'." % query


def c_def(s, name, repo=None, **_):
    rows = Q.definitions(s.indexes(repo), name)
    return "\n".join("%s/%s:%s-%s  %s%s%s" % (r["repo"], r["path"], r["line"], r["end"], "" if r["kind"] in (r["sig"] or "") else r["kind"] + ": ",
                                              r["sig"] or r["qual"], ("  -- " + r["doc"]) if r["doc"] else "")
                     for r in rows) or "No definition named %s." % name


def c_refs(s, name, repo=None, limit=60, **_):
    rows = Q.references(s.indexes(repo), name, int(limit))
    return "\n".join("%s/%s:%d%s  %s" % (r["repo"], r["path"], r["line"], " [test]" if r["test"] else "", r["text"]) for r in rows) or "No references to %s." % name


def c_callers(s, name, repo=None, **_):
    rows = Q.callers(s.indexes(repo), name)
    return "\n".join("%s/%s:%d  in %s%s" % (r["repo"], r["path"], r["line"], r["caller"], " [test]" if r["test"] else "") for r in rows) or "No callers of %s found." % name


def c_callees(s, name, repo=None, **_):
    rows = Q.callees(s.indexes(repo), name)
    return "\n".join("%s  line %d -> %s  (%s/%s:%d) %s" % (r["from"], r["line"], r["callee"], r["repo"], r["path"], r["def_line"], r["sig"]) for r in rows) or \
        "%s calls nothing defined in the repository (or was not found)." % name


def c_trace(s, src, dst, repo=None, **_):
    for idx in s.indexes(repo):
        path = Q.trace(idx, src, dst)
        if path:
            return "%s:\n" % idx["name"] + "\n".join("  %s -> %s  at %s" % (h["from"], h["to"], h["at"]) for h in path)
    return "No call path from %s to %s within 8 calls (calls through interfaces, events or other repositories are not followed)." % (src, dst)


def c_deps(s, path, **_):
    idx, rel = s.resolve_path(path)
    d = Q.deps(idx, rel)
    return "%s\nimports:\n%s\nimported by:\n%s\ntests:\n%s" % (rel, "\n".join("  " + x for x in d["imports"]) or "  -", "\n".join("  " + x for x in d["imported_by"]) or "  -",
                                                             "\n".join("  " + x for x in d["tests"]) or "  -")


def c_unused(s, repo=None, **_):
    out = []
    for idx in s.indexes(repo):
        rows = Q.unused(idx)
        if rows:
            out.append("%s (no reference found in this repository; may still be used by other repositories, frameworks or reflection):" % idx["name"])
            out += ["  %s:%d  %s %s" % (r["path"], r["line"], r["kind"], r["qual"]) for r in rows]
    return "\n".join(out) or "No unreferenced definitions found."


def c_impact(s, ref=None, staged=False, files=None, repo=None, as_json=False, **_):
    res = []
    for idx in s.indexes(repo):
        if files:
            ch = {}
            for f in (files if isinstance(files, list) else re.split(r"[,\s]+", files)):
                f = f.strip()
                if f.startswith(idx["name"] + "/"):
                    f = f[len(idx["name"]) + 1:]
                if f in idx["files"]:
                    ch[f] = [(1, 10 ** 6)]
        else:
            ch = Q.changed_files(idx["root"], ref, staged)
        if not ch:
            continue
        r = Q.impact(idx, ch, s.kb)
        r["repo"] = idx["name"]
        res.append(r)
    if as_json:
        return json.dumps(res, indent=2)
    if not res:
        return "No changes found%s." % ((" against " + ref) if ref else " in the working tree")
    out = []
    for r in res:
        out += ["Repository %s" % r["repo"], "Changed files: " + ", ".join(r["changed"])]
        if r["symbols"]:
            out.append("Definitions touched: " + ", ".join("%s (%s:%d)" % (x["qual"], x["path"], x["line"]) for x in r["symbols"][:30]))
        if r["dependents"]:
            out.append("Code that depends on them:")
            out += ["  %s  (%s)" % (d["path"], d["why"]) for d in r["dependents"][:40]]
        out.append("Tests to run: " + (", ".join(r["tests"]) or "none found - consider adding one"))
        if r["kb"]:
            out.append("Functional knowledge affected:")
            out += ["  [%s] %s (%s)" % (k["id"], k["name"], k["collection"]) for k in r["kb"][:40]]
        out.append("")
    return "\n".join(out)


def c_task(s, task, budget=8000, repo=None, **_):
    idxs = s.indexes(repo)
    if len(idxs) == 1:
        return Q.task_pack(idxs[0], s.search_data(idxs[0]), task, int(budget), s.kb)
    # several repositories: pick those where the task matches best, split the budget
    scored = []
    for idx in idxs:
        hits = SR.search(idx, s.search_data(idx), task, 5)
        scored.append((sum(h["score"] for h in hits), idx))
    scored.sort(key=lambda x: -x[0])
    top = [x for x in scored if x[0] > 0][:3] or scored[:1]
    tot = sum(x[0] for x in top) or 1.0
    parts = []
    if s.kb:
        parts.append(KP.ticket(s.kb, task, s.insights, 25))
    for sc, idx in top:
        parts.append(Q.task_pack(idx, s.search_data(idx), task, max(1500, int(int(budget) * sc / tot)), s.kb))
    return "\n\n---\n\n".join(parts)


def c_pack(s, out, style="markdown", mode="full", include=(), exclude=(), budget=None, split=None, line_numbers=False, no_comments=False,
           no_tests=False, no_docs=False, history=0, diff=None, focus=(), repo=None, **_):
    out = s.safe_out(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    res = P.pack(s.indexes(repo), out, style=style, mode=mode, include=list(include or []), exclude=list(exclude or []), budget=int(budget) if budget else None,
                 split=int(split) if split else None, line_numbers=line_numbers, comments=not no_comments, tests=not no_tests, docs=not no_docs,
                 history=int(history or 0), diff_ref=diff, focus_terms=list(focus or []))
    return "Packed %d files (~%d tokens of ~%d) into %s\nModes: %s\nRedacted values: %d; left out: %s" % (
        res["files"], res["tokens_pack"], res["tokens_source"], ", ".join(res["written"]), res["modes"], res["redactions"],
        ", ".join("%s (%s)" % x for x in res["skipped"]) or "none")


def c_agents_md(s, out=None, repo=None, **_):
    rep = None
    if s.ws:
        hs = [f for f in os.listdir(str(s.ws.p("report")))] if os.path.isdir(str(s.ws.p("report"))) else []
        rep = next((str(s.ws.p("report", f)) for f in hs if f.endswith(".html")), None)
    texts = []
    for idx in s.indexes(repo):
        t = AF.agents_md(idx, s.kb, s.insights, rep)
        d = AF.drift(idx)
        if d:
            t += "\n<!-- Existing instruction files in the repository mention things that no longer exist:\n%s\n-->\n" % "\n".join(
                "  %s:%d %s: %s" % (x["file"], x["line"], x["kind"], x["text"]) for x in d)
        if out:
            p = os.path.join(s.safe_out(out), idx["name"], "AGENTS.md")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(t)
            texts.append("wrote %s" % p)
        else:
            texts.append(t)
    return "\n".join(texts)


def c_drift(s, repo=None, **_):
    out = []
    for idx in s.indexes(repo):
        for x in AF.drift(idx):
            out.append("%s/%s:%d  %s: %s" % (idx["name"], x["file"], x["line"], x["kind"], x["text"]))
    return "\n".join(out) or "No stale paths or commands found in instruction files."


def c_memory_bank(s, out, **_):
    d = s.safe_out(out)
    os.makedirs(d, exist_ok=True)
    files = AF.memory_bank(s.kb, s.indexes(), s.insights)
    for name, text in files.items():
        with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    return "wrote %s" % ", ".join(os.path.join(d, n) for n in files)


def _need_kb(s):
    if not s.kb:
        raise SystemExit("This needs a knowledge-base workspace (--workspace) with kb/kb.json.")
    return s.kb


def c_ask(s, pack, arg="", **_):
    return KP.ask(_need_kb(s), pack, arg or "", s.insights)


def c_export(s, out, **_):
    files = KP.export(_need_kb(s), s.safe_out(out), s.insights)
    return "wrote %d files to %s" % (len(files), out)


def c_changed(s, as_json=False, **_):
    res = KP.changed(_need_kb(s), s.repos)
    if as_json:
        return json.dumps(res, indent=2)
    out = ["%s: %d files changed since %s (now %s)" % (k, v["changed_files"], v["built_from"], v["head"]) for k, v in res["repos"].items()]
    if res["stale"]:
        out += ["", "Knowledge that cites changed code (re-check or re-run the affected phases):"] + \
               ["  [%s] %s  (%s, %s/%s)" % (x["id"], x["name"], x["collection"], x["repo"], x["file"]) for x in res["stale"]]
    return "\n".join(out)


def c_tokens(s, paths=(), **_):
    out, tot = [], 0
    for p in paths or []:
        idx, rel = s.resolve_path(p)
        t = idx["files"][rel]["tokens"]
        tot += t
        out.append("%7d  %s" % (t, p))
    if not paths:
        for idx in s.indexes():
            out.append("%7d  %s (whole repository)" % (idx["stats"]["tokens"], idx["name"]))
            tot += idx["stats"]["tokens"]
    out.append("%7d  total (estimated)" % tot)
    return "\n".join(out)


COMMANDS = {
    "index": (c_index, "Build or refresh the code index of every repository."),
    "overview": (c_overview, "Languages, size, entry points, most depended-on files, cycles, markers."),
    "map": (c_map, "Ranked map of the most important definitions within a token budget; --focus files or words."),
    "tree": (c_tree, "Directory tree with file counts and token estimates."),
    "outline": (c_outline, "Definitions, imports, importers, tests and markers of one file."),
    "search": (c_search, "Keyword search over code and documents (identifier-aware)."),
    "def": (c_def, "Where a name is defined."),
    "refs": (c_refs, "Where a name is used."),
    "callers": (c_callers, "Functions that call a name."),
    "callees": (c_callees, "Functions a definition calls."),
    "trace": (c_trace, "Shortest call path between two functions."),
    "deps": (c_deps, "Imports, importers and tests of a file."),
    "unused": (c_unused, "Definitions nothing else references (candidates)."),
    "impact": (c_impact, "Blast radius of changes: touched definitions, dependents, tests, functional knowledge."),
    "task": (c_task, "Context pack for a task: relevant code, neighbours, tests, notes and knowledge."),
    "pack": (c_pack, "Pack repositories into one Markdown, XML or text file."),
    "agents-md": (c_agents_md, "Generate AGENTS.md instructions for each repository (to an output folder)."),
    "drift": (c_drift, "Stale paths and commands in existing instruction files."),
    "memory-bank": (c_memory_bank, "Write memory-bank files for long-running work."),
    "ask": (c_ask, "Knowledge-base packs: " + ", ".join(KP.PACKS)),
    "export": (c_export, "Export the knowledge base as Markdown, lookup.json and llms.txt."),
    "changed": (c_changed, "Knowledge that cites code changed since the knowledge base was built."),
    "tokens": (c_tokens, "Estimated tokens of files or repositories."),
}


def run(session, _command, **kw):
    fn = COMMANDS[_command][0]
    return fn(session, **kw)
