"""Map code locations to functions and read excerpts from the analysed snapshot.

Uses the code indexes written by `kbtool index` (workspace/ctx/<repo>/index.json).
When an index is missing, lookups degrade to "no enclosing symbol" rather than fail.
"""

import os
import re

from .common import read_json, redact_code


class CodeMap(object):
    def __init__(self, ws):
        self.ws = ws
        self.repos = {r["name"]: r for r in ws.repos()}
        self._idx = {}
        self._text = {}

    def index(self, repo):
        if repo not in self._idx:
            self._idx[repo] = read_json(self.ws.p("ctx", repo, "index.json"), {}) or {}
        return self._idx[repo]

    def symbols(self, repo, path):
        return ((self.index(repo).get("files") or {}).get(path) or {}).get("symbols") or []

    def enclosing(self, repo, path, line):
        """Innermost function/method (else class) whose line range contains line."""
        best = None
        for s in self.symbols(repo, path):
            lo, hi = s.get("line") or 0, s.get("end") or s.get("line") or 0
            if lo <= line <= hi:
                rank = 0 if s.get("kind") in ("function", "method") else 1
                cand = (rank, hi - lo, s)
                if best is None or cand[:2] < best[:2]:
                    best = cand
        if not best:
            return None
        s = best[2]
        return {"name": s.get("name"), "qual": s.get("qual") or s.get("name"), "kind": s.get("kind"), "line": s.get("line"),
                "end": s.get("end"), "sig": (s.get("sig") or "")[:200], "doc": (s.get("doc") or "")[:300]}

    def lines(self, repo, path):
        key = (repo, path)
        if key not in self._text:
            r = self.repos.get(repo)
            txt = None
            if r:
                fp = os.path.join(r["path"], path)
                if os.path.isfile(fp) and os.path.getsize(fp) < 2_000_000:
                    with open(fp, encoding="utf-8", errors="replace") as fh:
                        txt = fh.read().split("\n")
            self._text[key] = txt
        return self._text[key]

    def excerpt(self, repo, path, start, end, max_lines=60):
        ls = self.lines(repo, path)
        if not ls:
            return None
        start = max(1, int(start or 1))
        end = min(len(ls), int(end or start), start + max_lines - 1)
        return redact_code("\n".join(ls[start - 1:end]))

    def function_at(self, repo, path, line):
        """Qualified name of the function at a line. An annotation or decorator line above a method
        (an interface query method, a route decorator) resolves to the method declared just below it."""
        sym = self.enclosing(repo, path, line)
        if sym and sym.get("kind") in ("function", "method"):
            return sym["qual"]
        for s in self.symbols(repo, path):
            if s.get("kind") in ("function", "method") and 0 < (s.get("line") or 0) - line <= 3:
                return s.get("qual") or s.get("name")
        nxt = (self.lines(repo, path) or [])[line:line + 3]
        m = re.search(r"\b([a-z_]\w*)\s*\(", " ".join(x for x in nxt if not x.strip().startswith(("@", "#", "//"))))
        if m and m.group(1) not in ("if", "for", "while", "return", "new"):
            return ("%s.%s" % (sym["qual"], m.group(1))) if sym else m.group(1)
        return sym["qual"] if sym else None

    def calls_of(self, repo, path, qual):
        """Outgoing call names recorded by the index inside a symbol (best effort)."""
        f = (self.index(repo).get("files") or {}).get(path) or {}
        sym = next((s for s in f.get("symbols") or [] if s.get("qual") == qual), None)
        if not sym:
            return []
        out = []
        for c in f.get("calls") or []:
            # calls are [caller_qual, callee_name, line] in the index
            if isinstance(c, (list, tuple)) and len(c) >= 2 and c[0] == qual and c[1] not in out:
                out.append(c[1])
        return out[:40]
