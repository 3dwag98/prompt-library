---
name: context-engineering
description: Entry point for context engineering - deciding what an agent or model sees, in what order, at what size, and what it keeps outside the window. Explains the parts of a context (instructions, tool definitions, memory, retrieved material, history, observations, the request), why more context often makes answers worse, and the working principles; routes to the specialised skills for diagnosing failures, budgeting, compaction, memory, multi-agent orchestration, tool design, evaluation, harnesses, instruction security, project planning and code context. Use when designing or reviewing an agent, a prompt pipeline or a long-running session, when quality drops as a session grows, or when someone asks how to give a model the right context.
---

# Context engineering

A model answers from what is in front of it. Context engineering is the work
of choosing that: which facts, instructions, tools, examples and history go
into the window for this step, in which order and at which length, and what
lives outside it (files, memory, other agents) until it is needed.

The rule that drives everything else: **a context is a budget of attention,
not a container.** Every token competes with every other token. Adding
material that is true but not needed for the next step usually makes the
next step worse, not better.

## The parts of a context

| Part | What it is for | Typical failure |
|---|---|---|
| Instructions (system, developer, project rules) | Role, goals, rules, output contract | Vague goals, rules contradicting each other, rules that silently changed |
| Tool definitions | What the agent can do and when | Too many, overlapping, descriptions that do not say when to use them |
| Memory and notes | Facts and decisions carried between steps or sessions | Stale facts with no date, no source, never pruned |
| Retrieved material | Code, documents, records for this question | Too much, unranked, duplicated, irrelevant but plausible |
| History | What was asked and said | Kept verbatim long after it stopped mattering |
| Observations | Tool outputs | Huge outputs kept for ever; old copies of files beside new ones |
| The request | What to do now | Buried under everything else |

`references/context-anatomy.md` covers each part: how to write it, where to
put it, how big it should be, and how to test it.

## How models use what they are given

* **Position matters.** Material at the start and at the end of a long
  context is used more reliably than material in the middle. Put stable
  instructions first, the current request and its binding constraints last.
* **Length has a cost before the limit.** Accuracy and instruction-following
  drop as context grows, long before the advertised window is full. Treat a
  comfortable working size as a fraction of the window and measure it for
  your model and task.
* **Plausible noise hurts more than obvious noise.** A wrong but relevant-
  looking file, an outdated copy of a config, or a confident earlier mistake
  is more damaging than unrelated text.
* **Contradictions are resolved unpredictably.** If two sources disagree,
  the model may follow either. Remove the loser or state which source wins.
* **The model cannot see what you did not include, and cannot forget what
  you did.** A wrong statement stays influential until it is removed.

## Working principles

1. **Start from the next step.** Ask what the model must know to take the
   next action well, and assemble that. Everything else is a pointer.
2. **Load just in time.** Keep paths, ids and short summaries in context;
   fetch the full text when it is needed (files, search, the code index of
   `context-toolkit`).
3. **Stable first, volatile last.** System text, tool definitions and
   long-lived notes at the top, unchanged between calls (this is also what
   makes prompt caching work); new observations and the request at the end.
4. **One source of truth per fact.** Replace, do not append, when a fact
   changes. Date and source every remembered fact.
5. **Isolate independent work.** A sub-agent with a clean context and a
   precise brief beats one agent carrying every thread.
6. **Write it down outside the window.** Plans, decisions, findings and
   large outputs go to files or memory; the context holds the pointer.
7. **Measure per finished task.** Tokens, cost and time per completed task,
   and the success rate, are the numbers that matter; not tokens per call.
8. **Treat instructions as code.** Version them, review changes, test them
   against fixed cases, and audit what your agents load automatically.

## Which skill for which problem

| Situation | Skill |
|---|---|
| Quality drops as the session grows; the agent ignores rules, repeats itself, acts on old information | `context-diagnosis` |
| Too many tokens, high cost, slow calls, low cache reuse, window filling up | `context-budgeting` |
| A session must continue past the window, or be handed to another agent or person | `context-compaction` |
| Facts must persist across sessions; scratchpads, plans and outputs on disk | `agent-memory` |
| Several agents, sub-agents or a long autonomous run; writing the launch brief | `agent-orchestration` |
| Agents pick the wrong tool or misuse it; designing an MCP server | `agent-tool-design` |
| Knowing whether a change made things better; LLM-as-judge | `agent-evaluation` |
| Autonomous loops, research or optimisation harnesses, self-improving agents, hosted agents | `agent-harness` |
| What agents load automatically (AGENTS.md, rules, skills, MCP, hooks) and whether it was tampered with | `instruction-security` |
| Whether and how to build an LLM feature or pipeline; cost and scale | `llm-project-planning` |
| Code context for a task in a large codebase | `context-toolkit` |
| Functional knowledge of a whole system estate | `kb-orchestrator` |

## Shared tooling

The scripts of `context-diagnosis`, `context-budgeting` and
`context-compaction` read a **context dump** through
`scripts/ctxio.py`: a JSON message list (or an object with `system`, `tools`,
`messages`), JSONL, or Markdown / plain text split at headings or at
`User:` / `Assistant:` / `Tool:` markers. Token counts are estimates close to
current subword tokenizers; use them to compare, not to bill. Python 3.8+,
standard library only.

To get a dump: most agent frameworks can log the request they send; save it
as JSON. For a chat transcript, paste it as text with role markers.

## A quick review of any context

1. Measure it: `python3 <skills>/context-budgeting/scripts/context_budget.py measure dump.json`.
2. Lint it: `python3 <skills>/context-diagnosis/scripts/context_lint.py dump.json --task "<what it should do>"`.
3. Read the first and last screens yourself. Is the goal stated? Is the
   request last? Would a new colleague know what to do from this alone?
4. Remove one thing and re-run. If nothing changes, it was not needed.
