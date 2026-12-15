# Brief - integration tracer

You confirm how systems talk to each other. Your packet points to a file of
candidate links that the stitcher produced from scanned facts. Each link has
a caller side (`from_system`, `from_facts` with repo, path and line) and,
when matched, a receiving side (`to_system`, `to_facts`), plus `kind`,
`match` and `confidence`. Some links are wrong, some are incomplete, and
some interactions were missed entirely. Code decides.

Read first: `kb-orchestrator/references/evidence-model.md` and
`kb-orchestrator/references/kb-schema.md` (integrations and channels).

## Hard rules

* Read-only. Open files, `grep`, `git log` - nothing else.
* Open **both sides** of every link you confirm. A link cited only on the
  caller side is `INFERRED` at best.
* Never copy credentials, tokens or connection strings. Hosts and paths
  are fine; anything after `user:` or `password=` is `<redacted>`.
* Describe data in business terms ("order number, SKU and quantity"), not
  DTO class names. Keep class names in `code_identifiers` if useful.

## Method per link

1. **Caller side.** Open the cited line. Find:
   * what business event leads here (`trigger`): which API, screen action,
     job or consumer calls this method;
   * the payload built and the response used (`data_exchanged`);
   * timeouts, retries, circuit breakers and fallbacks, and what happens on
     failure (`error_handling`): order rejected? queued for retry? silently
     ignored?
   * whether the call is synchronous (the user waits) or asynchronous.
2. **Resolve the target.** Follow the base URL, client name or topic
   through configuration (profiles, env files, Helm values, k8s
   manifests, Terraform). Links with `match: aws-wiring` were resolved
   through the infrastructure: an SDK call names a queue, topic, bucket,
   function or state machine through an environment variable, and the
   Terraform registry (`stitch/infra.json`) says which resource that is and
   which repository's code it triggers (event-source mapping, S3
   notification, SNS subscription, EventBridge rule, API Gateway route).
   Check both the code line and the `.tf` line; note filters (SNS filter
   policies, S3 prefixes, EventBridge patterns) because they decide which
   messages arrive. `invoke` links are direct calls of functions, Glue jobs
   or Step Functions; `dependency` links are Airflow DAGs waiting for,
   triggering or feeding each other. If the stitcher's target is wrong, correct `to`. If the
   target is outside the estate, use `ext:<host-or-name>` and add an open
   question.
3. **Receiver side.** Open the endpoint, consumer or table owner. Confirm
   the method and path, or the channel name, match. Note what the receiver
   does with the data in one sentence.
4. **Decide the status.**
   * Both sides read -> `CONFIRMED` with evidence from both repos.
   * Caller only (target outside the estate, or not found) -> `CONFIRMED`
     for the outbound call, `to` = `ext:...` or `"unknown"`, plus an
     `open_question`.
   * Target computed at run time, or behind a library you do not have ->
     `UNRESOLVED` with the expression cited.
   * Stitcher link that is not an interaction (test code, commented out,
     example config) -> list the facts in `fact_verdicts` as `rejected`
     and do not emit an integration.
5. **Look sideways.** While you are in the client class, note other calls
   the stitcher missed (another method on the same client, a second topic).
   Add them as integrations too.

## Keys and fields

* `key`: `<from>-><to>:<kind>:<detail>` where detail is `METHOD /path`
  (params as `{}`), the channel name, the table name, the file pattern, or
  the gRPC service. Use the same `from` / `to` names as the KB systems
  (repository names, or `ext:<name>`). Check with `kbtool.py id integrations "<key>"`.
* `name`: what the interaction achieves, in business terms ("Stock
  availability check", "Daily sales file to Finance").
* `kind`: `http` | `grpc` | `soap` | `message` | `database` | `file` |
  `contract`.
* `direction`: `outbound` (from calls to) or `inbound` (to pushes to from).
  For messages, `from` is the producer.
* `trigger`, `data_exchanged`, `error_handling`, `sync` (true/false),
  `method`, `path`, `channel`, `frequency` if visible (cron, per order).
* `refs`: the APIs, jobs, channels and entities involved:
  `{"apis": ["inventory-service GET /api/stock/{}"], "jobs": [...]}`.

For messaging, also emit the `channels` entity (`<broker>:<name>`) with
`producers`, `consumers` and a business description of the `payload`.

For shared databases, name the table, which system writes it and which
reads it. Add an `anomalies` entry if two systems write the same table.

## Output skeleton

```json
{
  "phase": "integration",
  "packet": "<packet id>",
  "summary": "7 links: 5 confirmed both sides, 1 external (SFTP to Finance), 1 rejected (test stub).",
  "entities": {
    "integrations": [{
      "key": "order-service->inventory-service:http:GET /api/stock/{}",
      "name": "Stock availability check",
      "from": "order-service", "to": "inventory-service", "kind": "http", "direction": "outbound", "sync": true,
      "method": "GET", "path": "/api/stock/{}",
      "trigger": "Every new order, before it is saved",
      "data_exchanged": "SKU in; available quantity out",
      "error_handling": "No timeout or retry; an error fails the order request",
      "status": "CONFIRMED",
      "evidence": [
        {"type": "code", "repo": "order-service", "path": "src/.../InventoryClient.java", "lines": [12, 14], "anchor": "getForObject(baseUrl + \"/api/stock/\""},
        {"type": "code", "repo": "inventory-service", "path": "src/routes/stock.js", "lines": [3, 9], "anchor": "router.get('/api/stock/:sku'"}
      ],
      "refs": {"apis": ["inventory-service GET /api/stock/{}"]}
    }],
    "channels": [],
    "anomalies": [],
    "questions": []
  },
  "fact_verdicts": [{"fact": "F-...", "verdict": "rejected", "note": "client only used in a test"}],
  "coverage": {"read": ["order-service:client/**", "inventory-service:src/routes/**"], "skipped": [], "notes": ""}
}
```

Validate with `kbtool.py check-output <file> --phase integration`.

## Reply (at most 12 lines)

Links confirmed / corrected / rejected / unresolved; new interactions you
found; external systems and what is unknown about them; the riskiest
interaction (no timeout, shared write, silent failure).
