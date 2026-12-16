# System knowledge base and context engineering toolkit

Skills and a standard-library Python toolkit that turn an existing software
estate into **knowledge people and coding agents can use**:

1. a **code-first functional knowledge base**, published as one professional,
   offline HTML document for product owners and subject-matter experts; and
2. a **context engineering toolkit** that gives any agent (or engineer)
   exactly the code context a task needs: ranked repository maps, outlines,
   search and navigation, change impact, task packs, repository packs for
   long-context models, AGENTS.md files and an MCP server; and
3. **context engineering and agent skills** for building and running agents
   well: diagnosing and budgeting context windows, compaction and handoffs,
   memory, multi-agent briefs and contracts, tool design, evaluation,
   improvement loops and harnesses, instruction-surface security, and
   project planning with cost estimates. Each ships a small stdlib script.

The estate can be large: many repositories (front ends, gateways, services,
Python services and scripts, Airflow DAGs, Lambda and Glue jobs, batch jobs,
libraries, Terraform for AWS), plus SOPs, business documents, Confluence or
wiki pages and Jira. Little or no documentation is assumed. Code is read
first; documents and Jira are claims checked against the code; every
statement carries an evidence label, and anything unconfirmed is flagged and
becomes an open question.

## What you get

A single HTML file (no external resources, prints cleanly, light and dark
themes, Business / Functional / Technical depth switch) with:

* **Summary**: executive summary, key figures and findings, the system
  landscape, and the **context map** (bounded contexts, who depends on whom,
  data ownership with shared writes flagged).
* **Architecture**: the whole estate by layer (people, front ends, gateway,
  services, messaging, batch and pipelines, data stores, external parties)
  and one diagram per application showing who uses it, its entry points,
  its modules and what it depends on.
* **Functional drill-down**: system -> capability / screen / API / consumer /
  schedule -> the chain of functions it runs, each with its code, the table
  columns it reads, writes or filters, what it rejects, the states it sets
  and the calls and messages it sends, followed into the next repository.
* **Topic documents**: for any ad-hoc topic ("order cancellation") or any
  section of a large system (`billing-core:src/invoicing/**`), a focused
  document from architecture down to code lines and columns, with the
  topic's footprint and blast radius: callers, callees, other code on the
  same data, schedules, external parties.
* **Functional view**: capabilities, end-to-end business processes with
  sequence diagrams across systems, screens, roles, business rules, the data
  model, a **data dictionary** (every table and column with type, values,
  references and every function that reads, writes or filters it, across
  repositories), and **lifecycles & risks** (state diagrams including the
  implicit state machines mined from code - status writes, the checks made
  on the current state, query filters - with invariants, gaps such as
  states declared but never set, and risk findings labelled Confirmed,
  Likely or Fragile with the failing sequence, a fix, a regression test and
  a production check).
* **Technical view**: integrations, the API catalog, **schedules, pipelines &
  outputs** (24-hour timeline, Airflow DAG dependencies, task graphs),
  **cloud infrastructure** (event wiring from Terraform and which code runs
  on which resource), configuration, and the **engineering guide** (hotspots,
  start-here files, module graph, tests, conventions, runbooks, decisions).
* **Traceability and reference**: document claims marked corroborated,
  conflicting or documented only; Jira mapped to capabilities and code;
  glossary; open questions; repositories, analysis branch and commits
  analysed; **saved context & lessons** (what was learned, and what to look at next); method.

Every item opens a panel with its evidence: repository, file and line range
with a redacted excerpt, or the document section with a quote.

## Skills

| Skill | Role |
|---|---|
| `kb-orchestrator` | Entry point for a knowledge-base build: inputs, deterministic toolkit, analyst swarms phase by phase, merge, validation, report. |
| `kb-census` | Repository inventory and profiling (types such as backend service, front end, data pipeline, serverless functions, infrastructure). |
| `kb-code-mining` | Machine scan of all code, then code analysts per directory slice. |
| `kb-integration-mapping` | Cross-repository stitching (calls, routes, topics, queues, tables, files, AWS wiring, DAG dependencies), then tracers that confirm both sides. |
| `kb-docs-ingestion` | SOPs, business documents, wiki and Jira: normalisation, claim extraction, reconciliation against code. |
| `kb-functional-synthesis` | Capabilities, features and end-to-end processes. |
| `kb-lifecycle-audit` | Lifecycles (explicit, implicit, distributed, pipelines) and evidence-backed state risks. |
| `kb-context-map` | Bounded contexts, relations, data ownership, decisions, per-system engineering guides. |
| `kb-verification` | Citation validation and sceptic verifiers for high-impact statements. |
| `kb-html-report` | Narrative writing and the HTML document. |
| `kb-topic-analysis` | Ad-hoc topic or section deep-dive for impact analysis: footprint, blast radius, traced walk-throughs and a focused HTML document. |
| `context-toolkit` | Code index, maps, search, navigation, impact, task and repository packs, AGENTS.md and memory-bank generation, knowledge-base packs, MCP server. Works on any repository, and on a knowledge-base workspace. |

### Context engineering and agent skills

| Skill | Role | Script |
|---|---|---|
| `context-engineering` | Hub: what a context window holds, the principles, and which skill to use for a problem. Shared parsing for the scripts below. | `ctxio.py` |
| `context-diagnosis` | Find why an agent went wrong from its context: buried instructions, duplicates, stale copies, clashing rules, loops, unsupported claims, distractors. | `context_lint.py` |
| `context-budgeting` | Measure where tokens go, plan a budget per part of the window, mask old tool output, keep cacheable prefixes stable. | `context_budget.py` |
| `context-compaction` | Structured summaries and handoffs, the facts they must keep, probe questions to test them, compaction policies, agents that edit their own context. | `compaction_kit.py` |
| `agent-memory` | Memory that outlives a session: temporal facts with supersession, beliefs and intentions, file-based offloading, consolidation, forgetting. | `memory_store.py` |
| `agent-orchestration` | Single vs multi-agent, task briefs for long or delegated work, handoff contracts, briefing workers well. | `brief_lint.py` |
| `agent-tool-design` | Tool names, descriptions, parameters, outputs and errors that models use correctly; lint tool sets or a live MCP server. | `tool_lint.py` |
| `agent-evaluation` | Test sets, deterministic checks, model judges with bias controls, comparing versions with confidence intervals, judge calibration. | `eval_kit.py` |
| `agent-harness` | The loop, permissions and logs around an agent; unattended improvement loops with acceptance gates; hosted agents in sandboxes. | `run_ledger.py` |
| `instruction-security` | Find, scan and lock the files agents load or run automatically (instruction files, settings, tool servers, hooks, skills, auto-run tasks). | `surface_audit.py` |
| `llm-project-planning` | Task-model fit, proving the core step by hand, staged file pipelines, structured outputs, cost and run-time estimates from your own prices. | `pipeline_cost.py` |

## How it works

```
kb.config.json
  init -> census -> scan -> index -> stitch -> ingest-docs -> ingest-jira -> git-trace -> insights -> merge     deterministic toolkit
  analysts: census -> code -> integration -> docs + jira -> capability -> process -> lifecycle -> context        one work packet each,
            -> verify -> narrative   (merge after each phase)                                                   in parallel when possible
  validate -> report                                                                                            one offline HTML file
  topic --name "..." | --include repo:glob  ->  footprint + impact -> topic analysts -> merge -> report          one document per topic
  recall / remember / correct / lesson / learn / suggest                                                        saved context and lessons
  context toolkit: map / search / task / impact / pack / agents-md / ask / export / MCP server                  for agents afterwards
```

* **Toolkit**: `skills/kb-orchestrator/scripts/kbtool.py` (build) and
  `skills/context-toolkit/scripts/ctx.py` (context). Python 3.8+, standard
  library only, nothing to install. Facts with file and line are extracted
  from JVM languages, C#, JavaScript / TypeScript, Python (FastAPI, Flask,
  Django, Celery, SQLAlchemy, Airflow, boto3, Lambda, Glue), Go, Ruby, PHP,
  SQL, configuration, Docker, Kubernetes, Terraform (an HCL parser that
  resolves variables, tfvars, locals and local modules) and API contracts.
* **Analysts**: each packet is a self-contained Markdown brief with inputs,
  task and output path. Any agent that can read files, run `python3` and
  write a JSON file can execute one; the orchestrator runs them as parallel
  sub-agents, as parallel sessions, or one after another (see
  `skills/kb-orchestrator/references/swarm-protocol.md`).
* **Merge and validate**: deterministic ids, statuses recomputed from
  evidence, citations checked against the files, secrets and personal data
  checked, repositories confirmed unchanged.
* **Analysis branch**: every repository is analysed at its `master` branch
  (configurable, with fallbacks), exported read-only with `git archive` when
  the working copy is on another branch or has local edits.
* **Memory and learning**: context the requester gives (scope, corrections,
  decisions, terms, preferences) is saved as it is given; failed checks,
  validation errors and verifier verdicts become lessons; both are added to
  every later work packet and to the briefing a new session reads first
  (`kbtool recall`). A shared `memory_dir` carries them across workspaces.

## Using it

**With an agent that loads skills** (folders with `SKILL.md`): make the
`skills/` folders available to it (for example a user or project skills
folder, or this folder as a plugin), then ask, for example:

> Build a functional knowledge base of our claims platform for the product
> owners. The core repositories are in /work/src/claims-*, adjacent services
> are under /work/src/platform, infrastructure is in /work/src/infra, SOPs are
> in /work/docs/sops, and the Jira export is /work/exports/CLM.csv.

**With any other agent**: point it at `AGENTS.md` in this folder; it says
which file to read for each job.

For impact analysis of one topic or one part of a large system:

> What would changing how orders are cancelled touch? Go deep, down to the
> code and columns.

> Explain everything under billing-core/src/invoicing in depth.

**From a terminal**, without an agent:

```bash
K="python3 skills/kb-orchestrator/scripts/kbtool.py --workspace ~/kb-work/estate"
$K recall                                              # what earlier sessions saved and learned
$K topic --name "order cancellation"                   # footprint, impact, packets, report/topics/order-cancellation.html
$K topic --name "Invoicing" --include "billing-core:src/invoicing/**"   # section mode
$K remember --kind scope "Cancellation also happens in the admin tool"
python3 skills/context-toolkit/scripts/ctx.py --repo /path/to/repo map --budget 1500
python3 skills/context-toolkit/scripts/ctx.py --repo /path/to/repo task "add a refund reason" --budget 6000
python3 skills/context-toolkit/scripts/ctx.py --repo /path/to/repo pack --out /tmp/repo.md --budget 120000
python3 skills/kb-orchestrator/scripts/kbtool.py --help
```

Context engineering and agent scripts, for example:

```bash
S=skills
python3 $S/context-diagnosis/scripts/context_lint.py transcript.json --task "fix the refund limit"
python3 $S/context-budgeting/scripts/context_budget.py measure transcript.json
python3 $S/agent-tool-design/scripts/tool_lint.py --mcp "python3 $S/context-toolkit/scripts/ctx_mcp.py --repo /path/to/repo"
python3 -I $S/instruction-security/scripts/surface_audit.py scan /path/to/repo --fail-on high
python3 $S/llm-project-planning/scripts/pipeline_cost.py template --out /work/plan/spec.json
```

**As an MCP server** for any MCP-capable agent:
`python3 skills/context-toolkit/scripts/ctx_mcp.py --workspace <kb-workspace>`
(or `--repo <path>`), stdio transport.

Confluence and Jira can be provided as exports, or fetched into the workspace
by any connector the agent has (see
`skills/kb-orchestrator/references/input-manifest.md`).

## Guarantees

* **Read-only**: analysed repositories are never modified, built or run.
  Workspaces, indexes, snapshots, memory and outputs live outside them, and
  writing inside one is refused. The analysis branch is read with
  `git archive` and other read-only git commands. A snapshot taken at
  `init` is checked again at `validate`.
* **Code first**: documents and Jira never confirm behaviour on their own.
* **Flag, do not guess**: INFERRED needs reasoning, DOC_ONLY and CONFLICT are
  shown as such, UNRESOLVED raises an open question, Likely risk findings name
  the step that could not be confirmed.
* **No secrets, no personal data**: credentials are redacted in facts,
  excerpts, packs and the knowledge base; secret stores are never packed;
  sensitive Terraform attributes are never stored; secrets and parameters are
  recorded by name only. E-mail addresses are redacted. Git authors,
  assignees and reporters are never recorded.
* **Describe, do not prescribe**: the knowledge base describes the system;
  fixes appear only on risk findings, as the smallest change that removes the
  failure.

## Testing

```bash
python3 tests/run_smoke.py
```

The smoke test builds a fictional estate (React front end, API gateway, Java,
Node and Python services, a reporting batch, a serverless notifier, Airflow
DAGs with a Glue job, and Terraform for AWS), with an SOP in Markdown and
Word and a Jira CSV. It runs every deterministic phase, every packet planner
and the context toolkit, drops in simulated analyst outputs
(`tests/simulate_analysts.py`), then merges, validates and renders the
report. It fails on any validation error, missing section, unresolved cloud
wiring, external resource, secret, or personal data in the workspace. It then
runs `tests/run_context_skills.py`, which exercises every context engineering
and agent script on generated fixtures (also runnable on its own).

## Example

`examples/larkspur-order-management-knowledge-base.html` is a report
generated by the smoke test for the fictional Larkspur estate with simulated
analyst outputs; `examples/topics/` holds two topic documents from the same
run (a topic and a section).

## Layout

```
system-knowledge-base/
  AGENTS.md                    entry point for any agent
  .claude-plugin/plugin.json   plugin manifest (for agents that load plugins)
  skills/
    kb-orchestrator/           SKILL.md, references/, templates/, scripts/kbtool.py + kblib/ (build toolkit, report, ctx/ context engine)
    context-toolkit/           SKILL.md, references/recipes.md, scripts/ctx.py, scripts/ctx_mcp.py
    kb-census/ kb-code-mining/ kb-integration-mapping/ kb-docs-ingestion/ kb-functional-synthesis/
    kb-lifecycle-audit/ kb-context-map/ kb-verification/ kb-html-report/ kb-topic-analysis/
                               SKILL.md + references/
    context-engineering/       SKILL.md (hub), references/, scripts/ctxio.py (shared by the scripts below)
    context-diagnosis/ context-budgeting/ context-compaction/ agent-memory/ agent-orchestration/
    agent-tool-design/ agent-evaluation/ agent-harness/ instruction-security/ llm-project-planning/
                               SKILL.md + references/ + scripts/<one tool>.py
  tests/                       make_fixture.py, simulate_analysts.py, run_smoke.py, run_context_skills.py
  examples/                    sample report (fictional estate)
```
