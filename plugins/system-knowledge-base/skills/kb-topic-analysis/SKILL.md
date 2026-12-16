---
name: kb-topic-analysis
description: Deep-dive one topic or one section of a large estate (monolith or distributed) for a product owner's impact analysis - "refund approval", "order cancellation", "everything under billing-core/src/invoicing" - and publish a focused HTML document that goes from an architecture view of the systems involved down to the functions, code lines, tables, columns and state transitions that implement it, plus its footprint and blast radius (who calls it, what it calls, who else reads or writes the same data, which schedules run it). Always analyses the configured analysis branch (master by default). Use when someone asks what a change to a feature would touch, how a feature works end to end, or wants to understand only one part of a very large system in depth.
---

# Topic and section deep-dive

A product owner rarely needs the whole estate at once. They need one thing,
in depth: *what happens when a supervisor cancels an order, and what breaks
if we change it?* This skill answers that from code, for any ad-hoc topic,
and for any section of a system (a module of a monolith, a folder, a set of
services).

It builds on the orchestrator's workspace. With only the machine groundwork
(`init`, `scan`, `index`, `stitch`, `insights`) it already produces a
footprint, an impact analysis and a document; with a knowledge base and
topic analysts it adds verified walk-throughs and impact notes.

## Two modes

| Mode | How to ask | What is in scope |
|---|---|---|
| **Topic** | `--name "order cancellation"` (optionally `--query "cancel cancellation void"`, `--seed OrderService.cancel`) | Code whose names, text, routes, messages, tables or rules match the topic strongly, plus the call graph around it (`--depth`, default 2 hops). Words are weighted by how rare they are in the estate, so a common word such as "order" does not pull in everything. |
| **Section** | `--include "billing-core:src/invoicing/**"` (repeatable), `--exclude ...` | Every file in the globs. Calls leaving or entering the section become its **boundary**, and the systems on the other side become upstream / downstream. Use it to understand one part of a monolith or one service of many. |

Both modes can be combined (a topic inside a section).

## Procedure

1. **Recall.** `kbtool recall --topic "<name>"` prints the saved context and
   lessons that apply (earlier corrections, scope decisions, terminology).
   Apply them. If the requester adds context ("cancellation also exists in
   the admin tool"), save it first: `kbtool remember --kind scope "..."`.
2. **Footprint.** 
   ```bash
   kbtool topic --name "order cancellation" [--query ...] [--seed ...] [--include repo:glob] [--refresh]
   ```
   `--refresh` re-resolves the analysis branch of every repository first and
   rescans the ones whose branch moved. The command prints the systems,
   files and functions in scope, the tables and state machines touched,
   the schedules, the connected systems and the blast radius, and writes:
   * `topics/<slug>/footprint.json` and `footprint.md` (ranked files and
     functions, each with the reason it is included),
   * analyst packets `packets/topic/topic-<slug>-<repo>-NN.md`,
   * `report/topics/<slug>.html` (the document; rebuilt by every `report`).
3. **Check the footprint before dispatching.** Read `footprint.md` (it is
   short). If it is too broad, narrow with `--query` words or an
   `--include` scope; too narrow, add `--seed` names (symbols, routes,
   table names, KB ids) or raise `--depth`. Record what you changed and why
   with `kbtool remember --kind topic`.
4. **Dispatch topic analysts** with the swarm loop (`references/swarm-protocol.md`
   in kb-orchestrator): `kbtool next --phase topic`, one sub-agent per
   packet with `references/topic-analyst-brief.md`, then
   `kbtool check --phase topic` and `kbtool merge`. Each analyst walks the
   code of its slice from trigger to data and reports a walk-through and
   impact notes; unconfirmed steps are labelled, never smoothed over.
5. **Publish.** `kbtool report` rebuilds the main report and every topic
   document. `kbtool topics` lists topics, whether they are stale (the
   analysis branch moved since) and their documents.
6. **Learn.** `kbtool learn` turns check and validation failures into lessons
   that later packets receive automatically. If the requester corrects
   something, `kbtool correct "..." --about <id>`: corrections are verified
   against code before they change the knowledge base.

## What the topic document shows

From high level to the smallest detail, each layer one click deeper:

1. **Summary**: systems, functions, tables, state machines, schedules,
   connected systems, other code on the same data, blast radius.
2. **Architecture**: the systems in scope and their neighbours by layer
   (people, front ends, gateway, services, messaging, batch, data stores,
   external parties); a flow diagram (callers -> systems in scope -> data ->
   downstream and readers); and, per system, its inside (entry points,
   modules, dependencies).
3. **How it works**: analyst walk-throughs (sequence diagram and a step
   table: action, layer, system, function, data, evidence, status) and
   every entry point (screen, API, consumer, schedule) **traced through the
   code**: the chain of functions it runs, each with its code, the table
   columns it reads, writes or filters, what it rejects, the states it sets,
   the calls and messages it sends - following those into the next
   repository.
4. **Code footprint**: every file and function in scope, ranked, with the
   reason.
5. **Data touched**: tables and columns with type, values, references and
   all code using each column - inside and outside the topic.
6. **State machines**: the lifecycles the topic moves, with transitions,
   the check the code makes on the current state, and gaps.
7. **Impact**: upstream, downstream, other code using the same data,
   schedules, external parties, analysts' impact notes, blast radius.
8. **Related knowledge**, **Gaps and open questions**, **Method**.

## Rules

* Read-only, code first, evidence on every step, flag what is not confirmed
  (the orchestrator's non-negotiable rules apply unchanged).
* The analysis branch is the truth. A footprint built on a stale snapshot is
  marked stale by `kbtool topics`; refresh before an impact decision.
* Impact is described, not judged: say what would be touched and why, with
  evidence. No recommendations.
