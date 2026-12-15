#!/usr/bin/env python3
"""kbtool - command-line toolkit behind the kb-* skills.

Standard library only (Python 3.8+). Every command is read-only towards the
analysed repositories; all output goes to the workspace directory.

    kbtool.py --workspace WS init --config kb.config.json
    kbtool.py --workspace WS census | scan | stitch | ingest-docs | ingest-jira | git-trace
    kbtool.py --workspace WS plan --phase code            # write work packets
    kbtool.py --workspace WS next --phase code --n 8      # claim packets for a wave
    kbtool.py --workspace WS check --phase code [--finalize]
    kbtool.py --workspace WS merge | validate | report | status
    kbtool.py --workspace WS facts --packet code-x-001 [--category endpoint]
    kbtool.py --workspace WS search "refund approval"
    kbtool.py --workspace WS kb --id PRC-order-to-cash | --collection apis --system orders
    kbtool.py check-output path/to/output.json [--phase code]
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kblib import __version__  # noqa: E402
from kblib.common import (  # noqa: E402
    COLLECTIONS, Workspace, eprint, git_stamp, is_git_repo, make_id, now_iso, read_json, read_jsonl, write_json,
)


# --------------------------------------------------------------------------
# init
# --------------------------------------------------------------------------

def _discover(cfg):
    repos = []
    seen = set()

    def add(path, name=None, role=None, notes=None, aliases=None, display=None):
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(path):
            eprint("warning: repository path not found: %s" % path)
            return
        n = re.sub(r"[^A-Za-z0-9_.\-]+", "-", name or os.path.basename(path.rstrip("/"))) or "repo"
        base, i = n, 2
        while n.lower() in seen:
            n = "%s-%d" % (base, i)
            i += 1
        seen.add(n.lower())
        repos.append({"name": n, "path": path, "role": role or "unknown", "notes": notes or "", "aliases": aliases or [], "display_name": display})

    for r in cfg.get("repos", []) or []:
        if isinstance(r, str):
            r = {"path": r}
        add(r["path"], r.get("name"), r.get("role"), r.get("notes"), r.get("aliases"), r.get("display_name"))
    known = {r["path"] for r in repos}
    for root in cfg.get("repo_roots", []) or []:
        if isinstance(root, str):
            root = {"path": root}
        rp = os.path.abspath(os.path.expanduser(root["path"]))
        role = root.get("role", "unknown")
        roles = root.get("roles", {})
        exclude = set(root.get("exclude", []))
        include = set(root.get("include", []))
        if not os.path.isdir(rp):
            eprint("warning: repo root not found: %s" % rp)
            continue
        found = []
        for d1 in sorted(os.listdir(rp)):
            p1 = os.path.join(rp, d1)
            if not os.path.isdir(p1) or d1.startswith(".") or d1 in exclude or (include and d1 not in include):
                continue
            if is_git_repo(p1):
                found.append((p1, d1))
                continue
            nested = [d2 for d2 in sorted(os.listdir(p1)) if os.path.isdir(os.path.join(p1, d2)) and is_git_repo(os.path.join(p1, d2))]
            if nested:
                found += [(os.path.join(p1, d2), d2) for d2 in nested if d2 not in exclude]
            else:
                found.append((p1, d1))
        if not found and is_git_repo(rp):
            found = [(rp, os.path.basename(rp))]
        for p, n in found:
            if p not in known:
                add(p, n, roles.get(n, role))
                known.add(p)
    return repos


def cmd_init(ws, args):
    cfg_path = os.path.abspath(args.config) if args.config else str(ws.config_path)
    cfg = read_json(cfg_path)
    if cfg is None:
        raise SystemExit("config not found: %s (see templates/kb-config.example.json)" % cfg_path)
    ws.root.mkdir(parents=True, exist_ok=True)
    if os.path.abspath(cfg_path) != str(ws.config_path):
        write_json(ws.config_path, cfg)
    repos = _discover(cfg)
    if not repos:
        raise SystemExit("no repositories found - set 'repos' and/or 'repo_roots' in the config")
    for r in repos:
        rp = os.path.realpath(r["path"])
        if str(os.path.realpath(ws.root)).startswith(rp + os.sep) or os.path.realpath(ws.root) == rp:
            raise SystemExit("workspace %s is inside repository %s - choose a workspace outside every analysed repository" % (ws.root, r["path"]))
    st = ws.state()
    st.update({"tool_version": __version__, "created_at": st.get("created_at") or now_iso(), "updated_at": now_iso(),
               "tools_dir": os.path.dirname(os.path.abspath(__file__)), "repos": repos})
    st["readonly_snapshot"] = {r["name"]: git_stamp(r["path"]) for r in repos}
    st.setdefault("phases", {})
    ws.save_state(st)
    ws.mark_phase("init", "done", repos=len(repos))
    print("init: workspace %s - %d repositories" % (ws.root, len(repos)))
    for r in repos:
        snap = st["readonly_snapshot"][r["name"]]
        print("  - %-32s role=%-14s %s %s" % (r["name"], r["role"], (snap.get("commit") or "no-git")[:12], r["path"]))
    write_progress(ws)


# --------------------------------------------------------------------------
# progress
# --------------------------------------------------------------------------

PHASE_ORDER = ["init", "census", "scan", "index", "stitch", "ingest-docs", "ingest-jira", "git-trace", "insights", "code", "integration", "docs", "jira",
               "capability", "process", "lifecycle", "context", "verify", "narrative", "merge", "validate", "report"]


def write_progress(ws):
    st = ws.state()
    lines = ["# Knowledge base build - progress", "", "Workspace: `%s`  " % ws.root, "Updated: %s" % now_iso(), "",
             "| Phase | Status | Packets done / total | Notes |", "|---|---|---|---|"]
    for ph in PHASE_ORDER:
        p = (st.get("phases") or {}).get(ph)
        if not p:
            lines.append("| %s | - | | |" % ph)
            continue
        pk = p.get("packets") or {}
        done = sum(1 for x in pk.values() if x.get("status") == "done")
        failed = sum(1 for x in pk.values() if x.get("status") == "failed")
        extra = ", ".join("%s=%s" % (k, v) for k, v in p.items() if k not in ("status", "updated_at", "packets", "planned_at") and not isinstance(v, (dict, list)))
        lines.append("| %s | %s | %s | %s |" % (ph, p.get("status"), ("%d / %d%s" % (done, len(pk), (" (%d failed)" % failed) if failed else "")) if pk else "", extra))
    lines += ["", "Repositories: %d" % len(st.get("repos", [])), ""]
    (ws.root / "PROGRESS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_status(ws, args):
    write_progress(ws)
    print((ws.root / "PROGRESS.md").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# phase commands
# --------------------------------------------------------------------------

def _only(args):
    return [x.strip() for x in args.repos.split(",")] if getattr(args, "repos", None) else None


def cmd_census(ws, args):
    from kblib.census import run_census
    run_census(ws, _only(args))
    write_progress(ws)


def cmd_scan(ws, args):
    from kblib.scanner import run_scan
    run_scan(ws, _only(args), jobs=args.jobs)
    write_progress(ws)


def cmd_stitch(ws, args):
    from kblib.stitch import run_stitch
    run_stitch(ws)
    write_progress(ws)


def cmd_ingest_docs(ws, args):
    from kblib.docs import run_ingest_docs
    run_ingest_docs(ws)
    write_progress(ws)


def cmd_ingest_jira(ws, args):
    from kblib.jira import run_ingest_jira
    run_ingest_jira(ws)
    write_progress(ws)


def cmd_git_trace(ws, args):
    from kblib.gittrace import run_git_trace
    run_git_trace(ws)
    write_progress(ws)


def cmd_insights(ws, args):
    from kblib.insights import run_insights
    run_insights(ws)
    write_progress(ws)


def cmd_index(ws, args):
    """Code indexes (symbols, references, calls, imports, ranks) for every repository; used by packets and the context toolkit."""
    from kblib.ctx.commands import Session
    s = Session(str(ws.root), quiet=False)
    for idx in s.indexes():
        st = idx["stats"]
        print("index %-28s %5d files %6d symbols ~%d tokens" % (idx["name"], st["files"], st["symbols"], st["tokens"]))
    ws.mark_phase("index", "done", repos=len(s.repos))


def cmd_plan(ws, args):
    from kblib.packets import PLANNERS
    if args.phase not in PLANNERS:
        raise SystemExit("unknown phase %s (one of %s)" % (args.phase, ", ".join(PLANNERS)))
    kw = {}
    if args.phase == "code":
        kw = {"depth": args.depth, "target": args.target_loc}
    pk = PLANNERS[args.phase](ws, **kw) if kw else PLANNERS[args.phase](ws)
    total = sum(p.get("size", 0) or 0 for p in pk)
    print("plan %s: %d packets (total size %s) -> %s" % (args.phase, len(pk), total, ws.p("packets", args.phase)))
    for p in pk[:15]:
        print("  - %-48s %s" % (p["id"], p["title"]))
    if len(pk) > 15:
        print("  ... %d more" % (len(pk) - 15))
    write_progress(ws)


def cmd_next(ws, args):
    from kblib.packets import mark_dispatched, next_packets
    items = next_packets(ws, args.phase, args.n)
    if not args.peek:
        mark_dispatched(ws, args.phase, [pid for pid, _ in items])
    out = [{"id": pid, "brief": p["brief"], "output": p["output"], "title": p["title"]} for pid, p in items]
    print(json.dumps(out, indent=1))
    if not out:
        eprint("no pending packets for phase %s" % args.phase)


def cmd_check(ws, args):
    from kblib.schema import check_phase
    summary, report = check_phase(ws, args.phase, finalize=args.finalize)
    print("check %s: %s" % (args.phase, ", ".join("%s=%d" % kv for kv in summary.items())))
    for pid, what, errs in report[:50]:
        print("  - %s: %s %s" % (pid, what, ("; ".join(errs))[:400]))
    write_progress(ws)


def cmd_check_output(args):
    from kblib.schema import check_file
    errs, warns = check_file(args.file, args.phase)
    for w in warns[:30]:
        print("warning: " + w)
    for e in errs[:60]:
        print("ERROR: " + e)
    print("check-output: %s (%d errors, %d warnings)" % ("OK" if not errs else "FAILED", len(errs), len(warns)))
    sys.exit(1 if errs else 0)


def cmd_merge(ws, args):
    from kblib.merge import run_merge
    run_merge(ws)
    write_progress(ws)


def cmd_validate(ws, args):
    from kblib.validate import run_validate
    run_validate(ws)
    write_progress(ws)


def cmd_report(ws, args):
    from kblib.report.build import build_report
    path = build_report(ws, out=args.out)
    print("report: %s" % path)
    write_progress(ws)


# --------------------------------------------------------------------------
# lookup helpers for agents
# --------------------------------------------------------------------------

def _fact_line(f):
    d = f["data"]
    key = d.get("method", "") + " " + str(d.get("path") or d.get("channel") or d.get("name") or d.get("table") or d.get("value") or d.get("key") or d.get("url") or "")
    return "%s %s:%d %-18s %s" % (f["id"], f["path"], f["line"], f["category"], key.strip()[:140])


def cmd_facts(ws, args):
    rows = []
    if args.packet:
        phase = args.packet.split("-", 1)[0]
        rows = read_jsonl(ws.p("packets", phase, args.packet + ".facts.jsonl"))
    else:
        from kblib.scanner import load_facts
        rows = load_facts(ws, repo=args.repo)
    if args.category:
        cats = set(args.category.split(","))
        rows = [f for f in rows if f["category"] in cats]
    if args.grep:
        rx = re.compile(args.grep, re.I)
        rows = [f for f in rows if rx.search(json.dumps(f["data"])) or rx.search(f["path"]) or rx.search(f.get("snippet", ""))]
    for f in rows[: args.limit]:
        print(json.dumps(f) if args.json else _fact_line(f))
    if len(rows) > args.limit:
        print("... %d more (use --limit)" % (len(rows) - args.limit))


def cmd_search(ws, args):
    term = args.term
    rx = re.compile(re.escape(term), re.I)
    from kblib.scanner import load_facts
    n = 0
    print("== facts")
    for f in load_facts(ws):
        if rx.search(json.dumps(f["data"])) or rx.search(f.get("snippet", "")) or rx.search(f["path"]):
            print("  " + _fact_line(f))
            n += 1
            if n >= args.limit:
                break
    kb = read_json(ws.p("kb", "kb.json"), {}) or {}
    print("== knowledge base")
    n = 0
    for coll in COLLECTIONS:
        for e in kb.get(coll, []):
            blob = " ".join(str(e.get(k, "")) for k in ("key", "name", "description", "statement", "question", "purpose"))
            if rx.search(blob):
                print("  %-10s %-40s %s" % (coll, e["id"], (e.get("name") or e.get("statement") or "")[:100]))
                n += 1
                if n >= args.limit:
                    break
    print("== documents")
    n = 0
    for d in (read_json(ws.p("docs", "index.json"), {}) or {}).get("documents", []):
        tp = d.get("text_path")
        if not tp or not os.path.isfile(tp) or d.get("parse_status") != "parsed":
            continue
        with open(tp, encoding="utf-8", errors="replace") as fh:
            for i, ln in enumerate(fh, 1):
                if rx.search(ln):
                    sec = next((s for s in reversed(d.get("sections", [])) if s["lines"][0] <= i), None)
                    print("  %s %s L%d [%s] %s" % (d["id"], sec["id"] if sec else "", i, (sec or {}).get("title", "")[:40], ln.strip()[:120]))
                    n += 1
                    if n >= args.limit:
                        break
        if n >= args.limit:
            break
    print("== jira")
    n = 0
    for it in (read_json(ws.p("jira", "issues.json"), {}) or {}).get("issues", []):
        if rx.search(it.get("summary") or "") or rx.search(it.get("description") or ""):
            print("  %s [%s/%s] %s" % (it["key"], it.get("type"), it.get("status"), (it.get("summary") or "")[:110]))
            n += 1
            if n >= args.limit:
                break


def cmd_kb(ws, args):
    kb = read_json(ws.p("kb", "kb.json"), {}) or {}
    if args.id:
        for coll in COLLECTIONS:
            for e in kb.get(coll, []):
                if e["id"] == args.id or e.get("key") == args.id:
                    print(json.dumps(dict(e, _collection=coll), indent=1))
                    return
        raise SystemExit("not found: %s" % args.id)
    colls = [args.collection] if args.collection else list(COLLECTIONS)
    for coll in colls:
        items = kb.get(coll, [])
        if args.system:
            s = args.system.lower()
            items = [e for e in items if str(e.get("system", "")).lower() == s or s in [str(x).lower() for x in (e.get("systems") or [])]
                     or str(e.get("from", "")).lower() == s or str(e.get("to", "")).lower() == s or e.get("key", "").lower() == s]
        if not items:
            continue
        print("== %s (%d)" % (coll, len(items)))
        for e in items[: args.limit]:
            print("  %-44s %-12s %s" % (e["id"], e.get("status", ""), (e.get("name") or e.get("statement") or e.get("question") or "")[:110]))


def cmd_id(args):
    print(make_id(args.collection, args.key))


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(prog="kbtool", description="System knowledge base toolkit (v%s)" % __version__)
    ap.add_argument("--workspace", "-w", help="workspace directory (default: $KB_WORKSPACE or cwd)")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("init")
    p.add_argument("--config")
    for name in ("census", "scan"):
        p = sub.add_parser(name)
        p.add_argument("--repos", help="comma separated subset")
        if name == "scan":
            p.add_argument("--jobs", type=int, default=None)
    for name in ("index", "stitch", "ingest-docs", "ingest-jira", "git-trace", "insights", "merge", "validate", "status"):
        sub.add_parser(name)
    p = sub.add_parser("plan")
    p.add_argument("--phase", required=True)
    p.add_argument("--depth", choices=["quick", "standard", "deep"])
    p.add_argument("--target-loc", type=int)
    p = sub.add_parser("next")
    p.add_argument("--phase", required=True)
    p.add_argument("--n", type=int, default=8)
    p.add_argument("--peek", action="store_true")
    p = sub.add_parser("check")
    p.add_argument("--phase", required=True)
    p.add_argument("--finalize", action="store_true", help="mark dispatched packets without output as failed")
    p = sub.add_parser("check-output")
    p.add_argument("file")
    p.add_argument("--phase")
    p = sub.add_parser("report")
    p.add_argument("--out")
    p = sub.add_parser("facts")
    p.add_argument("--packet")
    p.add_argument("--repo")
    p.add_argument("--category")
    p.add_argument("--grep")
    p.add_argument("--limit", type=int, default=400)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("search")
    p.add_argument("term")
    p.add_argument("--limit", type=int, default=40)
    p = sub.add_parser("kb")
    p.add_argument("--id")
    p.add_argument("--collection")
    p.add_argument("--system")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--limit", type=int, default=300)
    p = sub.add_parser("id")
    p.add_argument("collection", choices=list(COLLECTIONS))
    p.add_argument("key")
    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return 2
    if args.cmd == "check-output":
        return cmd_check_output(args)
    if args.cmd == "id":
        return cmd_id(args)
    ws = Workspace(args.workspace or os.environ.get("KB_WORKSPACE") or os.getcwd())
    handler = {
        "init": cmd_init, "census": cmd_census, "scan": cmd_scan, "stitch": cmd_stitch, "ingest-docs": cmd_ingest_docs,
        "ingest-jira": cmd_ingest_jira, "git-trace": cmd_git_trace, "insights": cmd_insights, "index": cmd_index, "plan": cmd_plan, "next": cmd_next, "check": cmd_check,
        "merge": cmd_merge, "validate": cmd_validate, "report": cmd_report, "status": cmd_status, "facts": cmd_facts,
        "search": cmd_search, "kb": cmd_kb,
    }[args.cmd]
    if args.cmd != "init" and not ws.config_path.exists():
        raise SystemExit("workspace %s has no kb.config.json - run init first" % ws.root)
    handler(ws, args)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
