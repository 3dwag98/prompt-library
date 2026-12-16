# Pipeline patterns

## Stage types

| Stage | Job | Typical model | Notes |
|---|---|---|---|
| **Normalise** | Clean, split, deduplicate raw input | None (code) | Deterministic; do it once |
| **Triage** | Keep or drop, route by type | Small | Biggest cost lever: every dropped item skips later stages |
| **Extract** | Pull structured fields | Medium or large | Schema-validated output |
| **Enrich** | Join with reference data | None (code) | Lookups are code, not prompts |
| **Judge** | Score, classify, decide | Medium or large | Ask for evidence with each judgement |
| **Verify** | Check the earlier output against the source | Small or medium | Independent of the producing step |
| **Aggregate** | Combine many items into one view | Code first, model for prose | Do counts and sums in code |
| **Report** | Write the human-facing result | Large | Runs once; quality matters more than cost |

## File layout and naming

- One file per item per stage: `<stage>/<item_id>.json`. Item ids must be
  stable across runs (a hash of the source path or a natural key).
- Write to a temporary name, then rename: a half-written file never looks
  finished.
- Each output records its inputs: `{"id", "stage", "input_hash",
  "config_hash", "model", "result", "tokens", "at"}`. A stage re-processes
  an item when the input or config hash changes and skips it otherwise.
- Keep a manifest per run: counts in, out, errors and skipped per stage,
  the prices used, the config hash, start and end times.

## Idempotency rules

1. A stage reads only from earlier stage folders and writes only to its own.
2. Running a stage twice with the same inputs and config changes nothing.
3. Deleting a stage folder and re-running rebuilds it from earlier ones.
4. No stage edits another stage's output in place.

## Failure handling

| Failure | Handling |
|---|---|
| Rate limit, timeout, server error | Retry with exponential backoff and jitter; cap attempts |
| Output fails schema validation | One retry with the validation error in the prompt; then `_errors/` |
| Input too long | Cut to the relevant part (search, sections) before sending; never silently truncate |
| Refusal or empty answer | Record it as a result type; route to review |
| Repeated identical errors | Stop the stage; a systematic fault wastes money on every item |

Track the error rate per stage. A rising rate after a prompt change is a
regression, even if the successful outputs look better.

## Review queues

Route to a person: low-confidence judgements, items where the verifier
disagreed, refusals, and a random sample of confident items (to catch
confident errors). Record the person's decision next to the model's in the
same file, so the queue doubles as new evaluation data.

## Concurrency and limits

- Concurrency is bounded by the provider's request and token limits, not
  only by your machine. Start low, measure, then raise.
- Put expensive stages behind a budget counter that stops the run when it
  reaches the cap.
- Keep shared instructions at the start of every prompt and unchanged
  between items, so prompt caching applies; put the item last (see
  `context-budgeting`).

## When to use an agent instead of a fixed pipeline

Use a fixed pipeline when the steps are known in advance. Use an agent when
the next step depends on what was just found (investigation, debugging,
open-ended research). Hybrids are common: a fixed pipeline that calls an
agent for the hard items only.

## Estimating from a pilot

After the 1% pilot, update the spec with measured averages:

- input and output tokens per call, per stage
- real pass rates of the filters
- retry and error rates
- cache hit rates
- latency per call at the concurrency you used

Then re-run `pipeline_cost.py estimate` and `sensitivity`. If the
estimate moved by more than 25%, find out why before scaling up.
