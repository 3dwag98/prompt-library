---
name: context-diagnosis
description: Diagnose and fix context failures in agents and long sessions - instructions lost in the middle of a long context, poisoning by an earlier mistake or bad tool output, distraction by plausible but irrelevant material, confusion from mixed tasks or too many tools, clashes between instructions or facts, stale observations, and action loops. Includes a linter that finds these symptoms in a context dump, and a protocol to confirm a cause by ablation and to recover. Use when an agent's quality drops as a session grows, it ignores rules it followed earlier, repeats failing actions, acts on outdated information or asserts things that are not true.
---

# Context diagnosis

When an agent gets worse as a session goes on, the model has rarely
changed: the context has. This skill names the failure, proves it, and
fixes it.

## The failures

| Failure | What you see | Typical cause |
|---|---|---|
| **Buried instruction** | A rule followed early is ignored later | The rule sits in the middle of a long context; recent material outweighs it |
| **Poisoning** | The agent builds on something false and defends it | A hallucinated name, a misread output or injected text entered the context and is now treated as fact |
| **Distraction** | Answers drift to the wrong file, customer or topic | Large, plausible, irrelevant material (old search results, unrelated files) |
| **Confusion** | It applies the right method to the wrong sub-task, or calls the wrong tool | Several tasks or too many similar tools share one context |
| **Clash** | Behaviour flips between two rules or values | Two sources disagree (system vs user, old vs new config, two documents) |
| **Staleness** | It edits code that no longer exists, quotes old values | Older observations of the same file or record kept beside newer ones |
| **Loop** | The same call, the same error, again and again | Every failed attempt is kept verbatim and pulls the next attempt back |
| **Overload** | General decline: slower, vaguer, more mistakes | The context is past the size where this model works well for this task |

`references/failure-patterns.md` gives signs, confirmation tests and fixes
for each, including recovery from poisoning.

## Protocol

1. **Capture the exact context** of a bad step (the request the agent
   sent), not a description of it. Save it as JSON or text.
2. **Lint it:**

   ```bash
   python3 <skills>/context-diagnosis/scripts/context_lint.py dump.json \
       --task "what the agent was asked to do" --window 200000
   ```

   It reports size against the window, buried instructions, near-duplicate
   segments, stale observations of the same file or URL, opposite
   directives and settings with two values, repeated calls and errors,
   names the assistant asserted that no tool result or document contains,
   large low-relevance segments, and too many or overlapping tools. Each
   finding names its segments and a fix. `--json` for machines,
   `--fail-on high` for a CI gate.
3. **Confirm by ablation.** Remove or fix the suspected segment and replay
   the same step (same model, same settings, several samples). The cause is
   confirmed when the failure disappears and returns when you put the
   segment back. Without this step you have a hypothesis, not a diagnosis.
4. **Fix the system, not the instance.** A buried rule needs a placement
   rule in the harness (restate constraints before the request); a stale
   copy needs masking of superseded observations; a loop needs a retry
   limit and a failure note; a clash needs a precedence rule.
5. **Add a regression case** to the evaluation set (`agent-evaluation`):
   the context that failed and the behaviour you expect.

## Fixes by failure

* **Buried** - move rules to the start; restate the binding ones just
  before the request; shorten everything between.
* **Poisoning** - do not argue with it in a new turn. Remove the false
  statement (and what was built on it), or restart from the last clean
  checkpoint with a summary that states the correct fact and marks the
  wrong one as wrong. Verify facts with tools before they are written to
  memory.
* **Distraction** - retrieve less and rank better; cap retrieved material;
  drop results once used.
* **Confusion** - one task per context; sub-agents for independent tasks;
  load only the tools of the current phase.
* **Clash** - pick the winner, delete the loser, or state precedence
  ("project rules override general guidance; the latest user message
  overrides both").
* **Staleness** - keep only the latest observation of each file or
  record; mask older ones to a pointer.
* **Loop** - stop after N identical failures; write a short note of what
  was tried and why it failed; change approach or ask.
* **Overload** - compact (`context-compaction`), offload to files
  (`agent-memory`), split into sub-agents (`agent-orchestration`).

## Prevention in the harness

* Log every request sent to the model; you cannot diagnose what you did not
  keep.
* Run the linter on sampled real contexts every day, not only on failures.
* Put a size threshold and a compaction trigger in the harness, measured
  for your model (`context-compaction` profile).
* Verify before remembering: tool-checked facts only into long-term memory.
* Treat repeated identical tool calls as a signal to stop and re-plan.

## Limits of the linter

It is a heuristic reader. It finds symptoms that leave textual traces; it
cannot see attention, and it will miss contradictions phrased very
differently. A clean lint is not a clean bill of health; ablation is the
proof.
