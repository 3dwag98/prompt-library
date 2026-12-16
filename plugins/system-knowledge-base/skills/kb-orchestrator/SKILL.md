---
name: kb-orchestrator
description: Build a code-first functional knowledge base of an existing software system for product owners and subject-matter experts, and publish it as one professional, offline HTML document. Use when someone asks to document, reverse-engineer, map or explain an existing (often undocumented) application or estate - many repositories (Python, JVM, JavaScript and more, Airflow DAGs, AWS infrastructure in Terraform), plus optional SOPs, business documents, Confluence/wiki pages and Jira - including its capabilities, business processes, screens, APIs, business rules, data, lifecycles and risks, integrations, cloud wiring, schedules, the context map and upstream/downstream systems. Orchestrates a swarm of analysts (in parallel where the agent supports it, one after another otherwise); every statement is backed by code citations and anything unconfirmed is flagged.
---

# Knowledge-base orchestrator

You coordinate the whole build. You plan, dispatch, check and merge; the
analysis itself is done by sub-agents working from deterministic work
packets. The deliverable is a single HTML file that gives a product owner or
SME functional oversight of the system: what it does, how work flows through
it, the rules it enforces, the data it keeps, which systems feed it and which
it feeds - every statement labelled with how well it is evidenced.

**Code first.** Source code and configuration decide what the system does.
Documents and Jira are claims to be checked against the code. Anything that
cannot be confirmed is labelled and becomes an open question; nothing is
smoothed over.

## Skills in this suite

| Skill | Used for |
|---|---|
| `kb-orchestrator` (this) | Entry point, phase control, swarm dispatch, merge, validation, report |
| `kb-census` | Repository inventory and profiling |
| `kb-code-mining` | Machine scan of code + code-miner swarm (screens, APIs, rules, data, jobs) |
| `kb-integration-mapping` | Cross-repository stitching + integration-tracer swarm (upstream/downstream) |
| `kb-docs-ingestion` | SOPs, business documents, wiki pages and Jira: ingestion + claim reconciliation |
| `kb-functional-synthesis` | Capabilities, features, end-to-end business processes |
| `kb-lifecycle-audit` | Lifecycles (explicit, implicit, distributed, pipelines) and evidence-backed state risks |
| `kb-context-map` | Bounded contexts, relations, data ownership, decisions, per-system engineering guides |
| `kb-verification` | Independent verification and validation gates |
| `kb-html-report` | Narrative writing and the HTML document |
| `kb-topic-analysis` | Ad-hoc topic or section deep-dive: footprint, impact / blast radius, traced walk-throughs, a focused HTML document |
| `context-toolkit` | Code index, ranked maps, search and navigation, change impact, task and repository packs, AGENTS.md, MCP server; used by analysts during the build and by agents afterwards |

Read a skill's `SKILL.md` when you reach its phase. Agent briefs live in each
skill's `references/` folder; packets point agents at them automatically.

## Paths

* `SKILLS` = the parent folder of this skill's base directory (the folder
  that holds `kb-orchestrator`, `kb-census`, ...).
* Toolkit: `python3 $SKILLS/kb-orchestrator/scripts/kbtool.py --workspace $WS <command>`
  (Python 3.8+, standard library only, nothing to install). Below, `kbtool`
  means this full command.
* Context toolkit: `python3 $SKILLS/context-toolkit/scripts/ctx.py --workspace $WS <command>`
  (below, `ctx`). Analysts use it to navigate code; see that skill.
* `WS` = a new workspace directory **outside every repository** (for
  example `~/kb-work/<system-slug>`). All intermediate files and the report go
  there. The analysed repositories are never written to.

## Session start - recall what was learned (every session, every agent)

```bash
kbtool recall               # prints and writes memory/RECALL.md: saved context, lessons, suggestions, journal tail
```

Everything the requester tells you is saved and reused; every mistake becomes
a lesson that later packets receive automatically. Nothing depends on an
agent remembering:

| When | Run |
|---|---|
| The requester gives scope, an instruction, a fact, a decision, a term or a preference | `kbtool remember --kind scope\|instruction\|fact\|decision\|glossary\|preference\|topic\|feedback "..." [--about <ids or systems>]` |
| The requester says the knowledge base is wrong | `kbtool correct "..." --about <id>` - becomes an SME note, a lesson and a high-priority question until code confirms it. Code stays the source of truth. |
| A check, validation or verifier verdict failed | `kbtool learn` (`check` records failed packets as lessons and `validate` runs `learn` itself; run it after verifier verdicts and snapshots) |
| You found a better way of doing something | `kbtool lesson --category <c> --trigger "<when>" --lesson "<do this instead>" [--phase <p>]` |
| Deciding what to do next | `kbtool suggest` (stale topics, failing packets, unconfirmed high-impact items, open questions) |
| Sharing what was learned with another workspace | `memory_dir` in the config points several workspaces at one folder; or `kbtool memory export <file>` / `memory import <file>` |

`kbtool context` and `kbtool lessons` list what is saved. Each packet brief
carries a "Saved context and lessons learned" section chosen for its phase
and content, so sub-agents get them without being told.

## Step 0 - Agree the inputs (checkpoint with the requester)

Collect, in one message if you must ask:

1. Repository locations: paths of the core repositories and of folders that
   hold adjacent / upstream / downstream repositories. If the user gave one
   root folder with many repositories, use it as a `repo_roots` entry.
2. Which repositories are the core system; known upstream/downstream ones.
3. Documents: SOP / BRD / policy / manual folders; Confluence or wiki
   exports; Jira exports. If an Atlassian or document connector is available
   in this session, offer to fetch pages and issues into
   `$WS/docs/fetched/` and `$WS/jira/fetched/` (see
   `references/input-manifest.md`).
4. Name of the system, audience, depth (`quick`, `standard`, `deep`).

5. The analysis branch: `master` unless the requester says otherwise
   (`analysis_branch`; per repository `branch`). Working copies on other
   branches or with local edits are fine: the analysis reads the branch, not
   the working tree.

If the requester already gave enough, do not ask: write the config and state
your assumptions in the progress update. Save what they told you with
`kbtool remember` (the config is recorded automatically). Write `$WS/kb.config.json` from
`templates/kb-config.example.json` (field reference:
`references/input-manifest.md`).

## Step 1 - Deterministic groundwork (no agents)

```bash
kbtool init                 # discovers repositories; resolves each one's analysis branch (master, then main) and
                            # exports it read-only with git archive to snapshots/<repo>/ when the working copy is on
                            # another branch or has local edits (snapshot_mode auto|archive|in_place)
kbtool census               # language/framework/entry-point/contract/deployable profile per repository
kbtool scan                 # parallel code scan -> candidate facts with file:line (scan/facts/*.jsonl)
kbtool index                # code index per repository (symbols, references, calls, imports, ranks) -> ctx/
kbtool stitch               # cross-repository links, channels, external systems, Terraform registry and AWS wiring,
                            # Airflow DAG dependencies, data-store ownership (stitch/links.json, stitch/infra.json)
kbtool ingest-docs          # documents -> normalised text with section ids (docs/index.json)
kbtool ingest-jira          # Jira exports -> jira/issues.json
kbtool git-trace            # Jira keys in commit history -> code areas (git/trace.json)
kbtool insights             # hotspots, module graph and cycles, churn, co-change, test landscape (insights/insights.json),
                            # data dictionary: tables, columns, types, values and every function using each column
                            # (insights/data_model.json), implicit state machines mined from status writes, guards
                            # and query filters (insights/state_machines.json)
kbtool merge                # baseline knowledge base from machine facts
kbtool status
```

`kbtool snapshot` re-resolves the analysis branch later (`--refresh`
re-exports the repositories whose branch moved); `kbtool status` shows the
commit analysed per repository and flags fallbacks (no `master`, used `main`).

Report to the requester: repositories found and their inferred types (backend
service, front end, data pipeline, serverless functions, infrastructure, ...),
LOC, external systems detected, cloud resources and how many were mapped to
code, DAGs and their dependencies, documents and issues ingested, anything
skipped.
**Checkpoint:** if repository roles look wrong (a core service classified as
a library, an upstream system missing), fix `kb.config.json` and re-run
`init`..`merge`. In an unattended run, record the assumption and continue.

## Step 2 - Swarm phases

Run each phase with the loop in `references/swarm-protocol.md`:
`plan` -> waves of `next` + parallel sub-agents -> `check` -> retries ->
`check --finalize` -> `merge`.

| Order | Phase | Skill to read first | Notes |
|---|---|---|---|
| 1 | `census` | kb-census | Repository profiler agents name each system and its purpose. After the merge, run `kbtool stitch` and `kbtool merge` again so the aliases they found resolve more calls. |
| 2 | `code` | kb-code-mining | The bulk of the work. Packets are directory slices, prioritised infra/contracts -> gateway -> front ends -> core services -> batch/db -> libraries. |
| 3 | `integration` | kb-integration-mapping | Confirms every cross-system link; names data exchanged; resolves external systems. |
| 4 | `docs`, `jira` | kb-docs-ingestion | Can run in the same waves. Skip when no documents / Jira were provided. |
| 5 | `capability` | kb-functional-synthesis | Domain analysts build the capability map and propose processes. |
| 6 | `process` | kb-functional-synthesis | One tracer per process, end-to-end across repositories. |
| 7 | `lifecycle` | kb-lifecycle-audit | One auditor per system with state signals: lifecycles, invariants, risk findings (Confirmed / Likely / Fragile). |
| 8 | `context` | kb-context-map | One context mapper for the estate plus one guide writer per system. |
| 9 | `verify` | kb-verification | Independent sceptics re-read citations for high-impact claims, risk findings first. |
| 10 | `narrative` | kb-html-report | Plain-language summary and section introductions. |
| any time | `topic` | kb-topic-analysis | Ad-hoc topics and sections: `kbtool topic --name ...` plans one packet per repository slice. |

Always `merge` after a phase before planning the next one: later planners
read the merged knowledge base.

Give the requester a one-line progress update after each phase (packets
done/failed, entities added, notable findings such as conflicts with
documents).

## Step 3 - Validate, report, hand over

```bash
kbtool validate             # citations exist and match, status rules, dangling links, secrets, read-only check
kbtool report               # -> $WS/report/<system>-knowledge-base.html
```

* If `validate` reports errors, fix them at the source: re-run the packets
  whose entities are named (re-plan, or dispatch a repair agent with the
  error list), merge, validate again. Do not hand over a report with
  citation errors.
* `read-only respected: False` means a repository changed during the build:
  tell the requester which one; the report states the commits analysed.
* Open the report yourself (or screenshot it) to check that it renders.
  It also rebuilds every topic document under `report/topics/`.
* Hand over: the report path, the counts per catalog, the number of
  high-priority open questions with the top five listed, and anything not
  covered (failed packets, unparsed documents, skipped files).

## Modes

| Request | What to run |
|---|---|
| First full build | Session start, steps 0-3. |
| "What does changing X touch?" / "How does X work?" | `kbtool topic --name "X"` (kb-topic-analysis): footprint, impact and a document in minutes from the machine groundwork; topic analysts add verified walk-throughs. |
| "Explain only this part of the monolith / this service" | `kbtool topic --name "<section>" --include "<repo>:<glob>"` - section mode: everything in the globs, its boundary, upstream and downstream. |
| "Go deeper on X" | `scan --repos X`, `plan --phase code --depth deep`, code swarm for X, then integration/process/verify for affected items, merge, validate, report. |
| Code changed since last build | `kbtool snapshot --refresh` (the analysis branch moved?), `ctx changed` lists knowledge that cites changed code. Then `census`, `scan`, `index`, `stitch`, `insights`, and re-plan each swarm phase: unchanged packets keep `done`; run only the pending ones. `kbtool topics` shows which topic documents are stale; `kbtool topic --name ... --refresh` rebuilds one. |
| Agent-ready outputs | After the report: `ctx export --out $WS/export` (Markdown, lookup.json, llms.txt), `ctx agents-md --out $WS/agents` (one AGENTS.md per repository), `ctx memory-bank --out $WS/memory-bank`; offer the MCP server (`context-toolkit/scripts/ctx_mcp.py --workspace $WS`). |
| New documents / Jira only | `ingest-docs` / `ingest-jira`, docs/jira swarms, merge, validate, report. |
| Quick look | `depth: quick`, skip `verify`, narrative only for the executive group. Say clearly in the hand-over that it is a quick pass. |

## Non-negotiable rules (repeat them in every dispatch)

1. **Read-only.** Never edit, format, build, install, run tests or start
   anything in an analysed repository. Use only file reads and the toolkit.
   `git` read commands are fine. Analyse the analysis branch (`master`), as
   exported to `snapshots/`, never a feature branch that happens to be
   checked out.
2. **Evidence.** Every entity and every process step cites code
   (`repo` + `path` + `lines`) or, for document-only statements, the document
   section. Status labels follow `references/evidence-model.md`.
3. **Flag, do not guess.** Unconfirmed items are `INFERRED` (with reasoning),
   `DOC_ONLY`, `CONFLICT` or `UNRESOLVED` and produce open questions.
4. **No secrets, no personal data.** Never copy credentials, tokens, keys,
   connection-string passwords, customer data or people's names / e-mails.
   The toolkit redacts what it extracts; agents must keep it that way.
5. **Describe, do not prescribe.** No recommendations or redesigns in the
   knowledge base.
6. **Context discipline.** The orchestrator never bulk-reads code or agent
   outputs; it works from tool summaries and agents' short replies.
7. **Save and learn.** Save every piece of context the requester gives
   (`remember`, `correct`) the moment it is given; run `learn` after every
   failed check. Start every session with `recall`.

## Files in the workspace

```
kb.config.json        state.json          PROGRESS.md
snapshots/<repo>/     snapshots/manifest.json              (analysis-branch exports, read-only copies)
memory/               (context.jsonl, lessons.jsonl, journal.jsonl, suggestions.json, RECALL.md; or memory_dir)
census/               scan/facts/         scan/context/        stitch/links.json   stitch/infra.json
ctx/<repo>/           insights/insights.json   insights/data_model.json   insights/state_machines.json
docs/index.json       docs/text/          docs/fetched/        jira/issues.json   git/trace.json
packets/<phase>/      raw/<phase>/        kb/kb.json           kb/validation.json
topics/index.json     topics/<slug>/footprint.json|footprint.md|analysis.json
report/<system>-knowledge-base.html        report/topics/<slug>.html
```

## Troubleshooting

| Symptom | Action |
|---|---|
| A repository shows 0 files | Path wrong or everything excluded; check `census/repos/<name>.json` `skipped`. |
| Many calls end as external systems that are actually in scope | Add `aliases` for those repositories in the config (service names, hostnames), re-run `init`..`stitch`. |
| A packet fails three times | Split it: `plan --phase code --target-loc <smaller>`; or read the errors and dispatch a repair agent. |
| Agents report the packet is too big | Lower `--target-loc` / use `--depth deep` for that repository. |
| A document is `needs-agent-read` (scanned PDF, legacy Office) | Assign it to a document analyst who reads it directly, or ask for a text export. |
| Report too large to open comfortably | Use `depth: quick` for adjacent repositories or exclude generated code with `exclude_globs`. |
| A repository has no `master` | It falls back to `branch_fallbacks` (default `main`, then `HEAD`) and is flagged; set `branch` on that repository to be explicit. |
| A topic footprint is far too broad | Add rarer words with `--query`, scope it with `--include`, or give `--seed` names; check `footprint.md` for the reasons each file was included. |
| The same mistake keeps coming back | `kbtool lessons` - is there a lesson for it? If not, add one with `kbtool lesson`; packets planned afterwards carry it. |
