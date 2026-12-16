---
name: kb-context-map
description: Draws the context map of a multi-repository estate - bounded contexts, how they relate (supplier/consumer patterns, coupling, the integrations that carry each relation), who owns which data, lifecycles that span systems, and architecture decisions a change could break - and writes an engineering guide per system (conventions, how to change it, tests, runbooks, extension points). Use in the context phase of a knowledge-base build, or when someone asks how the domains fit together, who owns a table or queue, or how to work safely in a system they do not know.
---

# Context map and engineering guides

Functional catalogs say *what* the estate does. This skill says *how it is
divided and how to work in it*: which business domain owns which systems and
data, which way dependencies point, where two teams share a table, what the
unwritten rules of each codebase are, and how to find out what is wrong in
production without touching anything.

It runs as the **context** phase of the knowledge-base build, after the
lifecycle phase and before verification. Two packet kinds:

| Packet | One per | Writes |
|---|---|---|
| `context-map` | estate | `contexts`, distributed `state_machines`, `findings`, `decisions`, `anomalies`, `questions` |
| `guide-<system>` | system with code or infrastructure | updates to the `systems` entity (guide fields), `decisions`, `anomalies`, `questions` |

## What the packets give you

* Systems, integrations (with kind, direction and evidence), data stores with
  machine-derived **owner, writers and readers** (tables, buckets, queues,
  topics, DynamoDB tables), capabilities, known lifecycles, Airflow
  **DAG-to-DAG dependencies**, the **cloud registry** (Terraform resources and
  their wiring), and engineering **insights** (start-here files, module graph
  and cycles, churn, co-change, test landscape, hotspots).
* The context toolkit is available for code questions:
  `ctx.py --workspace <ws> map|outline|search|callers|refs|impact ...`.

## Procedure: context map

1. **Group systems into contexts** by the business capability they serve and
   the data they own, not by technology or team name. A context has one
   clear responsibility sentence. Shared libraries and platform systems
   (gateways, infrastructure repositories) form a platform context or are
   attached as supporting systems.
2. **Name the relation** for every pair of contexts that interact, using
   `references/relation-patterns.md`: pattern, direction, coupling and the
   integrations that carry it (`via`, integration ids). Direction follows
   the dependency: the supplier is upstream.
3. **Settle data ownership.** For each store the packet lists, confirm or
   correct the owner (the context that decides its content). A store written
   by more than one context is a finding unless there is a clear contract;
   say which.
4. **Model distributed lifecycles** (orders, payments, files moving through
   pipelines) as `state_machines` with `kind: distributed` and `parts`, and
   run the distributed checks from the lifecycle audit taxonomy.
5. **Record decisions** that the code makes visible (event-driven hand-offs,
   a shared database, file-based exchange with a partner, one service as the
   system of record) as `decisions` with consequences a change must respect.

## Procedure: engineering guide (per system)

Follow `references/system-guide-brief.md`: conventions observed in code,
how to add a feature end to end, definition of done, review checklist,
pitfalls, extension points, test landscape and commands (read from build
files, never run), and runbooks written as symptom, read-only checks, likely
causes, action.

## Rules

* Code first: every context, relation, owner and decision cites code,
  configuration or infrastructure. Documents can name things; they cannot
  prove them.
* Read-only. Commands are documented, not executed.
* Anything unconfirmed becomes a `question` with a suggested owner.
* Validate with `kbtool.py check-output <file>` before replying.

## In the report

* **Context map** (Summary): contexts diagram and table, relations, a
  who-depends-on-whom matrix and a data-ownership matrix with shared writes
  flagged.
* **Cloud infrastructure** and **Schedules, pipelines & outputs** show the
  wiring and DAG dependencies used here.
* **Engineering guide** (Technical): hotspots, per-system cards (start here,
  test landscape, module graph, co-change, the guide fields) and decisions.
