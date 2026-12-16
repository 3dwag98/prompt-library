---
name: llm-project-planning
description: Plan a project that uses language models before building it - decide whether a model is the right tool, prove the core step by hand, design the pipeline as staged files, choose structured outputs, estimate cost and run time, decide between one agent and several, and plan how to iterate. Use at the start of any model-powered feature, batch job or agent, when a prototype works on five examples and needs to work on fifty thousand, or when someone asks what a model pipeline will cost. Ships a stdlib cost and run-time estimator driven by your own prices.
---

# Planning a model-powered project

Most failed model projects fail at planning, not prompting: the task did
not suit a model, nobody tried the core step by hand, the pipeline could
not be resumed, or the bill arrived after the run. This skill front-loads
those decisions.

## 1. Does the task fit a model?

| Fits well | Fits poorly |
|---|---|
| Reading, summarising, classifying, extracting from messy text | Exact arithmetic, lookups with one right answer in a database |
| Many similar items, each judged on its own | Decisions needing state across millions of items at once |
| Some errors are tolerable or can be caught by a check | Every error is costly and undetectable |
| Inputs fit comfortably in a context window, or can be cut so they do | Each decision needs the whole corpus |
| Success can be described with examples | Nobody can say what "good" looks like |

If part of the task is deterministic (parsing, joins, filtering, maths),
do that part in ordinary code and give the model only the judgement.

## 2. Prove the core step by hand first

Before writing any pipeline code:

1. Pick 10 to 20 real, varied inputs, including awkward ones.
2. Write the prompt for the single most important step.
3. Run it manually and read every output.
4. Write down what good output looks like and how each failure looked.

If the manual step does not work, no amount of orchestration will fix it.
The notes from this step become the first evaluation set (see
`agent-evaluation`).

## 3. Design the pipeline as stages over files

Split the work into stages with one job each, and let each stage write its
results to disk:

```
work/
  00_input/      raw items (read-only)
  10_triage/     <id>.json   keep/drop + reason
  20_extract/    <id>.json   structured fields
  30_verify/     <id>.json   checks + confidence
  40_output/     final table, report
  _errors/       <stage>/<id>.json
  _manifest.json counts per stage, config hash, prices used
```

Why files:

- **Resumable** - a stage skips items that already have an output file.
  A crash costs one item, not the run.
- **Inspectable** - anyone can open an intermediate result.
- **Cheap to change** - re-run one stage without repeating the earlier,
  expensive ones.
- **Parallel** - items are independent files; workers do not coordinate.

Put cheap filters early (a small model or plain code that drops irrelevant
items) and expensive reasoning late, on fewer items.

`references/pipeline-patterns.md` has the stage patterns, file layouts and
failure handling in detail.

## 4. Structured outputs

- Ask for JSON that matches a schema, and validate every response. On
  failure, retry once with the validation error, then write to `_errors/`.
- Keep schemas small and flat; give each field a description and allowed
  values.
- Include a `reason` or `evidence` field for judgements, so a person can
  check them, and a `confidence` or `unsure` flag so uncertain items can
  be routed for review.
- Never let free text flow into the next stage's prompt unvalidated (see
  `instruction-security`).

## 5. Estimate cost and time before the run

Measure token counts on real samples from step 2, then estimate:

```bash
C=skills/llm-project-planning/scripts/pipeline_cost.py
python3 $C template --out /work/plan/spec.json    # edit: stages, token counts, YOUR prices
python3 $C estimate /work/plan/spec.json           # per-stage calls, tokens, cost, wall time
python3 $C sensitivity /work/plan/spec.json        # which assumption moves the total most
python3 $C budget /work/plan/spec.json --limit 500 # how many items fit
```

The estimator knows no prices: you supply them per model, including cache
read and write prices if you use prompt caching. It accounts for retries,
filtering between stages (`pass_rate`), fan-out, cached prefixes,
concurrency and rate limits. Then:

- Run the pipeline on 1% of items and compare the real numbers with the
  estimate before running the rest.
- Set a hard spending cap in the pipeline, not only in your head.
- Re-estimate when any top-three sensitivity assumption changes.

Typical levers, in order of effect: fewer items reaching expensive stages,
shorter inputs (send only the needed part), cacheable shared prefixes,
smaller models for easy stages, batch discounts where the provider offers
them, and fewer calls per item.

## 6. One agent or several?

Start with one. Add agents only for a reason you can name:

| Reason | Pattern |
|---|---|
| Independent subtasks that can run in parallel | Fan-out workers, one merge step |
| One context cannot hold the material | Workers each read a slice and return compact results |
| Different stages need different tools or permissions | Separate agents with separate tool sets |
| Quality needs an independent check | A reviewer that did not produce the work |

Each extra agent adds briefing cost, handoff loss and coordination
failures. `agent-orchestration` covers briefs, contracts and merge steps.

## 7. Plan the iteration

- Keep the evaluation set from step 2 and grow it with every failure found.
- Change one thing at a time; re-run the evaluation; keep a ledger of what
  changed and what happened (`agent-harness` has one).
- Expect the first full run to expose new failure types; budget time for
  two or three rounds.
- Decide the stop rule up front: a target score, a deadline, or "good
  enough for the people using it".

## Checklist

- [ ] Task-model fit written down; deterministic parts moved to code
- [ ] Core step tried by hand on 10-20 real items; notes kept
- [ ] Stages defined, each writing files; resumable; error folder
- [ ] Output schemas with validation and a retry rule
- [ ] Cost and time estimated with real token counts and current prices;
      sensitivity checked; spending cap set
- [ ] 1% pilot run compared with the estimate
- [ ] One agent unless a named reason says otherwise
- [ ] Evaluation set and change ledger in place

## References

- `references/pipeline-patterns.md` - stage patterns, file layouts,
  idempotency, failure handling, review queues.

## Related skills

`agent-evaluation`, `agent-orchestration`, `agent-harness`, `context-budgeting`
(fitting inputs into a window), `agent-tool-design` (if the pipeline gives a
model tools).
