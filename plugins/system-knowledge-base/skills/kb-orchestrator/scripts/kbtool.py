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
    kbtool.py --workspace WS snapshot [--refresh]          # re-resolve master of every repo
    kbtool.py --workspace WS topic --name "refund approval" [--query ...] [--include repo:glob]
    kbtool.py --workspace WS remember --kind instruction "..."  |  recall  |  lesson ...  |  learn  |  suggest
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

    def add(path, name=None, role=None, notes=None, aliases=None, display=None, branch=None, snapshot=None):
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
        rec = {"name": n, "path": path, "role": role or "unknown", "notes": notes or "", "aliases": aliases or [], "display_name": display}
        if branch:
            rec["branch"] = branch  # this repository's analysis branch, instead of the global one
        if snapshot:
            rec["snapshot"] = snapshot
        repos.append(rec)

    for r in cfg.get("repos", []) or []:
        if isinstance(r, str):
            r = {"path": r}
        add(r["path"], r.get("name"), r.get("role"), r.get("notes"), r.get("aliases"), r.get("display_name"), r.get("branch"), r.get("snapshot"))
    known = {r["path"] for r in repos}
    for root in cfg.get("repo_roots", []) or []:
        if isinstance(root, str):
            root = {"path": root}
        rp = os.path.abspath(os.path.expanduser(root["path"]))
        role = root.get("role", "unknown")
        roles = root.get("roles", {})
        branches = root.get("branches", {})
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
                add(p, n, roles.get(n, role), branch=branches.get(n) or root.get("branch"), snapshot=root.get("snapshot"))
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
    mem_dir = os.path.realpath(os.path.expanduser(cfg["memory_dir"])) if cfg.get("memory_dir") else None
    for r in repos:
        rp = os.path.realpath(r["path"])
        if str(os.path.realpath(ws.root)).startswith(rp + os.sep) or os.path.realpath(ws.root) == rp:
            raise SystemExit("workspace %s is inside repository %s - choose a workspace outside every analysed repository" % (ws.root, r["path"]))
        if mem_dir and (mem_dir == rp or mem_dir.startswith(rp + os.sep)):
            raise SystemExit("memory_dir %s is inside repository %s - choose a folder outside every analysed repository" % (mem_dir, r["path"]))
    from kblib.snapshot import snapshot_all
    st = ws.state()
    st["readonly_snapshot"] = {r["name"]: git_stamp(r["path"]) for r in repos}
    repos = snapshot_all(ws, repos, cfg, refresh=getattr(args, "refresh", False))
    st.update({"tool_version": __version__, "created_at": st.get("created_at") or now_iso(), "updated_at": now_iso(),
               "tools_dir": os.path.dirname(os.path.abspath(__file__)), "repos": repos})
    st.setdefault("phases", {})
    ws.save_state(st)
    ws.mark_phase("init", "done", repos=len(repos))
    print("init: workspace %s - %d repositories (analysis branch %s)" % (ws.root, len(repos), cfg.get("analysis_branch", "master")))
    _print_repos(repos)
    from kblib.memory import Memory
    Memory(ws).record_config(cfg, repos)
    write_progress(ws)


def _refuse_inside_repos(ws, path):
    """Outputs never go into an analysed repository: neither the analysed copy nor, when the
    analysis branch was exported, the developer's working copy it came from."""
    ap = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    for r in ws.repos():
        for root in (r.get("path"), r.get("source_path")):
            if root:
                rp = os.path.realpath(root)
                if ap == rp or ap.startswith(rp + os.sep):
                    raise SystemExit("Refusing to write inside analysed repository %s (%s). Choose a path outside it." % (r["name"], ap))
    return ap


def _print_repos(repos):
    for r in repos:
        print("  - %-30s role=%-13s %-14s %-9s %s%s" % (r["name"], r["role"], ((r.get("ref") or "no-git") + "@" + (r.get("commit") or "")[:8]).strip("@"),
                                                      r.get("snapshot", ""), r.get("source_path") or r["path"],
                                                      ("  [!] " + r["ref_warning"]) if r.get("ref_warning") else ""))


def cmd_snapshot(ws, args):
    """Re-resolve the analysis branch of every repository and refresh the exports that moved."""
    from kblib.snapshot import snapshot_all
    st = ws.state()
    before = {r["name"]: r.get("commit") for r in st.get("repos", [])}
    repos = snapshot_all(ws, st.get("repos", []), ws.config(), refresh=args.refresh)
    st["repos"] = repos
    st["readonly_snapshot"] = {r["name"]: git_stamp(r.get("source_path") or r["path"]) for r in repos}
    ws.save_state(st)
    moved = [r["name"] for r in repos if before.get(r["name"]) != r.get("commit")]
    print("snapshot: %d repositories, %d moved since the last snapshot%s" % (len(repos), len(moved), (": " + ", ".join(moved)) if moved else ""))
    _print_repos(repos)
    if moved:
        print("re-run census, scan, index, stitch and insights (or the topic command) so the knowledge base matches the new commits")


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
    if report:
        from kblib.memory import Memory
        n = Memory(ws).learn_from_check(args.phase, report)
        if n:
            print("check: %d problem(s) recorded as lessons; they are added to every new packet" % n)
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
    from kblib.memory import Memory
    run_validate(ws)
    m = Memory(ws)
    n = m.learn()
    sug = m.suggest()
    m.recall()
    print("learn: %d lesson observation(s); %d suggestion(s); briefing at %s" % (n, len(sug), m.p("RECALL.md")))
    write_progress(ws)


def cmd_report(ws, args):
    from kblib.report.build import build_report
    from kblib.memory import Memory
    Memory(ws).suggest()
    if args.out:
        _refuse_inside_repos(ws, args.out)
    path = build_report(ws, out=args.out)
    print("report: %s" % path)
    from kblib.report.topicdoc import build_all_topics
    for t in build_all_topics(ws):
        print("topic document: %s" % t)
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
# memory: saved context, lessons, suggestions
# --------------------------------------------------------------------------

def cmd_remember(ws, args):
    from kblib.memory import Memory
    about = [a.strip() for a in (args.about or "").split(",") if a.strip()]
    Memory(ws).remember(args.kind, " ".join(args.text), about=about, source=args.source, tags=[t for t in (args.tags or "").split(",") if t],
                        supersedes=args.supersedes)


def cmd_correct(ws, args):
    from kblib.memory import Memory
    about = [a.strip() for a in (args.about or "").split(",") if a.strip()]
    Memory(ws).remember("correction", " ".join(args.text), about=about, source=args.source)
    print("the correction becomes an open question on %s at the next merge and a lesson for every new packet" % (", ".join(about) or "the workspace"))


def cmd_context(ws, args):
    from kblib.memory import Memory
    rows = Memory(ws).context(include_superseded=args.all)
    if args.kind:
        rows = [r for r in rows if r["kind"] == args.kind]
    for r in rows[-args.limit:]:
        print("%s %-11s %s%s" % (r["id"], r["kind"], r["text"][:160], ("  [about %s]" % ", ".join(r["about"])) if r.get("about") else ""))


def cmd_lesson(ws, args):
    from kblib.memory import Memory
    m = Memory(ws)
    if args.retire:
        m.retire_lesson(args.retire)
        print("retired %s" % args.retire)
        return
    if not args.lesson:
        raise SystemExit("give --lesson \"what to do instead\" (and --category, --trigger)")
    r = m.add_lesson(args.category, args.trigger or args.lesson, args.lesson, phase=args.phase, source=args.source)
    print("lesson %s (%s, seen %dx)" % (r["id"], r["category"], r["count"]))


def cmd_lessons(ws, args):
    from kblib.memory import Memory
    rows = Memory(ws).lessons(include_retired=args.all)
    if args.phase:
        rows = [r for r in rows if args.phase in (r.get("phases") or [])]
    for r in sorted(rows, key=lambda r: -r.get("count", 1)):
        print("%s %-12s x%-3d %s%s" % (r["id"], r["category"], r.get("count", 1), r["lesson"][:150], "" if r.get("status", "active") == "active" else "  (retired)"))
    if not rows:
        print("no lessons yet")


def cmd_learn(ws, args):
    from kblib.memory import Memory
    m = Memory(ws)
    n = m.learn()
    print("learn: %d observation(s); %d active lessons" % (n, len(m.lessons())))


def cmd_suggest(ws, args):
    from kblib.memory import Memory
    for s in Memory(ws).suggest():
        print("[%s] %-12s %s%s" % (s["priority"], s["kind"], s["text"], ("\n      -> " + s["action"]) if s.get("action") else ""))


def cmd_recall(ws, args):
    from kblib.memory import Memory
    print(Memory(ws).recall(phase=args.phase, hint=args.topic or ""))


def cmd_memory(ws, args):
    from kblib.memory import Memory
    m = Memory(ws)
    if args.action == "export":
        if not args.file:
            raise SystemExit("give a file")
        _refuse_inside_repos(ws, args.file)
        d = m.export(args.file)
        print("exported %d lessons and %d context items to %s" % (len(d["lessons"]), len(d["context"]), args.file))
    elif args.action == "import":
        print("imported %d items" % m.import_(args.file))
    else:
        print("memory folder: %s" % m.dir)
        print("context items: %d, lessons: %d" % (len(m.context()), len(m.lessons())))


def cmd_topic(ws, args):
    """Deep-dive one topic (ad hoc subject) or one section (path scope) across every repository."""
    from kblib.topic import run_topic
    if not ws.p("scan", "facts").exists():
        raise SystemExit("no scanner facts yet - run census, scan, index, stitch and insights first (see kb-orchestrator)")
    if args.refresh:
        from kblib.snapshot import snapshot_all
        st = ws.state()
        before = {r["name"]: r.get("commit") for r in st.get("repos", [])}
        st["repos"] = snapshot_all(ws, st.get("repos", []), ws.config(), refresh=True)
        ws.save_state(st)
        moved = [r["name"] for r in st["repos"] if before.get(r["name"]) != r.get("commit")]
        if moved:
            print("analysis branch moved in %s: refreshing scan, index, stitch and insights" % ", ".join(moved))
            for c in ("scan", "index", "stitch", "insights"):
                main(["--workspace", str(ws.root), c])
    if not ws.p("insights", "data_model.json").exists():
        eprint("note: no insights/data_model.json - run 'insights' for the data dictionary and state machines in the topic")
    fp, packets = run_topic(ws, args.name, query=args.query, includes=args.include, excludes=args.exclude, seeds=args.seed,
                            depth=args.depth, plan=not args.no_plan)
    imp = fp["impact"]
    print("topic '%s' (%s): %d systems, %d files, %d functions, %d tables, %d state machines, %d jobs" % (
        fp["name"], fp["mode"], len(fp["systems"]), len(fp["code"]), sum(len(f["functions"]) for f in fp["code"]), len(fp["tables"]),
        len(fp["state_machines"]), len(fp["jobs"])))
    print("impact: %s blast radius %s" % (imp["summary"], imp["blast_radius"].upper()))
    for s in fp["systems"][:12]:
        print("  - %-28s %-14s %4d files %5d functions" % (s["name"], s.get("role") or "-", s["files"], s["functions"]))
    if imp["other_systems"]:
        print("  connected: %s" % ", ".join(imp["other_systems"]))
    for g in fp["gaps"][:8]:
        print("  gap: %s %s (%s)" % (g["id"], g["name"][:90], g["status"]))
    print("footprint: %s" % ws.p("topics", fp["slug"], "footprint.md"))
    if packets:
        print("packets: %d topic analyst packet(s) - dispatch with 'next --phase topic', then 'check --phase topic', 'merge', 'topic --name ... --no-plan' "
              "or 'report' to refresh the document" % len(packets))
    from kblib.report.topicdoc import build_topic_report
    print("document: %s" % build_topic_report(ws, fp["slug"]))
    write_progress(ws)


def cmd_topics(ws, args):
    from kblib.common import read_json as _rj
    idx = _rj(ws.p("topics", "index.json"), {"topics": []}) or {"topics": []}
    cur = {r["name"]: r.get("commit") for r in ws.repos()}
    if not idx["topics"]:
        print("no topics analysed yet - run: topic --name \"<subject>\" [--include repo:glob]")
    for t in idx["topics"]:
        stale = [s for s, c in (t.get("commits") or {}).items() if c and cur.get(s) and cur[s] != c]
        print("%-36s %-8s %-7s %s  %s%s" % (t["name"][:36], t.get("mode", "topic"), t.get("blast_radius", "-"), t.get("generated_at", "")[:16],
                                            ", ".join(t.get("systems", [])[:5]), ("  STALE: " + ", ".join(stale)) if stale else ""))
        p = ws.p("report", "topics", t["slug"] + ".html")
        if p.exists():
            print("    %s" % p)


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(prog="kbtool", description="System knowledge base toolkit (v%s)" % __version__)
    ap.add_argument("--workspace", "-w", help="workspace directory (default: $KB_WORKSPACE or cwd)")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("init")
    p.add_argument("--config")
    p.add_argument("--refresh", action="store_true", help="re-export every snapshot even if the commit did not move")
    p = sub.add_parser("snapshot", help="re-resolve the analysis branch (master) of every repository and refresh moved exports")
    p.add_argument("--refresh", action="store_true")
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
    from kblib.memory import CONTEXT_KINDS
    p = sub.add_parser("remember", help="save context given by a person (scope, instruction, fact, correction, decision, glossary, preference, topic, feedback)")
    p.add_argument("text", nargs="+")
    p.add_argument("--kind", choices=CONTEXT_KINDS, default="instruction")
    p.add_argument("--about", help="comma-separated KB ids, systems or topics")
    p.add_argument("--tags")
    p.add_argument("--source", default="user")
    p.add_argument("--supersedes", help="id of an earlier item this one replaces")
    p = sub.add_parser("correct", help="record a correction from a person (verified against code before it changes the knowledge base)")
    p.add_argument("text", nargs="+")
    p.add_argument("--about", required=True)
    p.add_argument("--source", default="user")
    p = sub.add_parser("context", help="list saved context")
    p.add_argument("--kind")
    p.add_argument("--all", action="store_true")
    p.add_argument("--limit", type=int, default=200)
    p = sub.add_parser("lesson", help="record a lesson (what went wrong and what to do instead) or retire one")
    p.add_argument("--category", default="analysis")
    p.add_argument("--trigger")
    p.add_argument("--lesson")
    p.add_argument("--phase")
    p.add_argument("--source", default="agent")
    p.add_argument("--retire")
    p = sub.add_parser("lessons")
    p.add_argument("--phase")
    p.add_argument("--all", action="store_true")
    sub.add_parser("learn", help="harvest lessons from validation, packet checks, verifier verdicts and snapshots")
    sub.add_parser("suggest", help="what to analyse or fix next")
    p = sub.add_parser("recall", help="print and write the briefing a new session reads first")
    p.add_argument("--phase")
    p.add_argument("--topic")
    p = sub.add_parser("memory", help="show, export or import saved lessons and context")
    p.add_argument("action", choices=["show", "export", "import"], nargs="?", default="show")
    p.add_argument("file", nargs="?")
    p = sub.add_parser("topic", help="deep-dive a topic or a section of the estate: footprint, impact, packets, document")
    p.add_argument("--name", required=True)
    p.add_argument("--query", help="extra search words (default: the name)")
    p.add_argument("--include", action="append", default=[], help="scope as repo:glob (repeatable), e.g. billing-core:src/billing/**")
    p.add_argument("--exclude", action="append", default=[])
    p.add_argument("--seed", action="append", default=[], help="known starting points: KB ids, symbols, table names, routes")
    p.add_argument("--depth", type=int, default=2, help="call-graph hops to follow from the seeds")
    p.add_argument("--refresh", action="store_true", help="refresh snapshots first if the analysis branch moved")
    p.add_argument("--no-plan", action="store_true", help="footprint and impact only; do not write analyst packets")
    p = sub.add_parser("topics", help="list analysed topics")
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
        "search": cmd_search, "kb": cmd_kb, "snapshot": cmd_snapshot,
        "remember": cmd_remember, "correct": cmd_correct, "context": cmd_context, "lesson": cmd_lesson, "lessons": cmd_lessons,
        "learn": cmd_learn, "suggest": cmd_suggest, "recall": cmd_recall, "memory": cmd_memory, "topic": cmd_topic, "topics": cmd_topics,
    }[args.cmd]
    if args.cmd != "init" and not ws.config_path.exists():
        raise SystemExit("workspace %s has no kb.config.json - run init first" % ws.root)
    if args.cmd not in ("status", "context", "lessons", "recall", "memory", "topics", "facts", "search", "kb"):
        from kblib.memory import Memory
        Memory(ws).journal(args.cmd, list(argv if argv is not None else sys.argv[1:]))
    handler(ws, args)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
