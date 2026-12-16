"""Phase 8 - mechanical verification of the merged knowledge base.

Checks, and records results in kb/validation.json (shown in the report's
"Method & coverage" section):
  * every code citation points to an existing file and an existing line range;
    when an evidence item names an `anchor` string it must occur in that range
  * every doc citation points to an ingested document and section
  * status rules (CONFIRMED needs code, DOC_ONLY must not have code, ...)
  * references resolve; no secret-looking values in the KB
  * speculative wording in confirmed statements
  * repositories unchanged since `init` (read-only guarantee)
  * coverage: packets done per phase, files assigned to packets"""

import os
import re
from collections import Counter, defaultdict

from .common import COLLECTIONS, SECRET_VALUE_RES, git_stamp, now_iso, read_json, read_jsonl, write_json
from .schema import CODE_EVIDENCE

SPECULATIVE = re.compile(r"(?i)\b(probably|likely|maybe|perhaps|presumably|seems to|appears to|might|i think|i believe|typically|usually|should be|we assume)\b")
TEXT_FIELDS = ("description", "statement", "purpose", "business_purpose", "does", "summary", "action", "outcome", "trigger")


def _iter_evidence(e, coll):
    for ev in e.get("evidence", []) or []:
        yield ev, None
    if coll == "processes":
        for s in e.get("steps", []) or []:
            for ev in s.get("evidence", []) or []:
                yield ev, s.get("n")


def run_validate(ws):
    kb = read_json(ws.p("kb", "kb.json"))
    if not kb:
        raise SystemExit("kb/kb.json not found - run merge first")
    repos = {r["name"]: r for r in ws.repos()}
    docs = {d["id"]: d for d in (read_json(ws.p("docs", "index.json"), {}) or {}).get("documents", [])}
    line_cache = {}
    doc_lines = {}
    results = {"generated_at": now_iso(), "checks": {}, "errors": [], "warnings": []}
    cnt = Counter()

    def file_lines(repo, path):
        k = (repo, path)
        if k not in line_cache:
            r = repos.get(repo)
            ap = os.path.join(r["path"], path) if r else None
            if not ap or not os.path.isfile(ap):
                line_cache[k] = None
            else:
                with open(ap, encoding="utf-8", errors="replace") as fh:
                    line_cache[k] = fh.read().split("\n")
        return line_cache[k]

    ids = set()
    for coll in COLLECTIONS:
        for e in kb.get(coll, []):
            ids.add(e["id"])
    bad_cites = []
    for coll in COLLECTIONS:
        for e in kb.get(coll, []):
            for ev, step in _iter_evidence(e, coll):
                t = ev.get("type")
                where = "%s %s%s" % (coll, e["id"], (" step %s" % step) if step else "")
                if t in ("code", "config", "contract", "sql", "stitch"):
                    cnt["code_citations"] += 1
                    lines = file_lines(ev.get("repo"), ev.get("path", ""))
                    if lines is None:
                        cnt["code_citations_missing_file"] += 1
                        bad_cites.append({"where": where, "evidence": ev, "problem": "file not found"})
                        continue
                    ln = ev.get("lines") or [1, 1]
                    a, b = ln[0], ln[-1]
                    if a < 1 or b > len(lines) + 1 or a > b:
                        cnt["code_citations_bad_range"] += 1
                        bad_cites.append({"where": where, "evidence": ev, "problem": "line range outside file (%d lines)" % len(lines)})
                        continue
                    anchor = ev.get("anchor")
                    if anchor:
                        seg = "\n".join(lines[a - 1:b])
                        if anchor not in seg and anchor.lower() not in seg.lower():
                            cnt["code_citations_anchor_missing"] += 1
                            bad_cites.append({"where": where, "evidence": ev, "problem": "anchor text not in cited lines"})
                            continue
                    cnt["code_citations_ok"] += 1
                elif t == "doc":
                    cnt["doc_citations"] += 1
                    d = docs.get(ev.get("doc"))
                    if not d:
                        if ev.get("doc") != "kb.config.json":
                            cnt["doc_citations_unknown_doc"] += 1
                            bad_cites.append({"where": where, "evidence": ev, "problem": "unknown document id"})
                        continue
                    sec = ev.get("section")
                    if sec and d.get("sections") and sec not in {s["id"] for s in d["sections"]} and not any(s["title"] == sec for s in d["sections"]):
                        cnt["doc_citations_unknown_section"] += 1
                        bad_cites.append({"where": where, "evidence": ev, "problem": "unknown section"})
                        continue
                    q = (ev.get("quote") or "").strip()
                    if q and d.get("parse_status") == "parsed" and len(q) > 12:
                        if d["id"] not in doc_lines:
                            try:
                                with open(d["text_path"], encoding="utf-8") as fh:
                                    doc_lines[d["id"]] = re.sub(r"\s+", " ", fh.read()).lower()
                            except OSError:
                                doc_lines[d["id"]] = ""
                        probe = re.sub(r"\s+", " ", q[:60]).lower().strip(" .\"'")
                        if probe and probe not in doc_lines[d["id"]]:
                            cnt["doc_quotes_not_found"] += 1
                            results["warnings"].append({"where": where, "problem": "quoted text not found verbatim in %s" % d["id"]})
                    cnt["doc_citations_ok"] += 1
                elif t == "jira":
                    cnt["jira_citations"] += 1
    results["checks"]["citations"] = dict(cnt)
    results["errors"] += bad_cites[:2000]

    # status rules
    st_err = []
    for coll in COLLECTIONS:
        for e in kb.get(coll, []):
            kinds = {ev.get("type") for ev, _ in _iter_evidence(e, coll)}
            s = e.get("status")
            if s in ("CONFIRMED", "CORROBORATED") and not (kinds & CODE_EVIDENCE):
                st_err.append({"id": e["id"], "problem": "%s without code evidence" % s})
            if s == "DOC_ONLY" and (kinds & CODE_EVIDENCE):
                st_err.append({"id": e["id"], "problem": "DOC_ONLY with code evidence"})
    results["checks"]["status_rule_violations"] = len(st_err)
    results["errors"] += st_err[:500]

    # dangling links
    dangling = []
    for coll in COLLECTIONS:
        for e in kb.get(coll, []):
            for rc, lst in (e.get("links") or {}).items():
                for x in lst:
                    if x not in ids:
                        dangling.append({"id": e["id"], "link": x})
    results["checks"]["dangling_links"] = len(dangling)
    results["errors"] += [{"where": x["id"], "problem": "link to missing entity %s" % x["link"]} for x in dangling[:300]]
    results["checks"]["unresolved_refs"] = (kb.get("meta", {}).get("merge") or {}).get("unresolved_refs")
    unres = [(e["id"], r) for coll in COLLECTIONS for e in kb.get(coll, []) for r in (e.get("unresolved_refs") or [])]
    results["warnings"] += [{"where": i, "problem": "reference does not match any KB entity (%s) - fix the key or add the entity" % r} for i, r in unres[:300]]

    # secrets in KB
    import json as _j
    blob = _j.dumps(kb)
    secret_hits = sum(len(rx.findall(blob)) for rx in SECRET_VALUE_RES)
    results["checks"]["secret_like_values"] = secret_hits
    if secret_hits:
        results["errors"].append({"problem": "%d secret-like values found in kb.json - redact before publishing" % secret_hits})

    # speculative wording in confirmed statements
    spec = []
    for coll in COLLECTIONS:
        for e in kb.get(coll, []):
            if e.get("status") not in ("CONFIRMED", "CORROBORATED"):
                continue
            for f in TEXT_FIELDS:
                v = e.get(f)
                if isinstance(v, str) and SPECULATIVE.search(v):
                    spec.append({"id": e["id"], "field": f, "word": SPECULATIVE.search(v).group(0)})
            for s in e.get("steps", []) or []:
                if isinstance(s.get("action"), str) and SPECULATIVE.search(s["action"]) and s.get("status", "CONFIRMED") in ("CONFIRMED", "CORROBORATED"):
                    spec.append({"id": e["id"], "field": "step %s" % s.get("n"), "word": SPECULATIVE.search(s["action"]).group(0)})
    results["checks"]["speculative_wording"] = len(spec)
    results["warnings"] += [{"where": x["id"], "problem": "speculative word '%s' in %s of a confirmed item" % (x["word"], x["field"])} for x in spec[:300]]

    # read-only guarantee
    st = ws.state()
    snap = st.get("readonly_snapshot", {})
    changed = []
    for name, before in snap.items():
        r = repos.get(name)
        if not r:
            continue
        now = git_stamp(r.get("source_path") or r["path"])
        if before.get("git") and (now.get("commit") != before.get("commit") or now.get("status_hash") != before.get("status_hash")):
            changed.append({"repo": name, "before": before.get("commit"), "after": now.get("commit"),
                            "working_tree_changed": now.get("status_hash") != before.get("status_hash")})
    results["checks"]["repos_changed_since_init"] = changed
    if changed:
        results["errors"].append({"problem": "repositories changed since init: %s" % ", ".join(c["repo"] for c in changed)})

    # coverage
    cov = {}
    for phase, ph in (st.get("phases") or {}).items():
        pk = ph.get("packets") or {}
        if pk:
            cov[phase] = {"packets": len(pk), "done": sum(1 for p in pk.values() if p.get("status") == "done"),
                          "failed": sum(1 for p in pk.values() if p.get("status") == "failed"),
                          "pending": sum(1 for p in pk.values() if p.get("status") in ("pending", "dispatched"))}
    code_idx = read_json(ws.p("packets", "code", "index.json"), {}) or {}
    assigned = defaultdict(int)
    for p in code_idx.get("packets", []):
        assigned[p.get("repo")] += p.get("loc", 0)
    repo_cov = []
    for r in ws.repos():
        prof = read_json(ws.p("census", "repos", r["name"] + ".json"), {}) or {}
        done_loc = sum(p.get("loc", 0) for p in code_idx.get("packets", []) if p.get("repo") == r["name"]
                       and (st.get("phases", {}).get("code", {}).get("packets", {}).get(p["id"], {}).get("status") == "done"))
        repo_cov.append({"repo": r["name"], "loc": (prof.get("totals") or {}).get("loc", 0), "assigned_loc": assigned.get(r["name"], 0),
                         "analysed_loc": done_loc, "skipped_files": prof.get("skipped", {})})
    results["checks"]["phase_coverage"] = cov
    results["checks"]["repo_coverage"] = repo_cov
    total_code = cnt["code_citations"] or 1
    results["summary"] = {
        "citations_checked": cnt["code_citations"] + cnt["doc_citations"],
        "citation_accuracy_pct": round(100.0 * cnt["code_citations_ok"] / total_code, 1) if cnt["code_citations"] else None,
        "errors": len(results["errors"]), "warnings": len(results["warnings"]),
        "read_only_respected": not changed,
    }
    write_json(ws.p("kb", "validation.json"), results, indent=1)
    ws.mark_phase("validate", "done", errors=len(results["errors"]), warnings=len(results["warnings"]))
    print("validate: %d citations checked (code accuracy %s%%), %d errors, %d warnings, read-only respected: %s" % (
        results["summary"]["citations_checked"], results["summary"]["citation_accuracy_pct"], results["summary"]["errors"],
        results["summary"]["warnings"], results["summary"]["read_only_respected"]))
    return results
