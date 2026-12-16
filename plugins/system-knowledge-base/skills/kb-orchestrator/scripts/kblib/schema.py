"""Validation of analyst (sub-agent) output files against the KB contract.

`kbtool.py check-output <file>` is run by every agent before it reports
back, and `kbtool.py check --phase <p>` is run by the orchestrator after each
wave. Errors block the packet; warnings are reported but accepted."""

import json
import os

from .common import COLLECTIONS, STATUSES

PHASES = ["census", "code", "integration", "docs", "jira", "capability", "process", "lifecycle", "context", "verify", "narrative", "topic"]
EVIDENCE_TYPES = {"code", "config", "contract", "sql", "doc", "jira", "git", "stitch"}
CODE_EVIDENCE = {"code", "config", "contract", "sql", "stitch"}
DOC_EVIDENCE = {"doc", "jira"}

REQUIRED = {
    "systems": ["key", "name"],
    "components": ["key", "name", "system"],
    "capabilities": ["key", "name"],
    "processes": ["key", "name"],
    "screens": ["key", "name", "system"],
    "apis": ["key", "system"],
    "integrations": ["key", "from", "to", "kind"],
    "channels": ["key", "name"],
    "entities": ["key", "name"],
    "state_machines": ["key", "entity"],
    "rules": ["key", "statement"],
    "jobs": ["key", "name", "system"],
    "roles": ["key", "name"],
    "reports": ["key", "name"],
    "configs": ["key", "name"],
    "glossary": ["key", "name"],
    "documents": ["key"],
    "doc_claims": ["key", "statement", "doc"],
    "jira": ["key"],
    "questions": ["key", "question"],
    "anomalies": ["key", "description"],
    "resources": ["key", "name"],
    "contexts": ["key", "name"],
    "findings": ["key", "name", "label"],
    "decisions": ["key", "name"],
}
NO_STATUS_NEEDED = {"documents", "jira", "questions", "anomalies", "glossary"}
FINDING_LABELS = {"confirmed", "likely", "smell"}


def _check_evidence(ev, where, errors, warnings):
    if not isinstance(ev, list):
        errors.append("%s: evidence must be a list" % where)
        return set()
    kinds = set()
    for i, e in enumerate(ev):
        if not isinstance(e, dict):
            errors.append("%s: evidence[%d] must be an object" % (where, i))
            continue
        t = e.get("type")
        if t not in EVIDENCE_TYPES:
            errors.append("%s: evidence[%d].type '%s' not in %s" % (where, i, t, sorted(EVIDENCE_TYPES)))
            continue
        kinds.add(t)
        if t in ("code", "config", "contract", "sql"):
            if not e.get("repo") or not e.get("path"):
                errors.append("%s: evidence[%d] (%s) needs repo and path" % (where, i, t))
            ln = e.get("lines")
            if not (isinstance(ln, list) and len(ln) in (1, 2) and all(isinstance(x, int) and x > 0 for x in ln)):
                errors.append("%s: evidence[%d].lines must be [start, end] positive integers" % (where, i))
        elif t == "doc":
            if not e.get("doc"):
                errors.append("%s: evidence[%d] (doc) needs doc id" % (where, i))
        elif t == "jira":
            if not e.get("key"):
                errors.append("%s: evidence[%d] (jira) needs key" % (where, i))
        elif t == "git" and not e.get("commit"):
            warnings.append("%s: evidence[%d] (git) without commit" % (where, i))
    return kinds


def validate_output(data, expected_phase=None):
    errors, warnings = [], []
    if not isinstance(data, dict):
        return ["output must be a JSON object"], warnings
    phase = data.get("phase")
    if phase not in PHASES:
        errors.append("phase must be one of %s" % PHASES)
    if expected_phase and phase != expected_phase:
        errors.append("phase '%s' does not match packet phase '%s'" % (phase, expected_phase))
    if not data.get("packet"):
        errors.append("packet id missing")
    ents = data.get("entities", {})
    if not isinstance(ents, dict):
        errors.append("entities must be an object keyed by collection")
        ents = {}
    for coll, items in ents.items():
        if coll not in COLLECTIONS:
            errors.append("unknown collection '%s' (allowed: %s)" % (coll, ", ".join(COLLECTIONS)))
            continue
        if not isinstance(items, list):
            errors.append("entities.%s must be a list" % coll)
            continue
        for i, it in enumerate(items):
            where = "%s[%d]%s" % (coll, i, (" " + str(it.get("key"))) if isinstance(it, dict) else "")
            if not isinstance(it, dict):
                errors.append("%s must be an object" % where)
                continue
            for f in REQUIRED[coll]:
                if it.get(f) in (None, ""):
                    if coll == "state_machines" and f == "entity" and (it.get("parts") or it.get("kind") in ("distributed", "pipeline", "ui")):
                        continue  # lifecycles that span systems, pipelines or screens are carried by parts, not one entity
                    errors.append("%s: missing '%s'" % (where, f))
            st = it.get("status")
            if coll not in NO_STATUS_NEEDED:
                if st not in STATUSES:
                    errors.append("%s: status '%s' not in %s" % (where, st, STATUSES))
            kinds = _check_evidence(it.get("evidence", []), where, errors, warnings)
            if coll == "processes":
                for j, step in enumerate(it.get("steps", []) or []):
                    if not isinstance(step, dict) or not step.get("action"):
                        errors.append("%s: steps[%d] needs an 'action'" % (where, j))
                        continue
                    sk = _check_evidence(step.get("evidence", []), "%s step %d" % (where, j + 1), errors, warnings)
                    kinds |= sk
                    if step.get("status") and step["status"] not in STATUSES:
                        errors.append("%s: steps[%d].status invalid" % (where, j))
            if st in ("CONFIRMED", "CORROBORATED") and not (kinds & CODE_EVIDENCE):
                errors.append("%s: status %s requires at least one code/config/contract evidence item" % (where, st))
            if st == "CORROBORATED" and not (kinds & DOC_EVIDENCE):
                errors.append("%s: status CORROBORATED requires code evidence AND doc/jira evidence" % where)
            if st == "DOC_ONLY" and (kinds & CODE_EVIDENCE):
                errors.append("%s: DOC_ONLY must not carry code evidence (use CORROBORATED or CONFLICT)" % where)
            if st == "DOC_ONLY" and not (kinds & DOC_EVIDENCE):
                errors.append("%s: DOC_ONLY requires doc or jira evidence" % where)
            if st == "INFERRED" and not it.get("reasoning"):
                errors.append("%s: INFERRED requires 'reasoning'" % where)
            if st == "CONFLICT" and not it.get("conflict"):
                warnings.append("%s: CONFLICT should explain the disagreement in 'conflict'" % where)
            if coll not in NO_STATUS_NEEDED and not it.get("evidence") and st not in ("UNRESOLVED",) and coll != "processes":
                errors.append("%s: no evidence" % where)
            if coll == "findings":
                if str(it.get("label") or "").lower() not in FINDING_LABELS:
                    errors.append("%s: label must be confirmed|likely|smell" % where)
                if str(it.get("label") or "").lower() in ("confirmed", "likely") and not it.get("sequence"):
                    errors.append("%s: confirmed/likely findings need a 'sequence' of steps, each citing code" % where)
                if str(it.get("label") or "").lower() == "likely" and not it.get("unverified_step"):
                    warnings.append("%s: a likely finding should name its 'unverified_step'" % where)
                for j, stp in enumerate(it.get("sequence") or []):
                    if isinstance(stp, dict) and stp.get("evidence"):
                        kinds |= _check_evidence(stp["evidence"], "%s sequence %d" % (where, j + 1), errors, warnings)
            if coll == "state_machines":
                for j, tr in enumerate(it.get("transitions") or []):
                    if not isinstance(tr, dict) or "to" not in tr:
                        errors.append("%s: transitions[%d] needs at least 'to'" % (where, j))
                    elif tr.get("evidence"):
                        _check_evidence(tr["evidence"], "%s transition %d" % (where, j + 1), errors, warnings)
            if coll == "questions" and it.get("priority") not in (None, "high", "medium", "low"):
                errors.append("%s: priority must be high|medium|low" % where)
    for i, v in enumerate(data.get("verdicts", []) or []):
        if v.get("verdict") not in ("verified", "corrected", "refuted", "insufficient"):
            errors.append("verdicts[%d]: verdict must be verified|corrected|refuted|insufficient" % i)
        if not v.get("id"):
            errors.append("verdicts[%d]: id missing" % i)
    for i, v in enumerate(data.get("fact_verdicts", []) or []):
        if v.get("verdict") not in ("confirmed", "rejected", "corrected"):
            errors.append("fact_verdicts[%d]: verdict must be confirmed|rejected|corrected" % i)
    if phase == "topic":
        if not data.get("topic"):
            errors.append("topic phase output needs 'topic' (the topic slug from the packet)")
        for i, w in enumerate(data.get("walkthrough") or []):
            where = "walkthrough[%d]" % i
            if not isinstance(w, dict) or not w.get("name"):
                errors.append("%s needs a 'name'" % where)
                continue
            if w.get("status") and w["status"] not in STATUSES:
                errors.append("%s: status invalid" % where)
            if not w.get("steps"):
                errors.append("%s needs 'steps' (each one layer: screen, API, service, data, message, job, external)" % where)
            for j, step in enumerate(w.get("steps") or []):
                sw = "%s step %d" % (where, j + 1)
                if not isinstance(step, dict) or not step.get("action"):
                    errors.append("%s needs an 'action'" % sw)
                    continue
                kinds = _check_evidence(step.get("evidence", []), sw, errors, warnings)
                if step.get("status") and step["status"] not in STATUSES:
                    errors.append("%s: status invalid" % sw)
                if step.get("status") in ("CONFIRMED", "CORROBORATED") and not (kinds & CODE_EVIDENCE):
                    errors.append("%s: status %s requires code evidence" % (sw, step["status"]))
                if not step.get("evidence") and step.get("status") not in ("UNRESOLVED", "INFERRED"):
                    errors.append("%s: cite code evidence, or mark the step INFERRED or UNRESOLVED" % sw)
                for k, dref in enumerate(step.get("data") or []):
                    if not isinstance(dref, dict) or not dref.get("table"):
                        errors.append("%s: data[%d] needs 'table' (and 'columns', 'op')" % (sw, k))
        for i, im in enumerate(data.get("impact") or []):
            if not isinstance(im, dict) or not im.get("affected"):
                errors.append("impact[%d] needs 'affected' (and 'change', 'why', 'evidence')" % i)
            elif im.get("evidence"):
                _check_evidence(im["evidence"], "impact[%d]" % i, errors, warnings)
    if phase == "narrative" and not data.get("narrative"):
        errors.append("narrative phase output needs a 'narrative' object")
    total = sum(len(v) for v in ents.values() if isinstance(v, list))
    if total == 0 and not data.get("verdicts") and not data.get("walkthrough") and phase not in ("narrative",):
        warnings.append("output contains no entities - explain why in 'summary' and 'coverage.notes'")
    if not data.get("coverage"):
        warnings.append("coverage section missing (what was read / skipped)")
    return errors, warnings


def check_file(path, expected_phase=None):
    if not os.path.exists(path):
        return ["file not found: %s" % path], []
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except ValueError as exc:
        return ["invalid JSON: %s" % exc], []
    return validate_output(data, expected_phase)


def check_phase(ws, phase, finalize=False):
    st = ws.state()
    pk = st.get("phases", {}).get(phase, {}).get("packets", {})
    summary = {"done": 0, "invalid": 0, "missing": 0, "pending": 0}
    report = []
    for pid, p in pk.items():
        out = p.get("output")
        if out and os.path.exists(out):
            errs, warns = check_file(out, phase)
            if errs:
                p["status"] = "failed"
                p["errors"] = errs[:20]
                summary["invalid"] += 1
                report.append((pid, "invalid", errs[:5]))
            else:
                p["status"] = "done"
                p["warnings"] = warns[:20]
                p.pop("errors", None)
                summary["done"] += 1
        else:
            if p.get("status") == "dispatched" and finalize:
                p["status"] = "failed"
                p["errors"] = ["no output written"]
                summary["missing"] += 1
                report.append((pid, "missing", []))
            elif p.get("status") == "dispatched":
                summary["missing"] += 1
            else:
                summary["pending"] += 1
    ph = st.get("phases", {}).get(phase, {})
    if pk and summary["done"] == len(pk):
        ph["status"] = "done"
    ws.save_state(st)
    return summary, report
