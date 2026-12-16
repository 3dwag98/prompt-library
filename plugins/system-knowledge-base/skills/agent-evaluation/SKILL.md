---
name: agent-evaluation
description: Evaluate agents and LLM features so changes are kept for evidence, not impressions - building a case set from real traffic and failures, deterministic checks first, rubrics with observable levels, LLM-as-judge done properly (direct scoring with reasons before scores, pairwise comparison with position swap, reference answers, bias controls, calibration against human labels), comparing a candidate with a baseline on paired cases with confidence intervals, regression suites as release gates, and production monitoring. Includes a kit for deterministic checks, paired comparison with bootstrap intervals and sign test, position-swapped pairwise judging, and judge-human agreement (kappa, weighted kappa, Spearman). Use when changing a prompt, model, tool, context strategy or agent design, when building quality gates, or when an LLM judge's scores need to be trusted.
---

# Agent evaluation

Every change to an agent (prompt, model, tools, context strategy) changes
its behaviour in ways nobody fully predicts. Evaluation turns "it looks
better" into "it passed 47 of 50 cases instead of 41, and nothing regressed".

## 1. Build the case set

* Start from **real inputs**: production requests, support tickets, the
  failures you have already seen. Synthetic cases fill gaps, they do not
  replace reality.
* Cover the **spread**: common cases, edge cases, adversarial ones, long
  ones (context pressure), and ones where the right answer is "I cannot" or
  "I need to ask".
* Give each case an **expected outcome** that can be checked: a value, a
  property, a file state, a test that passes, or a rubric.
* **Freeze** a held-out set you never tune on.
* 30-100 cases catch most regressions; grow it with every new failure.

## 2. Check deterministically first

Anything a program can check, a program should check: format, required
fields, forbidden content, values, length, tests passing, files changed.

```bash
E=<skills>/agent-evaluation/scripts/eval_kit.py
python3 $E check cases.jsonl outputs.jsonl --out results.json
```

Check types: `contains`, `not_contains`, `regex`, `not_regex`, `equals`,
`one_of`, `starts_with`, `ends_with`, `json_valid`, `json_field`,
`max_tokens`, `min_tokens`, `max_lines`. For agents, also check outcomes
(tests pass, the record changed, no forbidden file touched) with your own
scripts and write a pass/fail per case in the same result shape.

## 3. Judge what code cannot check

Use a model as judge for qualities like correctness of reasoning,
helpfulness, tone, faithfulness to sources.

* **Rubric with observable levels.** "4 = every claim is supported by a
  cited source; 2 = some claims unsupported" beats "rate accuracy 1-5".
* **Reasons before scores.** The judge writes its evidence first, then the
  score.
* **One criterion per call** when criteria matter separately.
* **A reference answer** when one exists.
* **Pairwise when comparing two versions**: ask which is better, run both
  orders, count a win only when both orders agree.

```bash
python3 $E pairwise judgments.jsonl        # win rates, inconsistent share, first-position bias
```

Prompt templates (direct scoring, pairwise, rubric generation) are in
`references/judge-prompts.md`; biases and how to control them are in
`references/bias-and-calibration.md`.

## 4. Trust the judge only after calibration

Label 50-100 items yourself (or with domain experts), have the judge label
the same items, and measure agreement:

```bash
python3 $E agreement labels.jsonl --a human --b judge --ordinal
```

Weighted kappa above about 0.6 is usable for trends; above 0.8 for gates.
Below that, fix the rubric or the judge prompt before using its scores.
Re-calibrate when you change the judge model or the rubric.

## 5. Compare candidate with baseline

Always on the **same cases**, paired:

```bash
python3 $E compare baseline-results.json candidate-results.json
```

Reports the mean difference with a bootstrap 95% interval, a sign test, and
the list of cases that regressed. A change is better when the interval is
above zero; read every regression anyway: a 5-point gain that breaks a
critical case may not ship.

Model outputs vary between runs. Run each case several times (3-5) when
differences are small, and compare averages per case.

## 6. Gate releases

* Deterministic checks: 100% on critical cases.
* Overall: no worse than baseline (interval not below zero).
* No new failures on the frozen set without an explicit decision.
* Cost and latency within budget (measure them in the same run).

## 7. Monitor production

* Sample real traffic daily; run the deterministic checks and the
  calibrated judge on the sample.
* Track per-segment rates (task type, customer tier, input length), not
  only the average.
* Every confirmed production failure becomes a case.

## Evaluating context strategies

Context changes (compaction, masking, retrieval, memory) are evaluated like
any other change, with two additions: include long cases that force the
strategy to act, and add probes that test what the agent still knows after
it acts (`context-compaction` probes). Report tokens per finished task next
to success.

## Pitfalls

* Tuning on the test set (keep a frozen held-out set).
* Averages hiding a broken segment.
* Judges preferring longer answers, their own style, or the first position.
* Measuring the answer but not the outcome (the agent said it fixed the
  bug; did the tests pass?).
* One run per case when outputs vary.
