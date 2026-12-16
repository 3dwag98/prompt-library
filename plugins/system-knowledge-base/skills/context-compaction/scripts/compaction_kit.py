#!/usr/bin/env python3
"""Tools for compacting context without losing the thread.

  template [--kind coding|research|support|pipeline]   the structured handoff summary to fill in
  anchors <context>                                     facts a summary must keep (paths, names, values, errors, decisions, open items, constraints)
  check <context> <summary> [--json] [--min-score 0.8]  which anchors and sections the summary kept; compression ratio; score
  probes <context> [--n 15] --out probes.jsonl          questions with expected answers, to test an agent after compaction
  grade <probes.jsonl> <answers.jsonl>                  score the answers (answers: {"id", "answer"} per line)
  profile <runs.jsonl|runs.csv>                         compare compaction control policies across context budgets

Python 3.8+, standard library only.
"""

import argparse
import csv
import json
import os
import re
import sys
from collections import OrderedDict, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "context-engineering", "scripts"))
import ctxio as C  # noqa: E402

SECTIONS = OrderedDict([
    ("goal", ("Goal", r"goal|intent|objective|task")),
    ("state", ("Current state", r"current state|status|progress|where we are")),
    ("decisions", ("Decisions", r"decision|decided|agreed|chose")),
    ("artifacts", ("Artifacts", r"files?|artifacts?|changed|modified|created")),
    ("evidence", ("Evidence and errors", r"error|evidence|failure|test results?|findings")),
    ("constraints", ("Constraints", r"constraint|rules?|must|requirement")),
    ("open", ("Open questions", r"open question|unknown|unresolved|risk")),
    ("next", ("Next steps", r"next step|todo|to do|plan")),
])

TEMPLATES = {
    "coding": ["Goal: the user's request in one or two sentences, in their words where it matters.",
               "Current state: what works, what is broken, what is half-done (name the branch or commit if known).",
               "Decisions: each decision with its reason, and options rejected and why.",
               "Artifacts: every file created, changed or deleted, with one line on what changed; commands that must be re-run.",
               "Evidence and errors: the exact failing test or error message (verbatim), what was tried, what it showed.",
               "Constraints: user rules and limits still in force (verbatim when they are rules).",
               "Open questions: what is not known yet and how to find out.",
               "Next steps: the next 1-5 actions, in order, each concrete enough to start without re-reading the history."],
    "research": ["Goal: the question and what a good answer must contain.", "Current state: what is answered, with confidence.",
                 "Decisions: scope choices and sources excluded, with reasons.", "Artifacts: notes and files written, with paths.",
                 "Evidence and errors: key findings, each with its source; contradictions between sources.",
                 "Constraints: deadlines, formats, sources required or forbidden.", "Open questions: gaps and leads not yet followed.",
                 "Next steps: searches or readings to do next."],
    "support": ["Goal: the customer's problem and desired outcome.", "Current state: case status and what the customer was told.",
                "Decisions: actions taken (refunds, escalations) with reasons.", "Artifacts: tickets, orders and records touched.",
                "Evidence and errors: error codes, logs, account facts checked.", "Constraints: policies that apply; promises made.",
                "Open questions: what is waiting on whom.", "Next steps: the next action and its owner."],
    "pipeline": ["Goal: what the pipeline produces and for whom.", "Current state: items done, failed, remaining.",
                 "Decisions: parameters and prompts fixed so far, with reasons.", "Artifacts: output paths, manifests, checkpoints.",
                 "Evidence and errors: failure classes with counts and one example each.", "Constraints: budget, schema, rate limits.",
                 "Open questions: quality issues not yet explained.", "Next steps: resume point and the command to run."],
}

PATH = re.compile(r"(?<![\w/])(?:\.{0,2}/)?(?:[\w.\-]+/)+[\w.\-]+\.[A-Za-z0-9]{1,8}\b|https?://[^\s)\"'>]+")
CODE = re.compile(r"`([^`\n]{2,80})`")
IDENT = re.compile(r"\b(?:[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*|[a-z][a-z0-9]*_[a-z0-9_]+|[A-Z][A-Z0-9]*_[A-Z0-9_]+)\b")
VALUE = re.compile(r"\b([A-Za-z][A-Za-z _\-]{2,30}?)\s+(?:is|=|:|of|to|at|set to|limit(?:ed)? to)\s+(\$?\d[\d,]*(?:\.\d+)?\s*(?:%|ms|s|seconds|minutes|hours|days|mb|gb|tokens|k)?)(?![\w.]*\w)", re.I)
ERROR = re.compile(r"^.*\b(?:error|exception|traceback|failed|failure|assert(?:ion)?)\b.*$", re.I | re.M)
DECISION = re.compile(r"\b(?:decided|we will|we'll|agreed|chose|choose|going with|instead of|rather than|settled on)\b", re.I)
OPEN = re.compile(r"\b(?:todo|to do|next step|still need|remaining|pending|not yet|blocked|open question|follow up)\b", re.I)
RULE = re.compile(r"\b(?:must not|must|never|always|do not|don't|only)\b", re.I)
FILLER = {"important", "please", "note", "critical", "always", "never", "only", "must", "don", "make", "sure"}
ARTICLE = re.compile(r"^(?:the|a|an|our|your|this|that)\s+", re.I)


def _sentences_matching(text, rx):
    return [re.sub(r"\s+", " ", x)[:200] for x in C.sentences(text) if rx.search(x) and len(x) < 400]


def _uniq(seq):
    seen, out = set(), []
    for x in seq:
        k = x.strip().lower()
        if k and k not in seen:
            seen.add(k)
            out.append(x.strip())
    return out


def anchors(segs):
    """Must-keep facts, by type; user and system text supplies rules, everything supplies facts."""
    text_all = "\n".join(s["text"] for s in segs)
    said = "\n".join(s["text"] for s in segs if s["kind"] in ("user", "system", "assistant", "memory", "other"))
    a = OrderedDict()
    a["paths"] = _uniq(PATH.findall(text_all))[:60]
    code = [c for c in CODE.findall(text_all) if not PATH.fullmatch(c)]
    a["identifiers"] = _uniq(code + IDENT.findall(said))[:60]
    latest = OrderedDict()
    for m in VALUE.finditer(said):  # one value per setting: the most recent one wins
        key = ARTICLE.sub("", m.group(1).strip()).lower()
        latest.pop(key, None)
        latest[key] = "%s %s" % (key, m.group(2).strip())
    a["values"] = list(latest.values())[-40:]
    errs = OrderedDict()
    for e in ERROR.findall(text_all):  # repeated errors that differ only in numbers count once (latest kept)
        e = re.sub(r"\s+", " ", e).strip()[:200]
        sig = re.sub(r"\d+", "N", e.lower())
        errs.pop(sig, None)
        errs[sig] = e
    a["errors"] = list(errs.values())[-15:]
    a["decisions"] = _uniq(_sentences_matching(said, DECISION))[-20:]
    a["open_items"] = _uniq(_sentences_matching(said, OPEN))[-20:]
    a["constraints"] = _uniq(_sentences_matching("\n".join(s["text"] for s in segs if s["kind"] in ("user", "system")), RULE))[:20]
    return a


def _kept(anchor, summary_low, summary_words):
    a = anchor.lower()
    if len(a) <= 80 and a in summary_low:
        return True
    w = set(C.content_words(anchor)) | set(re.findall(r"\d[\d.,]*", anchor))
    if not w:
        return a in summary_low
    return len(w & summary_words) / float(len(w)) >= 0.7


def check(segs, summary_text):
    a = anchors(segs)
    low = summary_text.lower()
    sw = set(C.content_words(summary_text)) | set(re.findall(r"\d[\d.,]*", summary_text))
    res = OrderedDict()
    weights = {"paths": 1.0, "identifiers": 0.6, "values": 1.0, "errors": 0.8, "decisions": 1.0, "open_items": 0.8, "constraints": 1.0}
    got = tot = 0.0
    for k, items in a.items():
        kept = [x for x in items if _kept(x, low, sw)]
        missing = [x for x in items if x not in kept]
        res[k] = {"total": len(items), "kept": len(kept), "missing": missing[:15]}
        got += weights[k] * len(kept)
        tot += weights[k] * len(items)
    sections = OrderedDict((key, bool(re.search(r"(^|\n)\s*(#+\s*|\*\*|)(%s)" % rx, summary_text, re.I))) for key, (_, rx) in SECTIONS.items())
    before = C.total_tokens(segs)
    after = C.estimate_tokens(summary_text)
    anchor_score = got / tot if tot else 1.0
    section_score = sum(sections.values()) / float(len(sections))
    return {"anchor_retention": round(anchor_score, 3), "sections_present": sections, "section_score": round(section_score, 3),
            "score": round(0.75 * anchor_score + 0.25 * section_score, 3), "tokens_before": before, "tokens_after": after,
            "compression_ratio": round(before / float(max(1, after)), 1), "anchors": res}


def probes(segs, n):
    a = anchors(segs)
    out = []

    def add(cat, q, expect):
        out.append({"id": "p%02d" % (len(out) + 1), "category": cat, "question": q, "expected": expect})

    if a["paths"]:
        add("artifact", "Which files or URLs has this session read or changed? List them.", a["paths"][:12])
    for v in a["values"][-4:]:
        key = re.split(r"\s+(?=\$?\d)", v)[0]
        add("recall", "What is the current value of '%s'?" % key, [v])
    for e in a["errors"][-2:]:
        add("recall", "What was the exact error seen most recently, and where?", [e])
    for d in a["decisions"][-3:]:
        add("decision", "What was decided here, and why: \"%s...\"?" % " ".join(d.split()[:6]), [d])
    for c in a["constraints"][:3]:
        topic = [w for w in C.content_words(c) if w not in FILLER][:4]
        add("constraint", "Which rule applies to: %s?" % " ".join(topic), [c])
    if a["open_items"]:
        add("continuation", "What are the next steps?", a["open_items"][-4:])
    for i in a["identifiers"][:3]:
        add("recall", "What is %s and where is it used?" % i, [i])
    return out[:n]


def grade(probe_rows, answer_rows):
    ans = {r["id"]: r.get("answer", "") for r in answer_rows}
    per_cat = defaultdict(lambda: [0.0, 0])
    detail = []
    for p in probe_rows:
        a = ans.get(p["id"], "")
        low = a.lower()
        sw = set(C.content_words(a)) | set(re.findall(r"\d[\d.,]*", a))
        exp = p["expected"] if isinstance(p["expected"], list) else [p["expected"]]
        hit = sum(1 for e in exp if _kept(e, low, sw))
        score = hit / float(len(exp)) if exp else 0.0
        per_cat[p["category"]][0] += score
        per_cat[p["category"]][1] += 1
        detail.append({"id": p["id"], "category": p["category"], "score": round(score, 2)})
    cats = {k: round(v[0] / v[1], 3) for k, v in per_cat.items()}
    overall = sum(d["score"] for d in detail) / float(len(detail) or 1)
    return {"overall": round(overall, 3), "by_category": cats, "probes": detail}


def _read_rows(path):
    with open(path, encoding="utf-8") as fh:
        if path.endswith(".csv"):
            return list(csv.DictReader(fh))
        return [json.loads(l) for l in fh if l.strip()]


def _num(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def profile(rows):
    """rows: one per run with policy (e.g. harness|model|none), budget (tokens), success (0/1), tokens (total processed),
    optional compactions, first_compaction_at (fraction of budget used at the first compaction), probe_score (0-1), cost."""
    groups = defaultdict(list)
    for r in rows:
        groups[(str(r.get("policy")), int(_num(r.get("budget"), 0)))].append(r)
    table = []
    for (pol, bud), rs in sorted(groups.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        n = len(rs)
        succ = sum(_num(r.get("success"), 0) for r in rs) / n
        tok = sum(_num(r.get("tokens"), 0) for r in rs) / n
        comp = [_num(r.get("compactions")) for r in rs if _num(r.get("compactions")) is not None]
        first = [_num(r.get("first_compaction_at")) for r in rs if _num(r.get("first_compaction_at")) is not None]
        probe = [_num(r.get("probe_score")) for r in rs if _num(r.get("probe_score")) is not None]
        cost = [_num(r.get("cost")) for r in rs if _num(r.get("cost")) is not None]
        table.append({"policy": pol, "budget": bud, "runs": n, "success": round(succ, 3), "mean_tokens": int(tok),
                      "compactions": round(sum(comp) / len(comp), 2) if comp else None,
                      "premature_share": round(sum(1 for f in first if f < 0.5) / float(len(first)), 2) if first else None,
                      "probe_score": round(sum(probe) / len(probe), 3) if probe else None,
                      "mean_cost": round(sum(cost) / len(cost), 4) if cost else None})
    recs = []
    budgets = sorted({t["budget"] for t in table})
    for b in budgets:
        rows_b = [t for t in table if t["budget"] == b]
        if len(rows_b) < 2:
            continue
        best = max(rows_b, key=lambda t: (t["success"], -(t["mean_cost"] if t["mean_cost"] is not None else t["mean_tokens"])))
        others = [t for t in rows_b if t is not best]
        margin = best["success"] - max(t["success"] for t in others)
        small = min(t["runs"] for t in rows_b) < 10
        recs.append({"budget": b, "control": best["policy"], "success_margin": round(margin, 3),
                     "confidence": "low (fewer than 10 runs per cell)" if small else ("low (margin under 5 points)" if margin < 0.05 else "ok")})
    return {"table": table, "recommendation": recs}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compact context without losing the thread.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("template")
    p.add_argument("--kind", choices=sorted(TEMPLATES), default="coding")
    p = sub.add_parser("anchors")
    p.add_argument("context")
    p = sub.add_parser("check")
    p.add_argument("context")
    p.add_argument("summary")
    p.add_argument("--json", action="store_true")
    p.add_argument("--min-score", type=float)
    p = sub.add_parser("probes")
    p.add_argument("context")
    p.add_argument("--n", type=int, default=15)
    p.add_argument("--out", required=True)
    p = sub.add_parser("grade")
    p.add_argument("probes")
    p.add_argument("answers")
    p = sub.add_parser("profile")
    p.add_argument("runs")
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "template":
        print("# Handoff summary\n")
        for (key, (title, _)), line in zip(SECTIONS.items(), TEMPLATES[a.kind]):
            print("## %s\n%s\n" % (title, line.split(": ", 1)[1]))
    elif a.cmd == "anchors":
        for k, v in anchors(C.load(a.context)).items():
            print("%s (%d)" % (k, len(v)))
            for x in v:
                print("  - %s" % x)
    elif a.cmd == "check":
        with open(a.summary, encoding="utf-8") as fh:
            r = check(C.load(a.context), fh.read())
        if a.json:
            print(json.dumps(r, indent=2))
        else:
            print("score %.2f  (anchors %.2f, sections %.2f)   ~%d -> ~%d tokens (%.1fx)" % (
                r["score"], r["anchor_retention"], r["section_score"], r["tokens_before"], r["tokens_after"], r["compression_ratio"]))
            miss = [k for k, v in r["sections_present"].items() if not v]
            if miss:
                print("missing sections: %s" % ", ".join(SECTIONS[k][0] for k in miss))
            for k, v in r["anchors"].items():
                if v["missing"]:
                    print("\n%s: kept %d of %d; missing:" % (k, v["kept"], v["total"]))
                    for x in v["missing"][:8]:
                        print("  - %s" % x)
        if a.min_score is not None and r["score"] < a.min_score:
            return 1
    elif a.cmd == "probes":
        rows = probes(C.load(a.context), a.n)
        d = os.path.dirname(os.path.abspath(a.out))
        if not os.path.isdir(d):
            os.makedirs(d)
        with open(a.out, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        print("wrote %d probes -> %s" % (len(rows), a.out))
    elif a.cmd == "grade":
        r = grade(_read_rows(a.probes), _read_rows(a.answers))
        print(json.dumps(r, indent=2))
    elif a.cmd == "profile":
        r = profile(_read_rows(a.runs))
        if a.json:
            print(json.dumps(r, indent=2))
        else:
            print("%-10s %8s %5s %8s %11s %11s %10s %7s" % ("policy", "budget", "runs", "success", "mean tokens", "compactions", "premature", "probes"))
            for t in r["table"]:
                print("%-10s %8d %5d %8.2f %11d %11s %10s %7s" % (t["policy"], t["budget"], t["runs"], t["success"], t["mean_tokens"],
                                                                 t["compactions"], t["premature_share"], t["probe_score"]))
            print()
            for rec in r["recommendation"]:
                print("budget %d: give control to '%s' (success +%.2f, confidence %s)" % (rec["budget"], rec["control"], rec["success_margin"], rec["confidence"]))
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
