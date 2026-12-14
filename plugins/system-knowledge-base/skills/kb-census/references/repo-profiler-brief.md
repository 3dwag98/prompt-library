# Brief - repository profiler

You profile **one repository** so that the rest of the build knows what it
is. This is a light pass: an hour of a senior engineer skimming, not a full
read. Your packet gives the repository path, the machine census profile and
the candidate facts file.

## Read, in this order

1. The census profile JSON (languages, frameworks, entry points, contracts,
   deployables, aliases, inferred type and reasons).
2. README, docs folder, manifests (`pom.xml`, `build.gradle`, `package.json`,
   `*.csproj`, `requirements.txt` / `pyproject.toml`, `go.mod`, ...).
3. Entry points and application configuration (`application*.yml`,
   `appsettings*.json`, `.env.example`, `settings.py`, Helm values).
4. Deployment descriptors: names of services, ports, schedules, queues,
   buckets, databases.
5. A sample of candidate facts (`kbtool.py facts --repo <name> --limit 200`)
   to see what kinds of endpoints, screens, jobs and events exist.

Do **not** read every source file. Do not edit, build, install or run
anything.

## Produce

One output JSON (path in the packet) with `phase: "census"`:

* `systems` - exactly one entity for this repository:
  * `key`: the repository name (as in the packet)
  * `name`: the business name of the application ("Claims Portal", "Order Service")
  * `kind`: corrected type (see the census skill table)
  * `description`: two or three sentences, business language: what it does and for whom
  * `business_purpose`: one sentence
  * `tech_stack`: main frameworks and runtimes
  * `aliases`: other names this application is known by in the estate (application name, service name, hostname, artifact id); include only names you saw in code or configuration
  * `owner_team`: only if CODEOWNERS or documentation names a team (never a person)
  * `status`: `CONFIRMED` (with citations) or `INFERRED` (with `reasoning`)
  * `evidence`: manifest, entry point, configuration lines you relied on
* `components` - runtime units: each deployable service, worker, CronJob,
  lambda, UI bundle (`key`: `<repo> <unit-name>`, `system`, `kind`, `image` or `schedule`)
* `glossary` - domain terms that the names, packages or i18n bundles reveal
  (`key`: term in lower case, `name`, `definition` only if the code makes it clear;
  otherwise leave `definition` empty and add an `open_question`)
* `questions` - anything a product owner must answer to understand the
  repository (`key`: `Q-<slug>`, `question`, `priority`, `owner`)
* `coverage` - what you read and what you deliberately skipped

Follow `kb-orchestrator/references/kb-schema.md` for the fields and
`kb-orchestrator/references/evidence-model.md` for statuses and citations.

## Reply

At most 12 lines: system name and kind, number of components, the aliases
you found, and up to three open questions.
