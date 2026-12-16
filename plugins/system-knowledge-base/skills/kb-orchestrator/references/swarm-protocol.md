# Swarm protocol

The orchestrator (the main session) never reads large amounts of code itself.
It plans deterministic work packets with the toolkit, dispatches them to
analysts in waves, checks every output mechanically, retries failures, and
merges. Analysts read code, write one JSON file each, and reply with a few
lines. This keeps the orchestrator's context small while the swarm covers
estates of any size.

The protocol is agent-neutral. A packet is a self-contained Markdown file;
anything that can read files, run `python3` and write one JSON file can
execute it.

| Execution mode | When | How |
|---|---|---|
| Parallel sub-agents | The agent can start sub-agents (a task / agent / delegate tool) | One sub-agent per packet, a wave started in one message. |
| Parallel sessions | Several agent sessions or terminals can share the workspace | Each session runs `next --n 1`, executes its packet, runs `check-output`; the orchestrator runs `check`. Packets are claimed atomically in `state.json`. |
| Sequential | No sub-agents | The orchestrator executes packets itself one at a time with `next --n 1`, and keeps only each packet's short reply in context (write the output, then drop the code you read). Slower, same result. |

## Roles

| Role | Phase | Brief | Unit of work |
|---|---|---|---|
| Repository profiler | `census` | `kb-census/references/repo-profiler-brief.md` | one repository |
| Code miner | `code` | `kb-code-mining/references/code-miner-brief.md` | a directory slice of ~6k-40k LOC |
| Integration tracer | `integration` | `kb-integration-mapping/references/integration-tracer-brief.md` | a system pair, external system or channel group |
| Document analyst | `docs` | `kb-docs-ingestion/references/doc-analyst-brief.md` | a batch of document sections |
| Jira analyst | `jira` | `kb-docs-ingestion/references/jira-analyst-brief.md` | a batch of issues grouped by epic |
| Domain analyst | `capability` | `kb-functional-synthesis/references/domain-analyst-brief.md` | one system |
| Process tracer | `process` | `kb-functional-synthesis/references/process-tracer-brief.md` | one business process |
| Lifecycle auditor | `lifecycle` | `kb-lifecycle-audit/references/lifecycle-auditor-brief.md` | one system with state signals |
| Context mapper | `context` | `kb-context-map/references/context-mapper-brief.md` | the estate |
| Guide writer | `context` | `kb-context-map/references/system-guide-brief.md` | one system |
| Verifier | `verify` | `kb-verification/references/verifier-brief.md` | a batch of high-impact claims |
| Narrative writer | `narrative` | `kb-html-report/references/narrative-writer-brief.md` | a group of report sections |

## The loop (run it for every swarm phase)

```bash
T="python3 <skills>/kb-orchestrator/scripts/kbtool.py --workspace <ws>"
$T plan --phase code                 # writes packets/<phase>/*.md and registers them in state.json
$T next --phase code --n 8           # claims up to 8 pending packets, prints their brief paths
```

For each claimed packet, start one sub-agent **in the same message** so they
run in parallel (use the agent's sub-agent or task tool with a general-purpose
agent type). The prompt is short and identical in shape:

```
You are a <role> in a knowledge-base build. Read the work packet at
<packet .md path> and execute it exactly, following the brief it names.
Analysed repositories are read-only. Write only the output file named in
the packet, validate it with the check-output command given there, and
reply in at most 12 lines.
```

After the wave returns:

```bash
$T check --phase code                # validates outputs, marks packets done/failed, prints a table
$T next --phase code --n 8           # next wave (failed packets are re-offered until 3 attempts)
...
$T check --phase code --finalize     # when nothing is pending: packets still without output become failed
$T merge                              # fold outputs into kb/kb.json (idempotent; run after every phase)
$T status                             # progress table, also written to <ws>/PROGRESS.md
```

Wave size: 6 to 10 agents. Larger waves are fine on large estates if the
environment allows; never more than 16 at once.

## Retry and repair

* `check` prints the validation errors of each failed packet. On a retry, add
  one line to the agent prompt: `Your previous output failed validation:
  <first 5 errors>. Fix only these and rewrite the file.`
* After 3 failed attempts a packet stays failed; the merge records a
  coverage-gap question so the gap is visible in the report.
* If an agent returns without writing its file, `check --finalize` marks it
  failed; re-run `next` to retry it.
* A partially valid file is merged (valid entities are kept) and listed under
  `meta.merge.invalid_outputs`.

## Phase order and dependencies

```
init -> census (+ profiler swarm) -> scan -> index -> stitch -> ingest-docs -> ingest-jira -> git-trace -> insights
     -> code swarm -> merge
     -> integration swarm -> merge
     -> docs swarm + jira swarm (can run together) -> merge
     -> capability swarm -> merge          (domain analysts also propose processes)
     -> process swarm -> merge             (planner reads processes from the merged KB)
     -> lifecycle swarm -> merge           (planner reads state machines and state signals)
     -> context swarm -> merge             (context map + one engineering guide per system)
     -> verify swarm -> merge
     -> validate -> narrative swarm -> merge -> report
```

Phases that only read the merged KB (`capability`, `process`, `lifecycle`,
`context`, `verify`, `narrative`) must be planned after the preceding merge.

## What the orchestrator keeps in its own context

Only: the config, phase status tables, counts, the agents' short replies,
validation summaries and the open questions that need the requester. Never
read raw facts, packet outputs or source files in bulk in the main session;
use `kbtool.py kb --id`, `search` and `facts --limit` for spot checks, and
the context toolkit (`ctx.py ... outline`, `map`, `ask entity`) for code
questions.

## Incremental runs

* **Refresh after code changes**: `ctx.py --workspace <ws> changed` shows the
  knowledge that cites changed code. `init` again (new commits are recorded),
  then `census`, `scan`, `index`, `stitch`, `insights`; re-plan phases. Packets whose inputs did
  not change keep their `done` status (fingerprints), so only changed slices
  are re-analysed.
* **Deep dive**: plan with `--depth deep` (or `--target-loc 4000`) and run
  only the code swarm for the repositories in question (`scan --repos a,b`
  then `plan --phase code`).
* **Add documents or Jira later**: re-run `ingest-docs` / `ingest-jira`, plan
  and run the docs / jira swarms, then merge, validate and report.
