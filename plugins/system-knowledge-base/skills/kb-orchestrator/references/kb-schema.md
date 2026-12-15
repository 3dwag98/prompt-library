# Knowledge-base schema and analyst output contract

Every analyst writes exactly one JSON file (the path is in its packet) and
validates it with `kbtool.py check-output <file>` before replying. The merge
step folds all outputs, plus the machine-extracted baseline, into
`kb/kb.json`, from which the HTML report is built.

## Output file

```json
{
  "phase": "code",                       // census | code | integration | docs | jira | capability | process | lifecycle | context | verify | narrative
  "packet": "code-order-service-001",    // the packet id
  "summary": "one or two sentences",
  "entities": {                           // collection -> list of entities (any subset of the collections below)
    "rules": [ { ... } ],
    "screens": [ { ... } ]
  },
  "fact_verdicts": [                      // code phase: what you did with the machine-extracted candidate facts
    {"fact": "F-1a2b3c4d5e", "verdict": "confirmed"},
    {"fact": "F-9f8e7d6c5b", "verdict": "rejected", "note": "commented-out route"},
    {"fact": "F-0a1b2c3d4e", "verdict": "corrected", "note": "path is /v2/orders after class prefix"}
  ],
  "verdicts": [ ... ],                    // verify phase only, see below
  "narrative": { ... },                   // narrative phase only, see below
  "coverage": {"read": ["src/main/java/**"], "skipped": ["src/generated/**"], "notes": "why anything was skipped"}
}
```

## Common entity fields

| Field | Meaning |
|---|---|
| `key` | Natural key (below). The same thing must get the same key from every analyst; `kbtool.py id <collection> <key>` shows the resulting id. |
| `name` | Short business name (sentence case). |
| `status` | One of the six evidence statuses (see evidence-model.md). Not required for documents, jira, questions, anomalies, glossary. |
| `evidence` | List of citations. Required unless `UNRESOLVED`. |
| `reasoning` | Required for `INFERRED`. |
| `conflict` | Required for `CONFLICT`: what the code does instead. |
| `open_question` | Optional: a question for the owner. |
| `refs` | Links to other entities: `{"collection": ["key or id", ...]}`. Use natural keys or ids. |

Write business language in `name`, `description`, `statement`, `purpose`.
Keep code names in technical fields (`handler`, `table`, `code_identifiers`).

## Collections, natural keys and specific fields

| Collection | Natural `key` | Specific fields |
|---|---|---|
| `systems` | repository name, or `ext:<host-or-name>` for external | `role`, `kind`, `description`, `business_purpose`, `tech_stack`, `owner_team`; engineering guide (context phase): `conventions`, `change_guide`, `extension_points`, `testing`, `operations` [{`symptom`, `checks`, `likely_causes`, `action`}] |
| `components` | `<system> <unit-name>` | `system`, `kind` (service, worker, cronjob, lambda, ui-bundle, serverless function, container service, Glue job, Airflow environment), `image`, `schedule` |
| `capabilities` | `CAP-<slug>` | `level` (1 or 2), `parent`, `description`, `systems`, `actors`, `features` [{`name`, `description`, `refs`}] |
| `processes` | `PRC-<slug>` | `description`, `trigger`, `actors`, `systems`, `steps`, `exceptions`, `state_changes`, `outcome`, `frequency`, `sla` |
| `screens` | `<system> <route>` (route as in code, e.g. `/orders/:id`) | `system`, `route`, `component`, `purpose`, `roles`, `fields` [{`name`, `label`, `type`, `required`, `validation`}], `actions` [{`label`, `api`, `navigates_to`}], `messages` |
| `apis` | `<system> <METHOD> <path>` | `system`, `method`, `path`, `purpose`, `roles`, `request` {`fields`}, `response` {`fields`}, `errors`, `handler` |
| `integrations` | `<from>-><to>:<kind>:<detail>` | `from`, `to`, `kind` (http, grpc, soap, message, database, file, invoke, dependency, contract), `direction`, `trigger`, `data_exchanged`, `error_handling`, `method`, `path`, `channel`; from infrastructure: `resource`, `target_resource`, `wiring`, `service`, `filter`; from DAGs: `dag_from`, `dag_to`, `dependency` |
| `channels` | `<broker>:<name>` | `name`, `broker`, `producers`, `consumers`, `payload`, `description` |
| `entities` | `<system> <table-or-collection>` | `system`, `table`, `business_meaning`, `fields` [{`name`, `type`, `key`, `required`, `relation`, `target`, `meaning`}], `references` |
| `state_machines` | `<system> <EnumOrField>` (distributed: `estate <name>`) | `kind` (explicit, implicit, distributed, pipeline, ui), `system`, `entity`, `field`, `carriers`, `states` (names or {`name`, `initial`, `terminal`, `max_dwell`}), `transitions` [{`from`, `to`, `trigger`, `guard`, `guard_enforcement`, `writers`, `emits`, `evidence`, `status`}], `readers`, `invariants`, `parts` [{`system`, `role`, `machine`, `note`}], `testing`, `observability`, `debugging`, `change_guide` |
| `rules` | `BR-<slug>` | `statement` (one testable sentence), `category` (validation, calculation, eligibility, authorization, workflow, limit, notification, data-retention), `parameters` [{`name`, `value`, `source`}], `system`, `rationale` |
| `jobs` | `<system> <job-name>` | `system`, `schedule`, `schedule_human`, `does`, `scheduler`, `handler`; Airflow DAGs: `dag_id`, `schedule_kind` (cron, preset, timedelta, dataset, manual), `tasks` [{`task_id`, `operator`}], `task_edges`, `datasets` |
| `roles` | role name as in code, upper case (`CLERK`) | `description`, `systems`, `source` |
| `reports` | `<system> <kind> <name>` | `kind` (report, export, notification, email, sms, file), `format`, `audience`, `description`, `system` |
| `configs` | `<system> <key>` | `key`, `value` (never secrets), `kind` (feature-flag, limit, schedule, endpoint, toggle), `description` |
| `glossary` | the term, lower case | `definition`, `synonyms`, `code_identifiers` |
| `documents` | the document id (`DOC-001`) | `summary`, `topics`, `audience`, `currency` |
| `doc_claims` | `CLM-<slug>` | `doc`, `section`, `quote`, `statement`, `category` (rule, process-step, role, screen, report, interface, sla, data), `refs` to the entities it talks about |
| `jira` | issue key (`ORD-101`) | `capability`, `refs`, `acceptance_criteria`, `note` |
| `questions` | `Q-<slug>` (any stable slug) | `question`, `priority`, `owner`, `why`, `detail`, `about` (ids) |
| `anomalies` | `ANM-<slug>` | `description` (dead code, unreachable states, duplicated logic, inconsistent limits) |
| `findings` | `FND-<slug>` | `label` (confirmed, likely, smell), `class` (lifecycle risk taxonomy), `impact` (money, data-integrity, security, user-visible, ops-only, cosmetic), `lifecycle`, `system`, `statement`, `sequence` [{`step`, `at`, `evidence`}], `unverified_step`, `fix`, `regression_test`, `detect_in_prod` |
| `contexts` | `CTX-<slug>` | `description`, `systems`, `capabilities`, `owned_data`, `language`, `relations` [{`to`, `pattern`, `direction`, `coupling`, `via`, `notes`}] |
| `decisions` | `ADR-<slug>` | `decision`, `context`, `consequences`, `systems`, `alternatives` |
| `resources` | Terraform address (machine-made; analysts may enrich) | `service`, `kind`, `name`, `address`, `system` (whose code runs on it), `map_confidence`, `env_bindings`, `wiring`, `attributes` (never sensitive values) |

### Process steps

```json
{"n": 4, "actor": "CLERK", "system": "order-service",
 "action": "Requests current stock for the SKU from Inventory",
 "screen": "order-web /orders/new", "api": "order-service POST /api/orders", "rule": "BR-stock-availability",
 "integration": "order-service->inventory-service:http:GET /api/stock/{}", "entity": "order-service orders",
 "decision": "Available stock lower than quantity?",
 "branches": [{"condition": "yes", "outcome": "Order rejected with 'Insufficient stock'"}],
 "status": "CONFIRMED", "evidence": [ ... ]}
```

`api` and `integration` decide the arrows in the sequence diagram: a step that
calls another system's API or integration is drawn from the step's system to
the receiving system.

### Verify phase output

```json
"verdicts": [
  {"id": "BR-refund-approval-limit", "collection": "rules", "verdict": "verified", "notes": "limit 500 at app/main.py:5"},
  {"id": "PRC-place-order", "collection": "processes", "verdict": "corrected", "notes": "steps 5 and 6 are in the opposite order",
   "corrections": {"steps": [ ... ]}},
  {"id": "SCR-order-web-orders-param", "collection": "screens", "verdict": "refuted", "notes": "route is commented out"},
  {"id": "API-...", "collection": "apis", "verdict": "insufficient", "notes": "handler delegates to a library not in scope"}
]
```

### Narrative phase output

```json
"narrative": {
  "executive_summary": "Two to four short paragraphs separated by blank lines. Cite entities as [BR-refund-approval-limit].",
  "system_purpose": "One paragraph: what the system does and for whom.",
  "highlights": ["One sentence per key finding, citing [IDs]."],
  "intros": {"landscape": "...", "capabilities": "...", "processes": "...", "screens": "...", "roles": "...", "rules": "...",
             "data": "...", "integrations": "...", "apis": "...", "jobs": "...", "config": "...", "docs": "...", "jira": "...",
             "glossary": "...", "questions": "...", "repos": "..."}
}
```

`[ID]` references in narrative text become links in the report.

## Merge behaviour

* Entities with the same collection and key are merged: evidence, refs and
  list fields are unioned; scalar fields from later phases override earlier
  ones (census < code < integration < docs < jira < capability < process <
  lifecycle < context < verify).
* Status is recomputed from the merged evidence: a conflict anywhere makes
  the entity `CONFLICT`; code plus document evidence gives `CORROBORATED`.
* Document claims linked with `refs` attach their document evidence to the
  entities they confirm, or record a conflict on them.
* `rejected` fact verdicts remove scan-only entities created from those facts.
* Ids are deterministic (`kbtool.py id`), so re-running a phase updates entities in place.
