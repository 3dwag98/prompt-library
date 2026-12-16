---
name: kb-lifecycle-audit
description: Finds every lifecycle in a code estate (explicit status enums, implicit flag and timestamp clusters, retries and leases, timers, pipeline runs, flows that span services) and audits each one for the ways state goes wrong (stuck, impossible, double-applied, raced, half-reset, drifted). Produces state machines with invariants and evidence-backed risk findings labelled Confirmed, Likely or Fragile. Use in the lifecycle phase of a knowledge-base build, or on its own when someone asks why records get stuck, how an order or payment moves through its states, or where state handling is fragile.
---

# Lifecycle audit

Most expensive production defects are state defects: a record that never
leaves PENDING, a refund paid twice after a retry, a cancel that races a
shipment, a status column that two services write with different spellings.
This skill makes those lifecycles visible and checks them systematically.

It runs as the **lifecycle** phase of the knowledge-base build (after the
process phase, before the context phase), one packet per system that shows
status writes, state enumerations or state-handling signals. It can also be
run alone on any repository set: create a workspace with the orchestrator's
`init`, `census`, `scan`, `index`, `stitch` and `insights` steps, then plan
this phase.

## Inputs the packet gives you

* Known state machines already in the knowledge base (from enums and status
  writes found by the scanner).
* **State signals** per file: status writes, lock/version guards,
  retry/lease handling, idempotency keys, timers and expiry, cancel and
  compensation code (machine-found, unverified).
* **Executors** that move state: scheduled jobs, Airflow tasks, queue
  consumers, Lambda handlers, webhooks.
* **Hotspots**: files that change often and hold business logic.

## Procedure (per packet)

1. **Inventory carriers.** For each candidate lifecycle, find where the
   state lives: an enum column, a string status, a set of booleans
   (`is_paid`, `is_shipped`), nullable timestamps (`approved_at`), a
   document field, a cache key, a workflow engine, an Airflow DAG run, a
   UI store. Several carriers for one lifecycle (a copy in another service,
   a cache, a search index) are recorded as separate `carriers`.
2. **Recover states.** List every value the carrier can hold, including
   implicit combinations (paid but not shipped). Mark `initial`, `terminal`
   and, where code or config implies it, the `max_dwell` (how long a record
   may stay before something must happen).
3. **Recover transitions.** For every write: from-state (or "any"), to-state,
   trigger (API, event, job, user action), the guard that protects it and
   how the guard is enforced (`db-constraint`, `conditional-update`,
   `lock`, `version-check`, `code-check`, `none`), the code that writes it
   (`writers`, path:line), and what it emits (events, emails, calls).
4. **Find readers.** Code that branches on the state (authorization by
   state, UI visibility, reports, downstream consumers).
5. **State the invariants.** One sentence each, testable: "a refund is paid
   at most once", "a shipped order is never cancelled", "every PENDING
   approval is decided within 3 days".
6. **Audit** every lifecycle against `references/risk-taxonomy.md`
   (single-service classes for each transition; distributed checks when the
   lifecycle crosses a process, queue, database or repository boundary).
7. **Write findings** only with a concrete failing sequence. Label honestly:
   * **Confirmed**: every step of the sequence was read in code.
   * **Likely**: all but one step read; name the `unverified_step`
     (runtime configuration, broker behaviour, another repository).
   * **Fragile** (`smell`): correct today only because of a convention or a
     guarantee held somewhere else.
8. Add the guidance fields on each state machine: `testing` (which
   transitions have tests, which do not), `observability` (how to see the
   distribution of states in production, read-only), `debugging` (how to
   find a stuck record and why it is stuck), `change_guide` (what to update
   when adding a state).

Read the cited files; cite only lines you read. Never run the code, never
connect to a database or broker: production checks are written down as
read-only queries for the owners to run.

## Output

One JSON file per packet (path in the packet), validated with
`kbtool.py check-output <file>`. Collections: `state_machines`, `findings`,
`questions`, optionally `rules` (invariants that are business rules) and
`anomalies`. Shapes are in `references/lifecycle-auditor-brief.md` and the
orchestrator's `kb-schema.md`.

## In the report

The **Lifecycles & risks** section shows a finding table (label, impact,
kind, lifecycle, system), then one card per lifecycle with its state
diagram, invariants, transition table, the systems it spans and its risks.
Change-impact and ticket packs of the context toolkit surface the same
findings to engineers working in that code.
