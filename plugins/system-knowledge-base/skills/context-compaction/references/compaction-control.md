# Compaction control: a profiling protocol

Question: for this model and this kind of task, should the harness decide
when to compact, or the model?

## Policies to compare

* **none** - no compaction (baseline; fails once tasks outgrow the budget).
* **harness** - compact when the context passes a threshold (for example
  70% of the budget) or at phase boundaries, with the structured summary.
* **model** - the model has a compaction tool (or context-edit tools) and a
  budget readout, and decides when.

Use the same summary format for harness and model so you compare control,
not summary quality.

## Task set

* 20 to 50 tasks representative of production, each with an automatic
  success check (tests pass, answer matches, record correct).
* A spread of lengths: some that fit in every budget, some that need
  several compactions in the smallest.

## Budget sweep

Run each policy at several budgets: an artificially small one (forces
compaction early), a medium one, and the production one. Small budgets show
which policy degrades gracefully; the production budget shows what you will
actually get.

## Runs

At least 10 runs per (policy, budget) cell; more if the success rates are
close. Record one row per run:

```json
{"policy": "model", "budget": 32000, "task": "t07", "success": 1, "tokens": 118400,
 "compactions": 3, "first_compaction_at": 0.41, "probe_score": 0.86, "cost": 0.37}
```

`first_compaction_at` is the share of the budget in use at the first
compaction; `probe_score` comes from `compaction_kit.py grade` run right
after the first compaction.

## Read the profile

`compaction_kit.py profile runs.jsonl` gives per cell: success rate, mean
tokens, mean compactions, the share of runs that compacted before half the
budget was used ("premature"), probe score and cost, and a recommendation
per budget.

What to look for:

* **Premature compaction** with the model policy: the model compacts as
  soon as it learns there is a budget. Try wording that states the
  threshold ("compact only after 70% is used") and re-measure.
* **Late compaction** with the model policy: it runs into the limit. Add a
  harness backstop (a hard threshold the harness enforces).
* **Probe scores** lower for one policy at equal success: it will fail on
  longer tasks; prefer the other.
* **Tokens are not cost.** Compaction calls, cache misses after
  compaction, and re-reading files all cost; compare `cost` where you can.

## Assign

Per model and budget regime, choose the policy with the best success, then
lowest cost; when margins are within noise, prefer the harness (simpler,
predictable). Re-profile when the model, the summary format or the task mix
changes.
