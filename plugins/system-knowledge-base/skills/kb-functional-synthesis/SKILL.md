---
name: kb-functional-synthesis
description: Turn code-level knowledge (screens, APIs, rules, data, jobs, integrations) into the functional picture a product owner works with - business capabilities, features, actors and end-to-end business processes traced step by step across every repository they touch. Use when building a functional knowledge base or when someone asks "what does this system do for the business", "how does an order flow end to end", or "which capabilities does this application support". Part of the system knowledge base suite; normally driven by kb-orchestrator.
---

# Functional synthesis - capabilities and processes

By this point the knowledge base holds hundreds of confirmed technical
facts. A product owner still cannot see the business through them. This
skill climbs from facts to function in two swarms:

1. **Domain analysts**, one per system, group screens, APIs, jobs, events and
   data into capabilities and features, name the actors, and propose the
   business processes the system takes part in.
2. **Process tracers**, one per proposed process, walk each process end to
   end in code, across repositories, step by step. Every step cites code,
   with decision points, rules, state changes, exceptions and downstream
   effects.

Commands: `python3 <skills>/kb-orchestrator/scripts/kbtool.py --workspace
<ws> ...`. Run after code, integration and (if any) docs/Jira outputs are
merged. The better the KB, the better the synthesis.

## Swarm 1 - capabilities

```
kbtool.py plan --phase capability      # one packet per non-external system
kbtool.py next --phase capability --n 8
# one analyst per packet (sub-agent, session, or yourself): "Read and execute packet <path>"
kbtool.py check --phase capability --finalize
kbtool.py merge
```

Brief: `references/domain-analyst-brief.md`.

The outputs are:

* `capabilities` (`CAP-<slug>`), level 1 for business domains and level 2
  for capabilities under them, with `features` that point at screens, APIs,
  jobs and reports;
* `processes` with `status: INFERRED`: names, triggers, actors, systems and
  a rough step outline;
* `roles` and actors, and glossary terms.

Capability keys must not fragment. Before the merge, read the capabilities
proposed by all agents (`kbtool.py kb --collection capabilities`). If two
agents named the same capability differently, re-run the later packet with
a note, or fix the key in one output file and re-run `merge`. A
capability that spans systems is one capability with several `systems`.

## Swarm 2 - processes

```
kbtool.py plan --phase process         # one packet per process in the KB
kbtool.py next --phase process --n 8
kbtool.py check --phase process --finalize
kbtool.py merge
```

Brief: `references/process-tracer-brief.md`.

A traced process has:

| Part | Content |
|---|---|
| `trigger` | The business event that starts it (customer request, file arrival, schedule, upstream message). |
| `actors` | Roles and systems that act in it. |
| `steps` | Ordered. Each step has an actor, a system, an action in business words, and the screen / API / rule / integration / entity involved, with evidence. |
| decisions | `decision` and `branches` on the step where the code branches. |
| `exceptions` | What goes wrong and what the system does then (rejected, retried, parked for manual action). |
| `state_changes` | Status transitions of business objects, matching the state machines. |
| `outcome` | The business result. |
| `frequency`, `sla` | Only when code or configuration shows them (schedules, timeouts). |

The report draws each process twice. A swimlane sequence diagram shows the
systems, with arrows where a step calls another system's API or
integration. A step table holds the citations.

## Coverage targets

* Every screen and every non-technical API belongs to at least one feature
  of a capability. Leftovers are listed by the domain analyst as
  `unmapped` in `coverage.notes`.
* Every state machine transition shows up in at least one process step.
  If none does, it may be dead code, or a process nobody proposed.
* Every external or upstream/downstream system in the landscape appears in
  at least one process step, or has an open question explaining its role.
* When a process tracer finds a process the domain analysts missed, it
  adds it with `INFERRED` status and its trace.

## Status rules for processes

* All steps confirmed in code -> `CONFIRMED`.
* Some steps assembled from naming or partial evidence -> `INFERRED`, with
  `reasoning`, and the weak steps marked `INFERRED` individually.
* A step leaves the estate (vendor, manual work, a system without code):
  the step is `UNRESOLVED`, with an open question saying what happens there.
* Process described in documents only -> `DOC_ONLY`. It appears in the report
  as "described but not found in code".
