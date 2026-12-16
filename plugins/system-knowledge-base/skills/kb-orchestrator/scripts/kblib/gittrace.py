"""Git history trace (read-only).

* maps issue keys found in commit subjects to repositories, folders and files
  (the code-first bridge between Jira and the code)
* change activity per repository and per top-level folder (hot spots)
No author names or e-mails are recorded."""

import re
from collections import Counter, defaultdict

from .common import git, is_git_repo, now_iso, read_json, write_json
from .snapshot import git_source

KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9})-(\d{1,6})\b")
FALSE_PROJECTS = {"UTF", "ISO", "SHA", "RFC", "HTTP", "TLS", "SSL", "AES", "RSA", "CVE", "X", "MD", "IE", "ES", "EC", "GMT", "UTC", "CP", "WIN", "PR", "MR", "JDK", "JSR", "PEP", "ECMA", "OAUTH"}


def run_git_trace(ws, max_commits=20000):
    cfg = ws.config()
    max_commits = int(cfg.get("git_max_commits", max_commits))
    jira = read_json(ws.p("jira", "issues.json"), {}) or {}
    known_projects = set((jira.get("projects") or {}).keys()) | set(cfg.get("jira_project_keys", []) or [])
    keys = defaultdict(lambda: {"repos": Counter(), "dirs": Counter(), "files": Counter(), "commits": 0, "first": None, "last": None, "subjects": []})
    activity = {}
    for r in ws.repos():
        src, ref = git_source(r)
        if not is_git_repo(src):
            activity[r["name"]] = {"git": False}
            continue
        log = git(src, "log", ref, "--no-merges", "-n", str(max_commits), "--date=short", "--pretty=format:@@@%H\x1f%ad\x1f%s", "--name-only", timeout=600) or ""
        commits = 0
        dir_changes = Counter()
        dates = []
        for block in log.split("@@@"):
            if not block.strip():
                continue
            head, _, files = block.partition("\n")
            parts = head.split("\x1f")
            if len(parts) < 3:
                continue
            sha, date, subject = parts[0], parts[1], parts[2]
            commits += 1
            dates.append(date)
            flist = [f for f in files.split("\n") if f.strip()]
            for f in flist:
                top = "/".join(f.split("/")[:2]) if "/" in f else "."
                dir_changes[top] += 1
            for pk, num in KEY_RE.findall(subject):
                if pk in FALSE_PROJECTS:
                    continue
                if known_projects and pk not in known_projects:
                    continue
                k = "%s-%s" % (pk, num)
                e = keys[k]
                e["commits"] += 1
                e["repos"][r["name"]] += 1
                for f in flist:
                    e["files"][r["name"] + ":" + f] += 1
                    e["dirs"][r["name"] + ":" + ("/".join(f.split("/")[:3]) if "/" in f else ".")] += 1
                e["first"] = min(filter(None, [e["first"], date])) if e["first"] else date
                e["last"] = max(filter(None, [e["last"], date])) if e["last"] else date
                if len(e["subjects"]) < 5:
                    e["subjects"].append({"repo": r["name"], "commit": sha[:12], "date": date, "subject": subject[:200]})
        authors = git(src, "shortlog", "-sn", "--no-merges", ref) or ""
        activity[r["name"]] = {
            "git": True, "commits_scanned": commits, "first_date": min(dates) if dates else None, "last_date": max(dates) if dates else None,
            "distinct_authors": len([l for l in authors.splitlines() if l.strip()]),
            "hot_spots": [{"dir": d, "changes": n} for d, n in dir_changes.most_common(25)],
        }
    out_keys = {}
    for k, v in keys.items():
        out_keys[k] = {"repos": dict(v["repos"]), "dirs": [d for d, _ in v["dirs"].most_common(15)], "files": [f for f, _ in v["files"].most_common(40)],
                       "commits": v["commits"], "first": v["first"], "last": v["last"], "subjects": v["subjects"]}
    write_json(ws.p("git", "trace.json"), {"generated_at": now_iso(), "issue_keys": out_keys, "activity": activity}, indent=1)
    ws.mark_phase("git-trace", "done", issue_keys=len(out_keys))
    print("git-trace: %d issue keys linked to code through commit messages; activity for %d repositories" % (len(out_keys), len(activity)))
    return out_keys
