#!/usr/bin/env python3
"""Find the symptoms of context failure in a context dump.

Checks (each finding names the segments involved):
  size         total tokens against the window and the usable share of it
  buried       critical instructions sitting in the middle of a long context
  duplicate    near-identical segments (wasted tokens, over-weighted content)
  stale        older observations of the same file, URL or command still present
  clash        directives with opposite polarity, or one setting with two values
  loop         the same failing call or the same error repeated
  unsupported  names the assistant asserts that no user, tool or document segment contains
  distractor   large segments with little relevance to the task (needs --task)
  tools        too many or overlapping tool definitions

Usage:
  context_lint.py <context.json|.jsonl|.md|-> [--task "..."] [--window 200000]
                  [--json] [--fail-on high|medium|low]
Exit code 1 when a finding at or above --fail-on exists.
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

SEV = {"high": 3, "medium": 2, "low": 1}
CRITICAL = re.compile(r"\b(must|must not|never|always|do not|don't|required|important|critical|only|forbidden|mandatory)\b", re.I)
DIRECTIVE = re.compile(r"\b(must not|must|never|always|do not|don't|should not|shouldn't|should|avoid|prefer|use|disable|enable)\b", re.I)
FLIP = {"skip", "ignore", "bypass", "omit", "disable", "remove", "drop"}
NEGATIVE = {"must not", "never", "do not", "don't", "should not", "shouldn't", "avoid", "disable"}
SETTING = re.compile(r"\b([a-z][a-z _\-]{2,40}?)\s+(?:is|=|:|of|to|at|limit(?:ed)? to|set to|equals)\s+\$?(\d+(?:\.\d+)?)\s*(%|ms|s|seconds|minutes|hours|days|mb|gb|kb|tokens|k)?\b", re.I)
PATHLIKE = re.compile(r"(?:[\w.\-]+/)+[\w.\-]+\.[A-Za-z0-9]{1,6}|https?://[^\s)\"'>]+")
ERRORLINE = re.compile(r"^.*\b(error|exception|traceback|failed|failure|denied|not found|no such file|timed out)\b.*$", re.I | re.M)
BACKTICK = re.compile(r"`([^`\n]{3,80})`")


def finding(sev, check, message, segs=(), hint=""):
    return {"severity": sev, "check": check, "message": message, "segments": list(segs), "hint": hint}


def check_size(segs, window, out):
    total = C.total_tokens(segs)
    if not window:
        return total
    share = total / float(window)
    if share > 0.9:
        out.append(finding("high", "size", "Context uses %d%% of the %d-token window." % (share * 100, window), hint=
                           "Compact or offload now; quality usually drops well before the window is full."))
    elif share > 0.6:
        out.append(finding("medium", "size", "Context uses %d%% of the window." % (share * 100), hint=
                           "Plan compaction; mask old tool outputs first (context_budget.py mask)."))
    return total


def check_buried(segs, total, out):
    if total < 8000:
        return
    for s in segs:
        if s["kind"] in ("system",) or (s["kind"] == "user" and s is next((x for x in segs if x["kind"] == "user"), None)):
            critical = True
        else:
            hits = len(CRITICAL.findall(s["text"]))
            critical = hits >= 3 and s["kind"] in ("user", "memory", "other")
        if not critical:
            continue
        mid = (s["start"] + s["tokens"] / 2.0) / total
        if 0.2 < mid < 0.8 and s["tokens"] < 0.5 * total:
            out.append(finding("medium", "buried", "Instructions in %s sit at %d%% of the context, where recall is weakest." % (C.label(s), mid * 100),
                               [s["i"]], "Move them to the start, or restate the binding constraints at the end before the request."))


def check_duplicates(segs, out):
    sh = [(s, C.shingles(s["text"])) for s in segs if s["tokens"] >= 60]
    seen = set()
    for a in range(len(sh)):
        for b in range(a + 1, len(sh)):
            sa, ha = sh[a]
            sb, hb = sh[b]
            if (sa["i"], sb["i"]) in seen:
                continue
            j = C.jaccard(ha, hb)
            if j >= 0.8:
                seen.add((sa["i"], sb["i"]))
                waste = min(sa["tokens"], sb["tokens"])
                out.append(finding("medium" if waste > 1000 else "low", "duplicate", "%s and %s are %d%% the same (~%d tokens repeated)." % (
                    C.label(sa, 40), C.label(sb, 40), j * 100, waste), [sa["i"], sb["i"]], "Keep the newer copy; replace the older with a one-line pointer."))


def check_stale(segs, out):
    by_target = defaultdict(list)
    for s in segs:
        if s["kind"] not in ("tool_result", "tool_call", "document"):
            continue
        targets = set(PATHLIKE.findall(s["text"][:400]))
        if s["kind"] == "tool_call":
            continue
        prev = segs[s["i"] - 1] if s["i"] > 0 else None
        if prev and prev["kind"] == "tool_call":
            targets |= set(PATHLIKE.findall(prev["text"]))
        for t in targets:
            by_target[t].append(s)
    for t, lst in by_target.items():
        if len(lst) < 2:
            continue
        older = lst[:-1]
        changed = any(C.jaccard(C.shingles(o["text"]), C.shingles(lst[-1]["text"])) < 0.9 for o in older)
        tokens = sum(o["tokens"] for o in older)
        if tokens < 200:
            continue
        out.append(finding("medium" if changed else "low", "stale", "%s was observed %d times; %d older copies (~%d tokens)%s." % (
            t, len(lst), len(older), tokens, ", and they differ from the latest" if changed else ""),
            [o["i"] for o in older] + [lst[-1]["i"]], "Mask the older observations; a stale copy that differs invites the model to act on old content."))


def _directives(text):
    for sent in C.sentences(text):
        m = DIRECTIVE.search(sent)
        if not m or len(sent) > 300:
            continue
        verb = m.group(1).lower()
        obj = [w for w in C.content_words(sent[m.end():])][:6]
        negative = verb in NEGATIVE
        if obj and obj[0] in FLIP:  # "always skip the tests" is a negative directive about tests
            negative, obj = not negative, obj[1:]
        if len(obj) >= 2:
            yield negative, frozenset(obj[:4]), sent


def check_clash(segs, out):
    pos, neg = defaultdict(list), defaultdict(list)
    for s in segs:
        if s["kind"] in ("tool_result", "tools"):
            continue
        for negative, key, sent in _directives(s["text"]):
            (neg if negative else pos)[key].append((s["i"], sent))
    reported = set()
    for key, nl in neg.items():
        for pkey, pl in pos.items():
            if len(key & pkey) >= max(2, min(len(key), len(pkey)) - 1):
                a, b = nl[0], pl[0]
                sig = (a[0], b[0], key)
                if sig in reported or a[1] == b[1]:
                    continue
                reported.add(sig)
                out.append(finding("high", "clash", "Opposite directives: \"%s\" vs \"%s\"." % (a[1][:120], b[1][:120]), sorted({a[0], b[0]}),
                                   "Decide which wins and delete or rewrite the other; state the precedence rule if both sources must stay."))
    values = defaultdict(list)
    for s in segs:
        if s["kind"] == "tools":
            continue
        for m in SETTING.finditer(s["text"]):
            key = " ".join(w for w in C.content_words(m.group(1)) if w not in ("value", "number"))[-40:]
            if len(key) < 4:
                continue
            values[key].append((s["i"], m.group(2) + (m.group(3) or ""), s["kind"]))
    for key, vals in values.items():
        distinct = {v for _, v, _ in vals}
        if len(distinct) > 1 and len({i for i, _, _ in vals}) > 1:
            out.append(finding("medium", "clash", "'%s' has different values: %s." % (key, ", ".join("%s in #%d (%s)" % (v, i, k) for i, v, k in vals[:4])),
                               sorted({i for i, _, _ in vals}), "Confirm the current value and remove the outdated one, or label which source is authoritative."))


def check_loops(segs, out):
    calls = defaultdict(list)
    for s in segs:
        if s["kind"] == "tool_call":
            calls[re.sub(r"\s+", " ", s["text"].strip())[:300]].append(s["i"])
    for call, idx in calls.items():
        if len(idx) >= 3:
            out.append(finding("high" if len(idx) >= 5 else "medium", "loop", "The same call was made %d times: %s" % (len(idx), call[:100]), idx,
                               "Stop and change approach; put the failed attempts in a short note instead of keeping every transcript."))
    errs = defaultdict(list)
    for s in segs:
        if s["kind"] in ("tool_result", "other"):
            for m in ERRORLINE.finditer(s["text"]):
                errs[re.sub(r"\d+", "N", m.group(0).strip())[:160]].append(s["i"])
    for e, idx in errs.items():
        idx = sorted(set(idx))
        if len(idx) >= 3:
            out.append(finding("medium", "loop", "The same error appears in %d results: %s" % (len(idx), e[:110]), idx,
                               "Summarise the failure once, with what was tried; repeated errors pull the model back into the same path."))


def check_unsupported(segs, out):
    grounded = "\n".join(s["text"] for s in segs if s["kind"] in ("user", "tool_result", "document", "system", "memory", "tools"))
    for s in segs:
        if s["kind"] != "assistant":
            continue
        missing = []
        for m in set(BACKTICK.findall(s["text"])) | set(PATHLIKE.findall(s["text"])):
            t = m.strip()
            if " " in t and not PATHLIKE.match(t):
                continue
            if t and t not in grounded:
                missing.append(t)
        if len(missing) >= 2:
            out.append(finding("medium", "unsupported", "%s names %d things no tool result, document or user message contains: %s" % (
                C.label(s, 30), len(missing), ", ".join(sorted(missing)[:6])), [s["i"]],
                "Verify before building on them; if wrong, remove the claim rather than correcting it later (poisoned context persists)."))


def check_distractors(segs, task, total, out):
    if not task:
        return
    cand = [s for s in segs if s["kind"] in ("tool_result", "document", "memory", "other") and s["tokens"] >= 300]
    if not cand:
        return
    scores = C.bm25_scores(task, [s["text"] for s in cand])
    top = max(scores) or 1.0
    low = [(s, sc) for s, sc in zip(cand, scores) if sc < 0.1 * top]
    tokens = sum(s["tokens"] for s, _ in low)
    if low and tokens > 0.1 * total:
        out.append(finding("medium" if tokens > 0.3 * total else "low", "distractor", "%d segments (~%d tokens, %d%% of context) have little to do with the task." % (
            len(low), tokens, 100.0 * tokens / max(1, total)), [s["i"] for s, _ in low][:20],
            "Drop or mask them; irrelevant but plausible material lowers accuracy even when the answer is present."))


def check_tools(segs, out):
    tools = [s for s in segs if s["kind"] == "tools"]
    if len(tools) > 25:
        out.append(finding("medium", "tools", "%d tool definitions (~%d tokens) are loaded." % (len(tools), sum(t["tokens"] for t in tools)), [t["i"] for t in tools][:30],
                           "Load tools for the current phase only, or merge overlapping ones (agent-tool-design)."))
    sh = [(t, set(C.content_words(t["text"]))) for t in tools]
    for a in range(len(sh)):
        for b in range(a + 1, len(sh)):
            j = C.jaccard(sh[a][1], sh[b][1])
            if j >= 0.6:
                out.append(finding("low", "tools", "Tools %s and %s describe nearly the same thing (%d%% shared words)." % (
                    sh[a][0]["name"] or "#%d" % sh[a][0]["i"], sh[b][0]["name"] or "#%d" % sh[b][0]["i"], j * 100), [sh[a][0]["i"], sh[b][0]["i"]],
                    "Merge them or make the descriptions say when to use each."))


def lint(segs, task=None, window=None):
    out = []
    total = check_size(segs, window, out)
    check_buried(segs, total, out)
    check_duplicates(segs, out)
    check_stale(segs, out)
    check_clash(segs, out)
    check_loops(segs, out)
    check_unsupported(segs, out)
    check_distractors(segs, task, total, out)
    check_tools(segs, out)
    out.sort(key=lambda f: -SEV[f["severity"]])
    kinds = defaultdict(int)
    for s in segs:
        kinds[s["kind"]] += s["tokens"]
    return {"segments": len(segs), "tokens": total, "by_kind": dict(kinds), "findings": out}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Find the symptoms of context failure in a context dump.")
    ap.add_argument("context")
    ap.add_argument("--task", help="what the agent is trying to do (enables the distractor check)")
    ap.add_argument("--window", type=int, help="the model's context window in tokens")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fail-on", choices=["high", "medium", "low"])
    a = ap.parse_args(argv)
    res = lint(C.load(a.context), a.task, a.window)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        print("Context: %d segments, ~%d tokens (%s)" % (res["segments"], res["tokens"],
                                                         ", ".join("%s %d" % kv for kv in sorted(res["by_kind"].items(), key=lambda kv: -kv[1]))))
        if not res["findings"]:
            print("No findings.")
        for f in res["findings"]:
            print("\n[%s] %s: %s" % (f["severity"].upper(), f["check"], f["message"]))
            if f["segments"]:
                print("  segments: %s" % ", ".join("#%d" % i for i in f["segments"][:12]))
            if f["hint"]:
                print("  fix: %s" % f["hint"])
    if a.fail_on and any(SEV[f["severity"]] >= SEV[a.fail_on] for f in res["findings"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
