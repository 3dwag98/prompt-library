---
name: context-compaction
description: Compact a long agent session or hand it over without losing the thread - when to compact, what must survive (goal, state, decisions with reasons, artifacts, exact errors, rules in force, open questions, next steps), structured and incrementally updated summaries, checking a summary against the original, probe questions that test an agent after compaction, deciding whether the harness or the model should control compaction for a given model and budget (with a profiling protocol), and safe designs where the model edits its own context. Includes a kit that extracts must-keep anchors, scores summaries, generates and grades probes, and compares compaction policies across budgets. Use when a session nears its window, work moves between sessions, agents or people, or compaction is losing information.
---

# Context compaction

Compaction replaces part of the context with something shorter. Done well,
the agent continues as if nothing happened. Done badly, it forgets the file
it was editing, the rule it was given, or the reason a decision was made,
and spends more tokens recovering than compaction saved.

## When to compact

* **At a threshold below the comfortable size** for the model and task,
  not at the window limit. Measure it (profile below).
* **At natural boundaries**: a sub-task finished, tests green, a phase
  done. A summary written at a boundary is cleaner than one written
  mid-thought.
* **Before a handoff** to another session, agent or person.
* **Not** in the middle of an edit, a multi-step tool sequence, or while
  an error is being worked on (finish or park it first).

## What must survive

The **anchors**: file paths and URLs touched; identifiers; current values
of settings; exact error messages (verbatim); decisions and their reasons
(including options rejected); rules and constraints still in force
(verbatim); open questions; next steps. Narrative, pleasantries, superseded
attempts and full tool outputs can go.

```bash
K=<skills>/context-compaction/scripts/compaction_kit.py
python3 $K anchors session.json           # what a summary of this session must keep
```

## Write a structured summary

Use fixed sections so nothing is forgotten by omission:

```bash
python3 $K template --kind coding         # also research, support, pipeline
```

Goal, Current state, Decisions, Artifacts, Evidence and errors,
Constraints, Open questions, Next steps. `references/handoff-template.md`
has a filled example and the rules for each section.

**Update incrementally.** Keep the summary as a living document: at each
compaction, merge the turns since the last summary into it (update state,
append decisions, replace values, close answered questions) instead of
re-summarising everything from scratch. Re-summarising summaries drifts;
anchored updates do not.

**Keep the artifact trail outside the summary.** The list of files changed
belongs in a file or comes from version control (`git status`, `git
diff --stat`); the summary names the source of truth.

## Check the summary

```bash
python3 $K check session.json summary.md --min-score 0.8
```

Reports the share of anchors kept (paths, identifiers, values, errors,
decisions, open items, constraints), which sections are present, the
compression ratio, and lists what is missing. Ratios are not the goal: a
30x summary that dropped the failing test name is worse than a 10x one that
kept it.

## Test the compacted agent

A summary can read well and still fail the agent. Ask it:

```bash
python3 $K probes session.json --out probes.jsonl        # questions with expected answers
# run the compacted agent on each question, write {"id", "answer"} lines to answers.jsonl
python3 $K grade probes.jsonl answers.jsonl              # score by category: artifact, recall, decision, constraint, continuation
```

Categories that score low tell you which section of the summary to fix.

## Who controls compaction: harness or model?

Two policies: the **harness** compacts on a rule (a token threshold, a phase
boundary), or the **model** is given a tool to compact (or edit) its own
context and decides when. Which one works better depends on the model and
on how tight the budget is; some models compact too early and too often
when they are told about their budget, others wait too long. Decide by
measurement, per model:

```bash
python3 $K profile runs.jsonl     # one row per run: policy, budget, success, tokens, compactions, first_compaction_at, probe_score, cost
```

It tabulates success, tokens, compaction count, premature compactions and
probe scores per policy and budget, and recommends a control per budget
with a confidence note. The protocol (task set, budget sweep, instructions
to vary, how many runs) is in `references/compaction-control.md`.

## When the model edits its own context

Giving the model read-write access to its own context (as an editable file
or through edit tools) can beat any fixed policy, but only inside a harness
that keeps the invariants: a pinned prefix it cannot change (instructions,
rules), an edit gate that rejects edits breaking the format or removing
pinned content, a receipt for every edit, a visible budget readout, and a
rollback. Design and measurement are in
`references/self-edited-context.md`.

## Anti-patterns

* Summarising at the hard limit, under pressure, mid-task.
* Free-form summaries ("we made good progress on the refactor").
* Dropping error text because it is ugly.
* Paraphrasing user rules (paraphrase changes meaning; quote them).
* Never testing a summary against the agent that will use it.
