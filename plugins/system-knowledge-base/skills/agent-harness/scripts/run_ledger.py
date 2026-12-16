#!/usr/bin/env python3
"""A tamper-evident experiment ledger with acceptance gates for autonomous loops.

An improvement loop (an agent tuning a prompt, a harness, code for a metric)
needs three things outside the agent's control: a record it cannot rewrite,
a metric it cannot edit, and a rule for keeping or discarding each attempt.

  init --ledger L --metric NAME --direction max|min --root DIR --locked "glob,glob" [--baseline VALUE] [--min-gain 0.0]
       Create the ledger; hash the locked files (evaluation code, tests, data) under DIR.
  record --ledger L --hypothesis "..." --change "..." --value V [--diff FILE] [--cost C] [--notes "..."]
       Append an attempt and decide: accepted when the locked files are unchanged, the idea is not a repeat,
       and V beats the best accepted value by at least min-gain. Exit 0 accepted, 2 rejected.
  status --ledger L [--plateau 8]     best value, acceptance rate, recent attempts, plateau and repetition warnings
  verify --ledger L                   check the hash chain and the locked files
  best --ledger L                     the entry to roll back to (best accepted)

Python 3.8+, standard library only.
"""

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "context-engineering", "scripts"))
import ctxio as C  # noqa: E402


def now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0, tzinfo=None).isoformat() + "Z"


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def hash_locked(root, patterns):
    out = {}
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules")]
        for f in files:
            rel = os.path.relpath(os.path.join(base, f), root).replace(os.sep, "/")
            if any(fnmatch.fnmatch(rel, p) for p in patterns):
                with open(os.path.join(base, f), "rb") as fh:
                    out[rel] = sha(fh.read())
    return out


def load(path):
    if not os.path.isfile(path):
        raise SystemExit("No ledger at %s (run init)" % path)
    with open(path, encoding="utf-8") as fh:
        return [json.loads(l) for l in fh if l.strip()]


def append(path, entry, prev):
    entry["prev"] = prev["hash"] if prev else None
    body = json.dumps({k: v for k, v in entry.items() if k != "hash"}, sort_keys=True, ensure_ascii=False)
    entry["hash"] = sha(body)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
    return entry


def better(a, b, direction):
    return a > b if direction == "max" else a < b


def best_entry(entries):
    head = entries[0]
    best = None
    for e in entries:
        if e["kind"] in ("baseline", "attempt") and e.get("accepted"):
            if best is None or better(e["value"], best["value"], head["direction"]):
                best = e
    return best


def similar(text, entries, threshold=0.7):
    w = set(C.content_words(text))
    hits = []
    for e in entries:
        if e["kind"] != "attempt":
            continue
        s = C.jaccard(w, set(C.content_words(e["hypothesis"] + " " + e["change"])))
        if s >= threshold:
            hits.append((e["seq"], round(s, 2), e.get("accepted")))
    return hits


def cmd_init(a):
    if os.path.exists(a.ledger):
        raise SystemExit("Ledger exists: %s" % a.ledger)
    root = os.path.abspath(a.root)
    ledger_abs = os.path.abspath(a.ledger)
    patterns = [p.strip() for p in a.locked.split(",") if p.strip()]
    locked = hash_locked(root, patterns)
    if not locked:
        raise SystemExit("No files match the locked patterns under %s" % root)
    d = os.path.dirname(ledger_abs)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    head = {"seq": 0, "kind": "header", "at": now(), "metric": a.metric, "direction": a.direction, "root": root,
            "locked_patterns": patterns, "locked": locked, "min_gain": a.min_gain}
    prev = append(a.ledger, head, None)
    if a.baseline is not None:
        append(a.ledger, {"seq": 1, "kind": "baseline", "at": now(), "value": a.baseline, "accepted": True,
                          "hypothesis": "baseline", "change": "none"}, prev)
    print("ledger %s: %d locked files, metric %s (%s)" % (a.ledger, len(locked), a.metric, a.direction))
    return 0


def cmd_record(a):
    entries = load(a.ledger)
    head = entries[0]
    reasons = []
    current = hash_locked(head["root"], head["locked_patterns"])
    changed = sorted(k for k in set(head["locked"]) | set(current) if head["locked"].get(k) != current.get(k))
    if changed:
        reasons.append("locked files changed: %s" % ", ".join(changed[:6]))
    rep = similar(a.hypothesis + " " + a.change, entries)
    if rep:
        reasons.append("repeats earlier attempts %s" % ", ".join("#%d (%.2f%s)" % (s, sim, ", accepted" if acc else "") for s, sim, acc in rep[:4]))
    best = best_entry(entries)
    gain = None
    if best is not None:
        gain = (a.value - best["value"]) if head["direction"] == "max" else (best["value"] - a.value)
        if gain < head.get("min_gain", 0.0) or gain <= 0:
            reasons.append("no gain over best #%d (%s %s; gain %.4g, needed > %.4g)" % (best["seq"], head["metric"], best["value"], gain,
                                                                                    max(0.0, head.get("min_gain", 0.0))))
    diff_hash = None
    if a.diff:
        with open(a.diff, "rb") as fh:
            diff_hash = sha(fh.read())
    entry = {"seq": entries[-1]["seq"] + 1, "kind": "attempt", "at": now(), "hypothesis": a.hypothesis, "change": a.change,
             "value": a.value, "gain": gain, "diff_sha256": diff_hash, "cost": a.cost, "notes": a.notes,
             "accepted": not reasons, "reasons": reasons}
    append(a.ledger, entry, entries[-1])
    print("#%d %s: %s=%s%s" % (entry["seq"], "ACCEPTED" if entry["accepted"] else "REJECTED", head["metric"], a.value,
                                ("" if entry["accepted"] else " - " + "; ".join(reasons))))
    return 0 if entry["accepted"] else 2


def cmd_verify(a):
    entries = load(a.ledger)
    problems = []
    prev = None
    for e in entries:
        body = json.dumps({k: v for k, v in e.items() if k != "hash"}, sort_keys=True, ensure_ascii=False)
        if sha(body) != e.get("hash"):
            problems.append("entry #%s was modified after it was written" % e.get("seq"))
        if e.get("prev") != (prev["hash"] if prev else None):
            problems.append("chain broken before entry #%s (entries removed or reordered)" % e.get("seq"))
        prev = e
    head = entries[0]
    current = hash_locked(head["root"], head["locked_patterns"])
    changed = sorted(k for k in set(head["locked"]) | set(current) if head["locked"].get(k) != current.get(k))
    if changed:
        problems.append("locked files differ from init: %s" % ", ".join(changed[:10]))
    print("ledger OK (%d entries, %d locked files)" % (len(entries), len(head["locked"])) if not problems else "\n".join("PROBLEM: " + p for p in problems))
    return 1 if problems else 0


def cmd_status(a):
    entries = load(a.ledger)
    head = entries[0]
    att = [e for e in entries if e["kind"] == "attempt"]
    acc = [e for e in att if e["accepted"]]
    best = best_entry(entries)
    print("metric %s (%s); attempts %d, accepted %d (%.0f%%)" % (head["metric"], head["direction"], len(att), len(acc),
                                                                  100.0 * len(acc) / max(1, len(att))))
    if best:
        print("best: #%d %s=%s  %s" % (best["seq"], head["metric"], best["value"], best.get("hypothesis", "")[:80]))
    since = 0
    for e in reversed(att):
        if e["accepted"]:
            break
        since += 1
    if since >= a.plateau:
        print("PLATEAU: %d attempts since the last accepted one. Change strategy, widen the search, or stop and report." % since)
    reps = sum(1 for e in att if any("repeats" in r for r in e.get("reasons", [])))
    if att and reps / float(len(att)) > 0.3:
        print("REPETITION: %d of %d attempts repeated earlier ideas. Require new hypotheses (read the ledger first)." % (reps, len(att)))
    cost = sum(e.get("cost") or 0 for e in att)
    if cost:
        print("cost so far: %.4g" % cost)
    print("\nrecent:")
    for e in att[-a.last:]:
        print("  #%d %s %s=%s  %s" % (e["seq"], "ok " if e["accepted"] else "rej", head["metric"], e["value"], e["hypothesis"][:70]))
    return 0


def cmd_best(a):
    entries = load(a.ledger)
    b = best_entry(entries)
    if not b:
        print("no accepted entry yet")
        return 1
    print(json.dumps(b, indent=2))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Tamper-evident experiment ledger with acceptance gates.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("init")
    p.add_argument("--ledger", required=True)
    p.add_argument("--metric", required=True)
    p.add_argument("--direction", choices=["max", "min"], required=True)
    p.add_argument("--root", required=True)
    p.add_argument("--locked", required=True, help="comma-separated glob patterns relative to --root")
    p.add_argument("--baseline", type=float)
    p.add_argument("--min-gain", type=float, default=0.0)
    p = sub.add_parser("record")
    p.add_argument("--ledger", required=True)
    p.add_argument("--hypothesis", required=True)
    p.add_argument("--change", required=True)
    p.add_argument("--value", type=float, required=True)
    p.add_argument("--diff")
    p.add_argument("--cost", type=float)
    p.add_argument("--notes")
    p = sub.add_parser("status")
    p.add_argument("--ledger", required=True)
    p.add_argument("--plateau", type=int, default=8)
    p.add_argument("--last", type=int, default=8)
    p = sub.add_parser("verify")
    p.add_argument("--ledger", required=True)
    p = sub.add_parser("best")
    p.add_argument("--ledger", required=True)
    a = ap.parse_args(argv)
    handlers = {"init": cmd_init, "record": cmd_record, "status": cmd_status, "verify": cmd_verify, "best": cmd_best}
    if a.cmd not in handlers:
        ap.print_help()
        return 0
    return handlers[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
