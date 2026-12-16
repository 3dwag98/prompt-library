---
name: agent-orchestration
description: Design work for more than one agent, or for one agent running a long time on its own - when several agents are worth their cost and when they are not, the patterns (orchestrator and workers, pipeline, parallel fan-out with a merge, debate or review, hierarchical teams), isolating context per agent, handoff contracts with validated result formats, consensus and conflict between agents, failure modes, and how to write the launch brief for a long autonomous run (goal, definitions, exact success test, outcomes that do not count, verification, stop and return conditions, budget and effort floor, progress state, diversity across parallel workers). Includes a brief linter and a result-contract validator. Use when splitting work across agents or sessions, briefing sub-agents, launching an autonomous run, or when multi-agent output is inconsistent, duplicated or unverifiable.
---

# Agent orchestration

Multiple agents help for one reason: **each gets a clean, focused context**.
They also cost more tokens, add coordination, and multiply the ways to
fail. Use them when the work splits into parts that do not need each
other's details.

## Should this be multi-agent?

| Signal | One agent | Several agents |
|---|---|---|
| Parts need each other's details at every step | yes | |
| Parts are independent (different files, sources, hypotheses) | | yes |
| The context of one agent would exceed its comfortable size | | yes |
| Strong sequential reasoning on one artifact | yes | |
| Breadth: search, survey, many items | | yes |
| Independent verification needed | | a separate reviewer |
| Budget is tight | yes | |

If in doubt, start with one agent plus files for memory; split when
measurements show context pressure or when parts are clearly independent.

## Patterns

* **Orchestrator and workers.** One agent plans and assigns; workers
  execute briefs and return condensed results; the orchestrator merges.
  The default for breadth.
* **Pipeline.** Fixed stages, each its own agent or prompt, each with a
  validated output format. Best for repeatable processing.
* **Fan-out and merge.** The same question to several workers with
  deliberately different approaches; a merge step compares and reconciles.
  Best for hard problems where one approach may fail.
* **Reviewer.** A separate agent with a clean context checks the work
  against the success test. It must not see the author's reasoning, only
  the result and the evidence.
* **Hierarchy.** Orchestrators of orchestrators for very large work; each
  level returns summaries, never transcripts.

The swarm protocol of `kb-orchestrator` (work packets, validated outputs,
merge, waves) is a worked example of orchestrator and workers.

## Isolation and handoffs

* **Brief, not transcript.** A worker gets the goal, the facts it needs
  with sources, constraints, the expected output and pointers to files. It
  does not get the orchestrator's history.
* **Result contract.** Every worker returns the same structure (status,
  summary under a length cap, findings with sources, open questions),
  validated before merge:

  ```bash
  L=<skills>/agent-orchestration/scripts/brief_lint.py
  python3 $L contract contract.json results/*.json
  ```

  `references/handoff-contracts.md` has contract examples.
* **One writer per artifact.** Workers write their own files; only the
  orchestrator writes shared state.
* **Results carry evidence.** A claim without a source is a lead, not a
  finding; the merge treats it as such.

## Consensus and conflict

* Do not average opinions. Compare evidence: a claim backed by a test, a
  file and line, or a reproducible measurement beats an unsupported one.
* When workers disagree and evidence is equal, send the specific question
  to a reviewer, or flag it for a human.
* Watch for agreement by contagion: workers that saw each other's output
  converge without independent evidence. Keep them isolated until the merge.

## Failure modes

| Failure | Fix |
|---|---|
| Duplicate work | Assign distinct slices or approaches explicitly |
| Workers drift from the goal | Goal and success test in every brief; a reviewer checks against it |
| Telephone effect (meaning lost through summaries) | Contracts with quoted evidence; the orchestrator reads sources for key claims |
| Token explosion | Cap result size; summarise at each level; no transcripts upward |
| One worker's error poisons the merge | Validate results; require evidence; reviewer before acceptance |
| Endless coordination | Fixed waves, a budget, and stop conditions in the orchestrator's brief |

## The launch brief for a long autonomous run

A long run fails at its edges: it stops early with a near-miss, it never
stops, or it reports success that does not hold. Write the brief like a
specification:

1. **Goal and why**, in plain words.
2. **Definitions** of every term the goal uses.
3. **Success test**: exact, checkable, stated as a predicate.
4. **Outcomes that do not count**: the near-misses you expect (passing by
   changing the test, partial solutions, results on a subset).
5. **Verification**: how success will be checked, independently.
6. **Stop and return conditions**: success, budget spent, blocked, a
   decision needed from a human.
7. **Budget and effort floor**: maximum time, tokens or attempts, and the
   minimum exploration before giving up.
8. **Progress state**: where to log attempts and decisions, so a restart
   or a reviewer can continue.
9. **Constraints and permissions.**
10. **Deliverable and format.**
11. For parallel workers: **the slice or approach** each one takes, and the
    result contract.

```bash
python3 $L brief launch-brief.md            # add --worker for worker briefs
```

The template is in `references/task-brief-template.md`; how to brief
workers efficiently (including shared prefixes when you control inference)
is in `references/worker-briefing.md`.

## Before launching

* Dry-run the brief on a small version of the task.
* Ask a fresh agent to restate the success test and the stop conditions
  from the brief alone; fix whatever it gets wrong.
* Make sure the verification can actually run.
