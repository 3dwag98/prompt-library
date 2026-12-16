"""Phase 1 - repository census.

Inventories every repository: languages and line counts, build manifests and
the frameworks they declare, entry points, deployables, contracts, i18n
bundles, tests, documentation found inside the repo and the names under which
other systems may address this repository (service aliases). Read-only."""

import json
import os
import re
from collections import Counter, defaultdict

from .snapshot import repo_stamp
from .common import (
    SOURCE_LANGS, file_language, git_stamp, now_iso, read_text, walk_repo, write_json, write_jsonl, count_lines,
)

# (label, ecosystem, regex) - matched against manifest text of the ecosystem.
FRAMEWORK_SIGNATURES = [
    # JVM
    ("Spring Boot", "jvm", r"spring-boot"),
    ("Spring Web MVC", "jvm", r"spring-boot-starter-web\b|spring-webmvc"),
    ("Spring WebFlux", "jvm", r"spring-boot-starter-webflux|spring-webflux"),
    ("Spring Cloud OpenFeign", "jvm", r"openfeign"),
    ("Spring Cloud Gateway", "jvm", r"spring-cloud-starter-gateway"),
    ("Netflix Zuul", "jvm", r"zuul"),
    ("Spring Cloud Stream", "jvm", r"spring-cloud-stream"),
    ("Spring Data JPA / Hibernate", "jvm", r"spring-boot-starter-data-jpa|hibernate-core|hibernate-entitymanager"),
    ("Spring Data MongoDB", "jvm", r"spring-boot-starter-data-mongodb|mongodb-driver"),
    ("Spring Kafka", "jvm", r"spring-kafka|kafka-clients"),
    ("RabbitMQ (Spring AMQP)", "jvm", r"spring-boot-starter-amqp|spring-rabbit|amqp-client"),
    ("JMS / ActiveMQ / IBM MQ", "jvm", r"spring-jms|activemq|artemis|com\.ibm\.mq|mq-jms"),
    ("Spring Batch", "jvm", r"spring-batch|spring-boot-starter-batch"),
    ("Spring Security", "jvm", r"spring-boot-starter-security|spring-security"),
    ("Spring Integration", "jvm", r"spring-integration"),
    ("Apache Camel", "jvm", r"camel-"),
    ("Quartz Scheduler", "jvm", r"quartz"),
    ("JAX-RS (Jersey / RESTEasy)", "jvm", r"jersey|resteasy|jakarta\.ws\.rs|javax\.ws\.rs"),
    ("Quarkus", "jvm", r"io\.quarkus"),
    ("Micronaut", "jvm", r"io\.micronaut"),
    ("MyBatis", "jvm", r"mybatis"),
    ("Liquibase", "jvm", r"liquibase"),
    ("Flyway", "jvm", r"flyway"),
    ("Apache POI (Excel)", "jvm", r"poi-ooxml|<artifactId>poi</artifactId>"),
    ("JasperReports", "jvm", r"jasperreports"),
    ("Struts", "jvm", r"struts"),
    ("JSF / PrimeFaces", "jvm", r"jsf-api|jakarta\.faces|primefaces|myfaces"),
    ("Thymeleaf", "jvm", r"thymeleaf"),
    ("Drools rules engine", "jvm", r"drools|kie-api"),
    ("Camunda BPM", "jvm", r"camunda"),
    ("Activiti / Flowable BPM", "jvm", r"activiti|flowable"),
    ("SOAP (JAX-WS / CXF / Spring-WS)", "jvm", r"jaxws|cxf-|spring-ws|jakarta\.xml\.ws|javax\.xml\.ws"),
    ("gRPC", "jvm", r"grpc-"),
    ("AWS SDK", "jvm", r"aws-java-sdk|software\.amazon\.awssdk"),
    ("Azure SDK", "jvm", r"com\.azure"),
    ("Google Cloud SDK", "jvm", r"com\.google\.cloud"),
    ("Elasticsearch", "jvm", r"elasticsearch"),
    ("Redis", "jvm", r"jedis|lettuce|spring-boot-starter-data-redis|redisson"),
    ("Java Mail", "jvm", r"spring-boot-starter-mail|javax\.mail|jakarta\.mail"),
    ("SFTP / FTP (JSch, Commons Net)", "jvm", r"jsch|commons-net|spring-integration-sftp"),
    ("LDAP", "jvm", r"spring-ldap|spring-security-ldap|unboundid"),
    ("OAuth2 / OIDC", "jvm", r"oauth2|keycloak|okta"),
    # Node
    ("React", "node", r'"react"'),
    ("React Router", "node", r'"react-router(-dom)?"'),
    ("Next.js", "node", r'"next"'),
    ("Angular", "node", r'"@angular/core"'),
    ("AngularJS 1.x", "node", r'"angular"\s*:'),
    ("Vue", "node", r'"vue"'),
    ("Nuxt", "node", r'"nuxt"'),
    ("Svelte", "node", r'"svelte"'),
    ("Redux", "node", r'"(@reduxjs/toolkit|redux)"'),
    ("Express", "node", r'"express"'),
    ("NestJS", "node", r'"@nestjs/core"'),
    ("Koa", "node", r'"koa"'),
    ("Fastify", "node", r'"fastify"'),
    ("Hapi", "node", r'"@hapi/hapi"|"hapi"'),
    ("Axios", "node", r'"axios"'),
    ("KafkaJS", "node", r'"kafkajs"'),
    ("amqplib (RabbitMQ)", "node", r'"amqplib"'),
    ("BullMQ / Bull", "node", r'"bullmq"|"bull"'),
    ("TypeORM", "node", r'"typeorm"'),
    ("Sequelize", "node", r'"sequelize"'),
    ("Mongoose", "node", r'"mongoose"'),
    ("Prisma", "node", r'"prisma"|"@prisma/client"'),
    ("GraphQL / Apollo", "node", r'"graphql"|"@apollo/'),
    ("Socket.IO", "node", r'"socket\.io"'),
    ("AWS SDK (JS)", "node", r'"aws-sdk"|"@aws-sdk/'),
    ("Nodemailer", "node", r'"nodemailer"'),
    ("node-cron / schedulers", "node", r'"node-cron"|"cron"|"agenda"|"node-schedule"'),
    ("i18n (i18next / ngx-translate / vue-i18n)", "node", r'"i18next"|"@ngx-translate/core"|"vue-i18n"|"react-intl"'),
    ("React Native", "node", r'"react-native"'),
    ("Ionic", "node", r'"@ionic/'),
    ("Electron", "node", r'"electron"'),
    ("Jest / Mocha / Jasmine", "node", r'"jest"|"mocha"|"jasmine-core"|"vitest"'),
    ("Cypress / Playwright", "node", r'"cypress"|"@playwright/test"'),
    # Python
    ("Django", "python", r"(?im)^\s*django\b|['\"]django['\"]"),
    ("Django REST framework", "python", r"(?i)djangorestframework"),
    ("Flask", "python", r"(?im)^\s*flask\b|['\"]flask['\"]"),
    ("FastAPI", "python", r"(?i)fastapi"),
    ("Celery", "python", r"(?i)celery"),
    ("SQLAlchemy", "python", r"(?i)sqlalchemy"),
    ("Alembic", "python", r"(?i)alembic"),
    ("Requests / httpx", "python", r"(?im)^\s*(requests|httpx)\b"),
    ("pika (RabbitMQ)", "python", r"(?i)\bpika\b"),
    ("Kafka (Python)", "python", r"(?i)kafka-python|confluent-kafka|aiokafka"),
    ("boto3 (AWS)", "python", r"(?i)boto3"),
    ("Airflow", "python", r"(?i)apache-airflow"),
    ("PySpark", "python", r"(?i)\bpyspark\b"),
    ("AWS Glue libraries", "python", r"(?i)aws-glue-libs|awsglue"),
    ("APScheduler", "python", r"(?i)apscheduler"),
    ("pandas", "python", r"(?i)\bpandas\b"),
    ("zeep (SOAP)", "python", r"(?i)\bzeep\b"),
    # Go
    ("Gin", "go", r"gin-gonic/gin"),
    ("Echo", "go", r"labstack/echo"),
    ("chi", "go", r"go-chi/chi"),
    ("gorilla/mux", "go", r"gorilla/mux"),
    ("Fiber", "go", r"gofiber/fiber"),
    ("GORM", "go", r"gorm\.io|jinzhu/gorm"),
    ("Kafka (Go)", "go", r"segmentio/kafka-go|Shopify/sarama|IBM/sarama|confluent-kafka-go"),
    ("gRPC (Go)", "go", r"google\.golang\.org/grpc"),
    ("NATS", "go", r"nats-io/nats"),
    # .NET
    ("ASP.NET Core", "dotnet", r"Microsoft\.AspNetCore|Microsoft\.NET\.Sdk\.Web"),
    ("ASP.NET MVC / Web API (Framework)", "dotnet", r"Microsoft\.AspNet\.(Mvc|WebApi)"),
    ("Entity Framework", "dotnet", r"EntityFramework"),
    ("Dapper", "dotnet", r"\bDapper\b"),
    ("MassTransit", "dotnet", r"MassTransit"),
    ("NServiceBus", "dotnet", r"NServiceBus"),
    ("Hangfire", "dotnet", r"Hangfire"),
    ("Quartz.NET", "dotnet", r"\bQuartz\b"),
    ("Azure Service Bus", "dotnet", r"Azure\.Messaging\.ServiceBus|Microsoft\.Azure\.ServiceBus"),
    ("RestSharp / Refit", "dotnet", r"RestSharp|Refit"),
    ("WCF (SOAP)", "dotnet", r"System\.ServiceModel"),
    ("Ocelot API gateway", "dotnet", r"\bOcelot\b"),
    ("MediatR", "dotnet", r"MediatR"),
    # Ruby / PHP
    ("Ruby on Rails", "ruby", r"(?m)^\s*gem ['\"]rails['\"]"),
    ("Sidekiq", "ruby", r"sidekiq"),
    ("Laravel", "php", r"laravel/framework"),
    ("Symfony", "php", r"symfony/"),
    ("Guzzle", "php", r"guzzlehttp"),
    # Mobile
    ("Flutter", "dart", r"(?m)^\s*flutter:"),
]

MANIFEST_ECOSYSTEM = [
    (re.compile(r"^(pom\.xml|build\.gradle(\.kts)?|settings\.gradle(\.kts)?|ivy\.xml|build\.sbt)$"), "jvm"),
    (re.compile(r"^package\.json$"), "node"),
    (re.compile(r"^(requirements[\w\-.]*\.txt|pyproject\.toml|Pipfile|setup\.py|setup\.cfg|environment\.ya?ml)$"), "python"),
    (re.compile(r"^go\.mod$"), "go"),
    (re.compile(r"^(.*\.csproj|.*\.vbproj|.*\.fsproj|packages\.config|Directory\.Packages\.props)$"), "dotnet"),
    (re.compile(r"^Gemfile$"), "ruby"),
    (re.compile(r"^composer\.json$"), "php"),
    (re.compile(r"^Cargo\.toml$"), "rust"),
    (re.compile(r"^pubspec\.yaml$"), "dart"),
]

ENTRY_MARKERS = [
    ("Spring Boot application", re.compile(r"@SpringBootApplication")),
    ("Java main()", re.compile(r"public\s+static\s+void\s+main\s*\(")),
    ("Python __main__", re.compile(r"if\s+__name__\s*==\s*['\"]__main__['\"]")),
    ("Go main()", re.compile(r"^func\s+main\s*\(\s*\)", re.M)),
    ("Node HTTP server", re.compile(r"\.listen\s*\(\s*(process\.env\.\w+|\d{2,5}|port|PORT)")),
    ("NestJS bootstrap", re.compile(r"NestFactory\.create")),
    ("Angular bootstrap", re.compile(r"bootstrapModule\s*\(|bootstrapApplication\s*\(")),
    ("React root", re.compile(r"ReactDOM\.render\s*\(|createRoot\s*\(")),
    ("Vue app", re.compile(r"new\s+Vue\s*\(|createApp\s*\(")),
    ("AngularJS module", re.compile(r"angular\.module\s*\(\s*['\"][\w.\-]+['\"]\s*,\s*\[")),
    ("ASP.NET Core host", re.compile(r"WebApplication\.CreateBuilder|Host\.CreateDefaultBuilder|UseStartup<")),
    ("Flask app", re.compile(r"Flask\s*\(\s*__name__")),
    ("FastAPI app", re.compile(r"=\s*FastAPI\s*\(")),
    ("Django project", re.compile(r"DJANGO_SETTINGS_MODULE")),
    ("Celery app", re.compile(r"=\s*Celery\s*\(")),
    ("AWS Lambda handler", re.compile(r"exports\.handler\s*=|def\s+lambda_handler\s*\(|implements\s+RequestHandler<|^def\s+\w+\s*\(\s*_?event\b[^,)]*,\s*_?context\b", re.M)),
    ("Airflow DAG", re.compile(r"(?:\bwith\s+|=\s*)(?:models\.)?DAG\s*\(|^@dag\b", re.M)),
    ("Spark / Glue job", re.compile(r"GlueContext\s*\(|SparkSession\.builder|from\s+awsglue\b")),
    ("Flutter app", re.compile(r"\brunApp\s*\(")),
    ("React Native app", re.compile(r"AppRegistry\.registerComponent")),
    ("Rails application", re.compile(r"class\s+Application\s*<\s*Rails::Application")),
    ("Laravel kernel", re.compile(r"class\s+Kernel\s+extends\s+(HttpKernel|ConsoleKernel)")),
    ("COBOL program", re.compile(r"PROCEDURE\s+DIVISION", re.I)),
]

CONTRACT_PATTERNS = [
    ("openapi", re.compile(r"(?i)(openapi|swagger)[\w\-.]*\.(ya?ml|json)$")),
    ("asyncapi", re.compile(r"(?i)asyncapi[\w\-.]*\.(ya?ml|json)$")),
    ("protobuf", re.compile(r"\.proto$")),
    ("graphql", re.compile(r"\.(graphql|gql)$")),
    ("wsdl", re.compile(r"(?i)\.wsdl$")),
    ("xsd", re.compile(r"(?i)\.xsd$")),
    ("avro", re.compile(r"\.avsc$")),
    ("pact", re.compile(r"(?i)pacts?/.*\.json$")),
    ("json-schema", re.compile(r"(?i)\.schema\.json$")),
]

DEPLOY_PATTERNS = [
    ("dockerfile", re.compile(r"(^|/)Dockerfile[\w.\-]*$")),
    ("docker-compose", re.compile(r"(^|/)(docker-)?compose[\w.\-]*\.ya?ml$")),
    ("helm-chart", re.compile(r"(^|/)Chart\.yaml$")),
    ("kubernetes", re.compile(r"(?i)(^|/)(k8s|kubernetes|manifests|deploy|deployment|kustomize|overlays|base)/.*\.ya?ml$")),
    ("terraform", re.compile(r"\.tf$")),
    ("serverless", re.compile(r"(^|/)serverless\.ya?ml$")),
    ("cloudformation-sam", re.compile(r"(?i)(^|/)(template|sam|cloudformation)[\w\-.]*\.ya?ml$")),
    ("ci-pipeline", re.compile(r"(^|/)(Jenkinsfile|\.gitlab-ci\.yml|azure-pipelines[\w\-.]*\.ya?ml|bitbucket-pipelines\.yml|\.github/workflows/.*\.ya?ml|\.circleci/config\.yml|buildspec\.ya?ml)$")),
    ("procfile", re.compile(r"(^|/)Procfile$")),
    ("nginx", re.compile(r"(?i)nginx[\w\-.]*\.conf$|(^|/)nginx/.*\.conf$")),
    ("api-gateway-config", re.compile(r"(?i)(ocelot[\w\-.]*\.json|kong[\w\-.]*\.ya?ml|apigateway[\w\-.]*\.(ya?ml|json))$")),
    ("crontab", re.compile(r"(?i)(^|/)(crontab|cron\.d/.*|.*\.cron)$")),
]

I18N_PATTERNS = [
    re.compile(r"(?i)(^|/)messages[\w\-]*\.properties$"),
    re.compile(r"(?i)(^|/)(i18n|locales?|lang|translations?|l10n)/.*\.(json|ya?ml|properties|po|xlf|xliff|resx|arb)$"),
    re.compile(r"(?i)\.resx$"),
    re.compile(r"(?i)\.po$"),
    re.compile(r"(?i)(^|/)(en|en[-_]\w\w)\.json$"),
]

DOC_PATTERNS = [
    re.compile(r"(?i)(^|/)README[\w.\-]*$"),
    re.compile(r"(?i)(^|/)(docs?|documentation|adr|adrs|wiki|design)/.*\.(md|rst|adoc|txt|html)$"),
    re.compile(r"(?i)(^|/)(CHANGELOG|HISTORY|CONTRIBUTING|ARCHITECTURE)[\w.\-]*$"),
]

TEST_PATTERNS = [
    re.compile(r"(?i)(^|/)(test|tests|__tests__|spec|specs|e2e|it|integration-test)/"),
    re.compile(r"(?i)(Test|Tests|IT|Spec)\.(java|kt|cs|scala|groovy)$"),
    re.compile(r"(?i)(\.test|\.spec)\.(js|jsx|ts|tsx|mjs)$"),
    re.compile(r"(?i)(^|/)test_[\w]+\.py$|_test\.(py|go|rb)$"),
    re.compile(r"\.feature$"),
]

MIGRATION_PATTERNS = [
    re.compile(r"(?i)(^|/)(db/)?migrat(e|ion|ions)/"),
    re.compile(r"(?i)(^|/)(flyway|liquibase|changelog|changelogs|alembic/versions)/"),
    re.compile(r"(?i)V\d+(_\d+)*__[\w\-]+\.sql$"),
]

UI_TEMPLATE_LANGS = {"html", "jsp", "jsf", "razor", "aspx", "erb", "template", "vue", "svelte"}


def _manifest_ecosystem(fn):
    for rx, eco in MANIFEST_ECOSYSTEM:
        if rx.match(fn):
            return eco
    return None


def _node_manifest_digest(text):
    """Return only dependency names/versions from package.json to avoid
    matching scripts or descriptions."""
    try:
        data = json.loads(text)
    except ValueError:
        return text, None, {}
    deps = {}
    for k in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        if isinstance(data.get(k), dict):
            deps.update(data[k])
    digest = "\n".join('"%s": "%s"' % (k, v) for k, v in sorted(deps.items()))
    return digest, data.get("name"), data.get("scripts") or {}


def _aliases_from_config(rel, text):
    names = set()
    for m in re.finditer(r"(?m)^\s*spring\.application\.name\s*[=:]\s*([\w\-.]+)", text):
        names.add(m.group(1))
    m = re.search(r"(?ms)^spring:\s*\n(?:[ \t]+.*\n)*?[ \t]+application:\s*\n[ \t]+name:\s*['\"]?([\w\-.]+)", text)
    if m:
        names.add(m.group(1))
    if rel.endswith(("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")):
        m = re.search(r"(?ms)^services:\s*\n(.*)", text)
        if m:
            for sm in re.finditer(r"(?m)^  ([\w\-.]+):\s*$", m.group(1)):
                names.add(sm.group(1))
    if re.search(r"(?m)^kind:\s*(Deployment|Service|StatefulSet|CronJob|Job|DaemonSet)\s*$", text):
        for sm in re.finditer(r"(?ms)^metadata:\s*\n(?:[ \t]+.*\n)*?[ \t]+name:\s*['\"]?([\w\-.]+)", text):
            names.add(sm.group(1))
    if rel.endswith("Chart.yaml"):
        m = re.search(r"(?m)^name:\s*['\"]?([\w\-.]+)", text)
        if m:
            names.add(m.group(1))
    return names


def _pom_artifact(text):
    # artifactId directly under <project>, i.e. after </parent> if present
    t = re.sub(r"(?s)<parent>.*?</parent>", "", text)
    t = re.sub(r"(?s)<dependencies>.*", "", t)
    m = re.search(r"<artifactId>\s*([\w\-.]+)\s*</artifactId>", t)
    return m.group(1) if m else None


def census_repo(repo, cfg):
    root = repo["path"]
    max_bytes = int(cfg.get("max_file_bytes", 2_000_000))
    exclude = cfg.get("exclude_globs", [])
    lang_files = Counter()
    lang_loc = Counter()
    skipped = Counter()
    skipped_samples = defaultdict(list)
    manifests = []
    eco_text = defaultdict(list)
    entry_points = []
    contracts = []
    deployables = []
    i18n = []
    docs = []
    tests = 0
    test_samples = []
    migrations = []
    ui_templates = 0
    aliases = set()
    build_modules = []
    codeowners = []
    files_out = []
    node_scripts = {}
    pkg_names = set()
    total_files = 0
    total_loc = 0
    dir_loc = Counter()

    for rel, ap, size, reason in walk_repo(root, exclude_globs=exclude, max_bytes=max_bytes):
        if reason:
            skipped[reason] += 1
            if len(skipped_samples[reason]) < 15:
                skipped_samples[reason].append(rel)
            continue
        total_files += 1
        fn = os.path.basename(rel)
        lang = file_language(rel)
        text = read_text(ap)
        lines, loc = count_lines(text)
        lang_files[lang] += 1
        lang_loc[lang] += loc
        total_loc += loc
        top = rel.split("/", 1)[0] if "/" in rel else "."
        dir_loc[top] += loc
        kind = "source" if lang in SOURCE_LANGS else "other"
        is_test = any(rx.search(rel) for rx in TEST_PATTERNS)
        if is_test:
            tests += 1
            kind = "test"
            if len(test_samples) < 10:
                test_samples.append(rel)
        eco = _manifest_ecosystem(fn)
        if eco:
            manifests.append({"path": rel, "ecosystem": eco})
            parent = os.path.dirname(rel) or "."
            if parent not in build_modules:
                build_modules.append(parent)
            if eco == "node":
                digest, nm, scripts = _node_manifest_digest(text)
                eco_text["node"].append(digest)
                if nm:
                    pkg_names.add(nm)
                if scripts and not node_scripts:
                    node_scripts = {k: str(v)[:160] for k, v in list(scripts.items())[:20]}
            else:
                eco_text[eco].append(text[:400_000])
                if fn == "pom.xml":
                    a = _pom_artifact(text)
                    if a:
                        pkg_names.add(a)
            kind = "manifest"
        for label, rx in CONTRACT_PATTERNS:
            if rx.search(rel):
                if label in ("openapi", "asyncapi") or not is_test:
                    contracts.append({"type": label, "path": rel})
                kind = "contract"
                break
        else:
            if lang in ("yaml", "json") and re.search(r"(?m)^\s*[\"']?(openapi|swagger)[\"']?\s*:\s*[\"']?\d", text[:2000]):
                contracts.append({"type": "openapi", "path": rel})
                kind = "contract"
            elif lang in ("yaml", "json") and re.search(r"(?m)^\s*[\"']?asyncapi[\"']?\s*:", text[:2000]):
                contracts.append({"type": "asyncapi", "path": rel})
                kind = "contract"
        for label, rx in DEPLOY_PATTERNS:
            if rx.search(rel):
                if label == "kubernetes" and not re.search(r"(?m)^kind:\s*\w+", text):
                    continue
                if label == "cloudformation-sam" and "AWSTemplateFormatVersion" not in text and "AWS::Serverless" not in text:
                    continue
                deployables.append({"type": label, "path": rel})
                kind = "deploy"
                break
        else:
            if lang == "yaml" and re.search(r"(?m)^kind:\s*(Deployment|CronJob|StatefulSet|Service|Ingress|Job)\s*$", text):
                deployables.append({"type": "kubernetes", "path": rel})
                kind = "deploy"
        if lang in ("yaml", "properties", "json", "docker") or fn.startswith("docker-compose") or fn == "Chart.yaml":
            aliases |= _aliases_from_config(rel, text)
        if any(rx.search(rel) for rx in I18N_PATTERNS):
            i18n.append({"path": rel, "keys": _count_i18n_keys(lang, text)})
            kind = "i18n"
        if any(rx.search(rel) for rx in DOC_PATTERNS) and lang in ("markdown", "rst", "asciidoc", "text", "html", "other"):
            docs.append(rel)
            kind = "doc"
        if any(rx.search(rel) for rx in MIGRATION_PATTERNS):
            migrations.append(rel)
            kind = "migration"
        if lang in UI_TEMPLATE_LANGS:
            ui_templates += 1
        if fn == "CODEOWNERS":
            for ln in text.splitlines():
                ln = ln.strip()
                if ln and not ln.startswith("#"):
                    parts = ln.split()
                    owners = [p for p in parts[1:] if p.startswith("@") and "/" in p]  # teams only
                    if owners:
                        codeowners.append({"pattern": parts[0], "teams": owners})
        if lang in SOURCE_LANGS and not is_test:
            for label, rx in ENTRY_MARKERS:
                m = rx.search(text)
                if m:
                    line = text.count("\n", 0, m.start()) + 1
                    entry_points.append({"type": label, "path": rel, "line": line})
                    break
        files_out.append({"path": rel, "lang": lang, "loc": loc, "size": size, "kind": kind})

    frameworks = []
    for label, eco, rx in FRAMEWORK_SIGNATURES:
        if eco in eco_text and any(re.search(rx, t) for t in eco_text[eco]):
            frameworks.append(label)
    if "AngularJS 1.x" in frameworks:
        # "angular": "^1.x" only - drop if the value is not 1.x
        if not any(re.search(r'"angular"\s*:\s*"[~^>=\s]*1\.', t) for t in eco_text.get("node", [])):
            frameworks.remove("AngularJS 1.x")
    if any(d["type"] == "terraform" for d in deployables):
        frameworks.append("Terraform")
    if any(d["type"] == "helm-chart" for d in deployables):
        frameworks.append("Helm")
    if any(d["type"] == "kubernetes" for d in deployables):
        frameworks.append("Kubernetes")
    if any(d["type"] == "dockerfile" for d in deployables):
        frameworks.append("Docker")

    stamp = repo_stamp(repo)
    languages = [
        {"lang": l, "files": lang_files[l], "loc": lang_loc[l]}
        for l, _ in sorted(lang_loc.items(), key=lambda kv: -kv[1]) if lang_files[l]
    ]
    rtype, reasons = infer_repo_type(frameworks, languages, entry_points, deployables, ui_templates, total_loc)
    aliases |= pkg_names
    aliases.add(repo["name"])
    profile = {
        "name": repo["name"],
        "path": root,
        "declared_role": repo.get("role", "unknown"),
        "declared_notes": repo.get("notes", ""),
        "git": stamp,
        "generated_at": now_iso(),
        "totals": {"files": total_files, "loc": total_loc, "tests": tests, "ui_templates": ui_templates},
        "languages": languages,
        "frameworks": frameworks,
        "manifests": manifests[:200],
        "build_modules": build_modules[:200],
        "npm_scripts": node_scripts,
        "entry_points": entry_points[:100],
        "contracts": contracts[:300],
        "deployables": deployables[:300],
        "i18n_bundles": i18n[:200],
        "docs_in_repo": docs[:300],
        "migrations": migrations[:50],
        "migration_count": len(migrations),
        "test_samples": test_samples,
        "codeowners": codeowners[:100],
        "aliases": sorted(a for a in aliases if a),
        "top_dirs": [{"dir": d, "loc": n} for d, n in dir_loc.most_common(40)],
        "skipped": dict(skipped),
        "skipped_samples": dict(skipped_samples),
        "inferred_type": rtype,
        "inferred_type_reasons": reasons,
    }
    return profile, files_out


def _count_i18n_keys(lang, text):
    if lang == "json":
        try:
            data = json.loads(text)
        except ValueError:
            return None

        def cnt(d):
            if isinstance(d, dict):
                return sum(cnt(v) for v in d.values())
            return 1
        return cnt(data)
    if lang == "properties":
        return sum(1 for ln in text.splitlines() if "=" in ln and not ln.lstrip().startswith(("#", "!")))
    if lang == "resx":
        return text.count("<data ")
    if lang == "gettext":
        return text.count("msgid ")
    return None


def infer_repo_type(frameworks, languages, entry_points, deployables, ui_templates, total_loc):
    fw = set(frameworks)
    reasons = []
    ui = fw & {"React", "Angular", "AngularJS 1.x", "Vue", "Svelte", "Next.js", "Nuxt", "Ionic"}
    mobile = fw & {"React Native", "Flutter"}
    backend = fw & {
        "Spring Web MVC", "Spring WebFlux", "Spring Boot", "JAX-RS (Jersey / RESTEasy)", "Quarkus", "Micronaut",
        "Express", "NestJS", "Koa", "Fastify", "Hapi", "Django", "Flask", "FastAPI", "Gin", "Echo", "chi",
        "gorilla/mux", "Fiber", "ASP.NET Core", "ASP.NET MVC / Web API (Framework)", "Ruby on Rails", "Laravel",
        "Symfony", "Struts", "JSF / PrimeFaces",
    }
    batch = fw & {"Spring Batch", "Quartz Scheduler", "Celery", "Airflow", "APScheduler", "Hangfire", "Sidekiq"}
    gateway = fw & {"Spring Cloud Gateway", "Netflix Zuul", "Ocelot API gateway"}
    langs = {l["lang"]: l["loc"] for l in languages}
    infra_loc = sum(langs.get(k, 0) for k in ("terraform", "yaml", "shell", "docker"))
    code_loc = sum(v for k, v in langs.items() if k in SOURCE_LANGS)
    if mobile or any(e["type"] in ("Flutter app", "React Native app") for e in entry_points):
        reasons.append("mobile framework declared: %s" % ", ".join(sorted(mobile)))
        return "mobile-app", reasons
    if gateway:
        reasons.append("API gateway framework: %s" % ", ".join(sorted(gateway)))
        return "api-gateway", reasons
    if ui and backend:
        reasons.append("UI (%s) and server (%s) frameworks in one repo" % (", ".join(sorted(ui)), ", ".join(sorted(backend))))
        return "full-stack-application", reasons
    if ui:
        reasons.append("UI framework declared: %s" % ", ".join(sorted(ui)))
        return "frontend-web-app", reasons
    if backend and ui_templates > 5:
        reasons.append("server framework with %d server-rendered templates" % ui_templates)
        return "server-rendered-web-app", reasons
    if backend:
        reasons.append("server framework declared: %s" % ", ".join(sorted(backend)))
        if batch:
            reasons.append("also declares batch/scheduler: %s" % ", ".join(sorted(batch)))
        return "backend-service", reasons
    entry_types = {e["type"] for e in entry_points}
    if "Airflow DAG" in entry_types or "Airflow" in fw:
        reasons.append("Airflow DAG definitions (scheduled data pipelines)")
        return "data-pipeline", reasons
    if batch:
        reasons.append("batch / scheduler framework: %s" % ", ".join(sorted(batch)))
        return "batch-worker", reasons
    if "Spark / Glue job" in entry_types:
        reasons.append("Spark / Glue job scripts")
        return "data-pipeline", reasons
    if entry_types == {"AWS Lambda handler"} and not any(d.get("type") in ("kubernetes", "helm", "docker-compose") for d in deployables):
        reasons.append("serverless function handlers only (no long-running server)")
        return "serverless-functions", reasons
    if code_loc and langs.get("sql", 0) > 0.6 * code_loc:
        reasons.append("SQL is %d of %d source lines" % (langs.get("sql", 0), code_loc))
        return "database", reasons
    if langs.get("cobol", 0) or langs.get("jcl", 0):
        reasons.append("COBOL/JCL sources present")
        return "mainframe-application", reasons
    if deployables and infra_loc > 4 * code_loc:
        reasons.append("infrastructure files outweigh application code")
        return "infrastructure", reasons
    if entry_points:
        reasons.append("entry points found: %s" % ", ".join(sorted({e["type"] for e in entry_points})[:5]))
        return "application", reasons
    if code_loc:
        reasons.append("source code without entry point or server framework")
        return "library", reasons
    reasons.append("no source code detected")
    return "documentation-or-config", reasons


def run_census(ws, only=None):
    cfg = ws.config()
    repos = ws.repos()
    summary = []
    for repo in repos:
        if only and repo["name"] not in only:
            continue
        if not os.path.isdir(repo["path"]):
            summary.append({"name": repo["name"], "error": "path not found: %s" % repo["path"]})
            continue
        profile, files = census_repo(repo, cfg)
        write_json(ws.p("census", "repos", repo["name"] + ".json"), profile)
        write_jsonl(ws.p("census", "files", repo["name"] + ".jsonl"), files)
        summary.append({
            "name": repo["name"], "role": repo.get("role", "unknown"), "type": profile["inferred_type"],
            "files": profile["totals"]["files"], "loc": profile["totals"]["loc"],
            "frameworks": profile["frameworks"][:12], "commit": profile["git"].get("commit", ""),
            "entry_points": len(profile["entry_points"]), "contracts": len(profile["contracts"]),
            "deployables": len(profile["deployables"]),
        })
        print("census: %-32s %-24s files=%-6d loc=%-8d fw=%s" % (
            repo["name"], profile["inferred_type"], profile["totals"]["files"], profile["totals"]["loc"],
            ", ".join(profile["frameworks"][:6])))
    existing = {s["name"]: s for s in (ws.state().get("census_summary") or [])}
    for s in summary:
        existing[s["name"]] = s
    write_json(ws.p("census", "census.json"), {"generated_at": now_iso(), "repos": list(existing.values())})
    st = ws.state()
    st["census_summary"] = list(existing.values())
    ws.save_state(st)
    ws.mark_phase("census", "done", repos=len(existing))
    return summary
