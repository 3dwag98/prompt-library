# Lifecycle risk taxonomy

Use these classes for `findings.class`. Each entry says what goes wrong, what
to look for in code, and the shape of the evidence that makes it Confirmed.

## Within one service

| Class | What goes wrong | Look for | Confirmed when |
|---|---|---|---|
| `impossible_state` | A record holds a combination the business says cannot exist (paid and cancelled). | Boolean clusters, separate writes to related fields, partial updates. | Two writers can each set one half; no constraint forbids the pair. |
| `stuck_state` | A non-terminal state has no way out, or the way out can be skipped (crash, missed event). | States with no outgoing writer; exits that depend on a single event or a job that can fail silently. | No writer leaves the state, or the only exit runs once and is not retried. |
| `missing_transition` | A business-required move has no code path (approve, expire, reopen). | Documents or UI imply a move; search finds no writer. | Search of the slice shows no writer; the UI or API offers the action. |
| `illegal_transition` | A move the business forbids is possible (cancel after shipment). | Writers that set the target state without checking the source state. | The writer's guard does not exclude the forbidden source. |
| `check_then_act` | Two requests both pass a check and both act (double approval, overselling). | Read, check in code, then write, without lock, version or conditional update. | Guard enforcement is `code-check` on a path reachable concurrently. |
| `double_apply` | A retried or duplicated trigger applies its effect twice (double payment, duplicate email). | Retries, at-least-once consumers, webhook redelivery, timeouts followed by retry, no idempotency key. | The side effect happens before the state write, or no dedupe key exists. |
| `stale_result` | A slow or late result overwrites newer state (late callback reopens a closed case). | Async callbacks, polling, background tasks writing without comparing versions. | The write does not check the current state or version. |
| `incomplete_reset` | Moving back (retry, reopen) leaves fields from the previous attempt. | Reset code that clears some fields; flags plus timestamps. | A field used by readers is not reset on the backward move. |
| `retry_timer` | Retries or timers misbehave: unbounded, no backoff, wrong unit, never fire, fire after the terminal state. | `attempts`, `sleep`, `retry`, schedulers, TTLs, visibility timeouts, Airflow `retries` and `retry_delay`. | Bound, unit or terminal check is missing at the cited line. |
| `error_path` | Failure handling leaves the record in a misleading state (marked done after an exception, swallowed error). | `except`/`catch` blocks, finally clauses, status writes before the risky call. | The status write and the failing call are ordered so a failure leaves the success state. |
| `stale_copy` | A cached or copied state is read as truth after it changed. | Caches, denormalised columns, search indexes, read replicas used for decisions. | A decision reads the copy; the copy's refresh is not tied to the write. |
| `default_created_state` | Records are created in a state that skips required steps (defaults, imports, admin tools). | Column defaults, constructors, bulk loaders, migrations. | The creation path sets a later state or none. |
| `orphan_transition` | Code writes a state no one reads, or reads a state no one writes. | Enum values with only readers or only writers. | Search shows writers without readers, or the reverse. |
| `drifted_copies` | Two definitions of the same states disagree (enum in one service, strings in another, UI labels). | Duplicate enums, string literals, mapping tables. | Two cited definitions differ in values or spelling. |
| `authz_by_state` | Permissions depend on state, and the state check is missing or bypassable. | Actions allowed only in some states; checks in UI but not API. | The API path lacks the state check the UI applies. |

## Distributed lifecycles (state crosses a process, queue, database or repository)

Fill `parts` with one entry per system: `owner` (decides the state),
`projection` (keeps a copy), `executor` (does work because of it),
`external` (outside the estate). Then check:

1. **Single owner.** Exactly one system decides each transition. Two writers
   of the same state in different systems is a finding (`drifted_copies` or
   `check_then_act`).
2. **State and message together.** A database write and a published message
   in one step, without an outbox or transactional publish, can lose either
   (`error_path` or `stuck_state`).
3. **Delivery and duplicates.** Consumers of at-least-once channels (SQS, SNS,
   Kafka, EventBridge, webhooks) must be idempotent (`double_apply`).
4. **Ordering.** Consumers that assume order on channels without it (standard
   SQS, SNS fan-out, parallel Lambda) can apply an older event last
   (`stale_result`).
5. **Value drift.** Every system's list of states and their spelling match
   (`drifted_copies`).
6. **Schema evolution.** Producers adding fields or states that consumers
   reject or mis-handle.
7. **Timeouts and compensation.** A step that waits for another system has a
   timeout and a compensating action (`stuck_state`, `retry_timer`).
8. **Dead letters.** Failed messages go somewhere visible and someone
   re-drives them (`stuck_state`).
9. **Webhooks.** Inbound callbacks are authenticated, idempotent and
   tolerate arriving before the record they refer to.
10. **Read-your-writes.** A user who just changed state is not shown the old
    state from a replica, cache or projection.
11. **Batch and schedule writers.** Jobs and DAG tasks that write state check
    the current state (a nightly job must not cancel an order paid a second
    ago) and are safe to re-run (Airflow retries and backfills).
12. **Cross-repository contract.** The producer and consumer of each message
    agree on the fields and states, with evidence from both repositories.

## Stack signals

**Python services and scripts.** `status =` assignments, `Enum` classes,
SQLAlchemy `with_for_update()`, `version_id_col`, `update(...).where(status=...)`
(conditional update), Django `select_for_update`, `F()` expressions,
`transaction.atomic`, Celery `autoretry_for`, `acks_late`, `tenacity` or
hand-written retry loops, `time.sleep`.

**Airflow.** DAG `schedule` and `catchup` (backfills re-run history),
`retries`, `retry_delay`, `execution_timeout`, `sla`, `depends_on_past`,
sensors (`mode`, `timeout`, `soft_fail`), `trigger_rule` (a task that runs on
`all_done` after a failure), datasets and `TriggerDagRunOperator` chains,
XCom used as state. Every task that writes to a database or bucket must be
idempotent because retries and clears re-run it.

**AWS.** SQS `visibility_timeout` shorter than the handler's runtime (double
processing), missing `redrive_policy` (no dead-letter queue), Lambda
`maximum_retry_attempts` and `on_failure` destinations, partial batch failure
(`ReportBatchItemFailures`), SNS filter policies that silently drop states,
EventBridge rules matching on detail values (value drift), S3 event
notifications (at-least-once, unordered), DynamoDB conditional writes
(`ConditionExpression`) and TTL deletions, Step Functions `Retry`/`Catch`,
Glue job bookmarks.

**Terraform.** The infrastructure is the only place some guarantees are
declared: DLQs, retry counts, timeouts, FIFO queues, content-based
deduplication. Cite the `.tf` line when a finding depends on it, and say
which environment's variables were used.

**JVM services.** `@Transactional` boundaries, `@Version` optimistic locking,
`@Lock`, `@Retryable`, `@Scheduled` jobs, Kafka listener acknowledgement
mode, JPA `@Enumerated(EnumType.ORDINAL)` (reordering an enum changes data).

**JavaScript / TypeScript.** Redux or store state machines in the UI,
optimistic updates without rollback, `async` handlers without awaiting the
write, Express routes that set status without a transaction.
