---
name: agent-memory
description: Give agents memory that outlives the context window - what to remember (facts, preferences, decisions, episodes), where (working context, files, a fact store, a knowledge graph or vector index), how to keep it true over time (sources, confidence, validity dates, supersession instead of overwrite, consolidation, forgetting), how to retrieve it (by key, by time, by search) and how to use the filesystem as context (scratchpads, plans, offloaded tool outputs, handoff files between agents, just-in-time discovery). Covers modelling an agent's beliefs, desires and intentions when reasoning must be explainable. Includes a file-backed, time-aware fact store with search, export to a memory file and output offloading. Use when an agent must remember across sessions, keep notes during long work, share state with other agents, or when memory has become stale or contradictory.
---

# Agent memory

The context window is working memory: fast, small, wiped at the end. Real
work needs more: what was decided yesterday, what this user prefers, what
the last run found. This skill designs that memory and keeps it true.

## Layers

| Layer | Lives in | Holds | Lifetime |
|---|---|---|---|
| Working | The context | The current step's material | One call |
| Session notes | Files in a work folder | Plan, progress, findings, offloaded outputs | One task |
| Long-term facts | A fact store (`scripts/memory_store.py`) or database | Facts, preferences, decisions, with sources and dates | Until superseded |
| Episodes | Logs and summaries | What happened in past sessions and how it ended | Archive; summarised |
| Knowledge | Documents, code, a knowledge base | The domain itself | Maintained separately |

Start with files and a fact store; add a vector index or a graph only when
search by key and words is measurably not enough.

## Rules that keep memory true

1. **Source and date everything.** A fact without a source cannot be
   checked; a fact without a date cannot be aged.
2. **Supersede, do not overwrite.** A new value closes the old one. The
   store then answers both "what is true now" and "what was true then".
3. **Verify before remembering.** Only tool-checked or user-stated facts go
   into long-term memory; guesses stay in session notes, marked as guesses.
4. **Remember decisions with reasons.** "Kept the limit in code because the
   user said only touch app/main.py" survives; "kept the limit in code" gets
   reversed by the next agent.
5. **Consolidate on a schedule.** Merge duplicates, archive closed facts,
   review low-confidence facts, surface conflicts.
6. **Forget deliberately.** Close facts that are wrong; erase personal data
   on request. Never store credentials (the store refuses values that look
   like secrets).
7. **Load selectively.** Put only the memory relevant to the task into the
   context, as a compact memory file, after instructions and before
   retrieved material.

## The fact store

```bash
M="python3 <skills>/agent-memory/scripts/memory_store.py --store <folder outside any repository>"
$M add --subject payment-service --predicate "refund approval limit" --value 1000 --source "app/main.py:5"
$M get --subject payment-service                          # current facts
$M get --subject payment-service --as-of 2026-06-01       # what was true then
$M get --subject payment-service --history                # every value with its interval
$M search "refund limit"                                  # word search over current facts
$M export --out memory.md --subject payment-service       # compact memory file for a context
$M consolidate --archive-after-days 180                   # archive old closed facts, merge duplicates, list conflicts
$M forget --id <id> --reason "wrong" [--purge]            # close, or erase personal data
```

Kinds: `fact`, `preference`, `decision`, `episode`, and `belief`,
`desire`, `intention` for agents that model mental states (below).

## The filesystem as context

Files are the cheapest memory an agent has. Patterns that work:

* **Scratchpad and plan.** `plan.md` with the goal, the steps and their
  status, updated as work proceeds. Re-read it at the start of every phase
  and after every compaction.
* **Offloaded outputs.** Large tool outputs go to a file; the context keeps
  a pointer, the size, the first lines and any error lines:
  `memory_store.py offload test-output.txt --dir work/out --label pytest`.
* **Handoff files.** Sub-agents write results to agreed paths in agreed
  formats; the orchestrator reads summaries, not transcripts
  (`agent-orchestration`).
* **Just-in-time discovery.** Instead of preloading, give the agent ways
  to find things: directory listings, search, a repository map
  (`context-toolkit`). It reads what it needs when it needs it.
* **Logs as memory.** Terminal and run logs are kept on disk; the agent
  searches them instead of carrying them.
* **Learned notes.** After a task, the agent appends what it learned
  (commands that work, traps in this codebase) to a notes file that future
  sessions load. Review these notes: they are instructions that agents wrote
  for themselves (`instruction-security`).

`references/filesystem-patterns.md` gives folder layouts, naming and
cleanup rules.

## Modelling beliefs, desires and intentions

When an agent's reasoning must be explainable (why did it act?), keep its
mental state explicit: **beliefs** (what it holds true, with evidence),
**desires** (goals it could pursue), **intentions** (goals it committed to,
with a plan). Each intention cites the beliefs that justify it; when a
belief is superseded, the intentions resting on it are re-examined.
`references/mental-state-modeling.md` shows the structure, the update rules
and when this is worth the cost.

## Choosing an architecture

| Need | Use |
|---|---|
| Notes during one long task | Files in a work folder |
| Facts and preferences across sessions, lookup by subject | The fact store |
| "What did we know on date X?" | The fact store's validity intervals |
| Fuzzy recall over many notes | Word search first; add embeddings if recall is measurably poor |
| Relationships (who owns what, what depends on what) | Subject-predicate facts are already a graph; query by subject |
| Shared memory between agents | A fact store or files with one writer per key, others read |

## Failure modes

* **Stale memory**: facts never closed. Fix: supersession and consolidation.
* **Contradictory memory**: two current values. Fix: one writer per key;
  `consolidate` lists conflicts.
* **Memory poisoning**: a wrong fact remembered and reloaded every session.
  Fix: verify before remembering; close wrong facts with a reason.
* **Over-loading**: the whole memory pasted into every context. Fix: export
  by subject or task.
