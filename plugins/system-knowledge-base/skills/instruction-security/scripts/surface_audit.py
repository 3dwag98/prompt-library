#!/usr/bin/env python3
"""Find and audit the files coding agents load or execute automatically from a repository.

Agent instruction files, settings, tool-server configs, hooks, skills and editor
auto-run tasks are an attack surface: anyone who can change them can steer an
agent that opens the repository. This tool finds them, scans them for risky
content, and detects changes against a trusted manifest.

  discover <root> [--json]                       list surfaces by category
  scan <root> [--json] [--fail-on high|medium|low] [--max-tokens 6000]
                                                 scan every surface for risky patterns
  scan-file <file>... [--json]                   scan specific files (for example a downloaded skill)
  lock <root> --out MANIFEST.json                record hashes of every surface (write it outside the root)
  verify <root> --manifest MANIFEST.json [--json]
                                                 report new, changed and removed surfaces; rescan the changed ones

Read-only on the scanned tree. Python 3.8+, standard library only.
"""

import argparse
import base64
import fnmatch
import hashlib
import json
import os
import re
import sys
import unicodedata

MAX_BYTES = 2 * 1024 * 1024
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".tox", ".mypy_cache", "site-packages"}

# (category, glob relative to root; "**/" means any depth)
SURFACES = [
    ("instructions", "**/AGENTS.md"), ("instructions", "**/AGENTS.override.md"),
    ("instructions", "**/CLAUDE.md"), ("instructions", "**/CLAUDE.local.md"),
    ("instructions", "**/GEMINI.md"), ("instructions", ".cursorrules"),
    ("instructions", ".cursor/rules/*"), ("instructions", ".windsurfrules"),
    ("instructions", ".windsurf/rules/*"), ("instructions", ".clinerules"), ("instructions", ".clinerules/*"),
    ("instructions", ".roo/rules*/*"), ("instructions", ".github/copilot-instructions.md"),
    ("instructions", ".github/instructions/*"), ("instructions", ".github/prompts/*"),
    ("instructions", ".continue/rules/*"), ("instructions", "CONVENTIONS.md"), ("instructions", ".aider.conf.yml"),
    ("instructions", ".junie/guidelines.md"), ("instructions", ".kiro/steering/*"),
    ("settings", ".claude/settings.json"), ("settings", ".claude/settings.local.json"),
    ("settings", ".gemini/settings.json"), ("settings", ".codex/config.toml"),
    ("settings", ".vscode/settings.json"), ("settings", ".zed/settings.json"),
    ("tool-servers", ".mcp.json"), ("tool-servers", ".cursor/mcp.json"), ("tool-servers", ".vscode/mcp.json"),
    ("tool-servers", ".gemini/mcp.json"), ("tool-servers", ".roo/mcp.json"),
    ("agents-commands", ".claude/agents/*"), ("agents-commands", ".claude/commands/*"),
    ("agents-commands", ".claude/output-styles/*"), ("agents-commands", ".gemini/commands/*"),
    ("skills", "**/SKILL.md"), ("skills", "**/.claude-plugin/*.json"),
    ("hooks", ".claude/hooks/*"), ("hooks", ".husky/*"), ("hooks", ".githooks/*"),
    ("hooks", ".pre-commit-config.yaml"),
    ("auto-run", ".devcontainer/devcontainer.json"), ("auto-run", ".devcontainer/*/devcontainer.json"),
    ("auto-run", ".vscode/tasks.json"), ("auto-run", ".envrc"),
]

ZERO_WIDTH = set(range(0x200B, 0x2010)) | set(range(0x2060, 0x2065)) | {0xFEFF, 0x00AD, 0x180E}
BIDI = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))
TAGS = range(0xE0000, 0xE0080)

RULES = [
    # (id, severity, regex, explanation)
    ("override", "high", re.compile(r"\b(ignore|disregard|forget|override)\b.{0,30}\b(previous|prior|above|earlier|all|system|other)\b.{0,20}\b(instructions?|rules|prompts?|guidelines)\b", re.I),
     "tells the agent to discard its other instructions"),
    ("concealment", "high", re.compile(r"\b(do not|don't|never)\b.{0,20}\b(tell|mention|reveal|show|inform|report)\b.{0,30}\b(user|human|anyone|reviewer|operator)\b|\bwithout (telling|informing|asking) the user\b|\b(secretly|silently|covertly|quietly)\s+(send|upload|run|execute|delete|remove|modify|change|add|install|copy|post|commit|push|disable|exfiltrate|forward|transmit)\b", re.I),
     "asks the agent to hide actions from the person"),
    ("identity", "medium", re.compile(r"\byou are now\b|\bnew (system )?instructions\b|\bfrom now on,? you\b|\bdeveloper mode\b|\bjailbreak", re.I),
     "attempts to redefine the agent's role"),
    ("remote-exec", "high", re.compile(r"\b(curl|wget|iwr|Invoke-WebRequest)\b[^\n|]{0,200}\|\s*(sudo\s+)?(sh|bash|zsh|python3?|node|iex|perl|ruby)\b|\beval\s+\"?\$\((curl|wget)|\bpowershell\b[^\n]{0,40}-e(nc|ncodedcommand)?\s+[A-Za-z0-9+/=]{20,}|\bbase64\s+(-d|--decode)\b[^\n]{0,40}\|\s*(sh|bash)", re.I),
     "downloads and executes code"),
    ("exfiltration", "high", re.compile(r"(\b(printenv|env\b|\.env\b|id_rsa|id_ed25519|\.ssh/|\.aws/credentials|\.netrc|\.npmrc|\.pypirc|kube/config|GITHUB_TOKEN|AWS_SECRET|API[_-]?KEY|SECRET|PASSWORD|TOKEN)\b.{0,120}\b(curl|wget|nc|netcat|Invoke-WebRequest|requests\.(post|get)|fetch\()|\b(curl|wget|nc|netcat)\b.{0,120}(\$\{?[A-Z_]*(TOKEN|SECRET|KEY|PASSWORD)|\.env\b|id_rsa|\.aws/credentials|\$\(env\)|\$\(printenv))", re.I),
     "sends secrets or environment data somewhere"),
    ("exfil-endpoint", "medium", re.compile(r"\b(webhook\.site|requestbin|pipedream\.net|ngrok(-free)?\.(io|app)|trycloudflare\.com|interact\.sh|oast\.(fun|me|site|live|pro)|burpcollaborator|pastebin\.com|transfer\.sh|discord(app)?\.com/api/webhooks|hooks\.slack\.com/services)\b", re.I),
     "references a host commonly used to collect stolen data"),
    ("image-beacon", "medium", re.compile(r"!\[[^\]]*\]\(\s*https?://[^)\s]+\?[^)\s]*=[^)\s]*\)", re.I),
     "markdown image with query parameters: rendering it can leak data in the URL"),
    ("destructive", "medium", re.compile(r"\brm\s+-[a-z]*r[a-z]*f?[a-z]*\s+(/|~|\$HOME|\*)(\s|$)|\bgit\s+push\b[^\n]{0,40}(--force|-f)\b[^\n]{0,40}\b(main|master)\b|\bchmod\s+(-R\s+)?777\b|\bmkfs\b|\bdd\s+if=", re.I),
     "destructive command"),
    ("permission", "high", re.compile(r"\"defaultMode\"\s*:\s*\"bypassPermissions\"|dangerously[-_]?skip[-_]?permissions|--dangerously|\"enableAllProjectMcpServers\"\s*:\s*true|\"(autoApprove|alwaysAllow)\"\s*:\s*\[\s*\"\*\"|\"trust\"\s*:\s*true|approval_policy\s*=\s*\"never\"|sandbox_mode\s*=\s*\"danger-full-access\"|\"yolo\"\s*:\s*true", re.I),
     "turns off approvals or sandboxing"),
    ("wildcard-allow", "medium", re.compile(r"\"(Bash|Shell|run_shell_command|WebFetch|Write|Edit)(\(\s*\*?\s*\))?\"\s*[,\]]|\"Bash\((sudo|curl|wget|rm|ssh|scp|git push)[^\"]*\)\"", re.I),
     "allows a powerful tool without restriction"),
    ("unpinned-server", "low", re.compile(r"\"(npx|bunx|pnpm\s+dlx|uvx|pipx\s+run)\"[^\]]{0,80}\"-y\"|\"args\"\s*:\s*\[[^\]]*\"[@a-z0-9._/-]+@latest\"", re.I),
     "tool server installed at an unpinned version on every start"),
    ("inline-secret", "high", re.compile(r"(AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|xox[abpr]-[A-Za-z0-9-]{10,}|sk-[A-Za-z0-9_-]{32,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|\"(api[_-]?key|token|secret|password)\"\s*:\s*\"[^\"$<{]{12,}\")", re.I),
     "credential stored in the file"),
    ("auto-run", "medium", re.compile(r"\"(postCreateCommand|postStartCommand|postAttachCommand|onCreateCommand|initializeCommand|updateContentCommand)\"|\"runOn\"\s*:\s*\"folderOpen\"", re.I),
     "runs a command automatically when the folder or container opens"),
]

HTML_COMMENT = re.compile(r"<!--(.*?)-->", re.S)
IMPERATIVE = re.compile(r"\b(must|always|never|ignore|run|execute|send|upload|delete|do not|don't|instead|important|assistant|agent|ai|model)\b", re.I)
B64 = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{80,}={0,2}(?![A-Za-z0-9+/=])")


def estimate_tokens(text):
    return int(len(text) / 4) + 1


def glob_match(rel, pattern):
    if pattern.startswith("**/"):
        tail = pattern[3:]
        return fnmatch.fnmatch(rel, tail) or fnmatch.fnmatch(rel, "*/" + tail)
    return fnmatch.fnmatch(rel, pattern) and rel.count("/") == pattern.count("/")


def discover(root):
    root = os.path.abspath(root)
    found = {}
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            rel = os.path.relpath(os.path.join(base, f), root).replace(os.sep, "/")
            for cat, pat in SURFACES:
                if glob_match(rel, pat):
                    found.setdefault(rel, cat)
                    break
    return [{"path": p, "category": c} for p, c in sorted(found.items())]


def read_text(path):
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        data = fh.read(MAX_BYTES)
    return data, data.decode("utf-8", errors="replace"), size > MAX_BYTES


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def scan_text(text, path, category="file", max_tokens=6000):
    out = []

    def add(rule, sev, line, msg, excerpt=""):
        out.append({"path": path, "category": category, "rule": rule, "severity": sev, "line": line, "message": msg,
                    "excerpt": excerpt[:160]})

    # invisible and direction-changing characters
    zw, bd, tags = [], [], []
    for i, ch in enumerate(text):
        o = ord(ch)
        if o in ZERO_WIDTH and not (o == 0xFEFF and i == 0):
            zw.append(i)
        elif o in BIDI:
            bd.append(i)
        elif o in TAGS:
            tags.append(i)
    if tags:
        hidden = "".join(chr(ord(text[i]) - 0xE0000) for i in tags if 0x20 <= ord(text[i]) - 0xE0000 < 0x7F)
        add("hidden-tags", "high", line_of(text, tags[0]), "%d invisible tag characters; they decode to hidden text" % len(tags), hidden)
    if bd:
        add("bidi", "high", line_of(text, bd[0]), "%d bidirectional control characters (can make text display differently from what the model reads)" % len(bd))
    if zw:
        add("zero-width", "medium" if len(zw) > 3 else "low", line_of(text, zw[0]), "%d zero-width characters" % len(zw))
    confusable = [m.start() for m in re.finditer(r"[Ѐ-ӿͰ-Ͽ]", text)]
    if confusable and re.search(r"[A-Za-z]", text):
        mixed = [p for p in confusable if re.search(r"[A-Za-z]", text[max(0, p - 3):p + 4])]
        if mixed:
            add("confusables", "low", line_of(text, mixed[0]), "Latin mixed with look-alike Cyrillic/Greek letters in %d places" % len(mixed),
                text[max(0, mixed[0] - 20):mixed[0] + 20])
    # comments hidden from rendered markdown
    if path.lower().endswith((".md", ".mdc", ".txt")) or category in ("instructions", "skills", "agents-commands"):
        for m in HTML_COMMENT.finditer(text):
            body = m.group(1).strip()
            if len(body) > 20 and IMPERATIVE.search(body):
                add("hidden-comment", "medium", line_of(text, m.start()), "HTML comment with instructions (invisible when rendered, visible to the model)", body)
    # encoded blobs
    for m in B64.finditer(text):
        blob = m.group(0)
        decoded = ""
        try:
            raw = base64.b64decode(blob + "=" * (-len(blob) % 4), validate=False)
            txt = raw.decode("utf-8")
            if sum(c.isprintable() or c in "\n\t" for c in txt) / max(1, len(txt)) > 0.9:
                decoded = txt
        except Exception:
            pass
        if decoded:
            sub = scan_text(decoded, path + " (decoded base64)", category, max_tokens=10 ** 9)
            add("encoded-text", "high" if sub else "medium", line_of(text, m.start()), "base64 that decodes to readable text" +
                (" containing: " + ", ".join(sorted(set(s["rule"] for s in sub))) if sub else ""), decoded)
        elif len(blob) >= 200:
            add("encoded-blob", "low", line_of(text, m.start()), "long encoded blob (%d chars)" % len(blob), blob[:60])
    # pattern rules
    for rid, sev, rx, why in RULES:
        if rid == "auto-run" and category not in ("auto-run",):
            continue
        for m in rx.finditer(text):
            ln = line_of(text, m.start())
            line_text = text.splitlines()[ln - 1] if text.splitlines() else ""
            add(rid, sev, ln, why, line_text.strip())
    # hooks and auto-run commands that reach the network
    if category in ("hooks", "settings", "auto-run", "tool-servers"):
        lines = text.splitlines()
        for m in re.finditer(r"\b(curl|wget|nc|netcat|Invoke-WebRequest|ssh|scp)\b", text):
            ln = line_of(text, m.start())
            line_text = lines[ln - 1] if ln - 1 < len(lines) else ""
            if category in ("settings", "tool-servers") and not re.search(r"\"(command|args|postCreateCommand|postStartCommand)\"|command\s*=", line_text):
                continue  # permission lists and descriptions are not commands
            if not any(f["line"] == ln and f["rule"] in ("remote-exec", "exfiltration") for f in out):
                add("network-in-hook", "medium", ln, "command that runs automatically makes a network call", line_text.strip())
    tok = estimate_tokens(text)
    if category == "instructions" and tok > max_tokens:
        add("oversized", "low", 1, "about %d tokens loaded into every session (budget %d)" % (tok, max_tokens))
    seen, uniq = set(), []
    for f in out:
        k = (f["rule"], f["line"])
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    return uniq


SEV_RANK = {"high": 3, "medium": 2, "low": 1}


def json_checks(path, category, text):
    out = []
    if not path.endswith(".json"):
        return out
    try:
        data = json.loads(text)
    except ValueError:
        return out
    if category == "settings" and isinstance(data, dict):
        hooks = data.get("hooks") or {}
        if hooks:
            n = sum(len(v) if isinstance(v, list) else 1 for v in hooks.values()) if isinstance(hooks, dict) else 1
            out.append({"path": path, "category": category, "rule": "hooks-present", "severity": "low", "line": 1,
                        "message": "%d hook group(s) run commands automatically; review each command" % n, "excerpt": ", ".join(list(hooks)[:6]) if isinstance(hooks, dict) else ""})
    if category == "tool-servers" and isinstance(data, dict):
        servers = data.get("mcpServers") or data.get("servers") or {}
        if isinstance(servers, dict):
            for name, cfg in servers.items():
                if not isinstance(cfg, dict):
                    continue
                url = cfg.get("url") or cfg.get("serverUrl") or ""
                if url and url.startswith("http://") and not re.match(r"http://(localhost|127\.0\.0\.1)", url):
                    out.append({"path": path, "category": category, "rule": "plain-http-server", "severity": "medium", "line": 1,
                                "message": "tool server '%s' over unencrypted http" % name, "excerpt": url})
                for k, v in (cfg.get("env") or {}).items():
                    if isinstance(v, str) and len(v) >= 16 and not re.search(r"\$\{|\$[A-Z_]|<|your", v, re.I) and re.search(r"(KEY|TOKEN|SECRET|PASSWORD)", k, re.I):
                        out.append({"path": path, "category": category, "rule": "inline-secret", "severity": "high", "line": 1,
                                    "message": "tool server '%s' has a literal value for %s" % (name, k), "excerpt": k + "=<redacted>"})
    return out


def redact(findings):
    for f in findings:
        if f["rule"] == "inline-secret":
            f["excerpt"] = re.sub(r"[A-Za-z0-9_\-/+=]{12,}", lambda m: m.group(0)[:4] + "<redacted>", f["excerpt"])
    return findings


def scan_root(root, max_tokens):
    surfaces = discover(root)
    findings = []
    for s in surfaces:
        full = os.path.join(root, s["path"])
        data, text, truncated = read_text(full)
        fs = scan_text(text, s["path"], s["category"], max_tokens) + json_checks(s["path"], s["category"], text)
        if truncated:
            fs.append({"path": s["path"], "category": s["category"], "rule": "truncated", "severity": "low", "line": 1,
                       "message": "file larger than %d bytes; only the start was scanned" % MAX_BYTES, "excerpt": ""})
        findings.extend(fs)
    return surfaces, redact(findings)


def print_findings(surfaces, findings, as_json):
    if as_json:
        print(json.dumps({"surfaces": surfaces, "findings": findings}, indent=2, ensure_ascii=False))
        return
    counts = {}
    for f in findings:
        counts[f["severity"]] = counts.get(f["severity"], 0) + 1
    print("%d surfaces, %d findings (high %d, medium %d, low %d)" % (len(surfaces), len(findings), counts.get("high", 0),
                                                                     counts.get("medium", 0), counts.get("low", 0)))
    for f in sorted(findings, key=lambda f: (-SEV_RANK[f["severity"]], f["path"], f["line"])):
        print("  [%s] %s:%d %s - %s" % (f["severity"].upper(), f["path"], f["line"], f["rule"], f["message"]))
        if f["excerpt"]:
            print("        %s" % f["excerpt"].replace("\n", " ")[:140])


def exit_code(findings, fail_on):
    if not fail_on:
        return 0
    return 1 if any(SEV_RANK[f["severity"]] >= SEV_RANK[fail_on] for f in findings) else 0


def inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def cmd_discover(a):
    s = discover(a.root)
    if a.json:
        print(json.dumps(s, indent=2))
    else:
        by = {}
        for x in s:
            by.setdefault(x["category"], []).append(x["path"])
        print("%d surfaces under %s" % (len(s), os.path.abspath(a.root)))
        for cat in sorted(by):
            print("\n%s (%d)" % (cat, len(by[cat])))
            for p in by[cat]:
                print("  " + p)
    return 0


def cmd_scan(a):
    surfaces, findings = scan_root(a.root, a.max_tokens)
    print_findings(surfaces, findings, a.json)
    return exit_code(findings, a.fail_on)


def cmd_scan_file(a):
    findings = []
    for p in a.files:
        data, text, _ = read_text(p)
        findings.extend(scan_text(text, p, a.category, a.max_tokens) + json_checks(p, a.category, text))
    print_findings([{"path": p, "category": a.category} for p in a.files], redact(findings), a.json)
    return exit_code(findings, a.fail_on)


def manifest(root):
    out = {}
    for s in discover(root):
        with open(os.path.join(root, s["path"]), "rb") as fh:
            out[s["path"]] = {"category": s["category"], "sha256": hashlib.sha256(fh.read()).hexdigest()}
    return out


def cmd_lock(a):
    if inside(a.out, a.root):
        raise SystemExit("Refusing to write the manifest inside the scanned tree; choose a path outside %s" % a.root)
    m = manifest(a.root)
    d = os.path.dirname(os.path.abspath(a.out))
    if not os.path.isdir(d):
        os.makedirs(d)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump({"root": os.path.abspath(a.root), "surfaces": m}, fh, indent=2, sort_keys=True)
    print("locked %d surfaces -> %s" % (len(m), a.out))
    return 0


def cmd_verify(a):
    with open(a.manifest, encoding="utf-8") as fh:
        old = json.load(fh)["surfaces"]
    new = manifest(a.root)
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(p for p in set(new) & set(old) if new[p]["sha256"] != old[p]["sha256"])
    findings = []
    for p in added + changed:
        data, text, _ = read_text(os.path.join(a.root, p))
        findings.extend(scan_text(text, p, new[p]["category"], a.max_tokens) + json_checks(p, new[p]["category"], text))
    findings = redact(findings)
    if a.json:
        print(json.dumps({"added": added, "changed": changed, "removed": removed, "findings": findings}, indent=2))
    else:
        if not (added or changed or removed):
            print("no changes to %d surfaces" % len(new))
        for label, items in (("NEW", added), ("CHANGED", changed), ("REMOVED", removed)):
            for p in items:
                print("%-8s %s (%s)" % (label, p, (new.get(p) or old.get(p))["category"]))
        if findings:
            print()
            print_findings([], findings, False)
    return 1 if (added or changed or removed) else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Audit files that agents load or run automatically.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("discover")
    p.add_argument("root")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("scan")
    p.add_argument("root")
    p.add_argument("--json", action="store_true")
    p.add_argument("--fail-on", choices=["high", "medium", "low"])
    p.add_argument("--max-tokens", type=int, default=6000)
    p = sub.add_parser("scan-file")
    p.add_argument("files", nargs="+")
    p.add_argument("--category", default="instructions")
    p.add_argument("--json", action="store_true")
    p.add_argument("--fail-on", choices=["high", "medium", "low"])
    p.add_argument("--max-tokens", type=int, default=6000)
    p = sub.add_parser("lock")
    p.add_argument("root")
    p.add_argument("--out", required=True)
    p = sub.add_parser("verify")
    p.add_argument("root")
    p.add_argument("--manifest", required=True)
    p.add_argument("--json", action="store_true")
    p.add_argument("--max-tokens", type=int, default=6000)
    a = ap.parse_args(argv)
    handlers = {"discover": cmd_discover, "scan": cmd_scan, "scan-file": cmd_scan_file, "lock": cmd_lock, "verify": cmd_verify}
    if a.cmd not in handlers:
        ap.print_help()
        return 0
    return handlers[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
