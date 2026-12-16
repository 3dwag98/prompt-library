---
name: kb-integration-mapping
description: Map how the repositories of an estate, and the systems outside it, talk to each other - HTTP/REST, SOAP, gRPC, messaging, shared databases, file transfers and contracts - and confirm every connection in code on both sides. Use when building a functional knowledge base that must show upstream and downstream systems, or when someone asks "what calls this service", "who consumes this topic", "which systems share this table" or "where does this file go". Part of the system knowledge base suite; normally driven by kb-orchestrator.
---

# Integration mapping

A product owner needs to know which systems feed theirs, which systems depend
on it, what business data crosses each boundary and what happens when the
other side is down. Nothing in the code says that in one place: a client in
repo A calls a URL built from a property, the property resolves to a gateway
route, the route forwards to a controller in repo B. This skill joins those
pieces deterministically first, then sends tracers to confirm each join in
code on both sides.

All commands below are `python3 <skills>/kb-orchestrator/scripts/kbtool.py
--workspace <ws> ...`. The workspace must already have run `census` and
`scan` (see kb-orchestrator).

## Step 1 - stitch (deterministic, seconds to minutes)

```
kbtool.py stitch
```

Reads every scanned fact and writes `stitch/links.json` and
`stitch/summary.json`. One link per observed interaction:

| Link kind | How it is joined |
|---|---|
| `http` | Outbound call (RestTemplate, WebClient, Feign, HttpClient, fetch/axios, requests, Retrofit, Go `net/http` ...) -> base URL from code or configuration -> repository by alias, host or service name -> endpoint by method and normalised path (path params become `{}`). Calls through an API gateway are routed via the gateway's route table (`via_system`). |
| `grpc` | Client stub service name -> repository that implements the service. |
| `soap` | Endpoint URL or WSDL location -> repository publishing it. |
| `message` | Producer and consumer on the same broker family and channel (Kafka topic, RabbitMQ exchange/queue, JMS destination, SQS/SNS, Pub/Sub, Service Bus, NATS, BullMQ ...). One-sided channels stay as `no-consumer-in-estate` / `no-producer-in-estate`. |
| `database` | Two repositories with connections to the same database (`shared-database`), or touching the same table, where the writer points at the reader (`shared-table`). |
| `file` | Two repositories using the same transfer target or bucket (`shared-storage`). SFTP/FTP/S3/SMB hosts that appear only in configuration become links to an external system. |
| `contract` | Pact files that name a consumer and a provider. |

Each link records `match` (how it was joined) and `confidence`:

* `high`: name and endpoint both match (`client-name+exact`, `service-name`,
  `external-host`).
* `medium`: system found but no endpoint (`...+no-endpoint-match`),
  gateway routing, shared table, configuration host with a transfer client.
* `low`: `ambiguous` (several candidate endpoints), `no-match`,
  `unresolved-target` (URL built at run time) or configuration URL only.

Low-confidence links are leads, not facts. They are exactly what the
tracer swarm resolves.

### Teaching the stitcher names

Repositories are rarely called the way clients refer to them. Add aliases
in `kb.config.json` (`repos[].aliases`) or let the census profilers learn
them (`systems[].aliases` in the KB). Then re-run `stitch` and `merge`.
Hosts of systems with no code go under `external_systems`, so that links get
a readable name rather than a bare host.

## Step 2 - integration tracer swarm

```
kbtool.py plan --phase integration
kbtool.py next --phase integration --n 8
```

Links are grouped by system pair (and per broker for messaging), at most 40
links per packet. Spawn one general-purpose agent per packet with the
prompt `Read and execute packet <path>`. Each agent follows
`references/integration-tracer-brief.md` and writes one JSON file. Then:

```
kbtool.py check --phase integration --finalize
kbtool.py merge
```

Merge turns every stitched link into a baseline integration entity
(`verification: scan`). Tracer output for the same key replaces the
baseline's descriptive fields and lifts it to agent-confirmed status.

## What a finished integration looks like

| Field | Example |
|---|---|
| `key` | `order-service->inventory-service:http:GET /api/stock/{}` |
| `name` | Stock availability check |
| `from` / `to` / `direction` | order-service -> inventory-service, outbound request/response |
| `trigger` | Each new order, before it is saved |
| `data_exchanged` | SKU in; available quantity out |
| `error_handling` | No timeout or retry configured; any error rejects the order |
| `status` | `CONFIRMED`, citing the client call and the receiving route |

## Coverage rules

* Every non-core system that appears in the landscape must have at least one
  integration with a stated direction. Otherwise it is either noise (drop it
  with a rejected fact verdict) or an open question.
* Every external system (`ext:` prefix) needs an open question: who owns it,
  what the contract is, and what the SLA is.
* Shared databases are integrations. Two services writing the same table is
  a risk worth a highlight.
* When the call target is computed at run time, say so (`UNRESOLVED`, with the
  expression cited) instead of guessing.

## Files

| Path | Content |
|---|---|
| `stitch/links.json` | All links with from/to facts (repo, path, line) |
| `stitch/summary.json` | Counts per kind and match type, unresolved calls |
| `packets/integration/<id>.links.json` | The links assigned to one tracer |
| `raw/integration/<id>.json` | Tracer output |
