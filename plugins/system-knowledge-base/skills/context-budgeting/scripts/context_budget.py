#!/usr/bin/env python3
"""Measure, plan and trim a context budget.

  measure <context>                      where the tokens go, by kind and by segment, with savings on offer
  plan --window N [--profile P]          a budget for each part of the context (coding, research, support, pipeline)
  mask <context.json> --keep-last K      copy of a JSON conversation with older tool results replaced by pointers
       [--min-tokens 200] --out FILE
  cache <before> <after>                 how much of the earlier context is a reusable prefix of the later one
  prefix-lint <context>                  volatile values (times, ids, counters) in the stable prefix that defeat caching

Python 3.8+, standard library only. Token counts are estimates (see ctxio.py).
"""

import argparse
import json
import os
import re
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "context-engineering", "scripts"))
import ctxio as C  # noqa: E402

PROFILES = {
    # share of the usable window (window minus output reserve); the rest is working space
    "coding": [("system", 0.04, "role, rules, repository conventions; stable"), ("tools", 0.06, "only the tools of the current phase"),
               ("memory", 0.04, "notes, plan, decisions carried between sessions"), ("retrieval", 0.25, "code slices: map, outlines, the functions being changed"),
               ("history", 0.25, "recent turns verbatim; older turns as a structured summary"), ("observations", 0.16, "latest tool outputs; older ones masked to pointers")],
    "research": [("system", 0.03, ""), ("tools", 0.05, ""), ("memory", 0.07, "findings so far, with sources"),
                 ("retrieval", 0.40, "ranked passages, deduplicated, with citations"), ("history", 0.15, ""), ("observations", 0.10, "")],
    "support": [("system", 0.08, "policies and tone; stable"), ("tools", 0.07, ""), ("memory", 0.10, "customer profile and case history"),
                ("retrieval", 0.25, "knowledge-base articles for this issue"), ("history", 0.25, ""), ("observations", 0.05, "")],
    "pipeline": [("system", 0.10, "task definition and output schema"), ("tools", 0.0, ""), ("memory", 0.0, ""),
                 ("retrieval", 0.10, "few-shot examples"), ("history", 0.0, "none: each item is independent"), ("observations", 0.0, "")],
}
KIND_BUCKET = {"system": "system", "tools": "tools", "memory": "memory", "document": "retrieval", "user": "history", "assistant": "history",
               "tool_call": "history", "tool_result": "observations", "other": "retrieval"}
VOLATILE = [("timestamp", re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?")), ("date", re.compile(r"\b\d{4}-\d{2}-\d{2}\b")),
            ("time", re.compile(r"\b\d{1,2}:\d{2}(:\d{2})?(\s?(am|pm|AM|PM)\b)?")),
            ("uuid", re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)),
            ("long hex id", re.compile(r"\b[0-9a-f]{16,}\b", re.I)), ("epoch", re.compile(r"\b1[6-9]\d{8}(\d{3})?\b")),
            ("counter", re.compile(r"\b(turn|step|request|attempt|iteration|run)\s*(#|no\.?|number)?\s*\d{1,6}\b(?!-)", re.I))]


def measure(segs, keep_last=3):
    total = C.total_tokens(segs)
    buckets = defaultdict(int)
    for s in segs:
        buckets[KIND_BUCKET.get(s["kind"], "retrieval")] += s["tokens"]
    results = [s for s in segs if s["kind"] == "tool_result"]
    maskable = results[:-keep_last] if keep_last else results
    mask_save = sum(max(0, s["tokens"] - 25) for s in maskable if s["tokens"] > 200)
    dup_save, seen = 0, []
    for s in segs:
        if s["tokens"] < 60:
            continue
        sh = C.shingles(s["text"])
        if any(C.jaccard(sh, o) >= 0.8 for o in seen):
            dup_save += s["tokens"]
        seen.append(sh)
    tools = [s for s in segs if s["kind"] == "tools"]
    top = sorted(segs, key=lambda s: -s["tokens"])[:10]
    return {"tokens": total, "by_bucket": dict(buckets), "top_segments": [{"segment": s["i"], "label": C.label(s), "tokens": s["tokens"]} for s in top],
            "savings": {"mask_old_tool_results": mask_save, "remove_duplicates": dup_save,
                        "tool_definitions": sum(t["tokens"] for t in tools)}, "tool_results": len(results)}


def plan(window, reserve, profile):
    usable = window - reserve
    rows, used = [], 0
    for name, share, note in PROFILES[profile]:
        n = int(usable * share)
        used += n
        rows.append((name, n, share, note))
    rows.append(("working space", usable - used, 1 - used / float(usable), "headroom for new observations and reasoning; compact before it is gone"))
    rows.append(("output reserve", reserve, None, "never spend it on input"))
    return rows


def mask(data, keep_last, min_tokens):
    """Replace older tool results (all but the last keep_last) with short pointers. Returns (data, masked_count, saved_tokens)."""
    msgs = data["messages"] if isinstance(data, dict) else data
    locs = []
    for mi, m in enumerate(msgs):
        c = m.get("content") if isinstance(m, dict) else None
        if isinstance(m, dict) and str(m.get("role")).lower() in ("tool", "function") and isinstance(c, str):
            locs.append((mi, None))
        elif isinstance(c, list):
            for bi, b in enumerate(c):
                if isinstance(b, dict) and b.get("type") in ("tool_result", "function_result"):
                    locs.append((mi, bi))
    victims = locs[:-keep_last] if keep_last else locs
    saved, count = 0, 0
    for mi, bi in victims:
        m = msgs[mi]
        if bi is None:
            text = m["content"]
        else:
            b = m["content"][bi]
            text = b.get("content") if isinstance(b.get("content"), str) else C._block_text(b)
        tok = C.estimate_tokens(text)
        if tok < min_tokens:
            continue
        first = re.sub(r"\s+", " ", text.strip())[:120]
        stub = "[masked: earlier tool output, ~%d tokens, %d lines. Began: \"%s\". Re-run the call or read the saved copy if it is needed again.]" % (
            tok, text.count("\n") + 1, first)
        if bi is None:
            m["content"] = stub
        else:
            m["content"][bi]["content"] = stub
        saved += tok - C.estimate_tokens(stub)
        count += 1
    return data, count, saved


def serialise(segs):
    return "\n".join("%s:%s\n%s" % (s["kind"], s["name"], s["text"]) for s in segs)


def cache(before, after):
    a, b = serialise(before), serialise(after)
    n = 0
    lim = min(len(a), len(b))
    while n < lim and a[n] == b[n]:
        n += 1
    prefix = a[:n]
    first_diff = None
    for s in after:
        if s["start"] >= C.estimate_tokens(prefix) - 1:
            first_diff = s
            break
    return {"before_tokens": C.estimate_tokens(a), "after_tokens": C.estimate_tokens(b), "reusable_prefix_tokens": C.estimate_tokens(prefix),
            "reuse_share_of_after": C.estimate_tokens(prefix) / float(max(1, C.estimate_tokens(b))),
            "breaks_at": C.label(first_diff) if first_diff else None, "break_excerpt": b[n:n + 120]}


def prefix_lint(segs):
    out = []
    stable = []
    for s in segs:
        if s["kind"] in ("system", "tools") or (s["i"] < 2 and s["kind"] in ("memory", "other")):
            stable.append(s)
        else:
            break
    for s in stable:
        spans = []
        for name, rx in VOLATILE:
            for m in rx.finditer(s["text"]):
                if any(a <= m.start() and m.end() <= b for a, b in spans):
                    continue  # already reported as part of a longer value
                spans.append((m.start(), m.end()))
                out.append({"segment": s["i"], "kind": name, "value": m.group(0), "label": C.label(s, 40)})
    return stable, out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Measure, plan and trim a context budget.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("measure")
    p.add_argument("context")
    p.add_argument("--keep-last", type=int, default=3)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("plan")
    p.add_argument("--window", type=int, required=True)
    p.add_argument("--reserve", type=int, help="tokens kept for the answer (default: 8%% of the window, at most 32000)")
    p.add_argument("--profile", choices=sorted(PROFILES), default="coding")
    p = sub.add_parser("mask")
    p.add_argument("context")
    p.add_argument("--keep-last", type=int, default=3)
    p.add_argument("--min-tokens", type=int, default=200)
    p.add_argument("--out", required=True)
    p = sub.add_parser("cache")
    p.add_argument("before")
    p.add_argument("after")
    p = sub.add_parser("prefix-lint")
    p.add_argument("context")
    a = ap.parse_args(argv)
    if a.cmd == "measure":
        r = measure(C.load(a.context), a.keep_last)
        if a.json:
            print(json.dumps(r, indent=2))
            return 0
        t = r["tokens"] or 1
        print("~%d tokens" % r["tokens"])
        for k, v in sorted(r["by_bucket"].items(), key=lambda kv: -kv[1]):
            print("  %-13s %8d  %5.1f%%" % (k, v, 100.0 * v / t))
        print("\nLargest segments:")
        for x in r["top_segments"]:
            print("  %7d  %s" % (x["tokens"], x["label"]))
        s = r["savings"]
        print("\nOn offer:")
        print("  mask older tool results (keep last %d): ~%d tokens" % (a.keep_last, s["mask_old_tool_results"]))
        print("  remove near-duplicates:                 ~%d tokens" % s["remove_duplicates"])
        print("  tool definitions loaded:                ~%d tokens (load per phase if large)" % s["tool_definitions"])
    elif a.cmd == "plan":
        reserve = a.reserve if a.reserve is not None else min(32000, int(a.window * 0.08))
        print("Budget for a %d-token window, profile '%s':\n" % (a.window, a.profile))
        for name, n, share, note in plan(a.window, reserve, a.profile):
            print("  %-15s %8d  %s  %s" % (name, n, ("%4.0f%%" % (share * 100)) if share is not None else "     ", note))
        print("\nCompact when working space falls below a quarter of its start; quality usually degrades before the window is full.")
    elif a.cmd == "mask":
        with open(a.context, encoding="utf-8") as fh:
            data = json.load(fh)
        data, n, saved = mask(data, a.keep_last, a.min_tokens)
        C.write_json(a.out, data)
        print("masked %d tool results, saved ~%d tokens -> %s" % (n, saved, a.out))
    elif a.cmd == "cache":
        r = cache(C.load(a.before), C.load(a.after))
        print("reusable prefix: ~%d of %d tokens (%.0f%%)" % (r["reusable_prefix_tokens"], r["after_tokens"], 100 * r["reuse_share_of_after"]))
        if r["breaks_at"]:
            print("first change in: %s\n  ...%s" % (r["breaks_at"], r["break_excerpt"].replace("\n", " ")))
    elif a.cmd == "prefix-lint":
        stable, found = prefix_lint(C.load(a.context))
        print("stable prefix: %d segments, ~%d tokens" % (len(stable), sum(s["tokens"] for s in stable)))
        if not found:
            print("no volatile values found in the prefix")
        for f in found[:40]:
            print("  %s in %s: %s" % (f["kind"], f["label"], f["value"]))
        return 1 if found else 0
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
