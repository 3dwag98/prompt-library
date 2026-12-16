"""Agent instruction files derived from the code: AGENTS.md per repository (commands, layout,
conventions, where to start, risky areas, what not to touch), a drift check for instruction files
that already exist, a memory bank for long-running work, and an llms.txt index.

Everything is written to an output folder; repositories are never modified."""

import glob
import json
import os
import re
from collections import Counter

from ..common import git, now_iso, read_text
from . import index as I

INSTRUCTION_FILES = ["AGENTS.md", "CLAUDE.md", "GEMINI.md", "CONVENTIONS.md", ".cursorrules", ".windsurfrules", ".github/copilot-instructions.md",
                     "CONTRIBUTING.md", "README.md"]
DIR_PURPOSE = [
    (r"^(tests?|__tests__|spec|specs|it|e2e)$", "tests"), (r"^(docs?|documentation|wiki)$", "documentation"),
    (r"^(dags?|airflow|pipelines?|workflows?)$", "scheduled pipelines (DAGs)"), (r"^(infra|infrastructure|terraform|tf|deploy|deployment|iac)$", "infrastructure as code"),
    (r"^(migrations?|alembic|flyway|liquibase|db|database|schema)$", "database schema and migrations"), (r"^(scripts?|bin|tools?)$", "scripts and tooling"),
    (r"^(config|conf|settings|env|environments)$", "configuration"), (r"^(api|apis|routes|controllers?|endpoints|handlers?|views)$", "request handling"),
    (r"^(models?|entities|domain|schemas?)$", "domain model"), (r"^(services?|usecases?|core|logic)$", "business logic"),
    (r"^(lambdas?|functions|serverless)$", "serverless functions"), (r"^(jobs?|tasks?|workers?|batch|cron)$", "background jobs"),
    (r"^(clients?|integrations?|adapters?|gateways?|connectors?)$", "calls to other systems"), (r"^(ui|web|frontend|client|app|pages|components|screens)$", "user interface"),
    (r"^(src|lib|pkg|internal|cmd)$", "source"), (r"^(\.github|\.gitlab|ci|\.circleci|\.buildkite)$", "continuous integration"),
    (r"^(helm|k8s|kubernetes|charts|manifests)$", "deployment manifests"), (r"^(glue|spark|etl|jobs_spark)$", "data processing jobs"),
]
GENERATED = re.compile(r"(^|/)(gen|generated|__generated__|build|dist|vendor|third_party)(/|$)|_pb2(_grpc)?\.py$|\.pb\.go$|\.g\.dart$|\.generated\.\w+$|(^|/)openapi-client/")
MIGRATION = re.compile(r"(^|/)(migrations?|alembic/versions|db/migrate|db/migration|flyway|liquibase)(/|$)")


def _read(root, rel):
    return read_text(os.path.join(root, rel), 400_000)


def _exists(root, *rels):
    return [r for r in rels if os.path.exists(os.path.join(root, r))]


def detect_commands(root):
    """[(purpose, command, source)] from manifests, build files and CI definitions."""
    cmds = []

    def add(purpose, cmd, src):
        if not any(c[1] == cmd for c in cmds):
            cmds.append((purpose, cmd, src))

    pj = os.path.join(root, "package.json")
    if os.path.exists(pj):
        try:
            scripts = (json.loads(read_text(pj)) or {}).get("scripts") or {}
        except ValueError:
            scripts = {}
        runner = "pnpm" if _exists(root, "pnpm-lock.yaml") else ("yarn" if _exists(root, "yarn.lock") else "npm run")
        add("install dependencies", {"pnpm": "pnpm install --frozen-lockfile", "yarn": "yarn install --frozen-lockfile"}.get(runner, "npm ci" if _exists(root, "package-lock.json") else "npm install"), "package.json")
        for name in ("build", "test", "test:unit", "test:e2e", "e2e", "lint", "typecheck", "type-check", "format", "start", "dev"):
            if name in scripts:
                add({"build": "build", "start": "run locally", "dev": "run locally (watch)", "lint": "lint", "format": "format"}.get(name, "test" if "test" in name or name == "e2e" else name),
                    "%s %s" % (runner, name), "package.json scripts")
    mk = _exists(root, "Makefile", "makefile", "GNUmakefile")
    if mk:
        targets = re.findall(r"(?m)^([A-Za-z][\w.-]*)\s*:(?!=)", _read(root, mk[0]))
        for t in targets:
            if t in ("build", "test", "tests", "lint", "fmt", "format", "check", "run", "install", "dev", "up", "deploy-local", "typecheck", "unit", "integration"):
                add({"fmt": "format", "tests": "test", "unit": "test", "integration": "integration test", "up": "run locally"}.get(t, t), "make %s" % t, mk[0])
    py = _exists(root, "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "requirements-dev.txt", "Pipfile")
    if py:
        pyproject = _read(root, "pyproject.toml") if "pyproject.toml" in py else ""
        if "[tool.poetry]" in pyproject:
            add("install dependencies", "poetry install", "pyproject.toml")
        elif "Pipfile" in py:
            add("install dependencies", "pipenv install --dev", "Pipfile")
        elif "[tool.uv]" in pyproject or _exists(root, "uv.lock"):
            add("install dependencies", "uv sync", "pyproject.toml")
        else:
            for req in ("requirements-dev.txt", "requirements.txt"):
                if req in py:
                    add("install dependencies", "pip install -r %s" % req, req)
                    break
            else:
                if "pyproject.toml" in py or "setup.py" in py:
                    add("install dependencies", "pip install -e .", py[0])
        if _exists(root, "tox.ini"):
            add("test (all environments)", "tox", "tox.ini")
        if _exists(root, "noxfile.py"):
            add("test (sessions)", "nox", "noxfile.py")
        has_pytest = _exists(root, "pytest.ini", "conftest.py") or "[tool.pytest" in pyproject or "pytest" in _read(root, "requirements-dev.txt") + _read(root, "requirements.txt") \
            or glob.glob(os.path.join(root, "tests", "**", "test_*.py"), recursive=True)
        if has_pytest:
            add("test", "python -m pytest", "pytest configuration or tests/")
        if "[tool.ruff" in pyproject or _exists(root, "ruff.toml", ".ruff.toml"):
            add("lint", "ruff check .", "ruff configuration")
        if "[tool.black" in pyproject:
            add("format", "black .", "pyproject.toml")
        if _exists(root, ".flake8") or "[flake8]" in _read(root, "setup.cfg") + _read(root, "tox.ini"):
            add("lint", "flake8", "flake8 configuration")
        if "[tool.mypy" in pyproject or _exists(root, "mypy.ini"):
            add("type check", "mypy .", "mypy configuration")
    dags = [d for d in ("dags", "airflow/dags", "src/dags") if os.path.isdir(os.path.join(root, d))]
    if dags:
        add("check DAGs import cleanly", "python -c \"import glob,runpy; [runpy.run_path(p) for p in glob.glob('%s/**/*.py', recursive=True)]\"" % dags[0], dags[0])
        add("run one DAG locally", "airflow dags test <dag_id> <yyyy-mm-dd>", dags[0])
    if _exists(root, "pom.xml"):
        mvn = "./mvnw" if _exists(root, "mvnw") else "mvn"
        add("build and test", "%s -q verify" % mvn, "pom.xml")
        add("test", "%s -q test" % mvn, "pom.xml")
    if _exists(root, "build.gradle", "build.gradle.kts"):
        gr = "./gradlew" if _exists(root, "gradlew") else "gradle"
        add("build", "%s build" % gr, "build.gradle")
        add("test", "%s test" % gr, "build.gradle")
    if _exists(root, "go.mod"):
        add("build", "go build ./...", "go.mod")
        add("test", "go test ./...", "go.mod")
        add("lint", "go vet ./...", "go.mod")
    if _exists(root, "Cargo.toml"):
        add("build", "cargo build", "Cargo.toml")
        add("test", "cargo test", "Cargo.toml")
        add("lint", "cargo clippy", "Cargo.toml")
    if glob.glob(os.path.join(root, "*.sln")) or glob.glob(os.path.join(root, "**", "*.csproj"), recursive=True)[:1]:
        add("build", "dotnet build", "solution / project file")
        add("test", "dotnet test", "solution / project file")
    if _exists(root, "Gemfile"):
        add("install dependencies", "bundle install", "Gemfile")
        if os.path.isdir(os.path.join(root, "spec")):
            add("test", "bundle exec rspec", "spec/")
    tf = glob.glob(os.path.join(root, "**", "*.tf"), recursive=True)
    if tf:
        tdir = os.path.relpath(os.path.dirname(sorted(tf, key=len)[0]), root)
        cd = "" if tdir == "." else "cd %s && " % tdir
        add("validate infrastructure code", "%sterraform init -backend=false && terraform validate" % cd, tdir)
        add("format infrastructure code", "terraform fmt -check -recursive", tdir)
        add("preview infrastructure changes", "%sterraform plan -var-file=<env>.tfvars" % cd, tdir)
    if _exists(root, "Dockerfile"):
        add("build container image", "docker build -t %s ." % os.path.basename(root).lower(), "Dockerfile")
    dc = _exists(root, "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
    if dc:
        add("run locally with dependencies", "docker compose up", dc[0])
    if _exists(root, ".pre-commit-config.yaml"):
        add("all pre-commit checks", "pre-commit run --all-files", ".pre-commit-config.yaml")
    return cmds


def ci_steps(root, limit=20):
    """Commands the CI pipelines actually run: the most reliable statement of how to build and test."""
    out = []
    for p in sorted(glob.glob(os.path.join(root, ".github", "workflows", "*.y*ml"))) + _exists(root, ".gitlab-ci.yml", "azure-pipelines.yml", "bitbucket-pipelines.yml",
                                                                                                     ".circleci/config.yml", "buildspec.yml"):
        p = p if os.path.isabs(p) else os.path.join(root, p)
        rel = os.path.relpath(p, root)
        text = read_text(p)
        for m in re.finditer(r"(?m)^\s*(?:-\s*)?run:\s*(\|)?\s*(.*)$", text):
            if m.group(1):
                block = text[m.end():].split("\n")
                ind = None
                for ln in block[1:8]:
                    if not ln.strip():
                        continue
                    cur = len(ln) - len(ln.lstrip())
                    if ind is None:
                        ind = cur
                    if cur < ind:
                        break
                    out.append((ln.strip(), rel))
            elif m.group(2).strip():
                out.append((m.group(2).strip().strip("'\""), rel))
        for m in re.finditer(r"(?m)^\s*-\s+(?!name:|uses:|run:)([a-z][\w./-]*\s.*)$", text) if rel.endswith((".gitlab-ci.yml", "buildspec.yml", "bitbucket-pipelines.yml")) else []:
            out.append((m.group(1).strip(), rel))
    jf = _exists(root, "Jenkinsfile")
    if jf:
        for m in re.finditer(r"""sh\s*\(?\s*['"]{1,3}(.+?)['"]{1,3}""", _read(root, jf[0])):
            out.append((m.group(1).strip(), jf[0]))
    seen, uniq = set(), []
    for c, src in out:
        if c not in seen and not c.startswith(("echo ", "#")):
            seen.add(c)
            uniq.append((c, src))
    return uniq[:limit]


def conventions(root, idx):
    out = []
    ec = _read(root, ".editorconfig")
    m = re.search(r"indent_size\s*=\s*(\d+)", ec)
    if m:
        out.append("Indentation: %s spaces (.editorconfig)." % m.group(1))
    pyproject = _read(root, "pyproject.toml")
    m = re.search(r"line[-_]length\s*=\s*(\d+)", pyproject + _read(root, "setup.cfg") + _read(root, ".flake8") + _read(root, "ruff.toml"))
    if m:
        out.append("Maximum line length: %s." % m.group(1))
    for name, files in (("Prettier", (".prettierrc", ".prettierrc.json", ".prettierrc.js", "prettier.config.js")), ("ESLint", (".eslintrc", ".eslintrc.js", ".eslintrc.json", "eslint.config.js", "eslint.config.mjs")),
                        ("Checkstyle", ("checkstyle.xml", "config/checkstyle/checkstyle.xml")), ("Spotless / ktlint", (".editorconfig",)) if "ktlint" in ec else ("", ()),
                        ("TFLint", (".tflint.hcl",)), ("SQLFluff", (".sqlfluff",))):
        if name and _exists(root, *files):
            out.append("%s is configured; run it before committing." % name)
    ts = _read(root, "tsconfig.json")
    if re.search(r'"strict"\s*:\s*true', ts):
        out.append("TypeScript strict mode is on.")
    files = idx["files"]
    tests = [r for r, f in files.items() if f.get("test")]
    if tests:
        dirs = Counter(t.split("/")[0] for t in tests)
        pats = Counter()
        for t in tests:
            b = os.path.basename(t)
            for rx, lab in ((r"^test_.+\.py$", "test_<name>.py"), (r".+_test\.(py|go)$", "<name>_test"), (r".+(Test|Tests)\.\w+$", "<Name>Test"),
                            (r".+IT\.\w+$", "<Name>IT (integration)"), (r".+\.(test|spec)\.\w+$", "<name>.test / .spec")):
                if re.match(rx, b):
                    pats[lab] += 1
        out.append("Tests live in %s; naming: %s." % (", ".join("`%s/`" % d for d, _ in dirs.most_common(3)), ", ".join(p for p, _ in pats.most_common(3)) or "mixed"))
    langs = Counter(f["lang"] for f in files.values() if f["lang"] in I.SYMBOL_LANGS and f["lang"] != "markdown")
    if langs:
        out.append("Languages: " + ", ".join("%s (%d files)" % kv for kv in langs.most_common(5)) + ".")
    py = [f for f in files.values() if f["lang"] == "python"]
    if py:
        typed = sum(1 for f in py for s in f["symbols"] if "->" in (s.get("sig") or ""))
        fns = sum(1 for f in py for s in f["symbols"] if s["kind"] in ("function", "method"))
        if fns:
            out.append("Python functions with return type hints: %d%% - %s." % (100 * typed // fns, "keep adding them" if typed * 2 >= fns else "hints are not the norm here"))
    return out


def layout(idx, limit=14):
    top = Counter()
    toks = Counter()
    for rel, f in idx["files"].items():
        d = rel.split("/")[0] if "/" in rel else "(root files)"
        top[d] += 1
        toks[d] += f["tokens"]
    out = []
    for d, n in sorted(top.items(), key=lambda x: -toks[x[0]])[:limit]:
        purpose = next((lab for rx, lab in DIR_PURPOSE if re.match(rx, d.lower())), "")
        out.append((d, n, toks[d], purpose))
    return out


def _first_paragraph(root):
    for name in ("README.md", "README.rst", "README.txt", "README"):
        t = _read(root, name)
        if t:
            paras = [p.strip() for p in re.split(r"\n\s*\n", t) if p.strip() and not p.strip().startswith(("#", "[!", "![", "<", "=", "-", "|", "```"))]
            if paras:
                return re.sub(r"\s+", " ", paras[0])[:500]
    return ""


def agents_md(idx, kb=None, insights=None, kb_report=None):
    root = idx["root"]
    name = idx["name"]
    sysent = None
    if kb:
        for s in kb.get("systems") or []:
            if s.get("repo") == name or s.get("key") == name:
                sysent = s
                break
    purpose = (sysent or {}).get("business_purpose") or (sysent or {}).get("description") or _first_paragraph(root) or \
        "Purpose not stated in the repository; see the overview below and confirm with the owning team."
    o = ["# AGENTS.md - %s" % name, "", "Instructions for coding agents and new engineers working in this repository. Derived from the code at commit %s on %s; "
         "statements marked (unconfirmed) were inferred and need an owner's check." % ((idx.get("commit") or "unknown")[:12], now_iso()[:10]), "",
         "## What this repository does", "", purpose, ""]
    if sysent:
        rel = [i for i in kb.get("integrations") or [] if name in (i.get("from"), i.get("to"))]
        if rel:
            o += ["Connected systems: " + ", ".join(sorted({(i.get("to") if i.get("from") == name else i.get("from")) + " (%s)" % i.get("kind") for i in rel})[:12]) + ".", ""]
    o += ["## Layout", ""]
    for d, n, tok, purpose_d in layout(idx):
        o.append("- `%s%s` - %d files%s" % (d, "/" if d != "(root files)" else "", n, (", " + purpose_d) if purpose_d else ""))
    cmds = detect_commands(root)
    ci = ci_steps(root)
    o += ["", "## Commands", ""]
    if cmds:
        o += ["| Purpose | Command | Found in |", "|---|---|---|"] + ["| %s | `%s` | %s |" % (p, c.replace("|", "\\|"), s) for p, c, s in cmds]
    else:
        o.append("No build or test commands were found in manifests. Ask the owning team.")
    if ci:
        o += ["", "What continuous integration runs (the most reliable reference):", ""] + ["- `%s` (%s)" % (c, s) for c, s in ci]
    o += ["", "## Where to start reading", ""]
    rank = idx.get("rank") or {}
    starts = sorted((r for r, f in idx["files"].items() if not f.get("test") and f["lang"] in I.SYMBOL_LANGS and f["lang"] != "markdown"),
                    key=lambda r: -rank.get(r, 0))[:6]
    for r in starts:
        syms = ", ".join(s["name"] for s in idx["files"][r]["symbols"][:5])
        o.append("- `%s`%s" % (r, (" - " + syms) if syms else ""))
    eps = I.entry_points(idx)[:6]
    if eps:
        o += ["", "Entry points: " + "; ".join("`%s` (%s)" % (e["path"], e["why"]) for e in eps)]
    conv = conventions(root, idx)
    if conv:
        o += ["", "## Conventions", ""] + ["- " + c for c in conv]
    if sysent:
        for k, lab in (("conventions", "Conventions noted by analysts"), ("change_guide", "How to make common changes"), ("testing", "Testing notes"),
                       ("operations", "Operations")):
            v = sysent.get(k)
            if v:
                o += ["", "### " + lab, ""] + (["- %s" % (x if isinstance(x, str) else json.dumps(x)) for x in v] if isinstance(v, list) else [str(v)])
    risky = []
    if insights:
        ri = (insights.get("repos") or {}).get(name) or {}
        for h in (insights.get("hotspots") or []):
            if h.get("repo") == name:
                risky.append("`%s` changes often and carries business logic%s." % (h["path"], "" if h.get("has_test") else " - and has no test named after it"))
        if ri.get("module_cycles"):
            risky.append("Module dependency cycle: %s." % "; ".join(" <-> ".join(c) for c in ri["module_cycles"][:3]))
    if kb:
        for f in kb.get("findings") or []:
            if f.get("system") in (name, (sysent or {}).get("key")):
                risky.append("[%s] %s (%s)" % (f["id"], f.get("statement") or f.get("name"), f.get("label")))
        for sm in kb.get("state_machines") or []:
            if sm.get("system") in (name, (sysent or {}).get("key")) and sm.get("invariants"):
                risky.append("Lifecycle %s: keep these rules - %s" % (sm.get("name") or sm["id"], "; ".join(map(str, sm["invariants"][:3]))))
    if risky:
        o += ["", "## Handle with care", ""] + ["- " + r for r in risky[:12]]
    dont = ["Never commit secrets; configuration values that look like secrets must come from the environment or the secret store."]
    gen = sorted({re.split(r"/(?=[^/]*$)", r)[0] for r in idx["files"] if GENERATED.search(r)})[:5]
    if gen:
        dont.append("Do not hand-edit generated code: %s." % ", ".join("`%s`" % g for g in gen))
    mig = sorted({MIGRATION.search(r).group(0).strip("/") for r in idx["files"] if MIGRATION.search(r)})[:3]
    if mig:
        dont.append("Do not edit migrations that may already have run (%s); add a new one." % ", ".join("`%s`" % m for m in mig))
    if any(r.endswith(".tf") for r in idx["files"]):
        dont.append("Do not run `terraform apply` from a workstation; infrastructure changes go through review and the pipeline.")
    o += ["", "## Do not", ""] + ["- " + d for d in dont]
    docs = [r for r, f in idx["files"].items() if f["lang"] in ("markdown", "rst", "asciidoc") and r not in INSTRUCTION_FILES][:8]
    if docs or kb_report:
        o += ["", "## Learn more", ""] + ["- `%s`" % d for d in docs] + (["- Knowledge base report: %s" % kb_report] if kb_report else [])
    return "\n".join(o) + "\n"


PATH_TOKEN = re.compile(r"`([^`\s]+)`")
CMD_TOKEN = re.compile(r"`((?:npm run|yarn|pnpm|make)\s+[\w:.-]+)[^`]*`")


def drift(idx):
    """Stale statements in instruction files that already exist in the repository."""
    root = idx["root"]
    out = []
    pkg = {}
    if os.path.exists(os.path.join(root, "package.json")):
        try:
            pkg = (json.loads(read_text(os.path.join(root, "package.json"))) or {}).get("scripts") or {}
        except ValueError:
            pkg = {}
    mk = _read(root, "Makefile")
    targets = set(re.findall(r"(?m)^([A-Za-z][\w.-]*)\s*:(?!=)", mk))
    for name in INSTRUCTION_FILES:
        text = _read(root, name)
        if not text:
            continue
        for i, ln in enumerate(text.split("\n"), 1):
            for m in PATH_TOKEN.finditer(ln):
                tok = m.group(1).rstrip(".,:;)")
                if ("/" in tok or re.search(r"\.(py|js|ts|java|go|md|json|ya?ml|toml|tf|sql|sh|cfg|ini)$", tok)) and not re.match(r"^(https?:|<|\$|~|\.\.\.|-|/|[A-Z_]+=)", tok) \
                        and "*" not in tok and "{" not in tok:
                    cand = tok.lstrip("./")
                    if cand and not os.path.exists(os.path.join(root, cand)) and not any(f == cand or f.endswith("/" + cand) for f in idx["files"]):
                        out.append({"file": name, "line": i, "kind": "path not found", "text": tok})
            for m in CMD_TOKEN.finditer(ln):
                parts = m.group(1).split()
                script = parts[-1]
                if parts[0] in ("npm", "yarn", "pnpm") and pkg and script not in pkg and script not in ("install", "ci", "add", "test"):
                    out.append({"file": name, "line": i, "kind": "script not in package.json", "text": m.group(1)})
                if parts[0] == "make" and mk and script not in targets:
                    out.append({"file": name, "line": i, "kind": "make target not found", "text": m.group(1)})
    return out


def memory_bank(kb, idxs, insights=None):
    """Files for long-running agent work, regenerated from the knowledge base and code."""
    meta = (kb or {}).get("meta", {})
    name = meta.get("system_name") or ", ".join(i["name"] for i in idxs)
    systems = (kb or {}).get("systems") or []
    files = {}
    core = [s for s in systems if s.get("role") == "core"]
    files["project-brief.md"] = "\n".join(["# Project brief: %s" % name, "", (kb or {}).get("narrative", {}).get("executive_summary", "") if isinstance((kb or {}).get("narrative"), dict) else "",
                                           "", "## Systems in scope", ""] + ["- **%s** (%s, %s): %s" % (s.get("name") or s["key"], s.get("role"), s.get("kind") or "", s.get("business_purpose") or s.get("description") or "")
                                                                             for s in systems] + [""]) if systems else "# Project brief: %s\n\n%s\n" % (
        name, "\n".join("- %s" % i["name"] for i in idxs))
    caps = (kb or {}).get("capabilities") or []
    procs = (kb or {}).get("processes") or []
    roles = (kb or {}).get("roles") or []
    files["product-context.md"] = "\n".join(["# Product context", "", "## Capabilities", ""] + ["- [%s] %s: %s" % (c["id"], c.get("name"), c.get("description") or "") for c in caps] +
                                            ["", "## Business processes", ""] + ["- [%s] %s: %s" % (p["id"], p.get("name"), p.get("description") or p.get("trigger") or "") for p in procs] +
                                            ["", "## Who uses it", ""] + ["- %s: %s" % (r.get("name"), r.get("description") or "") for r in roles] + [""])
    ints = (kb or {}).get("integrations") or []
    ctx = (kb or {}).get("context") or {}
    sp = ["# System patterns", "", "## How the systems connect", ""] + ["- %s -> %s (%s): %s" % (i.get("from"), i.get("to"), i.get("kind"), i.get("description") or i.get("channel") or i.get("path") or "")
                                                                         for i in ints[:60]]
    stores = ctx.get("data_stores") or []
    if stores:
        sp += ["", "## Data ownership", ""] + ["- %s `%s`: owner %s; writers %s; readers %s" % (d["kind"], d["name"], d.get("owner") or "unclear", ", ".join(d.get("writers") or []) or "-",
                                                                                                ", ".join(d.get("readers") or []) or "-") for d in stores[:40]]
    for coll, title in (("contexts", "Bounded contexts"), ("decisions", "Decisions to respect")):
        items = (kb or {}).get(coll) or []
        if items:
            sp += ["", "## " + title, ""] + ["- [%s] %s: %s" % (x["id"], x.get("name"), x.get("description") or x.get("decision") or "") for x in items]
    files["system-patterns.md"] = "\n".join(sp) + "\n"
    tc = ["# Technical context", ""]
    for idx in idxs:
        tc += ["## %s" % idx["name"], ""]
        for p, c, s in detect_commands(idx["root"]):
            tc.append("- %s: `%s`" % (p, c))
        tc.append("")
    res = (kb or {}).get("resources") or []
    if res:
        tc += ["## Cloud resources", ""] + ["- %s %s `%s`%s" % (r.get("service"), r.get("kind"), r.get("name"), (" runs " + r["system"]) if r.get("system") else "") for r in res[:60]] + [""]
    files["tech-context.md"] = "\n".join(tc)
    ac = ["# Active context", "", "Recent changes (newest first; subjects only):", ""]
    for idx in idxs:
        log = git(idx["root"], "log", "-12", "--date=short", "--format=%h %ad %s") or ""
        if log.strip():
            ac += ["## %s" % idx["name"], ""] + ["- " + l for l in log.strip().split("\n")] + [""]
    fnds = (kb or {}).get("findings") or []
    if fnds:
        ac += ["## Open risks", ""] + ["- [%s] %s (%s, %s)" % (f["id"], f.get("statement") or f.get("name"), f.get("label"), f.get("impact")) for f in fnds] + [""]
    files["active-context.md"] = "\n".join(ac)
    qs = (kb or {}).get("questions") or []
    counts = Counter(e.get("status") for coll, items in (kb or {}).items() if isinstance(items, list) for e in items if isinstance(e, dict) and e.get("status"))
    pr = ["# Progress", "", "## Knowledge confidence", ""] + ["- %s: %d" % kv for kv in counts.most_common()] + ["", "## Open questions", ""] + \
        ["- [%s] (%s) %s" % (q["id"], q.get("priority"), q.get("question")) for q in qs] + [""]
    files["progress.md"] = "\n".join(pr)
    return files


def llms_txt(title, summary, entries):
    """entries: [(section, [(label, relative_link, description)])]."""
    o = ["# %s" % title, "", "> %s" % summary, ""]
    for sec, items in entries:
        o += ["## %s" % sec, ""] + ["- [%s](%s)%s" % (lab, link, (": " + desc) if desc else "") for lab, link, desc in items] + [""]
    return "\n".join(o)
