"""Phase 2a - static fact extraction engine.

Runs language-specific rule families (see rules.py) over every text file of
every repository and writes candidate facts with exact file/line citations.
Facts are *candidates*: the code-mining swarm reads the cited code, confirms
or rejects them and adds the meaning. Two passes per repository:

  pass 1  collect string constants and flattened configuration so that
          annotations such as @KafkaListener(topics = Topics.ORDERS) or
          ${orders.base-url} can be resolved to literal values;
  pass 2  run the rule families file by file (in parallel processes).
"""

import bisect
import os
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor

from .common import (
    file_language, now_iso, read_json, read_jsonl, read_text, redact_code, short_hash, walk_repo, write_json, write_jsonl,
)
from .configmap import CONFIG_FILE_RE, ConfigResolver, flatten_config_file

# --------------------------------------------------------------------------
# Context passed to rule families
# --------------------------------------------------------------------------

COMMENT_PREFIX = {
    "java": ("//", "*", "/*"), "kotlin": ("//", "*", "/*"), "scala": ("//", "*", "/*"),
    "groovy": ("//", "*", "/*"), "csharp": ("//", "*", "/*", "///"), "javascript": ("//", "*", "/*"),
    "typescript": ("//", "*", "/*"), "go": ("//", "*", "/*"), "rust": ("//", "*", "/*"),
    "php": ("//", "#", "*", "/*"), "swift": ("//", "*", "/*"), "dart": ("//", "*", "/*"),
    "python": ("#",), "ruby": ("#",), "yaml": ("#",), "properties": ("#", "!"), "dotenv": ("#",),
    "shell": ("#",), "sql": ("--", "/*", "*"), "html": ("<!--",), "xml": ("<!--",), "jsp": ("<%--", "<!--"),
    "vue": ("//", "<!--", "*"), "terraform": ("#", "//"), "gherkin": ("#",), "cobol": ("*",),
}


class Ctx(object):
    def __init__(self, repo, rel, lang, text, consts, resolver, frameworks=()):
        self.repo = repo
        self.frameworks = set(frameworks or ())
        self.rel = rel
        self.lang = lang
        self.text = text
        self.consts = consts or {}
        self.resolver = resolver
        self.facts = []
        self._nl = [m.start() for m in re.finditer("\n", text)]
        self._lines = None
        self.local_consts = {}
        for m in re.finditer(
            r"(?:static\s+final|final\s+static|const|static\s+readonly|readonly|const\s+val|val)\s+"
            r"(?:String\s+|string\s+|str\s+)?([A-Za-z_]\w*)\s*(?::\s*\w+\s*)?=\s*[\"'`]([^\"'`\n]*)[\"'`]",
            text,
        ):
            self.local_consts[m.group(1)] = m.group(2)
        if lang == "python":
            for m in re.finditer(r"(?m)^([A-Z][A-Z0-9_]+)\s*=\s*['\"]([^'\"\n]*)['\"]", text):
                self.local_consts[m.group(1)] = m.group(2)
            # NAME = os.environ["VAR"] / os.environ.get("VAR") / os.getenv("VAR") -> ${VAR}, so the value can be
            # resolved through configuration or deployment wiring (Terraform environment blocks) later on.
            for m in re.finditer(r"(?m)^[ \t]*([A-Za-z_][A-Za-z0-9_]*)\s*(?::\s*\w+\s*)?=\s*os\.(?:environ\s*\[\s*|environ\.get\s*\(\s*|getenv\s*\(\s*)['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", text):
                self.local_consts.setdefault(m.group(1), "${%s}" % m.group(2))
        # Spring / Micronaut field injection: @Value("${key}") String name -> resolve through config
        for m in re.finditer(r"@Value\s*\(\s*\"(\$\{[^}]+\})\"\s*\)\s*(?:private|protected|public)?\s*(?:final\s+)?[\w<>]+\s+(\w+)", text):
            self.local_consts[m.group(2)] = m.group(1)

    # -- positions ---------------------------------------------------------
    def line_of(self, off):
        return bisect.bisect_left(self._nl, off) + 1

    def lines(self):
        if self._lines is None:
            self._lines = self.text.split("\n")
        return self._lines

    def line_text(self, n):
        ls = self.lines()
        return ls[n - 1] if 0 < n <= len(ls) else ""

    def is_commented(self, off):
        prefixes = COMMENT_PREFIX.get(self.lang)
        if not prefixes:
            return False
        s = self.line_text(self.line_of(off)).lstrip()
        if s.startswith("*") and self.lang in ("python", "ruby", "yaml"):
            return False
        # within a /* ... */ block?
        if self.lang not in ("python", "ruby", "yaml", "properties", "dotenv", "shell", "gherkin"):
            last_open = self.text.rfind("/*", 0, off)
            if last_open != -1 and self.text.rfind("*/", 0, off) < last_open:
                return True
        return s.startswith(prefixes)

    # -- emission ----------------------------------------------------------
    def emit(self, category, off, data, end=None, rule="", allow_commented=False):
        if not allow_commented and self.is_commented(off):
            return None
        line = self.line_of(off)
        end_line = self.line_of(end) if end is not None else line
        if end_line < line:
            end_line = line
        clean = {k: v for k, v in data.items() if v not in (None, "", [], {})}
        fid = "F-" + short_hash("%s|%s|%d|%s|%s" % (self.repo, self.rel, line, category, sorted(clean.items())), 10)
        fact = {
            "id": fid, "repo": self.repo, "path": self.rel, "line": line, "end_line": end_line, "lang": self.lang,
            "category": category, "rule": rule, "data": clean,
            "snippet": redact_code(self.line_text(line).strip())[:240],
        }
        self.facts.append(fact)
        return fact

    # -- value resolution --------------------------------------------------
    def const(self, ident):
        name = ident.split(".")[-1].strip()
        if name in self.local_consts:
            return self.local_consts[name]
        vals = self.consts.get(name)
        if vals and len(set(vals)) == 1:
            return vals[0]
        return None

    def resolve(self, expr):
        """Resolve a string expression: literal, constant, concatenation,
        template literal or ${config} placeholder. Unknown parts become {}.
        Returns (value, meta) where meta lists unresolved identifiers/keys."""
        meta = {"unresolved": []}
        if expr is None:
            return None, meta
        e = expr.strip()
        if not e:
            return None, meta
        parts = _split_concat(e)
        out = []
        for p in parts:
            p = p.strip()
            if not p:
                continue
            lit = _literal(p)
            if lit is not None:
                out.append(lit)
                continue
            if re.fullmatch(r"[A-Za-z_][\w.]*", p):
                c = self.const(p)
                if c is not None:
                    out.append(c)
                else:
                    meta["unresolved"].append(p)
                    out.append("{}")
                continue
            m = re.fullmatch(r"(?:process\.env\.|os\.environ\[['\"]|os\.getenv\(\s*['\"]|System\.getenv\(\s*\")(\w+).*", p)
            if m:
                out.append("${%s}" % m.group(1))
                continue
            meta["unresolved"].append(p[:60])
            out.append("{}")
        value = "".join(out)
        value = re.sub(r"\$\{([^}]*)\}", lambda m: "${%s}" % m.group(1) if ":" not in m.group(1) else "${%s}" % m.group(1), value)
        if self.resolver and "${" in value:
            value2, unresolved = self.resolver.resolve_placeholders(value)
            meta["placeholders"] = re.findall(r"\$\{([^}:]+)", value)
            meta["unresolved"].extend(unresolved)
            value = value2
        return value, meta


def _split_concat(expr):
    """Split 'a + "b" + c' on top-level + signs (outside quotes/parens).
    Template literals `x${y}z` are converted into concatenations."""
    e = expr
    if e.startswith("`") and e.endswith("`") and "${" in e:
        inner = e[1:-1]
        pieces = []
        last = 0
        for m in re.finditer(r"\$\{([^}]*)\}", inner):
            if m.start() > last:
                pieces.append('"%s"' % inner[last:m.start()])
            pieces.append(m.group(1))
            last = m.end()
        if last < len(inner):
            pieces.append('"%s"' % inner[last:])
        return pieces
    if (e.startswith(("f\"", "f'")) and "{" in e):
        inner = e[2:-1]
        pieces = []
        last = 0
        for m in re.finditer(r"\{([^}]*)\}", inner):
            if m.start() > last:
                pieces.append('"%s"' % inner[last:m.start()])
            pieces.append(m.group(1))
            last = m.end()
        if last < len(inner):
            pieces.append('"%s"' % inner[last:])
        return pieces
    if e.startswith("$\"") and "{" in e:  # C# interpolation
        inner = e[2:-1]
        pieces = []
        last = 0
        for m in re.finditer(r"\{([^}]*)\}", inner):
            if m.start() > last:
                pieces.append('"%s"' % inner[last:m.start()])
            pieces.append(m.group(1))
            last = m.end()
        if last < len(inner):
            pieces.append('"%s"' % inner[last:])
        return pieces
    parts, depth, cur, q = [], 0, "", None
    for ch in e:
        if q:
            cur += ch
            if ch == q:
                q = None
            continue
        if ch in "\"'`":
            q = ch
            cur += ch
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "+" and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        cur += ch
    parts.append(cur)
    return parts


def _literal(p):
    p = p.strip()
    m = re.fullmatch(r"[rRbBuU]?([\"'`])(.*)\1", p, re.S)
    if m:
        return m.group(2)
    m = re.fullmatch(r"@\"(.*)\"", p, re.S)
    if m:
        return m.group(1)
    return None


# --------------------------------------------------------------------------
# Worker
# --------------------------------------------------------------------------

_G = {}


def _init_worker(repo, consts, config_entries, frameworks=()):
    _G["repo"] = repo
    _G["frameworks"] = list(frameworks or ())
    _G["consts"] = consts
    _G["resolver"] = ConfigResolver(config_entries)


def _scan_one(args):
    from . import rules  # imported in the worker
    rel, ap = args
    lang = file_language(rel)
    text = read_text(ap)
    if not text:
        return []
    ctx = Ctx(_G["repo"], rel, lang, text, _G["consts"], _G["resolver"], _G.get("frameworks"))
    try:
        rules.run_all(ctx)
    except Exception as exc:  # a rule bug must not stop the census of a huge estate
        ctx.facts.append({
            "id": "F-" + short_hash(rel + str(exc), 10), "repo": ctx.repo, "path": rel, "line": 1, "end_line": 1,
            "lang": lang, "category": "scan_error", "rule": "engine", "data": {"error": str(exc)[:300]}, "snippet": "",
        })
    return ctx.facts


# --------------------------------------------------------------------------
# Pass 1
# --------------------------------------------------------------------------

CONST_RES = [
    re.compile(r"(?:static\s+final|final\s+static)\s+String\s+([A-Za-z_]\w*)\s*=\s*\"([^\"\n]*)\""),
    re.compile(r"const\s+val\s+([A-Za-z_]\w*)\s*(?::\s*String)?\s*=\s*\"([^\"\n]*)\""),
    re.compile(r"(?:public\s+|internal\s+|private\s+)?const\s+string\s+([A-Za-z_]\w*)\s*=\s*\"([^\"\n]*)\""),
    re.compile(r"static\s+readonly\s+string\s+([A-Za-z_]\w*)\s*=\s*\"([^\"\n]*)\""),
    re.compile(r"(?:export\s+)?const\s+([A-Z][A-Z0-9_]+)\s*(?::\s*string)?\s*=\s*['\"`]([^'\"`\n]*)['\"`]"),
    re.compile(r"(?m)^([A-Z][A-Z0-9_]+)\s*=\s*['\"]([^'\"\n]*)['\"]"),
    re.compile(r"(?m)^\s*([A-Za-z]\w*)\s+(?:string\s+)?=\s*\"([^\"\n]*)\"\s*$"),
    re.compile(r"(?m)^\s*([A-Z][A-Z0-9_]+)\s*\(\s*\"([^\"\n]*)\"\s*\)\s*[,;]"),  # enum CONST("value")
    re.compile(r"(?m)^\s*([A-Z][A-Z0-9_]+)\s*:\s*['\"]([^'\"\n]*)['\"]\s*,?\s*$"),  # TS object map
]


def collect_context(repo_name, files):
    consts = defaultdict(list)
    config_entries = defaultdict(list)
    config_files = []
    for rel, ap in files:
        lang = file_language(rel)
        if lang in ("java", "kotlin", "scala", "groovy", "csharp", "typescript", "javascript", "python", "go"):
            text = read_text(ap, 600_000)
            for rx in CONST_RES:
                for m in rx.finditer(text):
                    if len(consts[m.group(1)]) < 6 and m.group(2) not in consts[m.group(1)]:
                        consts[m.group(1)].append(m.group(2))
        if CONFIG_FILE_RE.search(rel) and lang in ("yaml", "properties", "json", "dotenv", "python", "typescript", "config", "xml"):
            text = read_text(ap, 600_000)
            flat = flatten_config_file(rel, text)
            if flat:
                config_files.append(rel)
            for k, v in flat.items():
                if len(config_entries[k]) < 8:
                    config_entries[k].append((v, rel))
    # Prefer default profile files first.
    for k, vals in config_entries.items():
        vals.sort(key=lambda vf: (0 if re.search(r"(^|/)(application|bootstrap|appsettings)\.(ya?ml|properties|json)$", vf[1]) else 1, vf[1]))
    return dict(consts), dict(config_entries), config_files


# --------------------------------------------------------------------------
# Post-processing (cross-file within a repo)
# --------------------------------------------------------------------------


def _post_process(repo_name, facts):
    from .common import join_paths, norm_path
    by_file = defaultdict(list)
    for f in facts:
        by_file[f["path"]].append(f)
    # Router mounts: app.use('/api/orders', ordersRouter) where ordersRouter was imported from './routes/orders'
    mounts = [f for f in facts if f["category"] == "route_mount" and f["data"].get("module")]
    for mt in mounts:
        base_dir = os.path.dirname(mt["path"])
        target = os.path.normpath(os.path.join(base_dir, mt["data"]["module"])).replace(os.sep, "/")
        for cand in by_file:
            stem = re.sub(r"\.(js|ts|mjs|cjs|jsx|tsx|py)$", "", cand)
            if stem == target or stem == target + "/index" or stem.replace("/", ".") == mt["data"]["module"].lstrip("."):
                for ep in by_file[cand]:
                    if ep["category"] == "endpoint" and not ep["data"].get("mounted"):
                        ep["data"]["path"] = join_paths(mt["data"].get("prefix", ""), ep["data"].get("path", ""))
                        ep["data"]["mounted"] = mt["data"].get("prefix", "")
                        ep["data"]["mount_ref"] = "%s:%d" % (mt["path"], mt["line"])
    for f in facts:
        if f["category"] in ("endpoint", "http_client", "contract_op", "gateway_route", "ui_route") and f["data"].get("path"):
            f["data"]["norm_path"] = norm_path(f["data"]["path"])
    return facts


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------


def scan_repo(ws, repo, jobs=None):
    cfg = ws.config()
    files_path = ws.p("census", "files", repo["name"] + ".jsonl")
    files = []
    if files_path.exists():
        for row in read_jsonl(files_path):
            files.append((row["path"], os.path.join(repo["path"], row["path"])))
    else:
        for rel, ap, size, reason in walk_repo(repo["path"], exclude_globs=cfg.get("exclude_globs", []),
                                                max_bytes=int(cfg.get("max_file_bytes", 2_000_000))):
            if not reason:
                files.append((rel, ap))
    consts, config_entries, config_files = collect_context(repo["name"], files)
    write_json(ws.p("scan", "context", repo["name"] + ".json"), {
        "constants": {k: v for k, v in list(consts.items())[:20000]},
        "config": {k: v for k, v in list(config_entries.items())[:40000]},
        "config_files": config_files,
    }, indent=1)
    facts = []
    from .common import read_json
    frameworks = (read_json(ws.p("census", "repos", repo["name"] + ".json"), {}) or {}).get("frameworks", [])
    jobs = jobs or max(1, min(8, (os.cpu_count() or 2)))
    if jobs == 1 or len(files) < 40:
        _init_worker(repo["name"], consts, config_entries, frameworks)
        for item in files:
            facts.extend(_scan_one(item))
    else:
        with ProcessPoolExecutor(max_workers=jobs, initializer=_init_worker,
                                 initargs=(repo["name"], consts, config_entries, frameworks)) as ex:
            for res in ex.map(_scan_one, files, chunksize=32):
                facts.extend(res)
    facts = _post_process(repo["name"], facts)
    # de-duplicate identical facts
    seen = set()
    uniq = []
    for f in facts:
        if f["id"] in seen:
            continue
        seen.add(f["id"])
        uniq.append(f)
    write_jsonl(ws.p("scan", "facts", repo["name"] + ".jsonl"), uniq)
    counts = Counter(f["category"] for f in uniq)
    return {"repo": repo["name"], "files": len(files), "facts": len(uniq), "by_category": dict(counts)}


def run_scan(ws, only=None, jobs=None):
    results = []
    for repo in ws.repos():
        if only and repo["name"] not in only:
            continue
        if not os.path.isdir(repo["path"]):
            continue
        r = scan_repo(ws, repo, jobs=jobs)
        results.append(r)
        top = ", ".join("%s=%d" % kv for kv in sorted(r["by_category"].items(), key=lambda kv: -kv[1])[:8])
        print("scan: %-32s files=%-6d facts=%-6d %s" % (repo["name"], r["files"], r["facts"], top))
    prev = (ws.state().get("scan_summary") or {})
    for r in results:
        prev[r["repo"]] = r
    st = ws.state()
    st["scan_summary"] = prev
    ws.save_state(st)
    write_json(ws.p("scan", "summary.json"), {"generated_at": now_iso(), "repos": prev})
    ws.mark_phase("scan", "done", repos=len(prev))
    return results


def load_facts(ws, repo=None, categories=None, stitched=True):
    """Scanned facts. With `stitched`, values resolved during stitching (resources named through
    Terraform wiring) are applied and facts derived from infrastructure are included."""
    out = []
    names = [repo] if repo else [r["name"] for r in ws.repos()]
    overlay = (read_json(ws.p("stitch", "resolutions.json"), {}) or {}) if stitched else {}
    for n in names:
        for f in read_jsonl(ws.p("scan", "facts", n + ".jsonl")):
            if categories and f["category"] not in categories:
                continue
            o = overlay.get(f["id"])
            if o:
                f["data"].update(o.get("data") or {})
            out.append(f)
    if stitched:
        for f in read_jsonl(ws.p("stitch", "derived_facts.jsonl")):
            if (repo and f["repo"] != repo) or (categories and f["category"] not in categories):
                continue
            out.append(f)
    return out
