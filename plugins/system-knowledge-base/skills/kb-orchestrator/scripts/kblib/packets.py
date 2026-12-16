"""Work-packet planning for the agent swarm.

A packet is a self-contained assignment for one sub-agent: a markdown brief
(what to read, what to produce, where to write it) plus optional input files.
Packets are planned deterministically from the census, scan, stitch, docs and
Jira outputs so that every repository directory, document and issue is
assigned to exactly one analyst and nothing is silently skipped.

Phases and their packet granularity:
  census       one packet per repository (repository profile)
  code         one packet per ~N lines of code (directory-tree bin packing)
  integration  one packet per system pair / external system / channel group
  docs         one packet per batch of document sections
  jira         one packet per batch of issues (grouped by epic)
  capability   one packet per system (domain analysts)
  process      one packet per business process to trace end-to-end
  verify       one packet per batch of high-impact claims
  narrative    one packet per report section group
"""

import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

from .common import now_iso, read_json, read_jsonl, write_json, write_jsonl

SKILLS_ROOT = Path(__file__).resolve().parents[3]

BRIEFS = {
    "census": SKILLS_ROOT / "kb-census" / "references" / "repo-profiler-brief.md",
    "code": SKILLS_ROOT / "kb-code-mining" / "references" / "code-miner-brief.md",
    "integration": SKILLS_ROOT / "kb-integration-mapping" / "references" / "integration-tracer-brief.md",
    "docs": SKILLS_ROOT / "kb-docs-ingestion" / "references" / "doc-analyst-brief.md",
    "jira": SKILLS_ROOT / "kb-docs-ingestion" / "references" / "jira-analyst-brief.md",
    "capability": SKILLS_ROOT / "kb-functional-synthesis" / "references" / "domain-analyst-brief.md",
    "process": SKILLS_ROOT / "kb-functional-synthesis" / "references" / "process-tracer-brief.md",
    "lifecycle": SKILLS_ROOT / "kb-lifecycle-audit" / "references" / "lifecycle-auditor-brief.md",
    "context": SKILLS_ROOT / "kb-context-map" / "references" / "context-mapper-brief.md",
    "context-guide": SKILLS_ROOT / "kb-context-map" / "references" / "system-guide-brief.md",
    "verify": SKILLS_ROOT / "kb-verification" / "references" / "verifier-brief.md",
    "narrative": SKILLS_ROOT / "kb-html-report" / "references" / "narrative-writer-brief.md",
    "topic": SKILLS_ROOT / "kb-topic-analysis" / "references" / "topic-analyst-brief.md",
}
SCHEMA_DOC = SKILLS_ROOT / "kb-orchestrator" / "references" / "kb-schema.md"
EVIDENCE_DOC = SKILLS_ROOT / "kb-orchestrator" / "references" / "evidence-model.md"
KBTOOL = SKILLS_ROOT / "kb-orchestrator" / "scripts" / "kbtool.py"

DEPTH_TARGET_LOC = {"quick": 40000, "standard": 15000, "deep": 6000}

TYPE_PRIORITY = {
    "infrastructure": 0, "api-gateway": 1, "frontend-web-app": 2, "full-stack-application": 2, "mobile-app": 2,
    "server-rendered-web-app": 3, "backend-service": 3, "application": 3, "mainframe-application": 3,
    "serverless-functions": 3, "batch-worker": 4, "data-pipeline": 4, "database": 4, "library": 5, "documentation-or-config": 6,
}
ROLE_PRIORITY = {"core": 0, "adjacent": 1, "upstream": 2, "downstream": 2, "shared-library": 3, "infrastructure": 3}

ANALYSABLE_KINDS = {"source", "manifest", "contract", "deploy", "migration", "i18n", "other"}
NON_CODE_LANGS = {"markdown", "rst", "asciidoc", "text", "csv", "other", "css", "notebook"}


def _packet_md(ws, phase, pid, title, sections, out_path, brief_key=None):
    brief = BRIEFS[brief_key or phase]
    lines = [
        "# Work packet %s - %s" % (pid, title), "",
        "| Field | Value |", "|---|---|",
        "| Phase | `%s` |" % phase,
        "| Packet | `%s` |" % pid,
        "| Workspace | `%s` |" % ws.root,
        "| Brief (read first, follow exactly) | `%s` |" % brief,
        "| KB schema | `%s` |" % SCHEMA_DOC,
        "| Evidence model | `%s` |" % EVIDENCE_DOC,
        "| Toolkit | `python3 %s --workspace %s <command>` |" % (KBTOOL, ws.root),
        "| **Write your output to** | `%s` |" % out_path,
        "",
        "Rules that override everything else: repositories are read-only (no edits, builds, installs or test runs); "
        "every claim cites evidence; anything you could not confirm in code is labelled, never smoothed over; "
        "secrets are never copied. When finished, validate with `kbtool.py check-output %s` and reply with at most "
        "12 lines: counts of what you produced and the most important open questions." % out_path,
        "",
    ]
    for heading, body in sections:
        lines.append("## " + heading)
        lines.append("")
        lines.append(body.rstrip())
        lines.append("")
    try:
        from .memory import Memory
        mem = Memory(ws).brief_section(phase, title + " " + " ".join(b[:400] for _, b in sections))
    except Exception:  # memory must never block planning
        mem = None
    if mem:
        lines += ["## Saved context and lessons learned", "", mem, ""]
    return "\n".join(lines)


def _register(ws, phase, packets):
    st = ws.state()
    ph = st.setdefault("phases", {}).setdefault(phase, {})
    old = ph.get("packets", {})
    new = {}
    for p in packets:
        prev = old.get(p["id"], {})
        new[p["id"]] = {
            "status": prev.get("status", "pending") if prev.get("fingerprint") == p.get("fingerprint") else "pending",
            "attempts": prev.get("attempts", 0), "brief": p["brief"], "output": p["output"], "title": p["title"],
            "fingerprint": p.get("fingerprint"), "size": p.get("size"),
        }
    ph["packets"] = new
    ph["planned_at"] = now_iso()
    ph["status"] = "planned"
    st["phases"][phase] = ph
    ws.save_state(st)
    write_json(ws.p("packets", phase, "index.json"), {"phase": phase, "planned_at": now_iso(), "packets": packets})
    return packets


def _repo_order(ws):
    census = {c["name"]: c for c in (read_json(ws.p("census", "census.json"), {}) or {}).get("repos", [])}

    def key(r):
        c = census.get(r["name"], {})
        return (TYPE_PRIORITY.get(c.get("type"), 5), ROLE_PRIORITY.get(r.get("role", "unknown"), 4), r["name"])
    return sorted(ws.repos(), key=key)


# --------------------------------------------------------------------------
# census packets
# --------------------------------------------------------------------------


def plan_census(ws):
    packets = []
    for r in _repo_order(ws):
        pid = "census-%s" % r["name"]
        out = ws.p("raw", "census", pid + ".json")
        prof = ws.p("census", "repos", r["name"] + ".json")
        body = [
            ("Repository", "* Name: `%s`\n* Path: `%s`\n* Declared role: `%s`\n* Notes from the requester: %s\n* Census profile (machine-generated): `%s`\n"
             "* Candidate facts for this repo: `%s`" % (r["name"], r["path"], r.get("role", "unknown"), r.get("notes") or "-", prof,
                                                     ws.p("scan", "facts", r["name"] + ".jsonl"))),
            ("Task", "Produce the repository profile described in the brief: what this application is, its runtime units, "
                     "entry points, main modules, external dependencies and the names other systems use for it. "
                     "Lightweight pass: read the census profile, README/manifests, entry points and a sample of facts; do not read every file."),
        ]
        md = _packet_md(ws, "census", pid, "Repository profile: %s" % r["name"], body, out)
        path = ws.p("packets", "census", pid + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(md, encoding="utf-8")
        packets.append({"id": pid, "title": "Profile %s" % r["name"], "brief": str(path), "output": str(out),
                        "repo": r["name"], "fingerprint": r["path"], "size": 1})
    return _register(ws, "census", packets)


# --------------------------------------------------------------------------
# code packets - directory tree bin packing
# --------------------------------------------------------------------------


def _weighted_loc(row):
    if row.get("kind") == "test":
        return 0
    if row.get("lang") in NON_CODE_LANGS:
        return 0
    if row.get("kind") == "i18n":
        return min(row.get("loc", 0), 200)
    if row.get("lang") in ("json", "yaml", "xml", "properties") and row.get("kind") not in ("contract", "deploy", "migration", "manifest"):
        return min(row.get("loc", 0), 400)
    return row.get("loc", 0)


def _units(files, target):
    """Split a repo file list into directory units no bigger than target."""
    tree = defaultdict(int)
    direct = defaultdict(list)
    for f in files:
        w = _weighted_loc(f)
        if w <= 0:
            continue
        parts = f["path"].split("/")
        d = "/".join(parts[:-1])
        direct[d].append((f["path"], w))
        for i in range(len(parts)):
            tree["/".join(parts[:i])] += w
    children = defaultdict(set)
    for d in list(tree.keys()):
        if d:
            parent = "/".join(d.split("/")[:-1])
            children[parent].add(d)

    units = []

    def visit(d):
        size = tree.get(d, 0)
        if size == 0:
            return
        if size <= target or not children.get(d):
            units.append({"selector": (d + "/**") if d else "**", "loc": size, "dir": d})
            return
        own = sum(w for _, w in direct.get(d, []))
        if own:
            units.append({"selector": (d + "/*") if d else "*", "loc": own, "dir": d})
        for c in sorted(children[d]):
            visit(c)
    visit("")
    return units


def _selector_match(path, sel):
    if sel == "**":
        return True
    if sel == "*":
        return "/" not in path
    if sel.endswith("/**"):
        return path.startswith(sel[:-3] + "/")
    if sel.endswith("/*"):
        base = sel[:-2]
        return path.startswith(base + "/") and "/" not in path[len(base) + 1:]
    return path == sel


def _orientation(ws, repo, paths, budget=900):
    """Repository map centred on the packet's files, when 'kbtool index' has run."""
    from .ctx import index as CI
    from .ctx import maps as CM
    idx = read_json(ws.p("ctx", repo, "index.json"))
    if not idx or idx.get("version") != CI.INDEX_VERSION:
        return None
    return CM.repo_map(idx, budget, [p for p in paths if p in idx["files"]][:300], ())


def plan_code(ws, depth=None, target=None):
    cfg = ws.config()
    depth = depth or cfg.get("depth", "standard")
    target = int(target or cfg.get("packet_target_loc") or DEPTH_TARGET_LOC.get(depth, 15000))
    packets = []
    for r in _repo_order(ws):
        files = read_jsonl(ws.p("census", "files", r["name"] + ".jsonl"))
        if not files:
            continue
        facts = read_jsonl(ws.p("scan", "facts", r["name"] + ".jsonl"))
        units = _units(files, target)
        bins, cur, cur_loc = [], [], 0
        for u in units:
            if cur and cur_loc + u["loc"] > target:
                bins.append(cur)
                cur, cur_loc = [], 0
            cur.append(u)
            cur_loc += u["loc"]
        if cur:
            bins.append(cur)
        profile = read_json(ws.p("census", "repos", r["name"] + ".json"), {}) or {}
        for i, b in enumerate(bins, 1):
            pid = "code-%s-%03d" % (r["name"], i)
            sels = [u["selector"] for u in b]
            loc = sum(u["loc"] for u in b)
            pf = [f for f in facts if any(_selector_match(f["path"], s) for s in sels)]
            pfiles = [f for f in files if any(_selector_match(f["path"], s) for s in sels) and _weighted_loc(f) > 0]
            facts_path = ws.p("packets", "code", pid + ".facts.jsonl")
            write_jsonl(facts_path, pf)
            files_path = ws.p("packets", "code", pid + ".files.txt")
            files_path.parent.mkdir(parents=True, exist_ok=True)
            files_path.write_text("\n".join("%6d  %s" % (f.get("loc", 0), f["path"]) for f in sorted(pfiles, key=lambda x: x["path"])), encoding="utf-8")
            counts = Counter(f["category"] for f in pf)
            out = ws.p("raw", "code", pid + ".json")
            body = [
                ("Scope", "* Repository: `%s` at `%s` (declared role `%s`, census type `%s`)\n* Commit: `%s`\n* Directories assigned to you (`**` = whole subtree, `*` = files directly in the folder):\n%s\n"
                 "* %d analysable files, ~%d weighted lines of code. Full file list: `%s`" % (
                     r["name"], r["path"], r.get("role", "unknown"), profile.get("inferred_type", "?"), (profile.get("git") or {}).get("commit", "n/a"),
                     "\n".join("  * `%s` (~%d LOC)" % (u["selector"], u["loc"]) for u in b), len(pfiles), loc, files_path)),
                ("Candidate facts (machine-extracted, unverified)", "File: `%s` (%d facts). By category: %s.\n\n"
                 "Read them with `kbtool.py facts --packet %s` (compact) or open the JSONL. Confirm, correct or reject each one you rely on; "
                 "add anything the patterns missed." % (facts_path, len(pf), ", ".join("%s=%d" % kv for kv in counts.most_common()) or "none", pid)),
                ("Repository context", "Census profile: `%s`. Frameworks: %s. Other repositories in this estate: %s." % (
                    ws.p("census", "repos", r["name"] + ".json"), ", ".join(profile.get("frameworks", [])[:15]) or "n/a",
                    ", ".join(x["name"] for x in ws.repos() if x["name"] != r["name"])[:1500] or "none")),
            ]
            orient = _orientation(ws, r["name"], [f["path"] for f in pfiles])
            if orient:
                body.append(("Orientation map", "The definitions in your slice that the rest of the code depends on most (signatures and line numbers). "
                                                "Read these first; for more use `ctx.py --workspace %s outline|callers|refs|search ...` from the context-toolkit skill."
                                                "\n\n```text\n%s\n```" % (ws.root, orient)))
            md = _packet_md(ws, "code", pid, "%s part %d/%d" % (r["name"], i, len(bins)), body, out)
            path = ws.p("packets", "code", pid + ".md")
            path.write_text(md, encoding="utf-8")
            packets.append({"id": pid, "title": "%s part %d/%d" % (r["name"], i, len(bins)), "brief": str(path), "output": str(out),
                            "repo": r["name"], "selectors": sels, "loc": loc, "facts": len(pf), "size": loc,
                            "fingerprint": "%s|%s" % ((profile.get("git") or {}).get("commit", ""), "|".join(sels))})
    _register(ws, "code", packets)
    return packets


# --------------------------------------------------------------------------
# integration packets
# --------------------------------------------------------------------------


def plan_integration(ws, max_links=40):
    stitch = read_json(ws.p("stitch", "links.json"), {}) or {}
    links = stitch.get("links", [])
    groups = defaultdict(list)
    for l in links:
        a, b = l.get("from_system") or "?", l.get("to_system") or "?"
        key = "--".join(sorted([a, b])) if l.get("kind") != "message" else "channel-" + (l.get("broker") or "msg")
        groups[key].append(l)
    packets = []
    for key, items in sorted(groups.items()):
        for part in range(0, len(items), max_links):
            chunk = items[part: part + max_links]
            pid = "integration-%s-%02d" % (re.sub(r"[^a-z0-9\-]+", "-", key.lower())[:60], part // max_links + 1)
            inp = ws.p("packets", "integration", pid + ".links.json")
            write_json(inp, {"links": chunk})
            out = ws.p("raw", "integration", pid + ".json")
            systems = sorted({x.get("from_system") for x in chunk} | {x.get("to_system") for x in chunk} - {None})
            repo_paths = "\n".join("* `%s`: `%s`" % (s, (ws.repo(s) or {}).get("path", "external - no code available")) for s in systems)
            body = [
                ("Links to trace", "File `%s` holds %d candidate links (%s). Each link names the caller side and, when matched, the receiving side with file/line facts." % (
                    inp, len(chunk), ", ".join("%s=%d" % kv for kv in Counter(x.get("match") for x in chunk).items()))),
                ("Systems involved", repo_paths),
                ("Task", "For every link: open both sides in code, confirm the interaction, describe the business data exchanged, the trigger, "
                         "synchronous/asynchronous behaviour, error handling, retries and timeouts. One-sided links (caller found, receiver not in the estate) "
                         "become integrations with an external system and an open question."),
            ]
            md = _packet_md(ws, "integration", pid, "Integration links %s" % key, body, out)
            path = ws.p("packets", "integration", pid + ".md")
            path.write_text(md, encoding="utf-8")
            packets.append({"id": pid, "title": "Links %s" % key, "brief": str(path), "output": str(out), "size": len(chunk),
                            "fingerprint": "|".join(sorted(x["id"] for x in chunk))})
    return _register(ws, "integration", packets)


# --------------------------------------------------------------------------
# docs / jira packets
# --------------------------------------------------------------------------


def plan_docs(ws, max_chars=60000):
    index = read_json(ws.p("docs", "index.json"), {}) or {}
    docs = index.get("documents", [])
    packets, batch, size = [], [], 0
    batches = []
    for d in sorted(docs, key=lambda x: (x.get("authority_rank", 5), x["id"])):
        n = d.get("chars", 0)
        if batch and size + n > max_chars:
            batches.append(batch)
            batch, size = [], 0
        batch.append(d)
        size += n
    if batch:
        batches.append(batch)
    for i, b in enumerate(batches, 1):
        pid = "docs-%03d" % i
        out = ws.p("raw", "docs", pid + ".json")
        listing = "\n".join("* `%s` %s - %s (%s, %d sections, %d chars): `%s`" % (
            d["id"], d.get("type", "doc"), d.get("title", "")[:90], d.get("authority", "unspecified"), len(d.get("sections", [])), d.get("chars", 0), d["text_path"]) for d in b)
        body = [
            ("Documents assigned", listing),
            ("Task", "Extract every functional claim (process steps, business rules, roles and responsibilities, screens, reports, interfaces, SLAs, "
                     "glossary terms, data definitions) with its document/section citation, then try to locate each claim in the knowledge base or the code. "
                     "Mark each claim CORROBORATED, CONFLICT or DOC_ONLY as defined in the evidence model."),
            ("Where to look for code evidence", "Knowledge base so far: `%s` (merged). Candidate facts: `%s`. Use `kbtool.py search \"<term>\"` to locate terms across facts and KB." % (
                ws.p("kb", "kb.json"), ws.p("scan", "facts"))),
        ]
        md = _packet_md(ws, "docs", pid, "Document analysis batch %d/%d" % (i, len(batches)), body, out)
        path = ws.p("packets", "docs", pid + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(md, encoding="utf-8")
        packets.append({"id": pid, "title": "Docs batch %d" % i, "brief": str(path), "output": str(out), "size": sum(d.get("chars", 0) for d in b),
                        "fingerprint": "|".join(d["id"] + str(d.get("chars")) for d in b)})
    return _register(ws, "docs", packets)


def plan_jira(ws, max_issues=150):
    data = read_json(ws.p("jira", "issues.json"), {}) or {}
    issues = data.get("issues", [])
    by_epic = defaultdict(list)
    for it in issues:
        by_epic[it.get("epic") or it.get("parent") or "no-epic"].append(it)
    batches, cur = [], []
    for epic in sorted(by_epic):
        items = by_epic[epic]
        if cur and len(cur) + len(items) > max_issues:
            batches.append(cur)
            cur = []
        cur.extend(items)
        while len(cur) > max_issues:
            batches.append(cur[:max_issues])
            cur = cur[max_issues:]
    if cur:
        batches.append(cur)
    packets = []
    for i, b in enumerate(batches, 1):
        pid = "jira-%03d" % i
        inp = ws.p("packets", "jira", pid + ".issues.json")
        write_json(inp, {"issues": b})
        out = ws.p("raw", "jira", pid + ".json")
        body = [
            ("Issues assigned", "`%s` - %d issues, epics: %s" % (inp, len(b), ", ".join(sorted({x.get("epic") or "-" for x in b}))[:600])),
            ("Code links already known", "Commits that mention issue keys: `%s` (key -> repos/files). Use them as the primary bridge from an issue to code." % ws.p("git", "trace.json")),
            ("Task", "Turn issues into functional knowledge: features and the capability they belong to, business rules and acceptance criteria, "
                     "known defects/limitations, and change history per area. Every statement cites the issue key; link to code facts where the commit trace or search finds them."),
        ]
        md = _packet_md(ws, "jira", pid, "Jira batch %d/%d" % (i, len(batches)), body, out)
        path = ws.p("packets", "jira", pid + ".md")
        path.write_text(md, encoding="utf-8")
        packets.append({"id": pid, "title": "Jira batch %d" % i, "brief": str(path), "output": str(out), "size": len(b),
                        "fingerprint": "|".join(x["key"] for x in b)})
    return _register(ws, "jira", packets)


# --------------------------------------------------------------------------
# capability / process / verify / narrative packets
# --------------------------------------------------------------------------


def plan_capability(ws):
    kb = read_json(ws.p("kb", "kb.json"), {}) or {}
    systems = [s for s in kb.get("systems", []) if s.get("role") != "external"] or [{"key": r["name"], "name": r["name"]} for r in ws.repos()]
    packets = []
    for s in systems:
        pid = "capability-%s" % re.sub(r"[^a-z0-9\-]+", "-", s["key"].lower())[:60]
        out = ws.p("raw", "capability", pid + ".json")
        body = [
            ("System", "`%s` - %s" % (s["key"], s.get("description", "")[:400])),
            ("Inputs", "* Merged knowledge base: `%s` (filter on system `%s`; use `kbtool.py kb --system %s --summary`)\n* Document claims and Jira items already in the KB\n* Stitched links: `%s`" % (
                ws.p("kb", "kb.json"), s["key"], s["key"], ws.p("stitch", "links.json"))),
            ("Task", "Group this system's screens, APIs, jobs, events and data into business capabilities and features; name the actors; "
                     "propose the end-to-end business processes this system takes part in (including ones that start or end in other systems). "
                     "Processes are proposals at this stage - they will be traced step by step by process tracers."),
        ]
        md = _packet_md(ws, "capability", pid, "Capabilities of %s" % s["key"], body, out)
        path = ws.p("packets", "capability", pid + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(md, encoding="utf-8")
        packets.append({"id": pid, "title": "Capabilities %s" % s["key"], "brief": str(path), "output": str(out), "size": 1, "fingerprint": s["key"]})
    return _register(ws, "capability", packets)


def plan_process(ws, per_packet=1):
    kb = read_json(ws.p("kb", "kb.json"), {}) or {}
    procs = kb.get("processes", [])
    packets = []
    for i in range(0, len(procs), per_packet):
        chunk = procs[i: i + per_packet]
        pid = "process-%s" % re.sub(r"[^a-z0-9\-]+", "-", chunk[0]["key"].lower())[:60] if per_packet == 1 else "process-%03d" % (i // per_packet + 1)
        out = ws.p("raw", "process", pid + ".json")
        listing = "\n".join("* `%s` **%s** - trigger: %s; systems: %s; %s" % (
            p["key"], p.get("name"), p.get("trigger") or "?", ", ".join(p.get("systems") or []) or "?", (p.get("description") or "")[:300]) for p in chunk)
        body = [
            ("Process(es) to trace", listing),
            ("Inputs", "Knowledge base `%s` (screens, APIs, integrations, entities, rules, jobs, doc claims, Jira). Stitched links `%s`. Repository paths are in `%s`." % (
                ws.p("kb", "kb.json"), ws.p("stitch", "links.json"), ws.p("state.json"))),
            ("Task", "Trace each process end-to-end in code, across every repository it touches: actor action -> screen -> API -> service logic -> data changes -> "
                     "events/integrations -> downstream effects -> notifications. Every step cites code. Capture decision points, business rules, "
                     "exception paths and state changes. Where the trail leaves the code you have, stop and record an open question."),
        ]
        md = _packet_md(ws, "process", pid, "Trace process %s" % chunk[0]["key"], body, out)
        path = ws.p("packets", "process", pid + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(md, encoding="utf-8")
        packets.append({"id": pid, "title": "Process %s" % chunk[0].get("name", chunk[0]["key"]), "brief": str(path), "output": str(out),
                        "size": len(chunk), "fingerprint": "|".join(p["key"] for p in chunk)})
    return _register(ws, "process", packets)


def plan_verify(ws, per_packet=25):
    kb = read_json(ws.p("kb", "kb.json"), {}) or {}
    # high-impact first: conflicts and inferences, then processes, integrations and rules; scan-only items
    # (machine extracted, not yet stated by an analyst) are skipped except integrations
    cap = int((ws.config() or {}).get("verify_max_targets") or 400)
    order = {"CONFLICT": 0, "INFERRED": 1, "DOC_ONLY": 2, "CORROBORATED": 3, "CONFIRMED": 4, "UNRESOLVED": 5}
    coll_rank = {c: i for i, c in enumerate(("findings", "processes", "rules", "integrations", "state_machines", "contexts", "doc_claims", "jobs",
                                               "capabilities", "screens", "entities", "apis", "decisions"))}
    targets = []
    for coll in coll_rank:
        for e in kb.get(coll, []):
            if e.get("verification") in ("verified", "refuted"):
                continue
            if e.get("verification") == "scan" and coll != "integrations":
                continue
            if coll == "doc_claims" and e.get("status") not in ("DOC_ONLY", "CONFLICT"):
                continue
            targets.append((coll, e["id"], e.get("name") or e.get("key"), order.get(e.get("status"), 6)))
    targets.sort(key=lambda t: (t[3], coll_rank[t[0]]))
    targets = [(c, i, n) for c, i, n, _ in targets[:cap]]
    packets = []
    for i in range(0, len(targets), per_packet):
        chunk = targets[i: i + per_packet]
        pid = "verify-%03d" % (i // per_packet + 1)
        inp = ws.p("packets", "verify", pid + ".targets.json")
        write_json(inp, {"targets": [{"collection": c, "id": x, "name": n} for c, x, n in chunk]})
        out = ws.p("raw", "verify", pid + ".json")
        body = [
            ("Claims to verify", "`%s` - %d entities (%s). Read each entity from `%s` (`kbtool.py kb --id <ID>`)." % (
                inp, len(chunk), ", ".join("%s=%d" % kv for kv in Counter(c for c, _, _ in chunk).items()), ws.p("kb", "kb.json"))),
            ("Task", "Act as an independent sceptic: re-open every cited line, try to falsify each statement, check that steps are in the order the code executes, "
                     "that conditions are complete, and that nothing is claimed beyond the evidence. Return a verdict per entity."),
        ]
        md = _packet_md(ws, "verify", pid, "Verification batch %d" % (i // per_packet + 1), body, out)
        path = ws.p("packets", "verify", pid + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(md, encoding="utf-8")
        packets.append({"id": pid, "title": "Verify batch %d" % (i // per_packet + 1), "brief": str(path), "output": str(out), "size": len(chunk),
                        "fingerprint": "|".join(x for _, x, _ in chunk)})
    return _register(ws, "verify", packets)


NARRATIVE_GROUPS = [
    ("executive", "`executive_summary`, `system_purpose`, `highlights`, and `intros` for the sections landscape, docs, jira and questions"),
    ("capabilities", "`intros` for the sections capabilities, processes, screens, roles, rules and glossary"),
    ("technical", "`intros` for the sections data, integrations, apis, jobs, config and repos"),
]


def plan_narrative(ws):
    packets = []
    for key, desc in NARRATIVE_GROUPS:
        pid = "narrative-%s" % key
        out = ws.p("raw", "narrative", pid + ".json")
        body = [
            ("Sections to write", desc),
            ("Inputs", "Knowledge base `%s`, validation results `%s`." % (ws.p("kb", "kb.json"), ws.p("kb", "validation.json"))),
            ("Task", "Write plain-language narrative for product owners and subject-matter experts, built only from KB entities you cite by ID. "
                     "No new facts, no recommendations, no speculation."),
        ]
        md = _packet_md(ws, "narrative", pid, "Narrative: %s" % key, body, out)
        path = ws.p("packets", "narrative", pid + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(md, encoding="utf-8")
        packets.append({"id": pid, "title": "Narrative %s" % key, "brief": str(path), "output": str(out), "size": 1, "fingerprint": key + now_iso()[:10]})
    return _register(ws, "narrative", packets)


def _facts_by_repo(ws, categories):
    from .scanner import load_facts
    out = {}
    for f in load_facts(ws, categories=categories):
        out.setdefault(f["repo"], []).append(f)
    return out


def _analysable_systems(ws, kb):
    census = {c["name"]: c for c in (read_json(ws.p("census", "census.json"), {}) or {}).get("repos", [])}
    out = []
    for r in ws.repos():
        if r.get("role") == "external":
            continue
        c = census.get(r["name"], {})
        if c.get("type") in ("documentation-or-config",):
            continue
        out.append(r)
    return out


def plan_lifecycle(ws, max_files=40):
    """One packet per system that shows lifecycle signals; large systems are split by module."""
    kb = read_json(ws.p("kb", "kb.json"), {}) or {}
    ins = read_json(ws.p("insights", "insights.json"), {}) or {}
    facts = _facts_by_repo(ws, {"status_transition", "status_enum", "state_signal", "job", "dag", "message_consumer", "lambda_handler"})
    sms = {}
    for sm in kb.get("state_machines", []):
        sms.setdefault(sm.get("system"), []).append(sm)
    hot = {}
    for h in ins.get("hotspots", []):
        hot.setdefault(h["repo"], []).append(h)
    packets = []
    for r in _analysable_systems(ws, kb):
        fs = facts.get(r["name"], [])
        writes = [f for f in fs if f["category"] == "status_transition" or (f["category"] == "state_signal" and f["data"].get("kind") == "status write")]
        if not (writes or sms.get(r["name"]) or [f for f in fs if f["category"] == "status_enum"]):
            continue
        files = sorted({f["path"] for f in fs})
        chunks = [files[i:i + max_files] for i in range(0, len(files), max_files)] or [[]]
        for ci, chunk in enumerate(chunks):
            pid = "lifecycle-%s" % r["name"] if len(chunks) == 1 else "lifecycle-%s-%02d" % (r["name"], ci + 1)
            out = ws.p("raw", "lifecycle", pid + ".json")
            in_chunk = [f for f in fs if f["path"] in set(chunk)]
            sm_lines = "\n".join("* `%s` %s - states: %s; transitions known: %d" % (sm["id"], sm.get("name"), ", ".join(str(x.get("name") if isinstance(x, dict) else x) for x in sm.get("states") or [])[:200],
                                                                                    len(sm.get("transitions") or [])) for sm in sms.get(r["name"], [])) or "none recorded yet"
            by_file = {}
            for f in in_chunk:
                if f["category"] == "state_signal":
                    by_file.setdefault(f["path"], []).append("%s x%s (lines %s)" % (f["data"]["kind"], f["data"].get("count"), ",".join(map(str, f["data"].get("lines", [])[:6]))))
                elif f["category"] == "status_transition":
                    by_file.setdefault(f["path"], []).append("sets %s=%s at line %d" % (f["data"].get("target"), f["data"].get("value"), f["line"]))
                elif f["category"] == "status_enum":
                    by_file.setdefault(f["path"], []).append("enum %s {%s} at line %d" % (f["data"].get("name"), ", ".join(f["data"].get("values", [])[:12]), f["line"]))
            sig = "\n".join("* `%s`: %s" % (p, "; ".join(v[:8])) for p, v in sorted(by_file.items())) or "none"
            execs = "\n".join("* %s `%s:%d` %s" % (f["category"], f["path"], f["line"], (f["data"].get("name") or f["data"].get("dag_id") or f["data"].get("channel")
                                                                                         or f["data"].get("function") or "")) for f in in_chunk
                               if f["category"] in ("job", "dag", "message_consumer", "lambda_handler"))[:4000] or "none"
            hs = "\n".join("* `%s` score %s - commits %s, facts %s, signals %s%s" % (h["path"], h["score"], h["commits"], h["facts"], h["signals"],
                                                                                 "" if h.get("has_test") else ", no named test")
                            for h in hot.get(r["name"], [])[:12] if not chunk or h["path"] in set(chunk)) or "none"
            body = [
                ("System", "`%s` (repository path in `%s`). Role: %s." % (r["name"], ws.p("state.json"), r.get("role"))),
                ("Known state machines", sm_lines),
                ("State signals by file (leads, not findings)", sig),
                ("Executors that move state (jobs, consumers, handlers, pipeline tasks)", execs),
                ("Hotspots in this system", hs),
                ("Inputs", "Knowledge base `%s`, stitched links `%s`, insights `%s`." % (ws.p("kb", "kb.json"), ws.p("stitch", "links.json"),
                                                                                           ws.p("insights", "insights.json"))),
                ("Task", "Find every lifecycle in this slice - explicit or implicit (status fields, flag clusters, nullable timestamps, retries/leases, "
                         "timers, pipeline runs, UI flows) - and audit it with the bug taxonomy in the brief. Output enriched `state_machines` and "
                         "`findings`, plus `questions` for anything you could not confirm. Read the cited files; cite only lines you read."),
            ]
            md = _packet_md(ws, "lifecycle", pid, "Lifecycle audit of %s" % r["name"], body, out)
            path = ws.p("packets", "lifecycle", pid + ".md")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(md, encoding="utf-8")
            packets.append({"id": pid, "title": "Lifecycles in %s" % r["name"], "brief": str(path), "output": str(out), "size": len(chunk),
                            "fingerprint": "%s|%d|%d" % ("|".join(chunk), len(writes), len(sms.get(r["name"], [])))})
    return _register(ws, "lifecycle", packets)


def plan_context(ws):
    """One estate-wide context-map packet, plus one engineering-guide packet per system with code."""
    kb = read_json(ws.p("kb", "kb.json"), {}) or {}
    ins = read_json(ws.p("insights", "insights.json"), {}) or {}
    st = read_json(ws.p("stitch", "links.json"), {}) or {}
    packets = []
    systems = kb.get("systems", [])
    pairs = {}
    for i in kb.get("integrations", []):
        k = (i.get("from"), i.get("to"))
        pairs.setdefault(k, set()).add(i.get("kind"))
    sys_lines = "\n".join("* `%s` %s - role %s, kind %s%s" % (s["key"], s.get("name"), s.get("role"), s.get("kind"),
                                                            (" - " + (s.get("business_purpose") or s.get("description") or "")[:160]) if (s.get("business_purpose") or s.get("description")) else "")
                          for s in systems)
    pair_lines = "\n".join("* %s -> %s: %s" % (a, b, ", ".join(sorted(x for x in k if x))) for (a, b), k in sorted(pairs.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))))
    store_lines = "\n".join("* %s `%s` - owner %s (%s); writers %s; readers %s" % (d["kind"], d["name"], d.get("owner"), d.get("owner_reason"),
                                                                              ", ".join(d["writers"]) or "-", ", ".join(d["readers"]) or "-") for d in st.get("data_stores", []))
    sm_lines = "\n".join("* `%s` %s (system %s): states %s" % (sm["id"], sm.get("name"), sm.get("system"), ", ".join(str(x.get("name") if isinstance(x, dict) else x) for x in sm.get("states") or [])[:160])
                         for sm in kb.get("state_machines", [])) or "none"
    caps = "\n".join("* `%s` %s - systems %s" % (c["id"], c.get("name"), ", ".join(c.get("systems") or [])) for c in kb.get("capabilities", [])) or "none yet"
    dag_lines = "\n".join("* %s -> %s (%s%s)" % (e["from"], e["to"], e["kind"], ", " + e["dataset"] if e.get("dataset") else "") for e in (st.get("dag_graph") or {}).get("edges", [])) or "none"
    out = ws.p("raw", "context", "context-map.json")
    body = [
        ("Systems", sys_lines or "none"),
        ("Who talks to whom (integration kinds)", pair_lines or "none"),
        ("Data stores: writers, readers and machine-derived owner", store_lines or "none"),
        ("Capabilities", caps),
        ("Lifecycles found so far", sm_lines),
        ("Pipeline (DAG) dependencies", dag_lines),
        ("Inputs", "Knowledge base `%s`, stitched links `%s` (also `data_stores`, `dag_graph`), cloud registry `%s`, insights `%s`." % (
            ws.p("kb", "kb.json"), ws.p("stitch", "links.json"), ws.p("stitch", "infra.json"), ws.p("insights", "insights.json"))),
        ("Task", "Draw the context map of the estate: bounded contexts (business domains, each owning systems, capabilities and data), the relation "
                 "between every pair of contexts that interact (pattern, direction, coupling, the integrations that carry it), data ownership "
                 "(confirm or correct the machine-derived owner; flag every store written by more than one context), lifecycles that span systems "
                 "(as `distributed` state machines with parts) checked against the distributed checklist, and estate-level decisions. "
                 "Output `contexts`, `state_machines`, `findings`, `decisions`, `anomalies` and `questions`."),
    ]
    md = _packet_md(ws, "context", "context-map", "Context map of the estate", body, out)
    path = ws.p("packets", "context", "context-map.md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(md, encoding="utf-8")
    packets.append({"id": "context-map", "title": "Context map", "brief": str(path), "output": str(out), "size": len(systems),
                    "fingerprint": "%d|%d|%d" % (len(systems), len(kb.get("integrations", [])), len(kb.get("state_machines", [])))})
    for r in _analysable_systems(ws, kb):
        ri = (ins.get("repos") or {}).get(r["name"], {})
        if not ri.get("source_files") and not [x for x in kb.get("resources", []) if x.get("defined_in") == r["name"]]:
            continue
        pid = "guide-%s" % r["name"]
        out = ws.p("raw", "context", pid + ".json")
        prof = read_json(ws.p("census", "repos", r["name"] + ".json"), {}) or {}
        facts_line = "frameworks: %s; entry points: %s; build files: %s; scripts: %s" % (
            ", ".join(prof.get("frameworks", [])[:12]) or "-", ", ".join("%s (%s)" % (e["type"], e.get("path")) for e in prof.get("entry_points", [])[:6]) or "-",
            ", ".join(m["path"] for m in prof.get("manifests", [])[:6]) or "-", ", ".join(sorted((prof.get("npm_scripts") or {}).keys())[:12]) or "-")
        eng = "start here: %s\nmodules: %s\nmodule cycles: %s\ntests: %s test files for %s source files (frameworks %s; %s%% of source files have a test named after them)\n" \
              "untested important files: %s\nmost changed (last %s days): %s" % (
                  ", ".join(x["path"] for x in ri.get("start_here", [])[:8]) or "-", ", ".join(m["name"] for m in ri.get("modules", [])[:12]) or "-",
                  ri.get("module_cycles") or "none", ri.get("test_files"), ri.get("source_files"), ", ".join(ri.get("test_frameworks") or []) or "-",
                  int(100 * (ri.get("named_test_ratio") or 0)), ", ".join(ri.get("untested_important") or []) or "-", ins.get("window_days"),
                  ", ".join("%s (%d)" % (c["path"], c["commits"]) for c in ri.get("churn_top", [])[:6]) or "-")
        body = [
            ("System", "`%s` - role %s. Repository path in `%s`." % (r["name"], r.get("role"), ws.p("state.json"))),
            ("Profile", facts_line),
            ("Engineering signals", eng),
            ("Inputs", "Knowledge base `%s` (this system's APIs, jobs, entities, lifecycles, findings, components, resources), insights `%s`." % (
                ws.p("kb", "kb.json"), ws.p("insights", "insights.json"))),
            ("Task", "Write the engineering guide for this system as an update to its `systems` entity: observed conventions, how to add a feature, "
                     "definition of done, review checklist, pitfalls, extension points, test landscape and commands, operations runbooks "
                     "(symptom -> read-only checks -> likely causes -> action). Add inferred `decisions` (ADRs) a change could violate, "
                     "`anomalies` (tech debt) and `questions`. Commands are read from build files and documented, never run."),
        ]
        md = _packet_md(ws, "context", pid, "Engineering guide for %s" % r["name"], body, out, brief_key="context-guide")
        path = ws.p("packets", "context", pid + ".md")
        path.write_text(md, encoding="utf-8")
        packets.append({"id": pid, "title": "Guide %s" % r["name"], "brief": str(path), "output": str(out), "size": ri.get("source_files") or 0,
                        "fingerprint": "%s|%s|%s" % (ri.get("source_files"), ri.get("test_files"), len(ri.get("start_here", [])))})
    return _register(ws, "context", packets)


PLANNERS = {
    "census": plan_census, "code": plan_code, "integration": plan_integration, "docs": plan_docs, "jira": plan_jira,
    "capability": plan_capability, "process": plan_process, "lifecycle": plan_lifecycle, "context": plan_context, "verify": plan_verify,
    "narrative": plan_narrative,
}


def next_packets(ws, phase, n):
    st = ws.state()
    pk = (st.get("phases", {}).get(phase, {}) or {}).get("packets", {})
    pending = [(pid, p) for pid, p in pk.items() if p.get("status") in ("pending", "failed") and p.get("attempts", 0) < 3]
    return pending[:n]


def mark_dispatched(ws, phase, ids):
    st = ws.state()
    pk = st.get("phases", {}).get(phase, {}).get("packets", {})
    for pid in ids:
        if pid in pk:
            pk[pid]["status"] = "dispatched"
            pk[pid]["attempts"] = pk[pid].get("attempts", 0) + 1
            pk[pid]["dispatched_at"] = now_iso()
    ws.save_state(st)
