# Discovery strategies - recovering functional knowledge from code

Assume the system is undocumented, or that the few documents that exist are
out of date. Everything below is a way to recover business meaning from
artefacts that the code itself contains. Use them in roughly this order of
reliability.

## 1. Contracts and infrastructure first

Read what the estate declares before reading what it does.

* **API contracts**: OpenAPI / Swagger, WSDL, GraphQL schemas, protobuf,
  AsyncAPI, Avro schemas, Pact files. They name operations, payloads and
  often carry descriptions written by the original developers.
* **Deployment descriptors**: docker-compose, Kubernetes / Helm, Terraform,
  serverless and CI files name the runtime units, their hostnames, schedules
  (CronJobs), queues, buckets and databases. Service names in these files are
  the aliases other repositories use to call them.
* **Gateway and proxy routes** (Spring Cloud Gateway, Zuul, Ocelot, nginx,
  Kong, API Management exports) map public paths to back-end services: the
  front door of the estate.
* **Database migrations** (Flyway, Liquibase, Alembic, EF, Rails, raw DDL):
  the authoritative data model, including constraints that encode business
  rules (`CHECK (quantity > 0)`, `NOT NULL`, unique keys, foreign keys).

## 2. The user's vocabulary lives in the front end

* **i18n / resource bundles** (`messages*.properties`, `en.json`, `.resx`,
  `.po`): screen titles, field labels, button captions, validation and error
  messages in business language. They are the best source for glossary terms
  and for naming screens the way users do.
* **Routes** (React Router, Angular, Vue, Next.js pages, AngularJS states,
  server-side controllers returning views): the screen inventory.
* **Forms**: input names, `required`, min/max, patterns, select options and
  disabled conditions are business rules as the user experiences them.
* **Menu and navigation configuration**: grouping of screens into business
  areas; role checks on menu items reveal permissions.

## 3. Business rules hide in predictable places

* Validation annotations and schemas (Bean Validation, FluentValidation,
  Joi/Yup/Zod, pydantic, Rails validations, JSON Schema).
* Exceptions thrown with business messages (`throw new BusinessException("...")`,
  `raise ValidationError(...)`): each message usually states a rule.
* Constants and enums: limits (`MAX_`, `_LIMIT`, `_THRESHOLD`, `_DAYS`), status
  enums (lifecycles), type codes (product, channel, region).
* `if` / `switch` chains on status, type, amount, date or role fields.
* Configuration values with business meaning (`unpaid-cancel-hours`,
  feature flags, rate tables) and database seed data (reference tables,
  default parameters).
* Stored procedures, triggers and views in SQL repositories.
* Rule engines and decision tables (Drools `.drl`, DMN, BPMN, spreadsheets
  loaded at start-up).

## 4. Lifecycles and processes

* Status enums plus every assignment to the status field give the state
  machine; the methods that perform each transition give the triggers.
* Scheduled jobs (cron annotations, Quartz, Kubernetes CronJobs, Celery beat,
  Airflow DAGs) are the "the system does X every night" steps nobody
  documents.
* Message producers and consumers connect steps across services; the topic
  or queue name is the join key.
* Workflow definitions (BPMN, Step Functions, Temporal, Camunda) are
  processes written down; read them first when present.
* Follow one business object end-to-end: where it is created (screen ->
  API), changed (service methods, jobs, consumers), read (reports, exports)
  and archived or deleted.

## 5. Tests and examples are executable specifications

* BDD feature files (Gherkin) are business scenarios verbatim.
* Test names (`shouldRejectRefundAboveLimit`, `@DisplayName`, `it('...')`) and
  fixtures state expected behaviour, including edge cases.
* Contract tests (Pact) document consumer expectations between systems.
Tests are read-only evidence: never run them.

## 6. History as a bridge to intent

* Commit messages that reference Jira keys connect tickets to the files that
  implemented them (`git/trace.json`). A ticket marked done with no commit
  trace is a finding.
* Frequently changed files ("hot spots") are where business change happens;
  prioritise them in deep dives.
* Never record author names or e-mails from history.

## 7. Integration discovery across repositories

Resolve every outbound call to a target before calling it external:

1. Named clients (Feign `name`, Refit/Retrofit interfaces, gRPC stubs,
   generated OpenAPI clients) -> service alias.
2. Service aliases from `spring.application.name`, package names, compose and
   Kubernetes service names, Helm release names, `aliases` in the config.
3. Hostnames (including Kubernetes DNS `svc.namespace.svc.cluster.local`) ->
   alias.
4. Base URLs in configuration (`*.base-url`, `*_HOST`, `*_ENDPOINT`), with
   placeholders resolved from properties and environment files.
5. Gateway routes -> back-end service.
6. Route template matching (`/orders/{id}` vs `/orders/:orderId`) with
   method, preferring exact over suffix matches; ties across repositories are
   ambiguous and become questions.
7. Shared database tables, shared files / buckets / SFTP paths, and shared
   contracts are integrations too, even without a direct call.

Anything left over is an external system (named by host) and gets an open
question for its owner.

## 7a. Python, Airflow and AWS estates (infrastructure in Terraform)

Many estates are mostly Python: services, Lambda functions, Airflow DAGs and
Glue/Spark jobs, wired together by AWS resources declared in Terraform. The
code alone does not say which queue a function reads or which bucket triggers
which job; the infrastructure does. Work from both sides.

1. **Terraform first for wiring.** The stitch step parses the `.tf` files
   (variables, `terraform.tfvars` / `*.auto.tfvars`, locals, local modules)
   into a registry of resources and their wiring: event-source mappings, S3
   notifications, SNS subscriptions, EventBridge rules and targets, API
   Gateway routes and integrations, Step Functions definitions, dead-letter
   queues, MWAA environments. Resource names are resolved with the variable
   file of the environment noted in the report; other environments may
   differ.
2. **Map compute to code.** Lambda `filename` / `source_dir` / `handler`,
   ECS image names and container environment, Glue `script_location` and
   the MWAA DAG bucket tell which repository's code runs where. The registry
   records the mapping with a confidence; low confidence is a question.
3. **Resolve SDK calls.** `boto3` / AWS SDK calls name resources through
   environment variables (`os.environ["QUEUE_URL"]`); the registry links the
   variable to the resource through the function's or task's `environment`
   block. A call that resolves becomes an integration with a resource and
   infrastructure evidence (`aws-wiring` match).
4. **Derived entry points.** API Gateway routes become API entries in the
   handler's system; EventBridge schedules become jobs. They cite both the
   `.tf` line and the handler.
5. **Airflow.** Each DAG becomes a job with its schedule (cron, preset,
   timedelta, dataset, manual), tasks and task order. Cross-DAG dependencies
   come from `ExternalTaskSensor`, `TriggerDagRunOperator` and datasets; a
   DAG that only assumes another finished (time offset, no sensor) is a
   finding. Operators that call AWS (Glue, Lambda, S3, Athena, Redshift) are
   integrations from the DAG's repository.
6. **Data ownership.** Tables, buckets, queues and DynamoDB tables get an
   owner (the system that declares or solely writes them), writers and
   readers. Shared writers are findings for the context phase.
7. **Python specifics.** FastAPI / Flask / Django routes, Celery tasks,
   SQLAlchemy and Django models, Pydantic models (request/response shapes),
   `click` / `argparse` entry points, `if __name__ == "__main__"` scripts,
   configuration via `os.environ` and settings modules.

## 8. When documents exist

Treat every sentence as a claim to test, not a fact. Extract claims, search
the code for each, and label them `CORROBORATED`, `CONFLICT` or `DOC_ONLY`.
Prefer approved and recent documents when two documents disagree, but the
code still decides what the system does today.

## 9. Stop rules

Stop following a trail and record an `UNRESOLVED` item with a question when:

* the call leaves the repositories provided (library without source,
  external host, mainframe transaction, vendor SaaS);
* behaviour depends on runtime data you cannot see (rule tables in a
  database, feature flags set per environment, dynamic class loading);
* the code path is reflective or generated and the generator input is absent.
