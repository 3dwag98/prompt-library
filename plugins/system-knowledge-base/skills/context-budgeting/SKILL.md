---
name: context-budgeting
description: Spend a context window well - measure where tokens go, set a budget per part of the context (instructions, tools, memory, retrieval, history, observations, working space, output reserve), and apply the techniques that cut tokens without losing quality - observation masking, just-in-time retrieval, per-phase tool loading, deduplication, cache-friendly prefix ordering, partitioning into sub-agents, and scoped retrieval. Includes scripts to measure a context dump, plan a budget, mask old tool outputs, measure prefix-cache reuse between calls and find values that defeat caching. Use when an agent is expensive or slow, its window fills up, cache hit rates are low, or you are designing the context layout of a new agent.
---

# Context budgeting

Tokens cost money, latency and accuracy. The goal is the fewest tokens per
**finished task** at the same success rate, which is not the same as the
fewest tokens per call: a context cut so hard that the agent has to re-read
files or retry has saved nothing.

## 1. Measure

```bash
S=<skills>/context-budgeting/scripts
python3 $S/context_budget.py measure dump.json --keep-last 3
```

Shows tokens by part (system, tools, memory, retrieval, history,
observations), the largest segments, and what masking older tool results,
removing near-duplicates, or loading fewer tools would save. In most agent
sessions observations dominate; that is where to start.

## 2. Plan

```bash
python3 $S/context_budget.py plan --window 200000 --profile coding    # also research, support, pipeline
```

A starting allocation per part, an output reserve, and working space. Treat
it as a hypothesis: measure the size at which your model's quality drops on
your tasks (`context-compaction` profile) and set the compaction trigger
below it.

## 3. Techniques, cheapest first

| Technique | What it does | Saves | Watch out |
|---|---|---|---|
| **Observation masking** | Older tool outputs become one-line pointers once acted on | Usually the most | Mask in batches at compaction points, not every turn, or you break the cache prefix each call |
| **Offload large outputs** | Write big results to a file; keep a summary and the path | Large | The agent needs a tool to read the file back |
| **Just-in-time retrieval** | Keep ids and paths; fetch content when needed | Large | Extra calls; give a good index (map, search) so fetches are precise |
| **Per-phase tools** | Load only the tools of the current phase | Tool definitions can be thousands of tokens | Switching tool sets changes the prefix; switch at phase boundaries |
| **Deduplicate** | Keep one copy of each document, file or record | Varies | Keep the newest |
| **Scoped retrieval** | Ranked, capped, trimmed to the relevant part, with source labels | Large | Measure recall: did the needed piece still make it in? |
| **Structured summaries** | Old history becomes a summary with fixed sections | Large on long sessions | See `context-compaction` for what must survive |
| **Partition** | Independent sub-tasks run in sub-agents with clean contexts; only their condensed results return | Large, and better focus | Coordination cost; see `agent-orchestration` |
| **Shorter instructions** | Cut repetition and examples that do not change behaviour | Small but paid on every call | Re-run your evaluation set after every cut |

`references/budget-playbook.md` has a decision table from symptom to
technique and the expected effect.

## 4. Mask

```bash
python3 $S/context_budget.py mask conversation.json --keep-last 3 --out masked.json
```

Replaces all but the last three tool results (above `--min-tokens`) with a
pointer that says what was there and how to get it back. Works on JSON
conversations with tool-result blocks or tool-role messages.

## 5. Keep the cache warm

Providers that cache prompt prefixes charge less and answer faster when
the start of the request is byte-identical to a previous one.

* Order: instructions, tools, long-lived memory, then everything that
  changes. Append; do not rewrite earlier turns except at planned
  compaction points.
* No timestamps, request ids, counters or random ordering in the prefix.
  Put the date in the request if the task needs it.
* Serialise deterministically (stable key order, stable tool order).

```bash
python3 $S/context_budget.py cache call-1.json call-2.json    # share of call 2 that reuses call 1's prefix
python3 $S/context_budget.py prefix-lint call-1.json          # dates, uuids, counters in the stable prefix
```

## 6. Sharing context with workers

When an orchestrator hands work to a worker, send a brief, not a transcript:
the goal, the relevant facts with sources, constraints, the expected
output, and pointers to files (`agent-orchestration` brief template). Where
you run your own inference stack and the orchestrator and workers share a
model, cached state for a shared prefix can be reused instead of re-reading
it; plan the shared prefix (instructions, the common documents) so every
worker's request starts with it.

## Targets that usually hold

* Observations under half of the context at any time.
* Tool definitions under a tenth.
* The comfortable working size measured, not assumed; compaction triggered
  below it.
* Cache reuse on agent loops: most of each call's input should be a cached
  prefix. If it is not, something volatile sits too early.
