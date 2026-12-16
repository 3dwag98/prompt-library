---
name: kb-census
description: Inventory and profile every repository of a multi-repository software estate (languages, frameworks, entry points, contracts, deployable units, data migrations, UI bundles, documentation) as the first phase of a code-first knowledge-base build. Use when starting to document or map an existing system, or when the estate's repositories, their roles and their technology need to be established before deeper analysis.
---

# Census - what is in the estate

The census establishes the map before anyone reads code in depth: which
repositories exist, what each one is (front end, service, gateway, batch,
database, library, infrastructure), what it is built with, how it is
deployed, and which names other systems use for it. Those names
(application names, service names, hostnames) are what the integration
stitcher later uses to resolve calls between repositories.

Toolkit: `python3 <skills>/kb-orchestrator/scripts/kbtool.py --workspace <ws> ...`
(see `kb-orchestrator/SKILL.md` for paths and the overall flow).

## 1. Machine census (deterministic)

```bash
kbtool init      # discovers repositories from kb.config.json, refuses a workspace inside a repository,
                 # records a read-only snapshot (commit, branch, dirty flag, status hash)
kbtool census    # per repository: census/repos/<repo>.json + census/files/<repo>.jsonl, summary census/census.json
```

The profile contains: file and line counts per language (generated, vendored
and binary files excluded and listed under `skipped`), frameworks detected
from manifests and imports, build modules, npm scripts, entry points,
contracts (OpenAPI, WSDL, proto, GraphQL, AsyncAPI, Avro, Pact), deployables
(Dockerfiles, Kubernetes, Helm, compose, serverless, Terraform), i18n
bundles, migrations, in-repo documentation, CODEOWNERS teams (team handles
only), aliases (application and service names) and an inferred repository
type with the reasons for it.

Look at `census/census.json` and report to the requester: repositories, type,
role, LOC, main frameworks. Fix wrong roles in `kb.config.json` now - roles
steer packet priority.

## 2. Repository-profiler swarm

```bash
kbtool plan --phase census
kbtool next --phase census --n 8     # then one sub-agent per packet, in parallel
kbtool check --phase census
kbtool merge
kbtool stitch && kbtool merge      # aliases found by profilers now resolve more cross-repository calls
```

Agents follow `references/repo-profiler-brief.md`. It is a light pass
(README, manifests, entry points, configuration, a sample of facts) whose
output is one `systems` entity per repository - business purpose,
runtime units (`components`), names used by other systems - plus glossary
terms and open questions about ownership or purpose.

Run the profiler swarm on large estates, or when repository names say
little about what the code does. On small estates (under about 10
repositories) you may skip it: code miners will describe systems too.

## Classification hints

| Inferred type | Typical signals |
|---|---|
| `frontend-web-app` | React / Angular / Vue / Svelte manifests, routes, components, i18n bundles |
| `api-gateway` | Spring Cloud Gateway / Zuul / Ocelot / nginx / Kong configuration dominates |
| `backend-service` | Web framework + controllers / handlers + data access |
| `full-stack-application` | Server and UI in one repository |
| `server-rendered-web-app` | MVC views / templates (JSP, Thymeleaf, Razor, Django templates, ERB) |
| `batch-worker` | Schedulers, CronJobs, job frameworks, no inbound HTTP |
| `database` | DDL, procedures, migrations only |
| `mainframe-application` | COBOL, JCL, copybooks |
| `infrastructure` | Terraform / Helm / Kubernetes with little code |
| `library` | Packaged module with no entry point |

The inferred type is a hint; profiler agents correct it in their output
(`kind` on the system entity).
