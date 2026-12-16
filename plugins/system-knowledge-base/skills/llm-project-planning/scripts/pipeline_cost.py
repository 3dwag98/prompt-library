#!/usr/bin/env python3
"""Estimate the cost, token volume and run time of a multi-stage model pipeline before building it.

Prices are never built in: put your provider's current prices in the spec.

  template [--out spec.json]                 print or write an example spec to edit
  estimate spec.json [--items N] [--json]    per-stage and total calls, tokens, cost, wall time
  sensitivity spec.json [--step 0.5]         which assumption moves the total most
  budget spec.json --limit AMOUNT            how many items fit in a budget

Spec (JSON):
  {"currency": "USD", "items": 10000, "budget": 400,
   "prices": {"<model>": {"input_per_mtok": .., "output_per_mtok": .., "cache_read_per_mtok": .., "cache_write_per_mtok": ..}},
   "stages": [{"name": "..", "model": "<model>", "calls_per_item": 1, "input_tokens": 3000, "output_tokens": 400,
               "cacheable_tokens": 2000, "cache_hit_rate": 0.9, "retry_rate": 0.05, "pass_rate": 1.0, "fanout": 1.0,
               "discount": 0.0, "latency_s": 5, "concurrency": 16, "rpm": null, "tpm": null}]}

Items flow from stage to stage: a stage receives the previous stage's output count;
pass_rate filters (0.3 = 30% continue) and fanout multiplies (3 = each input yields 3).
Python 3.8+, standard library only.
"""

import argparse
import copy
import json
import math
import sys

TEMPLATE = {
    "_note": "Example values only. Replace every price with your provider's current published prices and measure token counts on real samples.",
    "currency": "USD",
    "items": 10000,
    "budget": 250,
    "prices": {
        "small-model": {"input_per_mtok": 0.5, "output_per_mtok": 2.0, "cache_read_per_mtok": 0.05, "cache_write_per_mtok": 0.6},
        "large-model": {"input_per_mtok": 3.0, "output_per_mtok": 15.0, "cache_read_per_mtok": 0.3, "cache_write_per_mtok": 3.75},
    },
    "stages": [
        {"name": "triage", "model": "small-model", "calls_per_item": 1, "input_tokens": 1200, "output_tokens": 30,
         "cacheable_tokens": 900, "cache_hit_rate": 0.95, "retry_rate": 0.01, "pass_rate": 0.35, "latency_s": 1.5, "concurrency": 32},
        {"name": "extract", "model": "large-model", "calls_per_item": 1, "input_tokens": 4000, "output_tokens": 600,
         "cacheable_tokens": 1500, "cache_hit_rate": 0.9, "retry_rate": 0.05, "latency_s": 9, "concurrency": 16, "rpm": 500},
        {"name": "verify", "model": "small-model", "calls_per_item": 2, "input_tokens": 1500, "output_tokens": 80,
         "cacheable_tokens": 600, "cache_hit_rate": 0.9, "retry_rate": 0.02, "latency_s": 2, "concurrency": 32},
    ],
}

DEFAULTS = {"calls_per_item": 1.0, "input_tokens": 0, "output_tokens": 0, "cacheable_tokens": 0, "cache_hit_rate": 0.0,
            "retry_rate": 0.0, "pass_rate": 1.0, "fanout": 1.0, "discount": 0.0, "latency_s": 0.0, "concurrency": 1,
            "rpm": None, "tpm": None}


def load(path):
    with open(path, encoding="utf-8") as fh:
        spec = json.load(fh)
    problems = []
    if not spec.get("stages"):
        problems.append("no stages")
    prices = spec.get("prices") or {}
    for i, st in enumerate(spec.get("stages", [])):
        nm = st.get("name") or "stage %d" % (i + 1)
        if st.get("model") not in prices:
            problems.append("%s: model %r has no entry in prices" % (nm, st.get("model")))
        else:
            p = prices[st["model"]]
            for k in ("input_per_mtok", "output_per_mtok"):
                if not isinstance(p.get(k), (int, float)):
                    problems.append("%s: price %s missing for %s" % (nm, k, st["model"]))
        if st.get("cacheable_tokens", 0) > st.get("input_tokens", 0):
            problems.append("%s: cacheable_tokens exceeds input_tokens" % nm)
        for k in ("cache_hit_rate", "retry_rate", "pass_rate", "discount"):
            v = st.get(k)
            if v is not None and not (0 <= v <= (10 if k == "retry_rate" else 1)):
                problems.append("%s: %s=%s out of range" % (nm, k, v))
    if not isinstance(spec.get("items"), (int, float)) or spec["items"] <= 0:
        problems.append("items must be a positive number")
    if problems:
        raise SystemExit("Spec problems:\n  " + "\n  ".join(problems))
    return spec


def estimate(spec, items=None):
    prices = spec["prices"]
    flow = float(items if items is not None else spec["items"])
    rows = []
    for i, raw in enumerate(spec["stages"]):
        st = dict(DEFAULTS)
        st.update({k: v for k, v in raw.items() if v is not None or k in ("rpm", "tpm")})
        p = prices[st["model"]]
        cin, cout = p["input_per_mtok"] / 1e6, p["output_per_mtok"] / 1e6
        cread = p.get("cache_read_per_mtok", p["input_per_mtok"]) / 1e6
        cwrite = p.get("cache_write_per_mtok", p["input_per_mtok"]) / 1e6
        items_in = flow
        calls = items_in * st["calls_per_item"] * (1 + st["retry_rate"])
        cached = st["cacheable_tokens"]
        fresh = st["input_tokens"] - cached
        hit = st["cache_hit_rate"]
        per_call = fresh * cin + cached * hit * cread + cached * (1 - hit) * cwrite + st["output_tokens"] * cout
        cost = calls * per_call * (1 - st["discount"])
        in_tok = calls * st["input_tokens"]
        out_tok = calls * st["output_tokens"]
        conc = max(1, int(st["concurrency"]))
        t = math.ceil(calls / conc) * st["latency_s"]
        limits = []
        if st.get("rpm"):
            t_rpm = calls / float(st["rpm"]) * 60
            if t_rpm > t:
                limits.append("rpm")
                t = t_rpm
        if st.get("tpm"):
            t_tpm = (in_tok + out_tok) / float(st["tpm"]) * 60
            if t_tpm > t:
                limits.append("tpm")
                t = t_tpm
        no_cache = calls * (st["input_tokens"] * cin + st["output_tokens"] * cout) * (1 - st["discount"])
        rows.append({"stage": st.get("name") or "stage %d" % (i + 1), "model": st["model"], "items_in": items_in,
                     "calls": calls, "input_tokens": in_tok, "output_tokens": out_tok, "cost": cost,
                     "cost_without_cache": no_cache, "wall_s": t, "bound_by": "+".join(limits) or "latency/concurrency",
                     "input_share_of_cost": (cost - calls * st["output_tokens"] * cout * (1 - st["discount"])) / cost if cost else 0.0})
        flow = items_in * st["pass_rate"] * st["fanout"]
    total = {"cost": sum(r["cost"] for r in rows), "calls": sum(r["calls"] for r in rows),
             "input_tokens": sum(r["input_tokens"] for r in rows), "output_tokens": sum(r["output_tokens"] for r in rows),
             "wall_s": sum(r["wall_s"] for r in rows), "cost_without_cache": sum(r["cost_without_cache"] for r in rows)}
    n = float(items if items is not None else spec["items"])
    total["cost_per_item"] = total["cost"] / n
    return rows, total


def fmt_n(x):
    for unit, d in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(x) >= d:
            return "%.2f%s" % (x / d, unit)
    return "%.0f" % x


def fmt_t(s):
    if s >= 3600:
        return "%.1fh" % (s / 3600)
    if s >= 60:
        return "%.1fm" % (s / 60)
    return "%.0fs" % s


def cmd_template(a):
    text = json.dumps(TEMPLATE, indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print("wrote %s - replace the example prices before using the numbers" % a.out)
    else:
        print(text)
    return 0


def cmd_estimate(a):
    spec = load(a.spec)
    rows, total = estimate(spec, a.items)
    cur = spec.get("currency", "")
    if a.json:
        print(json.dumps({"stages": rows, "total": total, "currency": cur}, indent=2))
        return 0
    print("%-12s %-12s %9s %9s %9s %9s %11s %8s  %s" % ("stage", "model", "items", "calls", "in tok", "out tok", "cost", "time", "bound by"))
    for r in rows:
        print("%-12s %-12s %9s %9s %9s %9s %11.2f %8s  %s" % (r["stage"][:12], r["model"][:12], fmt_n(r["items_in"]), fmt_n(r["calls"]),
                                                             fmt_n(r["input_tokens"]), fmt_n(r["output_tokens"]), r["cost"],
                                                             fmt_t(r["wall_s"]), r["bound_by"]))
    print("%-12s %-12s %9s %9s %9s %9s %11.2f %8s" % ("TOTAL", "", "", fmt_n(total["calls"]), fmt_n(total["input_tokens"]),
                                                     fmt_n(total["output_tokens"]), total["cost"], fmt_t(total["wall_s"])))
    print("\ncost per item %.5f %s; caching saves %.2f %s (%.0f%%)" % (total["cost_per_item"], cur,
                                                                     total["cost_without_cache"] - total["cost"], cur,
                                                                     100 * (1 - total["cost"] / total["cost_without_cache"]) if total["cost_without_cache"] else 0))
    top = max(rows, key=lambda r: r["cost"])
    print("largest stage: %s (%.0f%% of cost, %.0f%% of it from input tokens)" % (top["stage"], 100 * top["cost"] / total["cost"] if total["cost"] else 0,
                                                                            100 * top["input_share_of_cost"]))
    if spec.get("budget"):
        b = spec["budget"]
        print("budget %.2f %s: %s (%.0f%% used)" % (b, cur, "OK" if total["cost"] <= b else "OVER", 100 * total["cost"] / b))
    return 0


def cmd_sensitivity(a):
    spec = load(a.spec)
    _, base = estimate(spec)
    s = a.step
    tests = []

    def run(label, mutate):
        sp = copy.deepcopy(spec)
        mutate(sp)
        _, t = estimate(sp)
        tests.append((label, t["cost"], t["cost"] - base["cost"]))

    run("items +%d%%" % (s * 100), lambda sp: sp.__setitem__("items", sp["items"] * (1 + s)))
    for i, st in enumerate(spec["stages"]):
        nm = st.get("name") or "stage %d" % (i + 1)

        def scale(key, factor, idx=i):
            def m(sp):
                v = sp["stages"][idx].get(key, DEFAULTS[key]) or 0
                sp["stages"][idx][key] = v * factor
                if key == "input_tokens":
                    sp["stages"][idx]["cacheable_tokens"] = min(sp["stages"][idx].get("cacheable_tokens", 0), sp["stages"][idx][key])
            return m

        run("%s input tokens +%d%%" % (nm, s * 100), scale("input_tokens", 1 + s))
        run("%s output tokens +%d%%" % (nm, s * 100), scale("output_tokens", 1 + s))
        if st.get("cacheable_tokens"):
            run("%s cache misses (hit rate 0)" % nm, lambda sp, idx=i: sp["stages"][idx].__setitem__("cache_hit_rate", 0.0))
        run("%s retries x3" % nm, lambda sp, idx=i: sp["stages"][idx].__setitem__("retry_rate", min(10, (sp["stages"][idx].get("retry_rate") or 0.02) * 3)))
        if st.get("pass_rate", 1.0) < 1.0:
            run("%s pass rate +%d%%" % (nm, s * 100), lambda sp, idx=i: sp["stages"][idx].__setitem__("pass_rate", min(1.0, sp["stages"][idx]["pass_rate"] * (1 + s))))
        run("%s one more call per item" % nm, lambda sp, idx=i: sp["stages"][idx].__setitem__("calls_per_item", sp["stages"][idx].get("calls_per_item", 1) + 1))
    cur = spec.get("currency", "")
    print("baseline cost %.2f %s\n" % (base["cost"], cur))
    print("%-44s %11s %10s" % ("assumption change", "cost", "delta"))
    for label, cost, d in sorted(tests, key=lambda x: -abs(x[2])):
        print("%-44s %11.2f %+9.1f%%" % (label[:44], cost, 100 * d / base["cost"] if base["cost"] else 0))
    print("\nMeasure the top rows on real samples before committing to a budget.")
    return 0


def cmd_budget(a):
    spec = load(a.spec)
    _, t = estimate(spec, 1)
    per = t["cost"]
    if per <= 0:
        print("cost per item is zero; check prices")
        return 1
    n = int(a.limit / per)
    print("cost per item %.6f %s -> about %s items fit in %.2f %s" % (per, spec.get("currency", ""), fmt_n(n), a.limit, spec.get("currency", "")))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Estimate model pipeline cost and run time from a spec.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("template")
    p.add_argument("--out")
    p = sub.add_parser("estimate")
    p.add_argument("spec")
    p.add_argument("--items", type=float)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("sensitivity")
    p.add_argument("spec")
    p.add_argument("--step", type=float, default=0.5)
    p = sub.add_parser("budget")
    p.add_argument("spec")
    p.add_argument("--limit", type=float, required=True)
    a = ap.parse_args(argv)
    handlers = {"template": cmd_template, "estimate": cmd_estimate, "sensitivity": cmd_sensitivity, "budget": cmd_budget}
    if a.cmd not in handlers:
        ap.print_help()
        return 0
    return handlers[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
