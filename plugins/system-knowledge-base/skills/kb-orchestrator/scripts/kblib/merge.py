"""Phase 7 - merge, reconcile and register open questions.

Builds kb/kb.json from three layers, lowest to highest precedence:
  1. deterministic baseline from scan facts, stitch links, doc index, Jira
     and git trace (verification = "scan");
  2. analyst outputs from every swarm phase (verification = "agent");
  3. verifier verdicts (verification = "verified" / corrected / refuted).
Then statuses are recomputed from evidence, document claims are reconciled
onto the entities they talk about, and the open-questions register is
generated from everything that is unconfirmed, conflicting or one-sided."""

import glob
import json
import os
import re
from collections import Counter, defaultdict

from .common import (
    COLLECTIONS, STATUSES, canonical_key, make_id, norm_path, now_iso, read_json, read_jsonl, short_hash, write_json,
)
from .scanner import load_facts
from .schema import CODE_EVIDENCE, DOC_EVIDENCE, PHASES, validate_output

PHASE_RANK = {"scan": 0, "census": 1, "code": 2, "integration": 3, "docs": 4, "jira": 4, "capability": 5, "process": 6, "lifecycle": 7, "context": 8,
              "verify": 9, "topic": 6}
EVIDENCE_LIST_FIELDS = {"evidence"}
UNION_LIST_FIELDS = {"tags", "systems", "actors", "roles", "consumers", "producers", "aliases", "synonyms", "code_identifiers", "users", "tech_stack",
                     "invariants", "conventions", "capabilities", "owned_data"}


def _ev_from_fact(f, kind=None):
    t = kind or ("config" if f["lang"] in ("yaml", "properties", "json", "dotenv", "xml") else ("sql" if f["lang"] == "sql" else "code"))
    if f["category"] == "contract_op":
        t = "contract"
    return {"type": t, "repo": f["repo"], "path": f["path"], "lines": [f["line"], max(f["line"], f.get("end_line") or f["line"])],
            "fact": f["id"], "note": f.get("rule")}


class KB(object):
    def __init__(self):
        self.c = {k: {} for k in COLLECTIONS}
        self.field_rank = defaultdict(dict)  # (coll,id) -> field -> rank
        self.log = Counter()
        self.question_keys = {}
        self.moved = {}  # id of an entry folded into another -> the id it lives under now
        self.mined_machines = []  # copies of lifecycles mined from code, kept before analysts overlay them

    def upsert(self, coll, item, rank, source):
        key = item.get("key")
        if not key:
            return None
        eid = item.get("id") if coll in ("documents", "jira") and item.get("id") else make_id(coll, key)
        cur = self.c[coll].get(eid)
        if cur is None:
            cur = {"id": eid, "key": canonical_key(coll, key) if coll not in ("documents", "jira", "questions", "anomalies", "doc_claims") else key,
                   "sources": [], "evidence": [], "verification": "scan" if rank == 0 else "agent"}
            self.c[coll][eid] = cur
            self.log["created:" + coll] += 1
        fr = self.field_rank[(coll, eid)]
        for k, v in item.items():
            if k in ("id", "key", "sources") or v in (None, "", [], {}):
                continue
            if k in EVIDENCE_LIST_FIELDS:
                seen = {json.dumps(e, sort_keys=True) for e in cur.get(k, [])}
                for e in v if isinstance(v, list) else []:
                    sig = json.dumps(e, sort_keys=True)
                    if sig not in seen:
                        cur.setdefault(k, []).append(e)
                        seen.add(sig)
                continue
            if k == "refs" and isinstance(v, dict):
                r = cur.setdefault("refs", {})
                for rc, vals in v.items():
                    vals = vals if isinstance(vals, list) else [vals]
                    lst = r.setdefault(rc, [])
                    for x in vals:
                        if x not in lst:
                            lst.append(x)
                continue
            if k in UNION_LIST_FIELDS and isinstance(v, list):
                lst = cur.setdefault(k, [])
                for x in v:
                    if x not in lst:
                        lst.append(x)
                continue
            if k == "status":
                cur.setdefault("_statuses", []).append((rank, v))
                continue
            if k == "open_question":
                cur.setdefault("_open_questions", []).append(v)
                continue
            prev = fr.get(k, -1)
            if rank >= prev or k not in cur:
                cur[k] = v
                fr[k] = rank
        if source and source not in cur["sources"]:
            cur["sources"].append(source)
        if rank > 0 and cur.get("verification") == "scan":
            cur["verification"] = "agent"
        return cur


# --------------------------------------------------------------------------
# Baseline
# --------------------------------------------------------------------------


def baseline(ws, kb):
    cfg = ws.config()
    census = {c["name"]: c for c in (read_json(ws.p("census", "census.json"), {}) or {}).get("repos", [])}
    for r in ws.repos():
        prof = read_json(ws.p("census", "repos", r["name"] + ".json"), {}) or {}
        kb.upsert("systems", {
            "key": r["name"], "name": r.get("display_name") or r["name"], "role": r.get("role", "unknown"), "kind": prof.get("inferred_type"),
            "repo": r["name"], "tech_stack": prof.get("frameworks", [])[:25], "code_available": True,
            "description": r.get("notes") or "", "languages": [l["lang"] for l in prof.get("languages", [])[:6]],
            "loc": (prof.get("totals") or {}).get("loc"), "files": (prof.get("totals") or {}).get("files"),
            "commit": (prof.get("git") or {}).get("commit"), "remote": (prof.get("git") or {}).get("remote"),
            "status": "CONFIRMED",
            "evidence": [{"type": "code", "repo": r["name"], "path": m["path"], "lines": [1, 1], "note": "build manifest"} for m in prof.get("manifests", [])[:3]]
            or [{"type": "config", "repo": r["name"], "path": d["path"], "lines": [1, 1], "note": "deployment definition (%s)" % d.get("type")}
                for d in prof.get("deployables", [])[:3] if d.get("path")],
        }, 0, "census")
    for ext in cfg.get("external_systems", []) or []:
        kb.upsert("systems", {"key": ext["name"], "name": ext.get("display_name", ext["name"]), "role": ext.get("role", "external"),
                              "kind": ext.get("kind", "external"), "description": ext.get("notes", ""), "code_available": False,
                              "status": "DOC_ONLY", "evidence": [{"type": "doc", "doc": "kb.config.json", "note": "declared by requester"}]}, 0, "config")
    facts = load_facts(ws)
    data_model = read_json(ws.p("insights", "data_model.json"), {}) or {}
    for t in data_model.get("tables", []):
        system = (t.get("systems") or t.get("writers") or t.get("readers") or ["unknown"])[0]
        ent = (t.get("entities") or [{}])[0]
        cols = []
        for c in t.get("columns", []):
            cols.append({k: c.get(k) for k in ("name", "type", "key", "required", "default", "fk", "enum", "enum_values", "values_seen", "field",
                                                "seen_in_code_only") if c.get(k) not in (None, "", [], False)})
            cols[-1]["used"] = {"read": len(c.get("read_by") or []), "written": len(c.get("written_by") or []), "filtered": len(c.get("filtered_by") or [])}
        kb.upsert("entities", {"key": "%s %s" % (system, t["name"]), "name": ent.get("name") or t["name"], "system": system, "table": t["name"],
                               "orm": ", ".join(t.get("orm") or []) or None, "fields": cols, "references": t.get("references") or None,
                               "readers": t.get("readers"), "writers": t.get("writers"), "shared_write": t.get("shared_write"),
                               "status": "CONFIRMED" if t.get("evidence") else "INFERRED",
                               "reasoning": None if t.get("evidence") else "Table seen only in queries; no definition found in the analysed code.",
                               "evidence": t.get("evidence") or [{"type": "code", "repo": u["system"], "path": u["path"], "lines": [u["line"], u["line"]], "note": "query"}
                                                                for c in t.get("columns", []) for u in (c.get("read_by") or c.get("written_by") or c.get("filtered_by") or [])[:1]][:3]
                               or [{"type": "code", "repo": u["system"], "path": u["path"], "lines": [u["line"], u["line"]], "note": "query"} for u in (t.get("table_level_uses") or [])[:3]]},
                  0, "datamodel")
    for f in facts:
        d = f["data"]
        cat = f["category"]
        ev = [_ev_from_fact(f)]
        if isinstance(d.get("infra"), dict) and d["infra"].get("path"):
            inf = d["infra"]
            ev.append({"type": "config", "repo": inf["repo"], "path": inf["path"], "lines": [inf["line"], inf["line"]],
                       "note": "infrastructure definition (%s)" % inf.get("resource", "terraform")})
        if cat == "dag" and d.get("dag_id"):
            tasks = d.get("tasks") or []
            kb.upsert("jobs", {"key": "%s %s" % (f["repo"], d["dag_id"]), "name": d["dag_id"], "system": f["repo"], "schedule": d.get("schedule"),
                               "schedule_kind": d.get("schedule_kind"), "scheduler": "Airflow", "kind": "pipeline", "dag_id": d["dag_id"],
                               "does": d.get("description"), "tags": d.get("tags") or [], "datasets": d.get("datasets") or [],
                               "tasks": [{"task_id": t["task_id"], "operator": t.get("operator"), "callable": t.get("callable"),
                                          "target": t.get("target") or {}, "outlets": t.get("outlets") or [], "line": t.get("line")} for t in tasks],
                               "task_edges": d.get("edges") or [], "catchup": d.get("catchup"), "retries": d.get("retries"),
                               "status": "CONFIRMED", "evidence": ev}, 0, "scan")
            continue
        if cat == "endpoint" and d.get("path") is not None:
            meth = (d.get("method") or "ANY").upper()
            kb.upsert("apis", {"key": "%s %s %s" % (f["repo"], meth, d.get("path") or "/"), "name": "%s %s" % (meth, d.get("path") or "/"),
                               "system": f["repo"], "method": meth, "path": d.get("path"), "handler": d.get("handler"), "framework": d.get("framework"),
                               "status": "CONFIRMED", "evidence": ev}, 0, "scan")
        elif cat == "contract_op" and d.get("path") and d.get("method") not in (None, "channel"):
            meth = (d.get("method") or "ANY").upper()
            kb.upsert("apis", {"key": "%s %s %s" % (f["repo"], meth, d["path"]), "name": "%s %s" % (meth, d["path"]), "system": f["repo"],
                               "method": meth, "path": d["path"], "operation": d.get("name"), "contract": d.get("kind"),
                               "status": "CONFIRMED", "evidence": ev}, 0, "scan")
        elif cat == "ui_route" and d.get("path"):
            kb.upsert("screens", {"key": "%s %s" % (f["repo"], d["path"] if d["path"].startswith("/") else "/" + d["path"]),
                                  "name": d.get("title") or d.get("component") or d.get("name") or d["path"], "system": f["repo"], "route": d["path"],
                                  "component": d.get("component"), "framework": d.get("framework"), "roles": d.get("roles") or [],
                                  "guard": d.get("guard"), "status": "CONFIRMED", "evidence": ev}, 0, "scan")
        elif cat == "job":
            name = d.get("name") or d.get("handler") or d.get("schedule") or f["path"].rsplit("/", 1)[-1]
            kb.upsert("jobs", {"key": "%s %s" % (f["repo"], name), "name": name, "system": f["repo"], "schedule": d.get("schedule"),
                               "scheduler": d.get("scheduler"), "handler": d.get("handler"), "does": d.get("description"),
                               "status": "CONFIRMED", "evidence": ev}, 0, "scan")
        elif cat in ("data_entity", "data_table") and data_model:
            continue
        elif cat in ("data_entity", "data_table"):
            table = d.get("table")
            name = d.get("name") or table
            fields = d.get("fields") or d.get("columns") or []
            kb.upsert("entities", {"key": "%s %s" % (f["repo"], (table or name)), "name": name, "system": f["repo"], "table": table,
                                   "orm": d.get("orm") or d.get("source") or ("DDL" if cat == "data_table" else None), "fields": fields,
                                   "references": d.get("references"), "status": "CONFIRMED", "evidence": ev}, 0, "scan")
        elif cat == "status_enum":
            kb.upsert("state_machines", {"key": "%s %s" % (f["repo"], d["name"]), "name": d["name"], "entity": d["name"], "system": f["repo"],
                                         "states": d.get("values", []), "transitions": [], "status": "CONFIRMED", "evidence": ev,
                                         "note": "States enumerated in code; transitions must be traced by analysts."}, 0, "scan")
        elif cat == "security" and d.get("kind") in ("role-check", "role-name", "route-rule") and d.get("value"):
            for role in re.split(r"\s*,\s*", d["value"]):
                role = role.strip().strip("'\"")
                if not role or len(role) > 60 or not re.match(r"^[A-Za-z][\w:.\- ]*$", role) or role.lower() in ("authenticated", "permitall", "anonymous", "denyall"):
                    continue
                role = re.sub(r"^(hasRole|hasAnyRole|hasAuthority|hasAnyAuthority)\(", "", role).rstrip(")")
                kb.upsert("roles", {"key": role, "name": role, "source": "code", "status": "CONFIRMED", "evidence": ev,
                                    "systems": [f["repo"]]}, 0, "scan")
        elif cat in ("report_export", "notification"):
            nm = d.get("name") or d.get("subject") or d.get("class") or f["path"].rsplit("/", 1)[-1]
            kb.upsert("reports", {"key": "%s %s %s" % (f["repo"], cat, nm), "name": nm, "system": f["repo"],
                                  "kind": "notification" if cat == "notification" else "report/export",
                                  "format": d.get("format") or d.get("channel"), "mechanism": d.get("library") or d.get("mechanism"),
                                  "status": "CONFIRMED", "evidence": ev}, 0, "scan")
        elif cat == "feature_flag":
            kb.upsert("configs", {"key": "%s flag %s" % (f["repo"], d["name"]), "name": d["name"], "system": f["repo"], "kind": "feature-flag",
                                  "value": d.get("value"), "business_relevant": True, "status": "CONFIRMED", "evidence": ev}, 0, "scan")
        elif cat == "deploy_unit" and d.get("name"):
            kb.upsert("components", {"key": "%s %s" % (f["repo"], d["name"]), "name": d["name"], "system": f["repo"], "kind": d.get("kind"),
                                     "image": d.get("image"), "schedule": d.get("schedule"), "depends_on": d.get("depends_on"),
                                     "status": "CONFIRMED", "evidence": ev}, 0, "scan")
    for m in (read_json(ws.p("insights", "state_machines.json"), {}) or {}).get("machines", []):
        key = "%s %s" % (m["enum_system"], m["enum"]) if m.get("enum") and m.get("enum_system") else m["key"]
        kb.upsert("state_machines", {"key": key, "name": m["name"], "kind": m["kind"], "system": m["system"], "systems": m["systems"],
                                     "entity": m["entity"], "field": m["field"], "states": m["states"], "transitions": m["transitions"],
                                     "writers": m["writers"], "anomalies_found": m["anomalies"], "status": m["status"], "reasoning": m["reasoning"],
                                     "mined": True, "evidence": m["evidence"]}, 0, "statemine")
        ent = kb.c["state_machines"].get(make_id("state_machines", key))
        if ent is not None:
            kb.mined_machines.append(json.loads(json.dumps(ent)))
    stitch = read_json(ws.p("stitch", "links.json"), {}) or {}
    fact_by_id = {f["id"]: f for f in facts}

    def evs(refs):
        out = []
        for r in refs or []:
            f = fact_by_id.get(r["fact"])
            if f:
                out.append(_ev_from_fact(f))
        return out

    for ext in stitch.get("external_systems", []):
        kb.upsert("systems", {"key": "ext:" + ext["name"], "name": ext["name"], "role": "external", "kind": "external-system",
                              "hosts": ext.get("hosts"), "code_available": False, "status": "CONFIRMED",
                              "description": "Referenced from code/config of: %s" % ", ".join(sorted(ext.get("from_systems", {}))),
                              "evidence": evs(ext.get("evidence"))[:10]}, 0, "stitch")
    for ch in stitch.get("channels", []):
        kb.upsert("channels", {"key": "%s:%s" % (ch["broker"], ch["channel"]), "name": ch["channel"], "broker": ch["broker"],
                               "producers": ch.get("producer_systems", []), "consumers": ch.get("consumer_systems", []),
                               "status": "CONFIRMED", "evidence": (evs(ch.get("producers")) + evs(ch.get("consumers")))[:12]}, 0, "stitch")
    for l in stitch.get("links", []):
        frm = l.get("from_system") or "unknown-producer"
        to = l.get("to_system") or ("unknown-consumer" if l["kind"] == "message" else "unresolved-target")
        label = l.get("channel") or l.get("table") or l.get("database") or ("%s %s" % (l.get("method", ""), l.get("path", ""))).strip() or l["kind"]
        key = "%s->%s:%s:%s" % (frm, to, l["kind"], label)
        status = "CONFIRMED" if l["confidence"] == "high" and l.get("to_facts") and l.get("from_facts") else ("INFERRED" if l.get("from_facts") or l.get("to_facts") else "UNRESOLVED")
        kb.upsert("integrations", {
            "key": key, "name": "%s \u2192 %s: %s" % (frm.replace("ext:", ""), to.replace("ext:", ""), label), "from": frm, "to": to, "kind": l["kind"], "channel": l.get("channel"),
            "broker": l.get("broker"), "method": l.get("method"), "path": l.get("path"), "match": l["match"], "confidence": l["confidence"],
            "table": l.get("table"), "database": l.get("database"), "file": l.get("file") or l.get("location"),
            "via_system": l.get("via_system"), "status": status,
            "evidence": evs(l.get("from_facts")) + evs(l.get("to_facts")) + evs(l.get("via_facts")) + [
                {"type": "config", "repo": x["repo"], "path": x["path"], "lines": [x["line"], x["line"]], "note": "infrastructure wiring"}
                for x in (l.get("infra_evidence") or [])],
            "wiring": l.get("wiring"), "resource": l.get("resource"), "target_resource": l.get("target_resource"), "service": l.get("service"),
            "mode": l.get("mode"), "sync": l.get("sync"), "filter": l.get("filter"), "dag_from": l.get("dag_from"), "dag_to": l.get("dag_to"),
            "dependency": l.get("dependency"), "same_system": l.get("same_system"),
            "reasoning": "Matched by %s (%s confidence) during cross-repository stitching." % (l["match"], l["confidence"]) if status == "INFERRED" else None,
            "candidates": l.get("candidates"), "stitch_link": l["id"],
        }, 0, "stitch")
    _cloud_resources(ws, kb, fact_by_id)
    docs = (read_json(ws.p("docs", "index.json"), {}) or {}).get("documents", [])
    for d in docs:
        kb.upsert("documents", {"id": d["id"], "key": d["id"], "name": d["title"], "type": d.get("type"), "authority": d.get("authority"),
                                "format": d.get("format"), "parse_status": d.get("parse_status"), "path": d.get("path"),
                                "sections": len(d.get("sections", [])), "chars": d.get("chars"), "source_kind": d.get("source_kind"),
                                "repo": d.get("repo"), "url": d.get("url"), "owner": d.get("owner"), "version": d.get("version")}, 0, "ingest")
    jira = (read_json(ws.p("jira", "issues.json"), {}) or {}).get("issues", [])
    trace = (read_json(ws.p("git", "trace.json"), {}) or {}).get("issue_keys", {})
    for it in jira:
        tr = trace.get(it["key"], {})
        kb.upsert("jira", {"id": it["key"], "key": it["key"], "name": it.get("summary"), "type": it.get("type"), "status_text": it.get("status"),
                           "epic": it.get("epic"), "epic_summary": it.get("epic_summary"), "labels": it.get("labels"), "components": it.get("components"),
                           "fix_versions": it.get("fix_versions"), "created": it.get("created"), "resolved": it.get("resolved"),
                           "code_repos": sorted(tr.get("repos", {})), "code_dirs": tr.get("dirs", [])[:10], "commits": tr.get("commits", 0)}, 0, "ingest")
    return facts


def _cloud_resources(ws, kb, fact_by_id):
    """Terraform registry -> `resources` collection; compute resources also become components of the system they run."""
    from .infra import WIRING_TYPES
    reg = read_json(ws.p("stitch", "infra.json"), {}) or {}
    res = {r["address"]: r for r in reg.get("resources", [])}
    wiring = defaultdict(list)
    for e in reg.get("edges", []):
        a, b = res.get(e["from"]), res.get(e["to"])
        other_b = b["name"] if b else e["to"].replace("external:", "")
        wiring[e["from"]].append({"direction": "out", "kind": e["kind"], "other": other_b, "other_address": e["to"], "detail": e.get("detail"),
                                  "system": (b or {}).get("system")})
        if a:
            wiring[e["to"]].append({"direction": "in", "kind": e["kind"], "other": a["name"], "other_address": e["from"], "detail": e.get("detail"),
                                    "system": a.get("system")})
    handlers = {}
    for f in fact_by_id.values():
        if f["category"] == "lambda_handler":
            handlers.setdefault((f["repo"], f["path"]), f)
    for r in reg.get("resources", []):
        if r["type"] in WIRING_TYPES:
            continue
        ev = [{"type": "config", "repo": r["repo"], "path": r["file"], "lines": [r["line"], max(r["line"], r.get("end_line") or r["line"])],
               "note": "terraform %s" % r["address"]}]
        env = [{"name": k, "target": (res.get(v["ref"]) or {}).get("name") or v.get("ref") if v.get("ref") else v.get("value"),
                "resource": v.get("ref")} for k, v in sorted((r.get("env") or {}).items())]
        item = {"key": "%s %s" % (r["repo"], r["address"]), "name": r["name"], "service": r["service"], "kind": r["kind"], "type": r["type"],
                "address": r["address"], "defined_in": r["repo"], "system": r.get("system"), "runs_systems": r.get("runs_systems"),
                "map_confidence": r.get("map_confidence"), "map_reason": r.get("map_reason"), "handler_file": r.get("handler_file"),
                "attrs": r.get("attrs") or {}, "env_bindings": env, "wiring": wiring.get(r["address"], []), "module": r.get("module"),
                "status": "CONFIRMED", "evidence": ev}
        kb.upsert("resources", item, 0, "stitch")
        if r.get("system") and r["service"] in ("lambda", "ecs", "batch", "glue", "airflow"):
            cev = list(ev)
            h = handlers.get((r["system"], r.get("handler_file")))
            if h:
                cev.append(_ev_from_fact(h))
            kb.upsert("components", {"key": "%s %s" % (r["system"], r["name"]), "name": r["name"], "system": r["system"],
                                     "kind": {"lambda": "serverless function", "ecs": "container service", "batch": "batch job", "glue": "Glue job",
                                              "airflow": "Airflow environment"}[r["service"]] if r["type"] != "aws_ecs_task_definition" else "container task",
                                     "handler": (r.get("package") or {}).get("handler"), "image": ", ".join((r.get("package") or {}).get("images") or []) or None,
                                     "resource": r["address"], "deployed_by": r["repo"], "map_confidence": r.get("map_confidence"),
                                     "status": "CONFIRMED" if r.get("map_confidence") == "high" else "INFERRED",
                                     "reasoning": None if r.get("map_confidence") == "high" else "Mapped to the repository because %s." % (r.get("map_reason") or "of naming"),
                                     "evidence": cev}, 0, "stitch")


# --------------------------------------------------------------------------
# Analyst outputs
# --------------------------------------------------------------------------


def overlay(ws, kb, facts):
    rejected = set()
    corrected = {}
    invalid = []
    narratives = {}
    verdicts = []
    for phase in PHASES:
        for path in sorted(glob.glob(str(ws.p("raw", phase, "*.json")))):
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
            except ValueError:
                invalid.append({"file": path, "errors": ["invalid JSON"]})
                continue
            errs, _ = validate_output(data, phase)
            if errs:
                invalid.append({"file": path, "errors": errs[:10]})
                # keep valid entities from a partially invalid file: drop only offending collections
            rank = PHASE_RANK.get(phase, 2)
            src = data.get("packet") or os.path.basename(path)
            for coll, items in (data.get("entities") or {}).items():
                if coll not in COLLECTIONS or not isinstance(items, list):
                    continue
                for it in items:
                    if not isinstance(it, dict) or not it.get("key"):
                        continue
                    if coll == "documents" and it.get("key") in kb.c["documents"]:
                        it = dict(it, id=it["key"])
                    if coll == "jira":
                        it = dict(it, id=it["key"])
                    kb.upsert(coll, it, rank, src)
            for fv in data.get("fact_verdicts", []) or []:
                if fv.get("verdict") == "rejected":
                    rejected.add(fv.get("fact"))
                elif fv.get("verdict") == "corrected":
                    corrected[fv.get("fact")] = fv.get("note") or fv.get("reason")
            if phase == "verify":
                verdicts.extend(data.get("verdicts", []) or [])
            if phase == "topic" and data.get("topic") and not errs:
                _collect_topic(ws, data, src)
            if phase == "narrative" and isinstance(data.get("narrative"), dict):
                for k, v in data["narrative"].items():
                    if isinstance(v, dict):
                        narratives.setdefault(k, {}).update(v)
                    elif isinstance(v, list):
                        cur = narratives.setdefault(k, [])
                        cur.extend(x for x in v if x not in cur)
                    elif v:
                        narratives[k] = v
    # drop scan-only entities whose only evidence was rejected by an analyst
    dropped = []
    for coll, items in kb.c.items():
        for eid in list(items):
            e = items[eid]
            if e.get("verification") != "scan":
                continue
            fids = [x.get("fact") for x in e.get("evidence", []) if x.get("fact")]
            if fids and all(f in rejected for f in fids):
                dropped.append({"collection": coll, "id": eid, "key": e["key"]})
                del items[eid]
    # verifier verdicts
    applied = Counter()
    index = {}
    for coll, items in kb.c.items():
        for eid in items:
            index[eid] = coll
    for v in verdicts:
        eid = v.get("id")
        coll = v.get("collection") or index.get(eid)
        e = kb.c.get(coll, {}).get(eid) if coll else None
        if not e:
            applied["unknown-id"] += 1
            continue
        verdict = v.get("verdict")
        e.setdefault("verification_notes", []).append({"verdict": verdict, "notes": v.get("notes"), "by": v.get("packet")})
        if verdict in ("verified", "corrected"):
            e["verification"] = "verified"
            for k, val in (v.get("corrections") or {}).items():
                if k not in ("id", "key"):
                    e[k] = val
            for ev in v.get("evidence", []) or []:
                e.setdefault("evidence", []).append(ev)
        elif verdict == "refuted":
            e["verification"] = "refuted"
            e.setdefault("_statuses", []).append((PHASE_RANK["verify"], "UNRESOLVED"))
            e.setdefault("_open_questions", []).append("Verifier refuted this statement: %s" % (v.get("notes") or ""))
        elif verdict == "insufficient":
            e["verification"] = "insufficient-evidence"
            e.setdefault("_statuses", []).append((PHASE_RANK["verify"], "INFERRED" if any(x.get("type") in CODE_EVIDENCE for x in e.get("evidence", [])) else "UNRESOLVED"))
            if not e.get("reasoning"):
                e["reasoning"] = "Verifier: %s" % (v.get("notes") or "evidence does not fully support the statement")
        applied[verdict] += 1
    return {"rejected_facts": len(rejected), "corrected_facts": len(corrected), "dropped_candidates": dropped[:500],
            "invalid_outputs": invalid, "verdicts": dict(applied)}, narratives


# --------------------------------------------------------------------------
# Reconciliation
# --------------------------------------------------------------------------


def _resolve_ref(kb, coll, ref):
    if ref is None:
        return None
    r = str(ref)
    if coll in kb.c and r in kb.c[coll]:
        return r
    eid = make_id(coll, r)
    if coll in kb.c and eid in kb.c[coll]:
        return eid
    moved = getattr(kb, "moved", {}).get(eid) or getattr(kb, "moved", {}).get(r)
    if moved and coll in kb.c and moved in kb.c[coll]:
        return moved
    return None


def reconcile_claims(kb):
    """Attach document claims to the entities they talk about."""
    stats = Counter()
    for cid, cl in kb.c["doc_claims"].items():
        st = None
        for rank, s in sorted(cl.get("_statuses", []), key=lambda x: x[0]):
            st = s
        doc_ev = {"type": "doc", "doc": cl.get("doc"), "section": cl.get("section"), "claim": cid, "quote": (cl.get("quote") or cl.get("statement") or "")[:200]}
        for coll, keys in (cl.get("refs") or {}).items():
            if coll not in kb.c:
                continue
            for k in keys if isinstance(keys, list) else [keys]:
                eid = _resolve_ref(kb, coll, k)
                if not eid:
                    stats["unresolved-link"] += 1
                    continue
                e = kb.c[coll][eid]
                if st == "CORROBORATED":
                    if doc_ev not in e.setdefault("evidence", []):
                        e["evidence"].append(doc_ev)
                    stats["corroborated"] += 1
                elif st == "CONFLICT":
                    e.setdefault("conflicts", []).append({"claim": cid, "doc": cl.get("doc"), "detail": cl.get("conflict") or cl.get("statement")})
                    stats["conflict"] += 1
                e.setdefault("doc_claims", []).append(cid)
    return dict(stats)


def compute_status(e, coll):
    kinds = {x.get("type") for x in e.get("evidence", []) if isinstance(x, dict)}
    if coll == "processes":
        for s in e.get("steps", []) or []:
            kinds |= {x.get("type") for x in s.get("evidence", []) if isinstance(x, dict)}
    ordered = sorted(e.get("_statuses", []), key=lambda x: x[0])
    agent = [s for r, s in ordered if r > 0]
    scan = [s for r, s in ordered if r == 0]
    has_code = bool(kinds & CODE_EVIDENCE)
    has_doc = bool(kinds & DOC_EVIDENCE)
    if e.get("conflicts") or "CONFLICT" in agent:
        return "CONFLICT"
    latest = agent[-1] if agent else None  # the most informed (highest phase) analyst wins
    if latest == "UNRESOLVED":
        return "UNRESOLVED"
    if latest == "INFERRED":
        return "INFERRED" if has_code else ("DOC_ONLY" if has_doc else "INFERRED")
    if has_code:
        return "CORROBORATED" if has_doc else "CONFIRMED"
    if has_doc:
        return "DOC_ONLY"
    if latest in STATUSES:
        return latest
    return scan[-1] if scan and scan[-1] in STATUSES else "UNRESOLVED"


SINGULAR = {"processes": "process", "capabilities": "capability", "entities": "entity", "glossary": "glossary term", "doc_claims": "document claim",
            "anomalies": "anomaly", "state_machines": "state machine", "apis": "API", "jira": "Jira issue"}


def singular(coll):
    return SINGULAR.get(coll, coll[:-1] if coll.endswith("s") else coll)


QUESTION_OWNER = {"business": "Product Owner / SME", "technical": "Tech Lead", "external": "Integration owner", "ops": "Operations"}


def generate_questions(ws, kb, coverage):
    qs = []

    def q(key, question, about, why, priority, owner, evidence=None, detail=None):
        qs.append({"key": key, "question": question, "about": about, "why": why, "priority": priority, "owner": owner,
                   "evidence": evidence or [], "detail": detail, "origin": "generated"})

    # a document claim that conflicts with a linked entity is asked once, on the entity
    claims_on_entities = {c.get("claim") for items in kb.c.values() for e in items.values() for c in (e.get("conflicts") or [])}
    seen_doc_quotes = set()

    def doc_sig(e):
        for x in e.get("evidence", []):
            if isinstance(x, dict) and x.get("type") == "doc":
                return (x.get("doc"), x.get("section"), (x.get("quote") or "")[:80])
        return None

    for coll, items in kb.c.items():
        if coll in ("questions", "documents", "jira", "anomalies"):
            continue
        for eid, e in items.items():
            label = e.get("name") or e.get("statement") or e.get("key")
            if coll == "doc_claims" and eid in claims_on_entities:
                continue
            if e.get("status") == "DOC_ONLY":
                sig = doc_sig(e)
                if sig and sig in seen_doc_quotes:
                    continue
                if sig:
                    seen_doc_quotes.add(sig)
            for oq in e.get("_open_questions", []):
                q("%s:%s:%s" % (coll, eid, short_hash(oq, 6)), oq, [eid], "analyst-raised", "medium",
                  "Product Owner / SME" if coll in ("processes", "rules", "capabilities", "screens", "roles") else "Tech Lead", e.get("evidence", [])[:3])
            st = e.get("status")
            if st == "CONFLICT":
                detail = "; ".join(str(c.get("detail"))[:200] for c in e.get("conflicts", [])[:3]) or e.get("conflict")
                q("conflict:%s" % eid, "Documents and code disagree about %s '%s'. Which behaviour is intended?" % (singular(coll), label), [eid], "conflict", "high",
                  "Product Owner / SME", e.get("evidence", [])[:4], detail)
            elif st == "DOC_ONLY" and coll not in ("glossary",):
                q("doconly:%s" % eid, "'%s' is described in documents but was not found in the code that was provided. Is it implemented elsewhere, manual, or obsolete?" % label,
                  [eid], "doc-only", "high" if coll in ("processes", "rules", "integrations") else "medium", "Product Owner / SME", e.get("evidence", [])[:3])
            elif st == "UNRESOLVED" and coll in ("integrations", "processes", "rules", "jobs", "apis", "screens"):
                q("unresolved:%s" % eid, "%s '%s' could not be determined from code alone. What is the actual behaviour / target?" % (singular(coll).capitalize(), label),
                  [eid], "unresolved", "medium", "Tech Lead", e.get("evidence", [])[:3], e.get("reasoning"))
            elif st == "INFERRED" and coll in ("processes", "rules", "capabilities"):
                q("inferred:%s" % eid, "Please confirm the inferred %s '%s'." % (singular(coll), label), [eid], "inferred", "low", "Product Owner / SME",
                  e.get("evidence", [])[:3], e.get("reasoning"))
    stitch = read_json(ws.p("stitch", "links.json"), {}) or {}
    ext = stitch.get("external_systems", [])
    for x in ext:
        eid = make_id("systems", "ext:" + x["name"])
        q("external:%s" % x["name"], "External system '%s' is called/referenced by %s but its code is not in scope. What is it, who owns it, and what contract/SLA applies?" % (
            x["name"], ", ".join(sorted(x.get("from_systems", {})))), [eid], "external", "medium", "Integration owner")
    by_sys = defaultdict(int)
    for u in stitch.get("unconsumed_endpoints", []):
        by_sys[u["repo"]] += 1
    for sysname, n in by_sys.items():
        if n:
            q("unconsumed:%s" % sysname, "%d endpoint(s) of '%s' have no caller in the provided repositories. Which upstream systems or users call them (or are they unused)?" % (n, sysname),
              [make_id("systems", sysname)], "gap", "medium", "Tech Lead")
    for l in stitch.get("links", []):
        if l["match"] == "ambiguous":
            q("ambiguous:%s" % l["id"], "A call from '%s' to %s %s matches endpoints in several systems (%s). Which one is the real target?" % (
                l["from_system"], l.get("method"), l.get("path"), ", ".join(l.get("candidates", []))), [], "ambiguity", "medium", "Tech Lead")
    try:
        from .memory import Memory
        notes = Memory(ws).kb_corrections()
    except Exception:
        notes = []
    index_all = {eid: coll for coll, items in kb.c.items() for eid in items}
    for n in notes:
        targets = [a for a in n.get("about", []) if a in index_all]
        for a in targets:
            kb.c[index_all[a]][a].setdefault("sme_notes", []).append({"kind": n["kind"], "text": n["text"], "id": n["id"], "at": n["at"]})
        if n["kind"] == "correction":
            q("correction:%s" % n["id"], "A person corrected this: \"%s\". Does the code confirm it?" % n["text"][:300], targets or n.get("about", []),
              "correction", "high", "Tech Lead", detail="Saved context %s (%s)" % (n["id"], n["at"][:10]))
    for r in ws.repos():
        if r.get("ref_warning"):
            q("branch:%s" % r["name"], "Repository '%s': %s. Which branch represents production behaviour?" % (r["name"], r["ref_warning"]),
              [make_id("systems", r["name"])], "branch", "high", "Tech Lead")
    for pkt_phase, pk in (ws.state().get("phases") or {}).items():
        for pid, p in (pk.get("packets") or {}).items():
            if p.get("status") in ("failed",) and p.get("attempts", 0) >= 2:
                q("coverage:%s" % pid, "Analysis packet %s (%s) could not be completed; its scope is not covered by this document." % (pid, p.get("title")), [],
                  "coverage-gap", "high", "KB maintainer")
    # merge with analyst-raised questions
    prev = read_json(ws.p("kb", "question_ids.json"), {}) or {}
    nxt = 1 + max([int(v.split("-")[1]) for v in prev.values()] or [0])
    existing = {}
    for e in kb.c["questions"].values():
        if not e.get("about"):
            e["about"] = [i for ids in (e.get("links") or {}).values() for i in ids]
        e.setdefault("origin", "analyst")
        existing[e["key"]] = e
    for g in qs:
        if g["key"] in existing:
            continue
        existing[g["key"]] = g
    out = {}
    order = {"high": 0, "medium": 1, "low": 2}
    for k in sorted(existing, key=lambda k: (order.get(existing[k].get("priority", "medium"), 1), k)):
        e = dict(existing[k])
        qid = prev.get(k)
        if not qid:
            qid = "Q-%04d" % nxt
            nxt += 1
            prev[k] = qid
        e["id"] = qid
        e.setdefault("priority", "medium")
        e.setdefault("owner", "Product Owner / SME")
        e.setdefault("state", "open")
        out[qid] = e
    kb.c["questions"] = out
    write_json(ws.p("kb", "question_ids.json"), prev)
    # link questions back onto entities
    index = {}
    for coll, items in kb.c.items():
        for eid in items:
            index[eid] = coll
    for qid, qq in out.items():
        for a in qq.get("about", []) or []:
            coll = index.get(a)
            if coll and coll != "questions":
                kb.c[coll][a].setdefault("questions", []).append(qid)


def resolve_refs(kb):
    unresolved = Counter()
    for coll, items in kb.c.items():
        for e in items.values():
            refs = e.get("refs") or {}
            res = {}
            for rc, keys in refs.items():
                if rc not in kb.c:
                    continue
                ids = []
                for k in keys:
                    rid = _resolve_ref(kb, rc, k)
                    if rid:
                        ids.append(rid)
                    else:
                        unresolved[rc] += 1
                        e.setdefault("unresolved_refs", []).append("%s: %s" % (rc, k))
                if ids:
                    res[rc] = sorted(set(ids))
            if res:
                e["links"] = res
    # backlinks
    for coll, items in kb.c.items():
        for eid, e in items.items():
            for rc, ids in (e.get("links") or {}).items():
                for rid in ids:
                    tgt = kb.c[rc].get(rid)
                    if tgt is not None:
                        bl = tgt.setdefault("backlinks", {}).setdefault(coll, [])
                        if eid not in bl:
                            bl.append(eid)
    return dict(unresolved)


def link_structural(kb):
    """Deterministic links that need no analyst: api->system, screen->system, integration->systems, etc."""
    sys_ids = {e["key"]: eid for eid, e in kb.c["systems"].items()}
    for coll in ("apis", "screens", "jobs", "entities", "components", "reports", "configs", "state_machines"):
        for e in kb.c[coll].values():
            s = e.get("system")
            if s and str(s).lower() in sys_ids:
                e.setdefault("refs", {}).setdefault("systems", [])
                if str(s).lower() not in e["refs"]["systems"]:
                    e["refs"]["systems"].append(str(s).lower())
    for e in kb.c["integrations"].values():
        for side in ("from", "to"):
            s = str(e.get(side) or "").lower()
            if s in sys_ids:
                e.setdefault("refs", {}).setdefault("systems", [])
                if s not in e["refs"]["systems"]:
                    e["refs"]["systems"].append(s)


def finalize(kb):
    for coll, items in kb.c.items():
        for e in items.values():
            if coll not in ("documents", "jira", "questions", "anomalies"):
                e["status"] = compute_status(e, coll)
            e.pop("_statuses", None)
            if coll == "processes":
                e["steps"] = sorted(e.get("steps", []) or [], key=lambda s: (s.get("n") if isinstance(s.get("n"), (int, float)) else 999))
            if coll == "state_machines" and e.get("states"):
                _normalise_states(e)


def _normalise_states(sm):
    """Analysts may give states as names or as objects ({name, initial, terminal, max_dwell}).
    Keep `states` as a list of names for every reader and move the details to `state_details`."""
    names, details = [], list(sm.get("state_details") or [])
    known = {d.get("name") for d in details if isinstance(d, dict)}
    for s in sm.get("states") or []:
        if isinstance(s, dict):
            n = str(s.get("name") or s.get("state") or "").strip()
            if n and n not in known:
                details.append(s)
                known.add(n)
        else:
            n = str(s).strip()
        if n and n not in names:
            names.append(n)
    sm["states"] = names
    if details:
        sm["state_details"] = details


def _context_extras(ws):
    """Deterministic estate-level views carried into the KB: data-store register, DAG graph, cloud summary, engineering insights."""
    st = read_json(ws.p("stitch", "links.json"), {}) or {}
    reg = read_json(ws.p("stitch", "infra.json"), {}) or {}
    ins = read_json(ws.p("insights", "insights.json"), {}) or {}
    return {"data_stores": st.get("data_stores", []), "dag_graph": st.get("dag_graph", {"nodes": [], "edges": []}),
            "cloud": dict(st.get("cloud") or {}, edges=reg.get("edges", [])), "engineering": ins}


def _collect_topic(ws, data, src):
    """Gather topic analysts' walk-throughs and impact notes into topics/<slug>/analysis.json."""
    slug = str(data["topic"])
    path = ws.p("topics", slug, "analysis.json")
    if not path.parent.exists():
        return
    cur = read_json(path, {}) or {}
    if cur.get("_merge_run") != ws.state().get("_merge_run"):
        cur = {"_merge_run": ws.state().get("_merge_run"), "walkthrough": [], "impact": [], "summaries": [], "packets": []}
    cur["packets"].append(src)
    if data.get("summary"):
        cur["summaries"].append({"packet": src, "text": str(data["summary"])[:2000]})
    seen = {(w.get("name"), w.get("system")) for w in cur["walkthrough"]}
    for w in data.get("walkthrough") or []:
        if isinstance(w, dict) and (w.get("name"), w.get("system")) not in seen:
            cur["walkthrough"].append(dict(w, packet=src))
    for im in data.get("impact") or []:
        if isinstance(im, dict):
            cur["impact"].append(dict(im, packet=src))
    write_json(path, cur, indent=1)


def _ent_norm(v):
    parts = [x for x in re.split(r"[\s.:/]+", str(v or "").lower()) if x]
    v = re.sub(r"[^a-z0-9]", "", parts[-1] if parts else "")
    return v[:-1] if v.endswith("s") else v


def _fold_into(a, m):
    """Add what a mined lifecycle knows to entry a: states, transitions (enriching a matching
    analyst transition with the code's guard and evidence), writers and gaps."""
    names = {(x.get("name") if isinstance(x, dict) else x) for x in a.get("states") or []}
    for st in m.get("states") or []:
        nm = st.get("name") if isinstance(st, dict) else st
        if nm not in names:
            a.setdefault("states", []).append(st)
            names.add(nm)
    trans = a.setdefault("transitions", [])
    for t in m.get("transitions") or []:
        if not isinstance(t, dict):
            continue
        same = [x for x in trans if isinstance(x, dict) and x.get("from") == t.get("from") and x.get("to") == t.get("to")]
        if not same and t.get("from") in ("(new)", "(start)"):
            same = [x for x in trans if isinstance(x, dict) and x.get("from") in ("(new)", "(start)") and x.get("to") == t.get("to")]
        if same:
            for x in same:
                for k in ("how", "guard", "guard_enforcement", "blocked", "except", "functions"):
                    if t.get(k) and not x.get(k):
                        x[k] = t[k]
                if t.get("evidence"):
                    have = {json.dumps(e, sort_keys=True) for e in x.get("evidence") or []}
                    for e in t["evidence"]:
                        if json.dumps(e, sort_keys=True) not in have:
                            x.setdefault("evidence", []).append(e)
            continue
        trans.append(dict(t, source="mined from code"))
    for k in ("writers", "anomalies_found"):
        for x in m.get(k) or []:
            if x not in (a.get(k) or []):
                a.setdefault(k, []).append(x)
    a["mined_from_code"] = True


def fold_mined_machines(kb):
    """A lifecycle mined from code and one written by an analyst for the same entity and field
    become one entry: the analyst's wording and rules, plus the mined states, transitions,
    writers and gaps that the analyst entry lacks. Works both when the analyst reused the mined
    entry's key (the analyst text overwrote it) and when the analyst used a different key."""
    sms = kb.c["state_machines"]
    folded = 0
    for m in kb.mined_machines:
        mid = m["id"]
        cur = sms.get(mid)
        overlaid = cur is not None and any(s != "statemine" for s in cur.get("sources") or [])
        if overlaid:
            _fold_into(cur, m)
            folded += 1
            continue
        if cur is None:
            continue
        for eid, a in list(sms.items()):
            if eid == mid or (a.get("mined") and not any(s != "statemine" for s in a.get("sources") or [])):
                continue
            same_sys = (a.get("system") or "") == (m.get("system") or "") or m.get("system") in (a.get("systems") or [])
            ea, em = _ent_norm(a.get("entity")), _ent_norm(m.get("entity"))
            same_ent = bool(ea) and ea == em
            same_fld = (a.get("field") or "status").lower() == (m.get("field") or "status").lower()
            if not (same_sys and same_ent and same_fld):
                continue
            _fold_into(a, m)
            if m.get("key") not in (a.get("aliases") or []):
                a.setdefault("aliases", []).append(m["key"])
            sms.pop(mid, None)
            kb.moved[mid] = eid
            folded += 1
            break
    return folded


def run_merge(ws):
    st = ws.state()
    st["_merge_run"] = now_iso()
    ws.save_state(st)
    kb = KB()
    facts = baseline(ws, kb)
    ov, narratives = overlay(ws, kb, facts)
    fold_mined_machines(kb)
    claim_stats = reconcile_claims(kb)
    link_structural(kb)
    unresolved_refs = resolve_refs(kb)
    finalize(kb)
    generate_questions(ws, kb, ov)
    for items in kb.c.values():
        for e in items.values():
            e.pop("_open_questions", None)
    cfg = ws.config()
    st = ws.state()
    repos_meta = []
    for r in ws.repos():
        prof = read_json(ws.p("census", "repos", r["name"] + ".json"), {}) or {}
        g = prof.get("git") or {}
        repos_meta.append({"name": r["name"], "role": r.get("role"), "path": r.get("source_path") or r["path"], "commit": g.get("commit"), "branch": g.get("branch"),
                           "analysis_branch": r.get("analysis_branch"), "snapshot": r.get("snapshot"), "ref_warning": r.get("ref_warning"),
                           "remote": g.get("remote"), "dirty": g.get("dirty"), "last_commit_date": g.get("last_commit_date"),
                           "type": prof.get("inferred_type"), "loc": (prof.get("totals") or {}).get("loc"), "files": (prof.get("totals") or {}).get("files")})
    phases = {}
    for name, ph in (st.get("phases") or {}).items():
        pk = ph.get("packets") or {}
        phases[name] = {"status": ph.get("status"), "packets": len(pk), "done": sum(1 for p in pk.values() if p.get("status") == "done"),
                        "failed": sum(1 for p in pk.values() if p.get("status") == "failed")}
    status_counts = {coll: dict(Counter(e.get("status") for e in items.values())) for coll, items in kb.c.items()}
    verification_counts = {coll: dict(Counter(e.get("verification") for e in items.values())) for coll, items in kb.c.items()}
    out = {
        "meta": {
            "system_name": cfg.get("system_name", "System"), "subtitle": cfg.get("subtitle"), "organisation": cfg.get("organisation"),
            "generated_at": now_iso(), "repos": repos_meta, "phases": phases, "depth": cfg.get("depth", "standard"),
            "counts": {k: len(v) for k, v in kb.c.items()}, "status_counts": status_counts, "verification_counts": verification_counts,
            "merge": {"facts": len(facts), "claim_reconciliation": claim_stats, "unresolved_refs": unresolved_refs, **{k: v for k, v in ov.items() if k != "dropped_candidates"},
                      "dropped_candidates": len(ov.get("dropped_candidates", []))},
            "audience": cfg.get("audience", "Product Owners and Subject-Matter Experts"),
        },
        "narrative": narratives,
        "context": _context_extras(ws),
    }
    for coll in COLLECTIONS:
        out[coll] = sorted(kb.c[coll].values(), key=lambda e: e["id"])
    write_json(ws.p("kb", "kb.json"), out, indent=1)
    ws.mark_phase("merge", "done", entities=sum(len(v) for v in kb.c.values()))
    print("merge: %s" % ", ".join("%s=%d" % (k, len(v)) for k, v in kb.c.items() if v))
    if ov["invalid_outputs"]:
        print("merge: %d analyst output file(s) had validation errors (valid parts merged); see meta.merge.invalid_outputs" % len(ov["invalid_outputs"]))
    return out
