# Budget playbook

## From symptom to technique

| Symptom (from `context_budget.py measure` or billing) | First move | Second move |
|---|---|---|
| Observations above half of the context | Mask tool results older than the last few | Offload large outputs to files with summaries |
| A few segments dominate | Trim each to the relevant part (outline, excerpt, query result instead of dump) | Fetch just in time instead of preloading |
| Tool definitions above a tenth | Per-phase tool sets | Merge overlapping tools (`agent-tool-design`) |
| History dominates in long sessions | Structured summary of older turns (`context-compaction`) | Hand off to a fresh session with the summary |
| Low cache reuse | Remove volatile values from the prefix (`prefix-lint`) | Stop rewriting early turns; compact in batches |
| Retrieval large but answers still miss | Better ranking and smaller chunks, not more chunks | Query rewriting; search by identifiers (`context-toolkit search`) |
| Cost high, success fine | Cheaper model for simple steps; shorter instructions | Batch independent items; cache shared prefixes |
| Cost high, success low | Do not cut yet: diagnose first (`context-diagnosis`) | Partition the task into sub-agents |

## Retrieval scoping rules

* Rank, then cap. A fixed top-k per query, and a token cap per call.
* Label each piece with its source; the agent should be able to fetch more
  of it.
* Prefer structure first (a map, an outline, a table of contents), then the
  parts that matter.
* Remove what has been used: once a passage informed a decision, keep the
  decision and the pointer, not the passage.

## Masking rules

* Never mask the latest output of a still-open action.
* Mask to a pointer that tells the agent how to get the content back (the
  call to repeat, or the file path).
* Keep error messages verbatim in the summary even when the output is
  masked; they are anchors (`context-compaction`).
* Mask at compaction points so the cache prefix changes rarely.

## Partitioning rules

* Split by independence: sub-tasks that do not need each other's details.
* Each worker gets a brief and returns a condensed result with sources,
  under a stated length.
* The orchestrator keeps the plan and the results, not the workers'
  transcripts.

## Measuring the effect of a change

1. Fix an evaluation set of tasks (`agent-evaluation`).
2. Record success rate, tokens per finished task, cost and time.
3. Apply one technique.
4. Re-run; keep the change only if success holds within noise and cost or
   time falls.
