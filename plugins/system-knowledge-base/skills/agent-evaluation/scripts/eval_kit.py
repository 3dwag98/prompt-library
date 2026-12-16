#!/usr/bin/env python3
"""Evaluation helpers for agents and LLM features.

  check <cases.jsonl> <outputs.jsonl> [--out results.json]
      Deterministic checks per case. A case: {"id", "checks": [{"type", ...}]}; an output: {"id", "output"}.
      Check types: contains / not_contains (value, case_sensitive), regex / not_regex (pattern), equals (value),
      one_of (values), json_valid, json_field (path "a.b.0", equals | exists | one_of), max_tokens / min_tokens (value),
      max_lines (value), starts_with / ends_with (value). A case passes when all its checks pass.

  compare <baseline.json> <candidate.json> [--metric pass] [--seed 7]
      Paired comparison of two result files (from `check`, or any {"cases": [{"id", "<metric>"}]}):
      mean difference with a bootstrap 95% interval, a sign test, and the cases that regressed.

  pairwise <judgments.jsonl>
      Pairwise judging with position swap. Each line: {"id", "first": "A"|"B", "winner": "first"|"second"|"tie"}
      Two lines per id (one per order). A verdict counts only when both orders agree; otherwise it is a tie.
      Reports win rates, the share of inconsistent pairs, and how often the first position won (position bias).

  agreement <labels.jsonl> --a human --b judge [--ordinal]
      Agreement between two raters on the same items: raw agreement, Cohen's kappa (quadratic-weighted with
      --ordinal), Spearman correlation for numeric labels, and the confusion table.

Python 3.8+, standard library only.
"""

import argparse
import json
import math
import os
import random
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "context-engineering", "scripts"))
import ctxio as C  # noqa: E402


def read_jsonl(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if text.lstrip().startswith("["):
        return json.loads(text)
    return [json.loads(l) for l in text.splitlines() if l.strip()]


def _field(obj, path):
    cur = obj
    for part in str(path).split("."):
        if isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def run_check(chk, out):
    t = chk.get("type")
    text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
    cs = chk.get("case_sensitive", False)
    a, b = (text, str(chk.get("value", ""))) if cs else (text.lower(), str(chk.get("value", "")).lower())
    if t == "contains":
        return b in a
    if t == "not_contains":
        return b not in a
    if t == "regex":
        return re.search(chk["pattern"], text, 0 if cs else re.I) is not None
    if t == "not_regex":
        return re.search(chk["pattern"], text, 0 if cs else re.I) is None
    if t == "equals":
        return text.strip() == str(chk.get("value")).strip()
    if t == "one_of":
        return text.strip() in [str(v).strip() for v in chk.get("values", [])]
    if t == "starts_with":
        return a.lstrip().startswith(b)
    if t == "ends_with":
        return a.rstrip().endswith(b)
    if t in ("json_valid", "json_field"):
        try:
            obj = out if not isinstance(out, str) else json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", out.strip()))
        except ValueError:
            return False
        if t == "json_valid":
            return True
        ok, val = _field(obj, chk["path"])
        if "equals" in chk:
            return ok and val == chk["equals"]
        if "one_of" in chk:
            return ok and val in chk["one_of"]
        return ok
    if t == "max_tokens":
        return C.estimate_tokens(text) <= int(chk["value"])
    if t == "min_tokens":
        return C.estimate_tokens(text) >= int(chk["value"])
    if t == "max_lines":
        return len(text.strip().splitlines()) <= int(chk["value"])
    raise SystemExit("unknown check type: %s" % t)


def check(cases, outputs):
    outs = {str(o["id"]): o.get("output", "") for o in outputs}
    res, by_type = [], defaultdict(lambda: [0, 0])
    for c in cases:
        cid = str(c["id"])
        if cid not in outs:
            res.append({"id": cid, "pass": 0, "missing_output": True, "failed": ["no output"]})
            continue
        failed = []
        for chk in c.get("checks", []):
            ok = run_check(chk, outs[cid])
            by_type[chk["type"]][0] += int(ok)
            by_type[chk["type"]][1] += 1
            if not ok:
                failed.append("%s %s" % (chk["type"], chk.get("value", chk.get("pattern", chk.get("path", "")))))
        res.append({"id": cid, "pass": int(not failed), "failed": failed, "tags": c.get("tags", [])})
    n = len(res) or 1
    return {"pass_rate": round(sum(r["pass"] for r in res) / float(n), 4), "cases": res,
            "by_check": {k: round(v[0] / float(v[1]), 4) for k, v in by_type.items()}}


def bootstrap_ci(diffs, iters=4000, seed=7):
    rnd = random.Random(seed)
    n = len(diffs)
    if n == 0:
        return (0.0, 0.0)
    means = sorted(sum(diffs[rnd.randrange(n)] for _ in range(n)) / float(n) for _ in range(iters))
    return (means[int(0.025 * iters)], means[int(0.975 * iters) - 1])


def sign_test(wins, losses):
    """Two-sided exact binomial test on non-tied pairs."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / float(2 ** n) if hasattr(math, "comb") else \
        sum(math.factorial(n) / (math.factorial(i) * math.factorial(n - i)) for i in range(0, k + 1)) / float(2 ** n)
    return min(1.0, 2 * p)


def compare(base, cand, metric="pass", seed=7):
    b = {str(c["id"]): float(c.get(metric, 0)) for c in base.get("cases", [])}
    c = {str(x["id"]): float(x.get(metric, 0)) for x in cand.get("cases", [])}
    ids = sorted(set(b) & set(c))
    diffs = [c[i] - b[i] for i in ids]
    lo, hi = bootstrap_ci(diffs, seed=seed)
    wins = sum(1 for d in diffs if d > 0)
    losses = sum(1 for d in diffs if d < 0)
    mean_b = sum(b[i] for i in ids) / float(len(ids) or 1)
    mean_c = sum(c[i] for i in ids) / float(len(ids) or 1)
    verdict = "better" if lo > 0 else "worse" if hi < 0 else "no clear difference"
    return {"paired_cases": len(ids), "baseline": round(mean_b, 4), "candidate": round(mean_c, 4), "difference": round(mean_c - mean_b, 4),
            "ci95": [round(lo, 4), round(hi, 4)], "improved": wins, "regressed": losses, "sign_test_p": round(sign_test(wins, losses), 4),
            "verdict": verdict, "regressions": [i for i in ids if c[i] < b[i]][:50],
            "only_in_baseline": sorted(set(b) - set(c))[:20], "only_in_candidate": sorted(set(c) - set(b))[:20]}


def pairwise(rows):
    by_id = defaultdict(list)
    for r in rows:
        by_id[str(r["id"])].append(r)
    wins = Counter()
    inconsistent = first_wins = decided = 0
    for i, rs in by_id.items():
        verdicts = []
        for r in rs:
            w = r.get("winner")
            if w == "tie":
                verdicts.append("tie")
                continue
            first = r.get("first", "A")
            second = "B" if first == "A" else "A"
            verdicts.append(first if w == "first" else second)
            decided += 1
            first_wins += int(w == "first")
        if len(verdicts) >= 2 and len(set(verdicts)) > 1:
            inconsistent += 1
            wins["tie"] += 1
        else:
            wins[verdicts[0] if verdicts else "tie"] += 1
    n = len(by_id) or 1
    return {"items": len(by_id), "A": wins["A"], "B": wins["B"], "tie_or_inconsistent": wins["tie"],
            "A_win_rate": round(wins["A"] / float(n), 3), "B_win_rate": round(wins["B"] / float(n), 3),
            "inconsistent_share": round(inconsistent / float(n), 3),
            "first_position_win_rate": round(first_wins / float(decided), 3) if decided else None}


def _ranks(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2.0 + 1
        i = j + 1
    return r


def spearman(x, y):
    rx, ry = _ranks(x), _ranks(y)
    n = len(x)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    vy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return cov / (vx * vy) if vx and vy else None


def agreement(rows, ka, kb, ordinal=False):
    pairs = [(r[ka], r[kb]) for r in rows if r.get(ka) is not None and r.get(kb) is not None]
    n = len(pairs)
    if not n:
        raise SystemExit("no items carry both '%s' and '%s'" % (ka, kb))
    cats = sorted({str(a) for a, _ in pairs} | {str(b) for _, b in pairs}, key=lambda s: (float(s) if re.match(r"^-?\d+(\.\d+)?$", s) else float("inf"), s))
    idx = {c: i for i, c in enumerate(cats)}
    k = len(cats)
    m = [[0] * k for _ in range(k)]
    for a, b in pairs:
        m[idx[str(a)]][idx[str(b)]] += 1
    ra = [sum(m[i]) for i in range(k)]
    rb = [sum(m[i][j] for i in range(k)) for j in range(k)]
    if ordinal and k > 1:
        w = [[1 - ((i - j) ** 2) / float((k - 1) ** 2) for j in range(k)] for i in range(k)]
    else:
        w = [[1.0 if i == j else 0.0 for j in range(k)] for i in range(k)]
    po = sum(w[i][j] * m[i][j] for i in range(k) for j in range(k)) / float(n)
    pe = sum(w[i][j] * ra[i] * rb[j] for i in range(k) for j in range(k)) / float(n * n)
    kappa = (po - pe) / (1 - pe) if pe < 1 else 1.0
    raw = sum(m[i][i] for i in range(k)) / float(n)
    rho = None
    try:
        rho = spearman([float(a) for a, _ in pairs], [float(b) for _, b in pairs])
    except (TypeError, ValueError):
        pass
    return {"items": n, "raw_agreement": round(raw, 3), ("weighted_kappa" if ordinal else "kappa"): round(kappa, 3),
            "spearman": round(rho, 3) if rho is not None else None, "categories": cats, "confusion": m}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Evaluation helpers for agents and LLM features.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("check")
    p.add_argument("cases")
    p.add_argument("outputs")
    p.add_argument("--out")
    p = sub.add_parser("compare")
    p.add_argument("baseline")
    p.add_argument("candidate")
    p.add_argument("--metric", default="pass")
    p.add_argument("--seed", type=int, default=7)
    p = sub.add_parser("pairwise")
    p.add_argument("judgments")
    p = sub.add_parser("agreement")
    p.add_argument("labels")
    p.add_argument("--a", required=True)
    p.add_argument("--b", required=True)
    p.add_argument("--ordinal", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        r = check(read_jsonl(a.cases), read_jsonl(a.outputs))
        if a.out:
            C.write_json(a.out, r)
        print("pass rate %.1f%% (%d cases)" % (100 * r["pass_rate"], len(r["cases"])))
        for k, v in sorted(r["by_check"].items()):
            print("  %-14s %.1f%%" % (k, 100 * v))
        for c in r["cases"]:
            if not c["pass"]:
                print("  FAIL %s: %s" % (c["id"], "; ".join(c["failed"])[:200]))
        return 0 if r["pass_rate"] == 1.0 else 1
    if a.cmd == "compare":
        with open(a.baseline, encoding="utf-8") as fh:
            base = json.load(fh)
        with open(a.candidate, encoding="utf-8") as fh:
            cand = json.load(fh)
        r = compare(base, cand, a.metric, a.seed)
        print(json.dumps(r, indent=2))
        return 1 if r["verdict"] == "worse" else 0
    if a.cmd == "pairwise":
        print(json.dumps(pairwise(read_jsonl(a.judgments)), indent=2))
        return 0
    if a.cmd == "agreement":
        print(json.dumps(agreement(read_jsonl(a.labels), a.a, a.b, a.ordinal), indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
