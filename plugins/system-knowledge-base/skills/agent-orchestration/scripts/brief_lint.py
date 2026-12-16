#!/usr/bin/env python3
"""Check launch briefs and worker results before and after a run.

  brief <brief.md> [--json] [--min-score 0.7]
      Does the brief for an autonomous agent or a worker contain what a long
      run needs: goal, definitions, success test, outcomes that do not count,
      verification, stop and return conditions, budget, deliverable, progress
      state, constraints, and (for workers) a result contract? Flags vague
      wording and unbounded instructions.

  contract <contract.json> <result.json ...> [--json]
      Validate worker results against a contract: a JSON Schema subset
      (type, required, properties, items, enum, minItems, maxItems,
      minLength, maxLength, minimum, maximum, pattern) plus "max_tokens" for
      the whole result.

Python 3.8+, standard library only.
"""

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "context-engineering", "scripts"))
import ctxio as C  # noqa: E402

ELEMENTS = [
    ("goal", "Goal and why it matters", r"(^|\n)#+\s*(goal|objective|mission|purpose|task)\b|\b(the goal is|your goal|objective:|we need you to)\b", 1.0),
    ("definitions", "Definitions of the terms the goal uses", r"(^|\n)#+\s*(definitions?|terms|glossary)\b|\b(means|is defined as|we call|refers to)\b", 0.6),
    ("success", "Exact success test", r"\b(success (is|means|criteria|condition)|done (when|means)|definition of done|acceptance criteria|counts as (a )?(solution|success)|you have succeeded)\b", 1.0),
    ("non_counting", "Outcomes that do not count", r"\b(does not count|do(es)? not count as|not acceptable|will be rejected|is not a solution|out of scope|not enough to|partial .* (is|are) not)\b", 0.8),
    ("verification", "How results are verified", r"\b(verif(y|ied|ication)|check(ed)? (by|with|that)|tests? (must )?pass|reproduc|independent(ly)? (check|review)|proof|audit)\b", 0.9),
    ("stop", "When to stop and return", r"\b(stop (when|if|after)|return (when|if|to me|only when)|escalate|give up|halt|report back|come back)\b", 1.0),
    ("budget", "Budget and effort floor", r"\b(budget|at most|no more than|up to \d|at least \d|minimum of|time limit|hours?|tokens|attempts|iterations|do not stop before)\b", 0.7),
    ("deliverable", "Deliverable and format", r"(^|\n)#+\s*(deliverables?|output|report|result)\b|\b(deliver|write (it|the result|your answer) to|output format|return a|json schema|in the following format)\b", 1.0),
    ("progress", "Where progress and state are kept", r"\b(progress|checkpoint|log (your|each)|state file|plan\.md|notes file|record (what|each)|journal)\b", 0.6),
    ("constraints", "Constraints and permissions", r"\b(must not|never|do not|don't|only (use|touch|edit|modify)|not allowed|forbidden|read-only|without (asking|approval))\b", 0.8),
    ("context", "Starting context and pointers", r"\b(you (have|can use)|available (tools|files|data)|start (from|with|by reading)|the repository|inputs?:|resources?:|background)\b", 0.6),
]
WORKER_ELEMENTS = [("contract", "Result contract for workers", r"\b(result (contract|schema|format)|return (a )?json|fields?:|schema|handoff)\b", 0.9),
                   ("diversity", "How parallel workers differ", r"\b(different (approach|strategy|angle)|diversity|do not duplicate|each worker|assigned (a|an) (approach|slice|part))\b", 0.5)]
VAGUE = re.compile(r"\b(try to|as much as possible|if possible|be thorough|do your best|as needed|etc\.?|and so on|various|some kind of|good enough|appropriate(ly)?|reasonable)\b", re.I)
UNBOUNDED = re.compile(r"\b(never stop|keep going (forever|indefinitely)|until (it|you) (is|are) perfect|no matter what|at all costs)\b", re.I)


def lint_brief(text, worker=False):
    found, missing = [], []
    score = total = 0.0
    for key, label, rx, w in ELEMENTS + (WORKER_ELEMENTS if worker else []):
        total += w
        if re.search(rx, text, re.I):
            score += w
            found.append(key)
        else:
            missing.append({"element": key, "what": label, "weight": w})
    vague = sorted({m.group(0).lower() for m in VAGUE.finditer(text)})
    unbounded = sorted({m.group(0).lower() for m in UNBOUNDED.finditer(text)})
    notes = []
    if unbounded:
        notes.append("Unbounded persistence (%s): pair it with explicit stop conditions and a budget." % ", ".join(unbounded))
    if "success" in found and "non_counting" not in found:
        notes.append("A success test without outcomes that do not count invites near-misses being reported as success.")
    if "stop" not in found:
        notes.append("No stop or return condition: the agent will either stop too early or never return.")
    if "verification" not in found:
        notes.append("No verification step: long runs need a check the agent cannot talk its way past.")
    tok = C.estimate_tokens(text)
    if tok > 6000:
        notes.append("The brief is ~%d tokens; move background into files the agent reads when needed." % tok)
    return {"score": round(score / total, 3), "found": found, "missing": missing, "vague": vague, "notes": notes, "tokens": tok}


TYPES = {"object": dict, "array": list, "string": str, "number": (int, float), "integer": int, "boolean": bool, "null": type(None)}


def validate(value, schema, path="$"):
    errs = []
    t = schema.get("type")
    if t:
        ts = t if isinstance(t, list) else [t]
        ok = any(isinstance(value, TYPES[x]) and not (x in ("number", "integer") and isinstance(value, bool)) for x in ts if x in TYPES)
        if not ok:
            return ["%s: expected %s, got %s" % (path, "/".join(ts), type(value).__name__)]
    if "enum" in schema and value not in schema["enum"]:
        errs.append("%s: %r not in %s" % (path, value, schema["enum"]))
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append("%s: shorter than %d" % (path, schema["minLength"]))
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errs.append("%s: longer than %d characters" % (path, schema["maxLength"]))
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append("%s: does not match %s" % (path, schema["pattern"]))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append("%s: below %s" % (path, schema["minimum"]))
        if "maximum" in schema and value > schema["maximum"]:
            errs.append("%s: above %s" % (path, schema["maximum"]))
    if isinstance(value, dict):
        for k in schema.get("required", []):
            if k not in value:
                errs.append("%s: missing '%s'" % (path, k))
        props = schema.get("properties", {})
        for k, v in value.items():
            if k in props:
                errs.extend(validate(v, props[k], "%s.%s" % (path, k)))
            elif schema.get("additionalProperties") is False:
                errs.append("%s: unexpected '%s'" % (path, k))
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append("%s: fewer than %d items" % (path, schema["minItems"]))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append("%s: more than %d items" % (path, schema["maxItems"]))
        if "items" in schema:
            for i, v in enumerate(value):
                errs.extend(validate(v, schema["items"], "%s[%d]" % (path, i)))
    return errs


def check_contract(contract, path):
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
        data = json.loads(raw)
    except (OSError, ValueError) as e:
        return ["%s: cannot read JSON (%s)" % (path, e)]
    errs = validate(data, contract)
    mt = contract.get("max_tokens")
    if mt and C.estimate_tokens(raw) > mt:
        errs.append("$: ~%d tokens, contract allows %d" % (C.estimate_tokens(raw), mt))
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check launch briefs and worker results.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("brief")
    p.add_argument("brief")
    p.add_argument("--worker", action="store_true", help="also require a result contract and a diversity rule")
    p.add_argument("--json", action="store_true")
    p.add_argument("--min-score", type=float)
    p = sub.add_parser("contract")
    p.add_argument("contract")
    p.add_argument("results", nargs="+")
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "brief":
        with open(a.brief, encoding="utf-8") as fh:
            r = lint_brief(fh.read(), a.worker)
        if a.json:
            print(json.dumps(r, indent=2))
        else:
            print("brief score %.2f (~%d tokens)" % (r["score"], r["tokens"]))
            for m in r["missing"]:
                print("  missing: %s" % m["what"])
            if r["vague"]:
                print("  vague wording: %s" % ", ".join(r["vague"]))
            for n in r["notes"]:
                print("  note: %s" % n)
        if a.min_score is not None and r["score"] < a.min_score:
            return 1
    elif a.cmd == "contract":
        with open(a.contract, encoding="utf-8") as fh:
            contract = json.load(fh)
        res = {p: check_contract(contract, p) for p in a.results}
        if a.json:
            print(json.dumps(res, indent=2))
        else:
            for p, errs in res.items():
                print("%s: %s" % (p, "OK" if not errs else "%d problems" % len(errs)))
                for e in errs[:20]:
                    print("  - %s" % e)
        return 1 if any(res.values()) else 0
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
