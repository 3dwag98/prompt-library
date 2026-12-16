---
name: kb-html-report
description: Produce the deliverable of a system knowledge base - a single, offline, professional HTML document that gives product owners and subject-matter experts functional oversight of an application estate (overview, landscape, context map, capabilities, processes, screens, roles, rules, data, lifecycles and risks, integrations, APIs, schedules and pipelines, cloud infrastructure, engineering guide, documentation check, Jira traceability, glossary, open questions), with evidence badges, code citations, diagrams and search. Use when the knowledge base is merged and validated and the report must be written, refreshed or re-styled. Part of the system knowledge base suite; normally driven by kb-orchestrator.
---

# HTML report

The report is generated from `kb/kb.json` by the toolkit. Agents write only
the narrative: the executive summary and short section introductions, built
from KB facts. Every number, table, diagram and badge comes straight from
the knowledge base, so the document cannot say more than the evidence.

Commands: `python3 <skills>/kb-orchestrator/scripts/kbtool.py --workspace <ws> ...`.

## Step 1 - narrative swarm

```
kbtool.py validate                  # the narrative writers read validation results too
kbtool.py plan --phase narrative    # three packets: executive, capabilities, technical
kbtool.py next --phase narrative --n 3
# one analyst per packet (sub-agent, session, or yourself): "Read and execute packet <path>"
kbtool.py check --phase narrative --finalize
kbtool.py merge
```

Brief: `references/narrative-writer-brief.md`. The narrative is optional:
without it the report still builds, but sections have no introduction and
the overview shows only generated figures and findings.

## Step 2 - build

```
kbtool.py report                    # -> <ws>/report/<system>-knowledge-base.html
kbtool.py report --out <file>       # somewhere else
```

`report` also rebuilds every topic document (`report/topics/<slug>.html`,
see kb-topic-analysis); each links back to the main report.

One self-contained file. CSS, JavaScript, diagrams and search index are all
inline. It has no external requests, works offline, can be e-mailed or
attached to a wiki page, and prints cleanly.

## What the reader gets

| Section | Content |
|---|---|
| Overview | Executive summary, system purpose, KPI tiles, key findings, decisions needed (conflicts and high-priority questions), "start here" items, evidence mix per catalog (with a table view). |
| Architecture | The whole estate in layered lanes (people and roles, front ends, edge and gateway, services, messaging, batch and pipelines, data stores, external parties), and per application a subsystem diagram: who uses it, its entry points, its modules, what it depends on. |
| System landscape | Diagram of core, adjacent, upstream, downstream and external systems, with labelled flows (HTTP, messaging, shared data, files, cloud events), plus upstream/downstream and systems tables. |
| Topic deep-dives | Every analysed topic or section: systems, functions, tables, blast radius and a link to its document. |
| Context map | Bounded contexts and their relations, a dependency matrix (how each system depends on each other), and a data-ownership matrix with shared writes flagged. |
| Capabilities | Capability cards with features, and a capability x system matrix. |
| Business processes | Per process: trigger, actors, outcome, swimlane sequence diagram across systems, step table with decisions, rules and citations, exceptions, state changes and open questions. |
| Functional drill-down | System -> capabilities and processes -> entry points (screens, APIs, consumers, schedules) -> the traced chain of functions: code with line numbers, columns read / written / filtered, rejections, state changes, calls and messages, followed across repositories. Filter box, expand / collapse all. |
| Screens & journeys, Roles & access | Screens with fields, actions and roles; role x screen/API access matrix. |
| Business rules | One testable statement per rule, with parameters, status and conflicts with documents. |
| Data model | Entities per system and an ER diagram per system. |
| Data dictionary | Every table and column: type, allowed values, references, owning and using systems, and every function that reads, writes or filters it (with the file and line). |
| Lifecycles & risks | State machines as diagrams (analysts' and the ones mined from code, folded together), the check the code makes on the current state for each transition, gaps the code shows (states declared but never set, changes that never check the current state), invariants, and risk findings labelled Confirmed, Likely or Fragile, each with the failing sequence, the smallest fix, a regression test and a production check. |
| Integrations, API catalog | Technical catalogs with business descriptions. |
| Schedules, pipelines & outputs | Plain-English schedules, a 24-hour timeline, Airflow DAG dependencies (including data-triggered runs) and task graphs, and the outputs each job produces. |
| Cloud infrastructure | Resources from Terraform (queues, topics, functions, buckets, rules, APIs, databases, secrets and parameters by name only), the event wiring between them, and which repository's code runs on which resource. |
| Configuration & flags | Settings and feature flags with their business effect. |
| Engineering guide | Per system: start-here files, hotspots, module graph, tests, conventions, runbooks and decisions. |
| Documentation check | Every document claim with its outcome: corroborated, conflicting or documented only. |
| Jira traceability | Issues mapped to capabilities and code; "no code trace" flags. |
| Glossary, Open questions, Repositories | Reference and honesty sections: what was analysed, on which branch and commit, what is unknown. |
| Saved context & lessons | Saved context (scope, corrections, decisions, terms), active lessons and what to look at next. |
| Method & coverage | How the knowledge base was built, what was verified. |

Reading aids:

* A **depth switch** (Business / Functional / Technical) hides code-level
  detail for business readers.
* **Search** across every entity, with `#e/<ID>` deep links.
* A **details panel** for any entity, with fields, badges, evidence
  (repo:path:lines with a short redacted code excerpt, or document section
  with quote), related items and back-links.
* Tables you can filter, sort, page and export to CSV.
* Diagrams you can zoom, pan, fit, show at full size ("All"), view full
  screen, download as SVG, and explore by hovering or clicking a node to
  highlight its neighbours.
* Light and dark themes, print styles, keyboard navigation, and support for
  reduced motion and forced colours.

## Evidence presentation

Every entity carries a status badge (icon plus label, never colour alone):

| Badge | Meaning |
|---|---|
| ✓ Confirmed in code | Seen directly in code or configuration, with citations. |
| ✓✓ Code + docs | Confirmed in code and stated the same way in documents or Jira. |
| ~ Inferred | Assembled from several code facts; the reasoning is shown. |
| ¶ Docs only | Stated in documents or Jira; not found in code. |
| ≠ Conflict | Code and documents disagree; both sides shown. |
| ? Unresolved | Not determinable from the code in scope; an open question exists. |

A second badge shows verification: independently verified, analyst
reviewed, machine extracted, refuted, or evidence insufficient.

## Styling rules (if you change the templates)

Templates live in `kb-orchestrator/scripts/kblib/report/` (`build.py`,
`diagrams.py`, `assets/report.css`, `assets/report.js`). Keep these rules:

* Role colours (core, adjacent / upstream / downstream, external) and
  status colours are fixed palettes, checked for colour-vision deficiency
  and contrast in light and dark mode. Do not add hues. Shared libraries
  and infrastructure are neutral gray, and every node also carries its role
  as text.
* Status is never shown by colour alone: badges always carry an icon and a
  label.
* Text uses text colours. Coloured marks sit beside the text.
* No external fonts, scripts or images. The document must stay one offline
  file.
* Code excerpts are redacted (`redact_text`) and limited to 12 lines in
  evidence panels; traced functions in the explorer and topic documents show
  the whole function up to 36 lines, also redacted.
* Diagrams stay readable: layered lanes left to right, one arrow per pair
  of boxes with combined labels, labels in the gaps (never behind boxes),
  long arrows routed between boxes, lifecycles read left to right from
  creation. Check a dense estate with "All" and full screen.

## Before handing over

* Open the file in a browser (or screenshot it headless) and check: the
  overview renders, the architecture and landscape diagrams are readable,
  one process diagram, one lifecycle diagram, one explorer trace, one
  details panel, search, dark mode and print preview; and one topic
  document if topics were analysed.
* Report size: a few hundred KB is typical. Above about 15 MB, drop
  adjacent repositories to `depth: quick` or exclude generated code.
* State in the hand-over which sections are thin (no documents, no Jira, no
  verification) so readers do not mistake absence of evidence for absence
  of behaviour.
