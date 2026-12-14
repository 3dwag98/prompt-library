# System knowledge base

Claude Code skills that build a **code-first functional knowledge base** of an
existing application estate and publish it as **one professional, offline
HTML document** for product owners and subject-matter experts.

The estate can be large: many repositories (front ends, gateways, services,
batch jobs, libraries, infrastructure code), plus SOPs, business documents,
Confluence or wiki pages and Jira. The skills assume little or no documentation
exists. They read the code first, treat documents and Jira as claims to check
against the code, and label every statement with how well it is evidenced.
Anything that cannot be confirmed is flagged and goes into an open-questions
register.

## What you get

A single HTML file (no external resources, prints cleanly, light and dark
themes) with:

* **Overview**: executive summary, purpose, key figures, key findings,
  decisions needed, and the evidence mix.
* **System landscape**: core, adjacent, upstream, downstream and external
  systems, and how they talk (HTTP, messaging, shared data, files), derived
  from code.
* **Functional view**: capabilities and features, end-to-end business
  processes with sequence diagrams across systems, screens and journeys, roles
  and access, business rules, data entities, ER diagrams and lifecycles
  (state machines).
* **Technical view**: integrations and data flows, the API catalog, jobs and
  reports, configuration and feature flags.
* **Traceability**: every document claim marked corroborated, conflicting or
  documented only; Jira issues mapped to capabilities and code.
* **Reference**: glossary, open questions, repositories analysed (with
  commits), and method and coverage.

Every item opens a details panel with its evidence: the repository, file and
line range with a short redacted excerpt, or the document section with a
quote. Status badges (Confirmed in code, Code + docs, Inferred, Docs only,
Conflict, Unresolved) always pair an icon with a label. A depth switch hides
code-level detail for business readers.

## Skills

| Skill | Role |
|---|---|
| `kb-orchestrator` | Entry point. Agrees the inputs, runs the deterministic toolkit, dispatches the agent swarms phase by phase, merges, validates and builds the report. |
| `kb-census` | Repository inventory and profiling: languages, frameworks, entry points, contracts, deployables, and the role of each system. |
| `kb-code-mining` | Machine scan of all code, then code-miner agents per directory slice: screens, APIs, rules, data, state machines, jobs, roles, reports, configuration. |
| `kb-integration-mapping` | Cross-repository stitching (calls, gateway routes, topics, queues, shared tables, files, contracts), then integration tracers that confirm both sides. |
| `kb-docs-ingestion` | SOPs, BRDs, policies, wiki and Jira: normalisation, then claim extraction and reconciliation against code. |
| `kb-functional-synthesis` | Capabilities and features per system, then end-to-end process tracing across repositories. |
| `kb-verification` | Mechanical citation validation, and sceptic agents who try to falsify high-impact statements. |
| `kb-html-report` | Narrative writers, and the HTML document. |

## How it works

```
inputs (kb.config.json)
  └─ init → census → scan → stitch → ingest-docs → ingest-jira → git-trace → merge     deterministic toolkit
       └─ swarms: census → code → integration → docs + jira → capability → process     parallel sub-agents,
                  → verify → narrative     (merge after each phase)                     one work packet each
            └─ validate → report                                                         one offline HTML file
```

* The **toolkit** (`skills/kb-orchestrator/scripts/kbtool.py`) is plain
  Python 3.8+ with the standard library only. There is nothing to install.
  It inventories repositories (about 70 file types recognised). It extracts
  candidate facts, with file and line, from JVM languages, C#, JavaScript /
  TypeScript, Python, Go, Ruby and PHP and their common frameworks, as well
  as from SQL, XML, configuration, Docker, Terraform, nginx and API
  contracts. It resolves configuration, joins systems together, normalises documents
  (`.md .txt .html .docx .xlsx .pptx .csv .json`, and PDF when `pdftotext`
  is present) and Jira exports (CSV, JSON, XML), and plans work packets.
* **Swarms**: each packet is a self-contained markdown brief with its inputs
  and its output path. The orchestrator spawns parallel general-purpose
  sub-agents, each of which reads one packet, analyses its slice
  (read-only), writes one JSON output, validates it, and replies in at most
  12 lines. The orchestrator never bulk-reads code, so the approach scales to
  very large estates.
* **Merge** folds all outputs into `kb/kb.json` with deterministic ids,
  recomputes each status from the evidence, attaches document claims to the
  entities they confirm or contradict, and generates open questions.
* **Validate** checks every citation (the file exists, the line range is
  inside it, the anchor text is present), enforces the status rules, finds
  secrets, and confirms that the analysed repositories did not change.

## Using it

Install the plugin from this repository's marketplace (or copy
`plugins/system-knowledge-base/skills/*` into `~/.claude/skills/` or a
project's `.claude/skills/`). Then ask Claude, for example:

> Build a functional knowledge base of our claims platform for the product
> owners. The core repos are in /work/src/claims-*, adjacent services are
> under /work/src/platform, SOPs are in /work/docs/sops, and the Jira export
> is /work/exports/CLM.csv.

The orchestrator skill takes it from there. It checks the inputs with you,
writes `kb.config.json` (see
`skills/kb-orchestrator/templates/kb-config.example.json`), and reports
progress after each phase. The report is written to
`<workspace>/report/<system>-knowledge-base.html`.

Confluence and Jira can be provided as exports. If an Atlassian connector
is available in the session, pages and issues can also be fetched into the
workspace (see `skills/kb-orchestrator/references/input-manifest.md`).

## Guarantees

* **Read-only**: analysed repositories are never modified, built or run.
  The workspace must be outside them. A snapshot taken at `init` is
  checked again at `validate`.
* **Code first**: documents and Jira never confirm behaviour on their own.
* **Flag, do not guess**: INFERRED needs reasoning, DOC_ONLY and CONFLICT
  are shown as such, and UNRESOLVED raises an open question.
* **No secrets, no personal data**: credentials are redacted in facts,
  excerpts and the KB. E-mail addresses in documents and Jira are redacted.
  Git authors, assignees and reporters are never recorded.
* **Describe, do not prescribe**: no recommendations in the knowledge base.

## Testing

```
python3 tests/run_smoke.py            # builds a fictional 6-repository estate and runs the whole pipeline
```

The smoke test creates a fixture estate (React front end, API gateway, Java,
Node and Python services, a reporting batch, an SOP in Markdown and Word, and
a Jira CSV). It runs every deterministic phase and every packet planner, then
drops in simulated analyst outputs (`tests/simulate_analysts.py`). After
merging, validating and rendering the report, it fails on any validation
error, missing report section, external resource, secret, or personal data
anywhere in the workspace.

## Example

`examples/larkspur-order-management-knowledge-base.html` is a report
generated by the smoke test for the fictional Larkspur estate, using
simulated analyst outputs. Open it in a browser to see the format.

## Layout

```
plugins/system-knowledge-base/
  .claude-plugin/plugin.json
  skills/
    kb-orchestrator/     SKILL.md, references/ (schema, evidence model, swarm protocol, strategies, inputs),
                         templates/kb-config.example.json, scripts/kbtool.py + kblib/ (toolkit and report)
    kb-census/  kb-code-mining/  kb-integration-mapping/  kb-docs-ingestion/
    kb-functional-synthesis/  kb-verification/  kb-html-report/     SKILL.md + references/<agent>-brief.md
  tests/                 make_fixture.py, simulate_analysts.py, run_smoke.py
  examples/              sample report (fictional estate)
```
