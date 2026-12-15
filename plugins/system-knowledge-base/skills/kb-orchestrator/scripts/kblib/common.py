"""Shared primitives: workspace layout, JSON I/O, identifiers, path
normalisation, secret redaction, file walking and git helpers."""

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# --------------------------------------------------------------------------
# Evidence / status vocabulary
# --------------------------------------------------------------------------

STATUSES = ["CONFIRMED", "CORROBORATED", "INFERRED", "DOC_ONLY", "CONFLICT", "UNRESOLVED"]
STATUS_LABEL = {
    "CONFIRMED": "Confirmed in code",
    "CORROBORATED": "Code + documents agree",
    "INFERRED": "Inferred from code",
    "DOC_ONLY": "Documents only - not found in code",
    "CONFLICT": "Documents and code disagree",
    "UNRESOLVED": "Cannot be determined statically",
}
VERIFICATION_LEVELS = ["scan", "agent", "verified"]

# Collections held in kb.json and the id prefix used for each one.
COLLECTIONS = {
    "systems": "SYS",
    "components": "CMP",
    "capabilities": "CAP",
    "processes": "PRC",
    "screens": "SCR",
    "apis": "API",
    "integrations": "INT",
    "channels": "CH",
    "entities": "ENT",
    "state_machines": "SM",
    "rules": "BR",
    "jobs": "JOB",
    "roles": "ROLE",
    "reports": "RPT",
    "configs": "CFG",
    "glossary": "TERM",
    "documents": "DOC",
    "doc_claims": "CLM",
    "jira": "JIRA",
    "questions": "Q",
    "anomalies": "ANM",
    "resources": "RES",
    "contexts": "CTX",
    "findings": "FND",
    "decisions": "ADR",
}

SYSTEM_ROLES = ["core", "adjacent", "upstream", "downstream", "shared-library", "infrastructure", "external", "unknown"]

# --------------------------------------------------------------------------
# Time / JSON helpers
# --------------------------------------------------------------------------


def now_iso():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def read_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    with p.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, data, indent=2):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=indent, ensure_ascii=False, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, p)


def read_jsonl(path):
    p = Path(path)
    if not p.exists():
        return []
    out = []
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    return out


def write_jsonl(path, rows):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def eprint(*a):
    print(*a, file=sys.stderr)


# --------------------------------------------------------------------------
# Identifiers
# --------------------------------------------------------------------------

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(text, max_len=48):
    s = _SLUG_RE.sub("-", str(text).lower()).strip("-")
    if not s:
        s = "x"
    if len(s) > max_len:
        h = hashlib.sha1(str(text).encode("utf-8")).hexdigest()[:6]
        s = s[: max_len - 7].rstrip("-") + "-" + h
    return s


def short_hash(text, n=8):
    return hashlib.sha1(str(text).encode("utf-8")).hexdigest()[:n]


def canonical_key(collection, key):
    """Normalise a natural key so that agents and scripts that spell it
    slightly differently still land on the same entity."""
    k = re.sub(r"\s+", " ", str(key or "").strip())
    if collection == "apis":
        # "<system> <METHOD> <path>"
        parts = k.split(" ", 2)
        if len(parts) == 3:
            return "%s %s %s" % (parts[0].lower(), parts[1].upper(), norm_path(parts[2]))
        return k.lower()
    if collection == "screens":
        parts = k.split(" ", 1)
        if len(parts) == 2 and parts[1].startswith("/"):
            return "%s %s" % (parts[0].lower(), norm_path(parts[1]))
        return k.lower()
    if collection == "channels":
        return k.lower()
    if collection in ("roles",):
        return k.upper()
    if collection in ("questions", "anomalies", "doc_claims", "documents", "jira"):
        return k
    return k.lower()


def make_id(collection, key):
    prefix = COLLECTIONS.get(collection, collection[:3].upper())
    ck = canonical_key(collection, key)
    if collection in ("questions", "anomalies", "doc_claims", "documents", "jira") and re.match(r"^[A-Z]+-[\w\-]+$", ck):
        return ck
    # an analyst may already have written the prefix ("CAP-order-management")
    if ck.lower().startswith(prefix.lower() + "-") and len(ck) > len(prefix) + 1:
        ck = ck[len(prefix) + 1:]
    # keep path parameters visible so /orders and /orders/{id} stay distinct
    ck = ck.replace("{*}", " all ").replace("{}", " param ")
    return "%s-%s" % (prefix, slugify(ck, 56))


# --------------------------------------------------------------------------
# URL / route normalisation
# --------------------------------------------------------------------------

_PARAM_PATTERNS = [
    (re.compile(r"\(\?P<[^>]+>[^)]*\)"), "{}"),        # django named regex group
    (re.compile(r"\([^)]*\)"), "{}"),                  # anonymous regex group
    (re.compile(r"\$\{[^}]*\}"), "{}"),                # ${expr}
    (re.compile(r"\{\{[^}]*\}\}"), "{}"),              # {{expr}}
    (re.compile(r"#\{[^}]*\}"), "{}"),                 # ruby #{expr}
    (re.compile(r"\{\*[^}]*\}"), "{*}"),               # {*rest}
    (re.compile(r"\{[^}/]*\}"), "{}"),                 # {name} / {name:regex}
    (re.compile(r"<[^>/]*>"), "{}"),                   # <id> / <int:id>
    (re.compile(r"\[\.\.\.[^\]]*\]"), "{*}"),          # [...slug]
    (re.compile(r"\[[^\]/]*\]"), "{}"),                # [id]
]


def norm_path(path):
    """Normalise an HTTP route or URL to a comparable template.

    '/orders/{id}', '/orders/:id', '/orders/<int:id>' and
    'https://host/orders/${id}?x=1' all become '/orders/{}'."""
    if path is None:
        return ""
    p = str(path).strip().strip("'\"`")
    m = re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://[^/]*(.*)$", p)
    if m:
        p = m.group(1)
    elif p.startswith("lb://"):
        p = "/"
    p = p.split("?", 1)[0].split("#", 1)[0]
    p = p.lstrip("^").rstrip("$")
    for rx, rep in _PARAM_PATTERNS:
        p = rx.sub(rep, p)
    p = re.sub(r"/:[A-Za-z_][\w]*\??", "/{}", p)
    p = re.sub(r"/\*\*?$", "/{*}", p)
    p = re.sub(r"/\*(\w+)$", "/{*}", p)
    p = p.replace("\\", "")
    p = re.sub(r"/{2,}", "/", p)
    if not p.startswith("/") and not p.startswith("{"):
        p = "/" + p
    if len(p) > 1:
        p = p.rstrip("/")
    return p or "/"


def join_paths(*parts):
    segs = []
    for part in parts:
        if not part:
            continue
        s = str(part).strip()
        if not s:
            continue
        segs.append(s.strip("/"))
    joined = "/" + "/".join(x for x in segs if x)
    return norm_path(joined)


def path_segments(p):
    return [s for s in norm_path(p).split("/") if s]


def route_match_score(call_path, route_path):
    """Score how well an outbound call path matches an inbound route.

    Returns (score, kind) where kind is 'exact', 'suffix' or None.
    Parameters ({}) match any single segment; {*} matches the remainder."""
    a = path_segments(call_path)
    b = path_segments(route_path)
    if not a or not b:
        return (0, None)

    def seg_eq(x, y):
        return x == y or x == "{}" or y == "{}"

    def match(xs, ys):
        i = 0
        while i < len(xs) and i < len(ys):
            if xs[i] == "{*}" or ys[i] == "{*}":
                return True
            if not seg_eq(xs[i], ys[i]):
                return False
            i += 1
        return len(xs) == len(ys)

    literals = [s for s in a if s not in ("{}", "{*}")]
    if match(a, b):
        return (100 if literals else 40, "exact")
    # Allow gateway / base-url prefixes on either side.
    for longer, shorter in ((a, b), (b, a)):
        if len(longer) > len(shorter):
            tail = longer[len(longer) - len(shorter):]
            if match(tail, shorter):
                lit = [s for s in shorter if s not in ("{}", "{*}")]
                if len(lit) >= 2:
                    return (70, "suffix")
                if len(lit) == 1:
                    return (45, "suffix")
    return (0, None)


# --------------------------------------------------------------------------
# Secret handling
# --------------------------------------------------------------------------

SECRET_KEY_RE = re.compile(
    r"(?i)(passw(or)?d|pwd|secret|token|api[_\-.]?key|private[_\-.]?key|credential|client[_\-.]?secret|"
    r"access[_\-.]?key|auth[_\-.]?key|signing[_\-.]?key|encryption[_\-.]?key|connection[_\-.]?string|sas[_\-.]?key)"
)
SECRET_VALUE_RES = [
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"),
    re.compile(r"(?i)\b(ghp|gho|ghs|glpat|xox[abps])[-_][A-Za-z0-9_\-]{10,}"),
    re.compile(r"(?i)\bsk_(live|test)_[A-Za-z0-9]{10,}"),
]
CRED_URL_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://)([^:/@\s]+):([^@/\s]+)@")
REDACTED = "<redacted>"


def looks_like_secret_value(value):
    v = str(value)
    for rx in SECRET_VALUE_RES:
        if rx.search(v):
            return True
    if re.fullmatch(r"[A-Za-z0-9+/=_\-]{32,}", v) and re.search(r"\d", v) and re.search(r"[A-Za-z]", v):
        return True
    return False


def redact_value(key, value):
    if value is None:
        return None
    v = str(value)
    if CRED_URL_RE.search(v):
        v = CRED_URL_RE.sub(lambda m: m.group(1) + m.group(2) + ":" + REDACTED + "@", v)
    if key and SECRET_KEY_RE.search(str(key)):
        if re.fullmatch(r"\$\{[^}]+\}|%\([^)]+\)s|\{\{[^}]+\}\}|<[^>]+>", v.strip()):
            return v  # placeholder reference, not a value
        return REDACTED if v.strip() else v
    if looks_like_secret_value(v):
        return REDACTED
    return v


def redact_text(text):
    t = CRED_URL_RE.sub(lambda m: m.group(1) + m.group(2) + ":" + REDACTED + "@", text)
    for rx in SECRET_VALUE_RES:
        t = rx.sub(REDACTED, t)
    return t


# `password: abc`, `"apiKey": "abc"`, `DB_PASSWORD=abc`, `token => 'abc'` - literal values assigned to
# secret-looking names in code and configuration (not used for prose, where "Password: must be ..." is text)
_KV_SECRET_RE = re.compile(
    r"(?i)([\w.\-]*(?:passw(?:or)?d|pwd|secret|token|api[_\-.]?key|private[_\-.]?key|credentials?|access[_\-.]?key|"
    r"auth[_\-.]?key|signing[_\-.]?key|encryption[_\-.]?key|connection[_\-.]?string|sas[_\-.]?key)[\w.\-]*[\"']?\s*"
    r"(?::=|=>|:(?!:)|=(?!=))\s*)([\"'])?([^\s\"'<>,;]+)"
)
_PLACEHOLDER_RE = re.compile(r"^(\$\{|\$\(|\{\{|%\(|\$[A-Z_]|<|process\.env|os\.environ|System\.getenv|env\(|ENV\[|getenv|config\.|settings\.|self\.|this\.|null$|None$|nil$|true$|false$|\*+$)")


def redact_code(text):
    """redact_text plus literal values assigned to secret-looking keys; for code and configuration lines."""
    t = redact_text(text)

    def _sub(m):
        quote, value = m.group(2) or "", m.group(3)
        if not quote and ("(" in value or _PLACEHOLDER_RE.match(value)):
            return m.group(0)
        if quote and _PLACEHOLDER_RE.match(value) and not value.startswith(("null", "None", "true", "false")):
            return m.group(0)
        return m.group(1) + quote + REDACTED
    return _KV_SECRET_RE.sub(_sub, t)


# --------------------------------------------------------------------------
# File system walking
# --------------------------------------------------------------------------

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "bower_components", "jspm_packages", "target", "build", "dist",
    "out", "bin", "obj", ".gradle", ".idea", ".vscode", "__pycache__", ".venv", "venv", "env", ".tox",
    ".mypy_cache", ".pytest_cache", "coverage", ".nyc_output", ".next", ".nuxt", ".angular", ".cache",
    ".parcel-cache", ".terraform", "site-packages", "Pods", "DerivedData", ".dart_tool", ".pub-cache",
    ".serverless", ".aws-sam", "tmp", ".tmp", "logs", "vendor", ".bundle", ".sass-cache", "storybook-static",
}
SKIP_FILE_RES = [
    re.compile(r".*\.min\.(js|css)$"), re.compile(r".*\.map$"), re.compile(r".*\.(lock)$"),
    re.compile(r"^(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|Gemfile\.lock|composer\.lock|go\.sum|Cargo\.lock|packages\.lock\.json)$"),
]
BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svgz", ".webp", ".tif", ".tiff", ".psd", ".ai",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".zip", ".gz", ".tgz",
    ".bz2", ".xz", ".7z", ".rar", ".jar", ".war", ".ear", ".class", ".dll", ".exe", ".so", ".dylib", ".a",
    ".o", ".obj", ".pyc", ".pyo", ".whl", ".egg", ".mp3", ".mp4", ".mov", ".avi", ".wav", ".ogg", ".flac",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".db", ".sqlite", ".sqlite3", ".mdb", ".bin", ".dat",
    ".keystore", ".jks", ".p12", ".pfx", ".der", ".crt", ".cer", ".pem", ".key", ".iso", ".img", ".dmg",
}

LANG_BY_EXT = {
    ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".scala": "scala", ".groovy": "groovy",
    ".py": "python", ".rb": "ruby", ".php": "php", ".go": "go", ".rs": "rust", ".cs": "csharp",
    ".vb": "vbnet", ".fs": "fsharp", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".ts": "typescript", ".tsx": "typescript", ".vue": "vue", ".svelte": "svelte",
    ".swift": "swift", ".m": "objc", ".dart": "dart", ".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp",
    ".hpp": "cpp", ".sql": "sql", ".pls": "sql", ".pks": "sql", ".pkb": "sql", ".prc": "sql",
    ".html": "html", ".htm": "html", ".jsp": "jsp", ".jspx": "jsp", ".jsf": "jsf", ".xhtml": "jsf",
    ".cshtml": "razor", ".razor": "razor", ".aspx": "aspx", ".ascx": "aspx", ".erb": "erb",
    ".hbs": "template", ".handlebars": "template", ".mustache": "template", ".ftl": "template",
    ".vm": "template", ".njk": "template", ".jinja": "template", ".jinja2": "template", ".j2": "template",
    ".twig": "template", ".pug": "template", ".ejs": "template", ".liquid": "template",
    ".css": "css", ".scss": "css", ".sass": "css", ".less": "css",
    ".xml": "xml", ".xsd": "xml", ".wsdl": "wsdl", ".json": "json", ".yml": "yaml", ".yaml": "yaml",
    ".properties": "properties", ".conf": "config", ".cfg": "config", ".ini": "config", ".toml": "toml",
    ".env": "dotenv", ".proto": "proto", ".graphql": "graphql", ".gql": "graphql", ".avsc": "avro",
    ".feature": "gherkin", ".md": "markdown", ".rst": "rst", ".txt": "text", ".adoc": "asciidoc",
    ".sh": "shell", ".bash": "shell", ".ps1": "powershell", ".bat": "batch", ".cmd": "batch",
    ".tf": "terraform", ".hcl": "terraform", ".tfvars": "terraform", ".gradle": "gradle", ".cbl": "cobol", ".cob": "cobol",
    ".cpy": "cobol", ".jcl": "jcl", ".rpg": "rpg", ".abap": "abap", ".pl": "perl", ".pm": "perl",
    ".r": "r", ".lua": "lua", ".ex": "elixir", ".exs": "elixir", ".erl": "erlang", ".clj": "clojure",
    ".resx": "resx", ".po": "gettext", ".jrxml": "jasper", ".rdl": "rdl", ".bpmn": "bpmn", ".dmn": "dmn",
    ".drl": "drools", ".csv": "csv", ".ipynb": "notebook",
}
SPECIAL_FILES = {
    "Dockerfile": "docker", "Jenkinsfile": "ci", "Makefile": "make", "Procfile": "config",
    "Gemfile": "ruby", "Rakefile": "ruby", "CODEOWNERS": "codeowners", "Vagrantfile": "ruby",
}
SOURCE_LANGS = {
    "java", "kotlin", "scala", "groovy", "python", "ruby", "php", "go", "rust", "csharp", "vbnet", "fsharp",
    "javascript", "typescript", "vue", "svelte", "swift", "objc", "dart", "c", "cpp", "sql", "jsp", "jsf",
    "razor", "aspx", "erb", "html", "template", "cobol", "jcl", "rpg", "abap", "perl", "r", "lua", "elixir",
    "erlang", "clojure", "shell", "powershell", "drools",
}


def file_language(path):
    name = os.path.basename(path)
    if name in SPECIAL_FILES:
        return SPECIAL_FILES[name]
    if name.startswith("Dockerfile"):
        return "docker"
    if name.startswith(".env"):
        return "dotenv"
    ext = os.path.splitext(name)[1].lower()
    return LANG_BY_EXT.get(ext, "other")


def is_probably_binary(path, sample=4096):
    ext = os.path.splitext(path)[1].lower()
    if ext in BINARY_EXT:
        return True
    try:
        with open(path, "rb") as fh:
            chunk = fh.read(sample)
        return b"\x00" in chunk
    except OSError:
        return True


def walk_repo(root, extra_skip_dirs=(), exclude_globs=(), max_bytes=2_000_000):
    """Yield (relpath, abspath, size, skipped_reason) for files under root."""
    root = os.path.abspath(root)
    skip = SKIP_DIRS | set(extra_skip_dirs or ())
    ex_res = [re.compile(_glob_to_re(g)) for g in (exclude_globs or ())]
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in skip and not os.path.islink(os.path.join(dirpath, d))
            and not any(rx.match((rel_dir + "/" + d).lstrip("/") + "/") for rx in ex_res)
        )
        for fn in sorted(filenames):
            ap = os.path.join(dirpath, fn)
            rp = (rel_dir + "/" + fn).lstrip("/")
            if os.path.islink(ap):
                continue
            if any(rx.match(fn) for rx in SKIP_FILE_RES):
                yield rp, ap, 0, "generated-or-lock"
                continue
            if any(rx.match(rp) for rx in ex_res):
                yield rp, ap, 0, "excluded-by-config"
                continue
            try:
                size = os.path.getsize(ap)
            except OSError:
                continue
            if size > max_bytes:
                yield rp, ap, size, "too-large"
                continue
            if is_probably_binary(ap):
                yield rp, ap, size, "binary"
                continue
            yield rp, ap, size, None


def _glob_to_re(glob):
    g = glob.strip()
    out = ""
    i = 0
    while i < len(g):
        c = g[i]
        if c == "*":
            if i + 1 < len(g) and g[i + 1] == "*":
                out += ".*"
                i += 2
                if i < len(g) and g[i] == "/":
                    i += 1
                continue
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c in ".+()^$|{}[]\\":
            out += "\\" + c
        else:
            out += c
        i += 1
    return "^" + out + "$"


def read_text(path, limit=None):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read() if limit is None else fh.read(limit)
    except OSError:
        return ""


def count_lines(text):
    total = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    blank = sum(1 for ln in text.splitlines() if not ln.strip())
    return total, total - blank


# --------------------------------------------------------------------------
# Git helpers (read-only)
# --------------------------------------------------------------------------


def git(repo, *args, timeout=120):
    try:
        out = subprocess.run(
            ["git", "-C", str(repo)] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, check=False,
        )
        if out.returncode != 0:
            return None
        return out.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return None


def is_git_repo(path):
    return os.path.isdir(os.path.join(path, ".git")) or os.path.isfile(os.path.join(path, ".git"))


def git_stamp(repo):
    if not is_git_repo(repo):
        return {"git": False}
    head = (git(repo, "rev-parse", "HEAD") or "").strip()
    branch = (git(repo, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    remote = (git(repo, "config", "--get", "remote.origin.url") or "").strip()
    remote = CRED_URL_RE.sub(lambda m: m.group(1), remote)
    remote = re.sub(r"(https?://)[^@/]+@", r"\1", remote)
    date = (git(repo, "log", "-1", "--format=%cI") or "").strip()
    porcelain = git(repo, "status", "--porcelain") or ""
    return {
        "git": True, "commit": head, "branch": branch, "remote": remote, "last_commit_date": date,
        "dirty": bool(porcelain.strip()), "status_hash": short_hash(porcelain, 16),
    }


def web_url_for(remote, commit, path, lines=None):
    """Build a browsable source URL for common hosts, else None."""
    if not remote or not commit:
        return None
    r = remote.strip()
    m = re.match(r"^git@([^:]+):(.+?)(\.git)?$", r)
    if m:
        r = "https://%s/%s" % (m.group(1), m.group(2))
    r = re.sub(r"\.git$", "", r)
    if not r.startswith("http"):
        return None
    anchor = ""
    if "bitbucket" in r:
        if lines:
            anchor = "#lines-%d:%d" % (lines[0], lines[-1])
        return "%s/src/%s/%s%s" % (r, commit, path, anchor)
    if "gitlab" in r:
        if lines:
            anchor = "#L%d-%d" % (lines[0], lines[-1])
        return "%s/-/blob/%s/%s%s" % (r, commit, path, anchor)
    if "dev.azure.com" in r or "visualstudio.com" in r:
        q = "?path=/%s&version=GC%s" % (path, commit)
        if lines:
            q += "&line=%d&lineEnd=%d&lineStartColumn=1&lineEndColumn=200" % (lines[0], lines[-1])
        return r + q
    if lines:
        anchor = "#L%d-L%d" % (lines[0], lines[-1])
    return "%s/blob/%s/%s%s" % (r, commit, path, anchor)


# --------------------------------------------------------------------------
# Workspace
# --------------------------------------------------------------------------


class Workspace(object):
    def __init__(self, root):
        self.root = Path(root).resolve()

    def p(self, *parts):
        return self.root.joinpath(*parts)

    @property
    def config_path(self):
        return self.p("kb.config.json")

    @property
    def state_path(self):
        return self.p("state.json")

    def config(self):
        cfg = read_json(self.config_path)
        if cfg is None:
            raise SystemExit("No kb.config.json in workspace %s - run 'kbtool.py init' first." % self.root)
        return cfg

    def state(self):
        return read_json(self.state_path, {}) or {}

    def save_state(self, state):
        write_json(self.state_path, state)

    def repos(self):
        st = self.state()
        return st.get("repos", [])

    def repo(self, name):
        for r in self.repos():
            if r["name"] == name:
                return r
        return None

    def mark_phase(self, phase, status, **extra):
        st = self.state()
        ph = st.setdefault("phases", {})
        entry = ph.setdefault(phase, {})
        entry.update({"status": status, "updated_at": now_iso()})
        entry.update(extra)
        self.save_state(st)


def find_workspace(arg=None):
    cand = arg or os.environ.get("KB_WORKSPACE") or os.getcwd()
    return Workspace(cand)
