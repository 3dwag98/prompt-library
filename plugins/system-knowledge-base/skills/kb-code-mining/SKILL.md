---
name: kb-code-mining
description: Mine source code of one or many repositories for functional knowledge - screens and their fields, API endpoints, business rules and validations, data entities and lifecycles, scheduled jobs, events, roles and permissions, reports and notifications - with file and line citations. Runs a deterministic multi-language scanner and then a swarm of code-miner sub-agents over directory slices. Use during a code-first knowledge-base build, or whenever functional behaviour must be recovered from undocumented code.
---

# Code mining

Two layers:

1. **Scanner** (deterministic, fast, no agents): `kbtool scan` reads every
   analysable file of every repository in parallel and emits *candidate
   facts* - each with repository, path, line range, a category and a short
   snippet. It covers Java/Kotlin (Spring MVC/WebFlux, JAX-RS, Micronaut,
   Feign, Retrofit, gRPC, SOAP, JPA/Hibernate, MyBatis, Spring Batch, Quartz,
   Kafka/JMS/RabbitMQ/SQS/SNS/Service Bus), C# (ASP.NET Core / Web API, EF,
   HttpClient, Hangfire, MassTransit), JavaScript/TypeScript (Express, Koa,
   Fastify, NestJS, Next.js, React/Angular/Vue/AngularJS routes and forms,
   axios/fetch/HttpClient, TypeORM/Mongoose/Sequelize/Prisma, kafkajs,
   amqplib, BullMQ), Python (Flask, FastAPI, Django/DRF, SQLAlchemy, Celery,
   Airflow, requests/httpx, pika, boto3), Go, Ruby on Rails, PHP/Laravel, SQL
   (DDL, procedures, seeds), XML (Liquibase, MyBatis, Spring XML, BPMN, WSDL,
   Struts, web.xml, report templates), configuration (YAML, properties, .env,
   JSON) with placeholder resolution, gateways, nginx, Docker, Kubernetes,
   Terraform, contracts (OpenAPI, AsyncAPI, proto, GraphQL, Avro, Pact),
   Gherkin and tests. Secrets in configuration are redacted at extraction.
2. **Code-miner swarm**: analysts read the code slice by slice, confirm or
   reject the candidate facts, and write the functional knowledge the
   patterns cannot see (what a screen is for, what a rule means, the order
   of a flow, the meaning of a status).

Facts are *candidates*. Nothing is reported as confirmed until an analyst has
read the lines - except plain inventory items (endpoints, routes, tables,
jobs) which appear in the report as "machine extracted" until reviewed.

## Run

```bash
kbtool scan [--repos a,b] [--jobs N]     # scan/facts/<repo>.jsonl, scan/context/<repo>.json
kbtool facts --repo <repo> --category endpoint,ui_route --limit 50     # spot check
kbtool plan --phase code [--depth quick|standard|deep] [--target-loc N]
```

The planner splits every repository into slices by directory tree (whole
subtrees when they fit, files of a folder otherwise) so that each packet has
roughly the target lines of code, and orders packets by priority:
infrastructure and contracts, gateways, front ends, core services, batch and
database, libraries. Each packet lists its directories, the file list, and a
pre-filtered facts file for exactly those files. Every analysable file is in
exactly one packet.

Then run the swarm loop (`kb-orchestrator/references/swarm-protocol.md`)
with `references/code-miner-brief.md` as the agents' brief, `check`, and
`merge`.

## Depth guide

| Depth | LOC per packet | Use for |
|---|---|---|
| `quick` | ~40,000 | First look at a very large estate; adjacent systems |
| `standard` | ~15,000 | Default |
| `deep` | ~6,000 | Core repositories, complex domains, deep-dive requests |

Mixed depth: plan `standard`, then re-plan selected repositories with
`--target-loc` after `scan --repos ...`.

## Fact categories

`endpoint`, `route_mount`, `http_client`, `client_base`, `message_producer`,
`message_consumer`, `domain_event`, `ui_route`, `ui_elements`, `form_submit`,
`data_entity`, `data_table`, `data_access`, `repository`, `stored_procedure`,
`job`, `async_task`, `security`, `config_key`, `env_var`, `external_url`,
`db_connection`, `validation`, `business_exception`, `business_constant`,
`status_enum`, `status_transition`, `notification`, `report_export`,
`file_transfer`, `feature_flag`, `gateway_route`, `contract_op`,
`deploy_unit`, `bdd_scenario`, `test_spec`, `workflow_def`.

Useful queries for analysts and for spot checks:

```bash
kbtool facts --packet code-claims-service-003                 # facts of one packet, compact
kbtool facts --repo claims-service --category validation,business_exception,business_constant
kbtool facts --grep "refund|approval" --limit 100
kbtool search "approval limit"                                # facts + KB + documents + Jira
```

## Quality bar for a code packet

* Every screen in the slice: purpose, fields with labels and validations,
  actions and the APIs they call, roles that can use it.
* Every endpoint: purpose in business words, roles, request/response
  fields that matter, business errors.
* Every business rule: one testable sentence, parameters with values and
  where they come from (constant, configuration, database).
* Every status field: states and transitions with triggers.
* Every job, consumer and producer: what it does and when.
* Rejected facts (commented code, tests, dead code) are reported as
  `fact_verdicts`, so the report does not show them.
* Anything unclear is labelled and asked, never guessed.
