"""Cloud resource registry built from Terraform (AWS), and the wiring between resources.

Terraform is the one place where an AWS estate says which queue triggers which
function, which bucket notifies whom, which rule runs what on a schedule and
which environment variable points at which resource. Code alone only shows
`os.environ["QUEUE_URL"]`; this module closes that gap.

What it does (read-only, standard library only):

  1. Parses every `.tf` / `.tfvars` file of every repository with a small HCL
     reader: blocks, attributes, strings with interpolation, heredocs, lists,
     objects, `jsonencode(...)`.
  2. Evaluates what is needed to name things: variables (defaults, tfvars,
     module inputs), locals, `path.module`, local modules (`source = "./..."`)
     and their outputs, references between resources.
  3. Builds a registry of resources (queues, topics, buckets, tables, functions,
     containers, jobs, rules, routes, state machines, ...) with file:line.
  4. Derives wiring edges: event source mappings, topic subscriptions, bucket
     notifications, EventBridge rules/targets and schedules, API Gateway routes,
     Step Functions definitions, dead-letter queues, ECS services.
  5. Records environment bindings (Lambda environment blocks, ECS / Batch
     container definitions): variable name -> resource or literal.
  6. Maps each compute resource to the repository whose code it runs
     (package path, handler module, container image, Glue script), with a
     confidence and the reason.

Secrets: values of sensitive attributes are never stored; secrets and
parameters are recorded by name only.
"""

import os
import re
from collections import defaultdict

from .common import read_jsonl, redact_value, short_hash

# --------------------------------------------------------------------------
# HCL-lite reader
# --------------------------------------------------------------------------

IDENT_RE = re.compile(r"[A-Za-z_][\w\-]*")


class Block(object):
    __slots__ = ("type", "labels", "attrs", "blocks", "line", "end_line", "file")

    def __init__(self, type_, labels, line, file):
        self.type, self.labels, self.line, self.file = type_, labels, line, file
        self.attrs, self.blocks, self.end_line = {}, [], line

    def attr(self, name):
        a = self.attrs.get(name)
        return a[0] if a else None

    def sub(self, type_):
        return [b for b in self.blocks if b.type == type_]


def _skip_string(t, i):
    """t[i] is a double quote: return the index after the closing quote (interpolations may nest strings)."""
    n = len(t)
    i += 1
    depth = 0
    while i < n:
        c = t[i]
        if c == "\\":
            i += 2
            continue
        if c == "$" and t[i + 1:i + 2] == "{":
            depth += 1
            i += 2
            continue
        if depth and c == "{":
            depth += 1
        elif depth and c == "}":
            depth -= 1
        elif c == '"':
            if depth == 0:
                return i + 1
            i = _skip_string(t, i)
            continue
        elif c == "\n" and depth == 0:
            return i  # unterminated string: stop at end of line
        i += 1
    return n


HEREDOC_RE = re.compile(r"<<-?\s*([A-Za-z_]\w*)[ \t]*\n")


def _skip_heredoc(t, i):
    m = HEREDOC_RE.match(t, i)
    if not m:
        return i + 2
    end = re.compile(r"(?m)^[ \t]*%s[ \t]*$" % re.escape(m.group(1))).search(t, m.end())
    return end.end() if end else len(t)


def _skip_comment(t, i):
    if t.startswith("/*", i):
        j = t.find("*/", i + 2)
        return len(t) if j == -1 else j + 2
    j = t.find("\n", i)
    return len(t) if j == -1 else j


def _expr_end(t, i, stop_at_comma=False):
    """End of an expression starting at i: end of line at bracket depth 0."""
    n = len(t)
    depth = 0
    while i < n:
        c = t[i]
        if c == '"':
            i = _skip_string(t, i)
            continue
        if c == "<" and t.startswith("<<", i) and HEREDOC_RE.match(t, i):
            i = _skip_heredoc(t, i)
            continue
        if c == "#" or (c == "/" and t[i + 1:i + 2] in ("/", "*")):
            if depth == 0:
                return i
            i = _skip_comment(t, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                return i
            depth -= 1
        elif c == "\n" and depth == 0:
            return i
        elif c == "," and depth == 0 and stop_at_comma:
            return i
        i += 1
    return n


def _matching_brace(t, i):
    """t[i] == '{' -> index of the matching '}'."""
    n = len(t)
    depth = 0
    while i < n:
        c = t[i]
        if c == '"':
            i = _skip_string(t, i)
            continue
        if c == "<" and t.startswith("<<", i) and HEREDOC_RE.match(t, i):
            i = _skip_heredoc(t, i)
            continue
        if c == "#" or (c == "/" and t[i + 1:i + 2] in ("/", "*")):
            i = _skip_comment(t, i)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def parse_hcl(text, file):
    """Parse an HCL document into a root Block."""
    nl = [i for i, c in enumerate(text) if c == "\n"]

    def line_of(off):
        lo, hi = 0, len(nl)
        while lo < hi:
            mid = (lo + hi) // 2
            if nl[mid] < off:
                lo = mid + 1
            else:
                hi = mid
        return lo + 1

    def body(start, end, blk):
        i = start
        while i < end:
            c = text[i]
            if c in " \t\r\n,;":
                i += 1
                continue
            if c == "#" or (c == "/" and text[i + 1:i + 2] in ("/", "*")):
                i = _skip_comment(text, i)
                continue
            m = IDENT_RE.match(text, i)
            if not m:
                i += 1
                continue
            name = m.group(0)
            j = m.end()
            while j < end and text[j] in " \t":
                j += 1
            if j < end and text[j] == "=" and text[j + 1:j + 2] != "=":
                k = j + 1
                while k < end and text[k] in " \t":
                    k += 1
                e = min(_expr_end(text, k), end)
                blk.attrs[name] = (text[k:e].strip(), line_of(k))
                i = e
                continue
            labels = []
            k = j
            ok = False
            while k < end:
                while k < end and text[k] in " \t":
                    k += 1
                if k >= end:
                    break
                if text[k] == '"':
                    e = _skip_string(text, k)
                    labels.append(text[k + 1:e - 1])
                    k = e
                    continue
                lm = IDENT_RE.match(text, k)
                if lm:
                    labels.append(lm.group(0))
                    k = lm.end()
                    continue
                if text[k] == "{":
                    ok = True
                break
            if not ok:
                i = j + 1
                continue
            close = _matching_brace(text, k)
            child = Block(name, labels, line_of(m.start()), file)
            child.end_line = line_of(close)
            body(k + 1, close, child)
            blk.blocks.append(child)
            i = close + 1

    root = Block("<root>", [], 1, file)
    body(0, len(text), root)
    return root


# --------------------------------------------------------------------------
# Expression evaluation
# --------------------------------------------------------------------------


class Ref(object):
    """A reference to another resource's attribute (an ARN, URL, name...)."""
    __slots__ = ("addr", "attr")

    def __init__(self, addr, attr):
        self.addr, self.attr = addr, attr

    def __repr__(self):
        return "Ref(%s.%s)" % (self.addr, self.attr)


def _split_top(s, seps=",\n"):
    parts, depth, cur, i, n = [], 0, [], 0, len(s)
    while i < n:
        c = s[i]
        if c == '"':
            e = _skip_string(s, i)
            cur.append(s[i:e])
            i = e
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c in seps and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip() and not p.strip().startswith(("#", "//"))]


REF_RE = re.compile(r"\b((?:module\.[\w\-]+\.)?(?:data\.)?[a-z][a-z0-9]*_[\w\-]+\.[\w\-]+)\.([\w\-]+)")


class Scope(object):
    """Evaluation scope of one module instance."""

    def __init__(self, repo, mdir, prefix, var_values, parent=None):
        self.repo, self.dir, self.prefix, self.parent = repo, mdir, prefix, parent
        self.var_values = var_values        # name -> (raw expression, scope to evaluate it in) or python value
        self.var_defaults = {}
        self.locals = {}
        self.modules = {}                   # module name -> child Scope
        self.outputs = {}                   # output name -> raw expression
        self.resources = {}                 # "type.name" -> Block
        self.data = {}                      # "data.type.name" -> Block
        self._busy = set()

    def addr(self, local_addr):
        return self.prefix + local_addr

    # -- evaluation -------------------------------------------------------
    def ev(self, expr, depth=0):
        if expr is None or depth > 25:
            return None
        e = expr.strip()
        if not e:
            return None
        if e[0] == '"' and _skip_string(e, 0) == len(e):
            return self._interp(e[1:-1], depth)
        if e.startswith("<<"):
            m = HEREDOC_RE.match(e + "\n")
            if m:
                body = e[m.end():]
                body = re.sub(r"(?m)^[ \t]*%s[ \t]*$" % re.escape(m.group(1)), "", body)
                return body
        if e[0] == "[" and e.endswith("]"):
            return [self.ev(p, depth + 1) for p in _split_top(e[1:-1])]
        if e[0] == "{" and e.endswith("}"):
            out = {}
            for p in _split_top(e[1:-1]):
                m = re.match(r'^"?([\w\-./:]+)"?\s*[=:]\s*([\s\S]+)$', p)
                if m:
                    out[m.group(1)] = self.ev(m.group(2), depth + 1)
            return out
        if re.match(r"^-?\d+(\.\d+)?$", e) or e in ("true", "false", "null"):
            return None if e == "null" else e
        m = re.match(r"^jsonencode\s*\(([\s\S]*)\)$", e)
        if m:
            return {"__json__": m.group(1)}
        m = re.match(r"^var\.([\w\-]+)$", e)
        if m:
            return self.var(m.group(1), depth)
        m = re.match(r"^local\.([\w\-]+)$", e)
        if m:
            key = "local." + m.group(1)
            if key in self._busy or m.group(1) not in self.locals:
                return None
            self._busy.add(key)
            try:
                return self.ev(self.locals[m.group(1)], depth + 1)
            finally:
                self._busy.discard(key)
        if e in ("path.module", "path.cwd"):
            return self.dir or "."
        if e == "path.root":
            return "."
        m = re.match(r"^module\.([\w\-]+)\.([\w\-]+)$", e)
        if m:
            child = self.modules.get(m.group(1))
            if child and m.group(2) in child.outputs:
                return child.ev(child.outputs[m.group(2)], depth + 1)
            return None
        m = re.match(r"^(data\.)?([a-z][a-z0-9]*_[\w\-]+)\.([\w\-]+)\.([\w\-]+)(\[[^\]]*\])?$", e)
        if m:
            local = "%s%s.%s" % (m.group(1) or "", m.group(2), m.group(3))
            if (m.group(1) and local in self.data) or (not m.group(1) and local in self.resources):
                return Ref(self.addr(local), m.group(4))
            return None
        m = re.match(r"^(?:tostring|trimspace|lower|upper)\s*\(([\s\S]*)\)$", e)
        if m:
            return self.ev(m.group(1), depth + 1)
        return None

    def _interp(self, s, depth):
        out, i, n = [], 0, len(s)
        while i < n:
            if s.startswith("${", i):
                j, d = i + 2, 1
                while j < n and d:
                    if s[j] == "{":
                        d += 1
                    elif s[j] == "}":
                        d -= 1
                    j += 1
                inner = s[i + 2:j - 1]
                v = self.ev(inner, depth + 1)
                if isinstance(v, str):
                    out.append(v)
                elif isinstance(v, Ref):
                    out.append("${%s.%s}" % (v.addr, v.attr))
                else:
                    out.append("${%s}" % inner.strip())
                i = j
                continue
            if s[i] == "\\" and i + 1 < n:
                out.append(s[i + 1])
                i += 2
                continue
            out.append(s[i])
            i += 1
        return "".join(out)

    def var(self, name, depth=0):
        if name in self.var_values:
            v = self.var_values[name]
            if isinstance(v, tuple):
                raw, scope = v
                return scope.ev(raw, depth + 1)
            return v
        if name in self.var_defaults:
            return self.ev(self.var_defaults[name], depth + 1)
        return None

    def refs_in(self, raw):
        """All resource references inside a raw expression, resolved to registry addresses."""
        out = []
        for m in REF_RE.finditer(raw or ""):
            path = m.group(1)
            if path.startswith("module."):
                parts = path.split(".")
                child = self.modules.get(parts[1])
                if child and parts[2] in child.outputs:
                    v = child.ev(child.outputs[parts[2]])
                    if isinstance(v, Ref):
                        out.append(v)
                continue
            if path.startswith("data.") and path in self.data or path in self.resources:
                out.append(Ref(self.addr(path), m.group(2)))
        for m in re.finditer(r"\bmodule\.([\w\-]+)\.([\w\-]+)", raw or ""):
            child = self.modules.get(m.group(1))
            if child and m.group(2) in child.outputs:
                v = child.ev(child.outputs[m.group(2)])
                if isinstance(v, Ref):
                    out.append(v)
        return out


def _tfvars(text):
    out = {}
    root = parse_hcl(text, "")
    for k, (raw, _ln) in root.attrs.items():
        out[k] = raw
    return out


# --------------------------------------------------------------------------
# Resource catalogue
# --------------------------------------------------------------------------

# type -> (service, kind, name attributes in order of preference)
RESOURCE_TYPES = {
    "aws_sqs_queue": ("sqs", "queue", ("name", "name_prefix")),
    "aws_sns_topic": ("sns", "topic", ("name", "name_prefix")),
    "aws_s3_bucket": ("s3", "bucket", ("bucket", "bucket_prefix")),
    "aws_dynamodb_table": ("dynamodb", "table", ("name",)),
    "aws_kinesis_stream": ("kinesis", "stream", ("name",)),
    "aws_kinesis_firehose_delivery_stream": ("firehose", "delivery stream", ("name",)),
    "aws_msk_cluster": ("kafka", "Kafka cluster", ("cluster_name",)),
    "aws_mq_broker": ("mq", "message broker", ("broker_name",)),
    "aws_cloudwatch_event_bus": ("eventbridge", "event bus", ("name",)),
    "aws_cloudwatch_event_rule": ("eventbridge", "rule", ("name", "name_prefix")),
    "aws_scheduler_schedule": ("eventbridge", "schedule", ("name",)),
    "aws_lambda_function": ("lambda", "function", ("function_name",)),
    "aws_sfn_state_machine": ("stepfunctions", "state machine", ("name",)),
    "aws_glue_job": ("glue", "job", ("name",)),
    "aws_glue_crawler": ("glue", "crawler", ("name",)),
    "aws_glue_catalog_database": ("glue", "catalog database", ("name",)),
    "aws_glue_catalog_table": ("glue", "catalog table", ("name",)),
    "aws_athena_workgroup": ("athena", "workgroup", ("name",)),
    "aws_ecs_task_definition": ("ecs", "task definition", ("family",)),
    "aws_ecs_service": ("ecs", "service", ("name",)),
    "aws_ecs_cluster": ("ecs", "cluster", ("name",)),
    "aws_batch_job_definition": ("batch", "job definition", ("name",)),
    "aws_batch_job_queue": ("batch", "job queue", ("name",)),
    "aws_mwaa_environment": ("airflow", "Airflow environment", ("name",)),
    "aws_db_instance": ("rds", "database", ("identifier", "db_name", "name")),
    "aws_rds_cluster": ("rds", "database cluster", ("cluster_identifier", "database_name")),
    "aws_redshift_cluster": ("redshift", "warehouse", ("cluster_identifier", "database_name")),
    "aws_elasticache_cluster": ("elasticache", "cache", ("cluster_id",)),
    "aws_elasticache_replication_group": ("elasticache", "cache", ("replication_group_id",)),
    "aws_opensearch_domain": ("opensearch", "search domain", ("domain_name",)),
    "aws_elasticsearch_domain": ("opensearch", "search domain", ("domain_name",)),
    "aws_apigatewayv2_api": ("apigateway", "API", ("name",)),
    "aws_apigatewayv2_route": ("apigateway", "route", ("route_key",)),
    "aws_apigatewayv2_integration": ("apigateway", "integration", ()),
    "aws_api_gateway_rest_api": ("apigateway", "REST API", ("name",)),
    "aws_api_gateway_resource": ("apigateway", "resource", ("path_part",)),
    "aws_api_gateway_method": ("apigateway", "method", ("http_method",)),
    "aws_api_gateway_integration": ("apigateway", "integration", ()),
    "aws_lb": ("elb", "load balancer", ("name",)),
    "aws_lb_listener_rule": ("elb", "listener rule", ()),
    "aws_cloudfront_distribution": ("cloudfront", "CDN distribution", ("comment",)),
    "aws_cognito_user_pool": ("cognito", "user pool", ("name",)),
    "aws_ses_email_identity": ("ses", "e-mail identity", ("email",)),
    "aws_secretsmanager_secret": ("secretsmanager", "secret", ("name", "name_prefix")),
    "aws_ssm_parameter": ("ssm", "parameter", ("name",)),
    "aws_ecr_repository": ("ecr", "image repository", ("name",)),
    "aws_cloudwatch_metric_alarm": ("cloudwatch", "alarm", ("alarm_name",)),
    "aws_lambda_event_source_mapping": ("lambda", "event source mapping", ()),
    "aws_sns_topic_subscription": ("sns", "subscription", ()),
    "aws_s3_bucket_notification": ("s3", "bucket notification", ()),
    "aws_cloudwatch_event_target": ("eventbridge", "target", ()),
}
WIRING_TYPES = {"aws_lambda_event_source_mapping", "aws_sns_topic_subscription", "aws_s3_bucket_notification", "aws_cloudwatch_event_target",
                "aws_apigatewayv2_integration", "aws_api_gateway_integration", "aws_api_gateway_method", "aws_api_gateway_resource",
                "aws_lb_listener_rule"}
COMPUTE_TYPES = {"aws_lambda_function", "aws_ecs_task_definition", "aws_ecs_service", "aws_glue_job", "aws_batch_job_definition",
                 "aws_mwaa_environment"}
# attributes worth showing (never secrets): resource type prefix -> attributes
SHOW_ATTRS = ("handler", "runtime", "timeout", "memory_size", "schedule_expression", "description", "event_pattern", "engine", "engine_version",
              "instance_class", "protocol_type", "route_key", "integration_type", "fifo_queue", "visibility_timeout_seconds",
              "message_retention_seconds", "billing_mode", "hash_key", "range_key", "stream_enabled", "desired_count", "launch_type",
              "glue_version", "worker_type", "number_of_workers", "max_retries", "airflow_version", "dag_s3_path", "environment_class",
              "retention_in_days", "versioning", "http_method", "path_part", "batch_size", "maximum_retry_attempts", "protocol", "endpoint",
              "kms_master_key_id", "type", "tier", "comparison_operator", "metric_name", "threshold", "state")
SENSITIVE_ATTR_RE = re.compile(r"(?i)password|secret_string|secret|token|private_key|credentials|value$|^value|key_material")


def _service_of(rtype):
    if rtype in RESOURCE_TYPES:
        return RESOURCE_TYPES[rtype]
    svc = rtype[4:].split("_", 1)[0] if rtype.startswith("aws_") else rtype.split("_", 1)[0]
    return svc, rtype.split("_", 1)[-1].replace("_", " "), ("name",)


NOISE_RE = re.compile(r"^aws_(iam_|.*_policy$|.*_policy_attachment$|lambda_permission$|security_group|vpc|subnet|route_table|route$|"
                      r"internet_gateway|nat_gateway|eip|cloudwatch_log_group|kms_|acm_|network_|.*_attachment$|s3_bucket_(acl|versioning|"
                      r"server_side|public_access|ownership|lifecycle|cors|logging|website|policy)|appautoscaling|launch_template|"
                      r"autoscaling_|default_|key_pair|ebs_|instance$|ami)")


# --------------------------------------------------------------------------
# Loading modules
# --------------------------------------------------------------------------


def _tf_files(ws, repo_name):
    rows = read_jsonl(ws.p("census", "files", repo_name + ".jsonl"))
    return [r["path"] for r in rows if r["path"].endswith((".tf", ".tfvars"))]


def _norm_dir(p):
    p = os.path.normpath(p).replace("\\", "/")
    return "." if p in ("", ".") else p


class _Loader(object):
    def __init__(self, ws):
        self.ws = ws
        self.repos = {r["name"]: r for r in ws.repos()}
        self.dirs = {}       # (repo, dir) -> list of (file, root Block)
        self.tfvars = {}     # (repo, dir) -> {file: {name: raw}}
        self.scopes = []     # instantiated scopes (all modules)

    def load(self):
        for name, r in sorted(self.repos.items()):
            for rel in _tf_files(self.ws, name):
                path = os.path.join(r["path"], rel)
                try:
                    with open(path, "r", encoding="utf-8", errors="replace") as fh:
                        text = fh.read(2_000_000)
                except OSError:
                    continue
                d = _norm_dir(os.path.dirname(rel))
                if rel.endswith(".tfvars"):
                    self.tfvars.setdefault((name, d), {})[rel] = _tfvars(text)
                else:
                    self.dirs.setdefault((name, d), []).append((rel, parse_hcl(text, rel)))
        referenced = set()
        for (repo, d), files in self.dirs.items():
            for _rel, root in files:
                for mb in root.sub("module"):
                    src = self._eval_literal(mb.attr("source"))
                    if src and src.startswith("."):
                        referenced.add((repo, _norm_dir(os.path.join(d, src))))
        roots = sorted(k for k in self.dirs if k not in referenced)
        for repo, d in roots:
            tv = self.tfvars.get((repo, d), {})
            chosen = None
            for cand in sorted(tv, key=lambda f: (0 if f.endswith("terraform.tfvars") else (1 if ".auto." in f else 2), f)):
                chosen = cand
                break
            values = {}
            for f in sorted(tv):
                if f.endswith(".auto.tfvars"):
                    values.update({k: (v, None) for k, v in tv[f].items()})
            if chosen:
                values.update({k: (v, None) for k, v in tv[chosen].items()})
            scope = Scope(repo, d, "", {}, None)
            scope.tfvars_file = chosen
            scope.tfvars_variants = sorted(tv)
            for k, (raw, _s) in values.items():
                scope.var_values[k] = (raw, scope)
            self._instantiate(scope, repo, d, depth=0)
        return self

    @staticmethod
    def _eval_literal(raw):
        if raw and raw.startswith('"') and raw.endswith('"'):
            return raw[1:-1]
        return None

    def _instantiate(self, scope, repo, d, depth):
        self.scopes.append(scope)
        files = self.dirs.get((repo, d), [])
        module_blocks = []
        for rel, root in files:
            for b in root.blocks:
                if b.type == "variable" and b.labels:
                    if b.attr("default") is not None:
                        scope.var_defaults[b.labels[0]] = b.attr("default")
                elif b.type == "locals":
                    for k, (raw, _ln) in b.attrs.items():
                        scope.locals[k] = raw
                elif b.type == "output" and b.labels:
                    scope.outputs[b.labels[0]] = b.attr("value")
                elif b.type == "resource" and len(b.labels) >= 2:
                    scope.resources["%s.%s" % (b.labels[0], b.labels[1])] = b
                elif b.type == "data" and len(b.labels) >= 2:
                    scope.data["data.%s.%s" % (b.labels[0], b.labels[1])] = b
                elif b.type == "module" and b.labels:
                    module_blocks.append(b)
        for vname in list(scope.var_values):
            raw, sc = scope.var_values[vname]
            if sc is None:
                scope.var_values[vname] = (raw, scope)
        for mb in module_blocks:
            src = scope.ev(mb.attr("source")) if mb.attr("source") else None
            inputs = {k: (raw, scope) for k, (raw, _ln) in mb.attrs.items() if k not in ("source", "version", "providers", "count", "for_each",
                                                                                         "depends_on")}
            prefix = scope.prefix + "module.%s." % mb.labels[0]
            if isinstance(src, str) and src.startswith(".") and depth < 6:
                cd = _norm_dir(os.path.join(d, src))
                child = Scope(repo, cd, prefix, inputs, scope)
                scope.modules[mb.labels[0]] = child
                self._instantiate(child, repo, cd, depth + 1)
            else:
                # remote module: keep it as one opaque resource so it still shows up (and can be mapped by its inputs)
                child = Scope(repo, d, prefix, inputs, scope)
                child.remote_source = src if isinstance(src, str) else None
                child.module_block = mb
                scope.modules[mb.labels[0]] = child
                self.scopes.append(child)


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------


def _first_str(v):
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        for x in v:
            if isinstance(x, str):
                return x
    return None


def _clean_name(v):
    if not isinstance(v, str):
        return None
    return v.strip() or None


def _record(scope, local_addr, b, data_src=False):
    rtype, tfname = b.labels[0], b.labels[1]
    service, kind, name_attrs = _service_of(rtype)
    name = None
    for a in name_attrs:
        if b.attr(a) is not None:
            name = _clean_name(_first_str(scope.ev(b.attr(a))))
            if name:
                break
    attrs = {}
    for a in SHOW_ATTRS:
        raw = b.attr(a)
        if raw is None or SENSITIVE_ATTR_RE.search(a):
            continue
        v = scope.ev(raw)
        if isinstance(v, (str, list)) and v:
            vv = v if isinstance(v, str) else ", ".join(x for x in v if isinstance(x, str))
            vv = redact_value(a, vv)
            if vv:
                attrs[a] = vv[:200]
    return {
        "address": scope.addr(local_addr), "type": rtype, "tf_name": tfname, "service": service, "kind": kind,
        "name": name or tfname, "named": bool(name), "repo": scope.repo, "file": b.file, "line": b.line, "end_line": b.end_line,
        "module": scope.prefix.rstrip(".") or None, "attrs": attrs, "env": {}, "system": None, "map_confidence": None, "map_reason": None,
    }


def _env_from_value(scope, v, out):
    if isinstance(v, dict):
        for k, x in v.items():
            if k == "__json__":
                continue
            if isinstance(x, Ref):
                out[k] = {"ref": x.addr, "attr": x.attr}
            elif isinstance(x, str):
                out[k] = {"value": redact_value(k, x)}


CONTAINER_ENV_RES = [
    re.compile(r"\{\s*name\s*=\s*\"(\w+)\"\s*,?\s*value\s*=\s*([^}\n]+?)\s*,?\s*\}"),
    re.compile(r"\{\s*\"name\"\s*:\s*\"(\w+)\"\s*,\s*\"value\"\s*:\s*\"([^\"]*)\"\s*\}"),
]
IMAGE_RES = [re.compile(r"\bimage\s*=\s*(\"[^\"\n]+\"|[\w.\[\]\-]+)"), re.compile(r"\"image\"\s*:\s*\"([^\"]+)\"")]


def _container_info(scope, raw, out_env):
    images = []
    for i, rx in enumerate(CONTAINER_ENV_RES):
        for m in rx.finditer(raw or ""):
            val = m.group(2).strip()
            v = scope.ev(val) if i == 0 else val
            if isinstance(v, Ref):
                out_env[m.group(1)] = {"ref": v.addr, "attr": v.attr}
            elif isinstance(v, str):
                out_env[m.group(1)] = {"value": redact_value(m.group(1), v)}
    for i, rx in enumerate(IMAGE_RES):
        for m in rx.finditer(raw or ""):
            v = scope.ev(m.group(1)) if i == 0 else m.group(1)
            if isinstance(v, str):
                images.append(v)
    return images


def build_registry(ws):
    """Parse all Terraform in the workspace's repositories; return the registry dict."""
    loader = _Loader(ws).load()
    resources = {}
    edges = []
    scopes_by_addr = {}
    for scope in loader.scopes:
        mb = getattr(scope, "module_block", None)
        if mb is not None:
            inputs = {k: scope.var(k) for k in scope.var_values}
            name = _first_str(inputs.get("function_name")) or _first_str(inputs.get("name")) or mb.labels[0]
            rec = {"address": scope.prefix.rstrip("."), "type": "module", "tf_name": mb.labels[0], "service": "module",
                   "kind": "external module", "name": name, "named": True, "repo": scope.repo, "file": mb.file, "line": mb.line,
                   "end_line": mb.end_line, "module": None, "attrs": {"source": (getattr(scope, "remote_source", None) or "?")[:160]},
                   "env": {}, "system": None, "map_confidence": None, "map_reason": None, "inputs": {}}
            for k in ("handler", "runtime", "source_dir", "filename", "image_uri", "s3_key"):
                if isinstance(inputs.get(k), str):
                    rec["inputs"][k] = inputs[k]
            if "function_name" in inputs or "handler" in inputs:
                rec["service"], rec["kind"] = "lambda", "function (module)"
            resources[rec["address"]] = rec
            scopes_by_addr[rec["address"]] = scope
            continue
        for local_addr, b in scope.resources.items():
            rtype = b.labels[0]
            if not rtype.startswith("aws_") or NOISE_RE.match(rtype):
                continue
            rec = _record(scope, local_addr, b)
            resources[rec["address"]] = rec
            scopes_by_addr[rec["address"]] = scope
            _wire(scope, rec, b, edges, resources)

    # second pass: references that need every resource present
    for addr, rec in resources.items():
        scope = scopes_by_addr[addr]
        if rec["type"] == "module":
            continue
        b = scope.resources.get(addr[len(scope.prefix):])
        if b is None:
            continue
        _env_and_packaging(scope, rec, b)
        _wire_late(scope, rec, b, edges, resources)

    _map_compute(ws, resources, scopes_by_addr, edges)
    reg = {"resources": sorted(resources.values(), key=lambda r: (r["repo"], r["service"], r["address"])), "edges": _dedupe(edges),
           "roots": [{"repo": s.repo, "dir": s.dir, "tfvars": getattr(s, "tfvars_file", None), "tfvars_variants": getattr(s, "tfvars_variants", [])}
                     for s in loader.scopes if s.parent is None and getattr(s, "module_block", None) is None]}
    return reg


def _dedupe(edges):
    seen, out = set(), []
    for e in edges:
        k = (e["from"], e["to"], e["kind"], e.get("detail"))
        if k in seen:
            continue
        seen.add(k)
        out.append(e)
    return out


def _edge(edges, frm, to, kind, rec, detail=None, line=None, **extra):
    if not frm or not to:
        return
    e = {"from": frm, "to": to, "kind": kind, "detail": detail, "repo": rec["repo"], "file": rec["file"], "line": line or rec["line"],
         "via": rec["address"]}
    e.update({k: v for k, v in extra.items() if v})
    edges.append(e)


def _target(scope, raw):
    """A target expression -> registry address (Ref) or external endpoint string."""
    if raw is None:
        return None
    v = scope.ev(raw)
    if isinstance(v, Ref):
        return v.addr
    refs = scope.refs_in(raw)
    if refs:
        return refs[0].addr
    if isinstance(v, str) and v:
        return "name:" + v
    return None


def _wire(scope, rec, b, edges, resources):
    """Edges that only need the block itself (targets resolved to addresses; names checked later)."""
    t = rec["type"]
    if t == "aws_lambda_event_source_mapping":
        src = _target(scope, b.attr("event_source_arn"))
        fn = _target(scope, b.attr("function_name"))
        _edge(edges, src, fn, "triggers", rec, detail="batch %s" % scope.ev(b.attr("batch_size")) if b.attr("batch_size") else None)
    elif t == "aws_sns_topic_subscription":
        topic = _target(scope, b.attr("topic_arn"))
        proto = scope.ev(b.attr("protocol")) if b.attr("protocol") else None
        ep_raw = b.attr("endpoint")
        ep = _target(scope, ep_raw)
        if isinstance(proto, str) and proto in ("http", "https", "email", "email-json", "sms") and ep and ep.startswith("name:"):
            ep = "external:" + ep[5:]
        _edge(edges, topic, ep, "subscribes", rec, detail=proto if isinstance(proto, str) else None)
    elif t == "aws_s3_bucket_notification":
        bucket = _target(scope, b.attr("bucket"))
        for nb in b.blocks:
            key = {"lambda_function": "lambda_function_arn", "queue": "queue_arn", "topic": "topic_arn"}.get(nb.type)
            if not key:
                continue
            tgt = _target(scope, nb.attr(key))
            pre = scope.ev(nb.attr("filter_prefix")) if nb.attr("filter_prefix") else None
            suf = scope.ev(nb.attr("filter_suffix")) if nb.attr("filter_suffix") else None
            det = " ".join(x for x in (("prefix " + pre) if isinstance(pre, str) else "", ("suffix " + suf) if isinstance(suf, str) else "") if x)
            _edge(edges, bucket, tgt, "notifies", rec, detail=det or None, line=nb.line, prefix=pre if isinstance(pre, str) else None)
    elif t == "aws_cloudwatch_event_target":
        rule = _target(scope, b.attr("rule"))
        tgt = _target(scope, b.attr("arn"))
        _edge(edges, rule, tgt, "targets", rec)
    elif t == "aws_scheduler_schedule":
        for tb in b.sub("target"):
            _edge(edges, rec["address"], _target(scope, tb.attr("arn")), "targets", rec, line=tb.line)
    elif t == "aws_apigatewayv2_integration":
        _edge(edges, rec["address"], _target(scope, b.attr("integration_uri")), "integrates", rec,
              detail=scope.ev(b.attr("integration_type")) if b.attr("integration_type") else None)
    elif t == "aws_api_gateway_integration":
        _edge(edges, rec["address"], _target(scope, b.attr("uri")), "integrates", rec)
    elif t == "aws_ecs_service":
        _edge(edges, rec["address"], _target(scope, b.attr("task_definition")), "runs", rec)
    elif t == "aws_sqs_queue":
        rp = b.attr("redrive_policy") or ""
        for r in scope.refs_in(rp):
            _edge(edges, rec["address"], r.addr, "dead-letter", rec)
    elif t == "aws_sfn_state_machine":
        for r in scope.refs_in(b.attr("definition") or ""):
            _edge(edges, rec["address"], r.addr, "orchestrates", rec)
    elif t == "aws_lb_listener_rule":
        for r in scope.refs_in(b.attr("listener_arn") or ""):
            pass


def _wire_late(scope, rec, b, edges, resources):
    t = rec["type"]
    if t == "aws_apigatewayv2_route":
        tgt = b.attr("target") or ""
        for r in scope.refs_in(tgt):
            _edge(edges, rec["address"], r.addr, "routes", rec, detail=rec["name"])
    elif t == "aws_api_gateway_method":
        res = scope.refs_in(b.attr("resource_id") or "")
        path = _rest_path(scope, res[0].addr if res else None, resources)
        rec["name"] = "%s %s" % (rec["attrs"].get("http_method") or "ANY", path or "/")
        rec["named"] = True
    elif t == "aws_api_gateway_integration":
        res = scope.refs_in(b.attr("resource_id") or "")
        meth = scope.ev(b.attr("http_method")) if b.attr("http_method") else None
        path = _rest_path(scope, res[0].addr if res else None, resources)
        rec["name"] = "%s %s" % (meth if isinstance(meth, str) else "ANY", path or "/")
        rec["named"] = True


def _rest_path(scope, addr, resources, depth=0):
    if not addr or depth > 12:
        return ""
    loc = addr[len(scope.prefix):]
    b = scope.resources.get(loc)
    if b is None:
        return ""
    part = scope.ev(b.attr("path_part")) if b.attr("path_part") else ""
    parent = scope.refs_in(b.attr("parent_id") or "")
    base = _rest_path(scope, parent[0].addr, resources, depth + 1) if parent and parent[0].attr != "root_resource_id" else ""
    return (base.rstrip("/") + "/" + (part if isinstance(part, str) else "{}")) if part else base


def _env_and_packaging(scope, rec, b):
    t = rec["type"]
    pkg = {}
    if t == "aws_lambda_function":
        for eb in b.sub("environment"):
            v = scope.ev(eb.attr("variables")) if eb.attr("variables") else None
            _env_from_value(scope, v, rec["env"])
        for a in ("filename", "s3_key", "image_uri", "source_code_hash"):
            raw = b.attr(a)
            if raw is None:
                continue
            v = scope.ev(raw)
            if isinstance(v, Ref) and v.addr.split(".")[-2:-1] and "archive_file" in v.addr:
                db = scope.data.get(v.addr[len(scope.prefix):])
                if db is not None:
                    for k in ("source_dir", "source_file"):
                        if db.attr(k):
                            sv = scope.ev(db.attr(k))
                            if isinstance(sv, str):
                                pkg["source_dir" if k == "source_dir" else "source_file"] = sv
            elif isinstance(v, str) and a != "source_code_hash":
                pkg[a] = v
        h = scope.ev(b.attr("handler")) if b.attr("handler") else None
        if isinstance(h, str):
            pkg["handler"] = h
    elif t in ("aws_ecs_task_definition", "aws_batch_job_definition"):
        raw = b.attr("container_definitions") or b.attr("container_properties") or ""
        imgs = _container_info(scope, raw, rec["env"])
        if imgs:
            pkg["images"] = imgs
    elif t == "aws_glue_job":
        for cb in b.sub("command"):
            v = scope.ev(cb.attr("script_location")) if cb.attr("script_location") else None
            if isinstance(v, str):
                pkg["script_location"] = v
    if pkg:
        rec["package"] = pkg


# --------------------------------------------------------------------------
# Compute -> repository mapping
# --------------------------------------------------------------------------


def _segments(p):
    return [s for s in re.split(r"[/\\]+", p or "") if s and s not in (".", "..") and not s.startswith("${")]


def _map_compute(ws, resources, scopes_by_addr, edges):
    repos = [r["name"] for r in ws.repos()]
    aliases = {}
    for r in ws.repos():
        for a in [r["name"]] + list(r.get("aliases") or []):
            aliases[a.lower()] = r["name"]
    files = {name: [row["path"] for row in read_jsonl(ws.p("census", "files", name + ".jsonl"))] for name in repos}
    basenames = defaultdict(list)
    for name, fl in files.items():
        for f in fl:
            basenames[os.path.basename(f)].append((name, f))

    def repo_in_path(p):
        segs = _segments(p)
        for i in range(len(segs) - 1, -1, -1):
            s = re.sub(r"\.(zip|jar|tar\.gz|tgz)$", "", segs[i]).lower()
            s2 = re.sub(r"[:@].*$", "", s)
            for cand in (s, s2):
                if cand in aliases:
                    return aliases[cand], "/".join(segs[i + 1:])
        return None, None

    def handler_file(repo, sub, handler, runtime):
        if not handler:
            return None
        if "::" in handler:  # Java Class::method
            cls = handler.split("::")[0].split(".")[-1] + ".java"
            hits = [f for f in files.get(repo, []) if f.endswith("/" + cls)]
            return hits[0] if hits else None
        mod = handler.rsplit(".", 1)[0].replace(".", "/") if "." in handler else handler
        cands = [mod + ext for ext in (".py", ".js", ".mjs", ".ts", ".rb")]
        fl = files.get(repo, [])
        for c in cands:
            for prefix in ([sub + "/"] if sub else []) + [""]:
                if prefix + c in fl:
                    return prefix + c
        for c in cands:
            hits = [f for f in fl if f.endswith("/" + c)]
            if len(hits) == 1:
                return hits[0]
        return None

    for addr, rec in resources.items():
        t = rec["type"]
        pkg = dict(rec.get("package") or {}, **(rec.get("inputs") or {}))
        if t in ("aws_lambda_function",) or rec.get("kind") == "function (module)":
            handler = pkg.get("handler")
            sys_, sub, conf, why = None, None, None, None
            for k in ("source_dir", "source_file", "filename", "s3_key", "image_uri"):
                if pkg.get(k):
                    r, s = repo_in_path(pkg[k])
                    if r:
                        sys_, sub, conf, why = r, s, ("high" if k in ("source_dir", "source_file", "filename") else "medium"), \
                            "deployment package path %s names the repository" % k
                        break
            hf = handler_file(sys_, sub, handler, None) if sys_ else None
            if sys_ and hf:
                conf, why = "high", why + "; handler file %s exists there" % hf
            if not sys_ and handler:
                found = []
                for r in repos:
                    f = handler_file(r, None, handler, None)
                    if f:
                        found.append((r, f))
                if len(found) == 1:
                    sys_, hf, conf, why = found[0][0], found[0][1], "medium", "handler module %s found only in this repository" % found[0][1]
                elif found:
                    rec["map_candidates"] = sorted({r for r, _f in found})
            if not sys_:
                toks = set(re.split(r"[-_.]+", (rec["name"] or "").lower()))
                best = [r for r in repos if r.lower() in (rec["name"] or "").lower() or set(r.lower().split("-")) <= toks]
                if len(best) == 1:
                    sys_, conf, why = best[0], "low", "function name resembles the repository name"
            if sys_:
                rec.update({"system": sys_, "map_confidence": conf, "map_reason": why, "handler_file": hf})
        elif t in ("aws_ecs_task_definition", "aws_batch_job_definition"):
            for img in pkg.get("images") or []:
                repo_part = img.rsplit("/", 1)[-1].split(":")[0].split("@")[0].lower()
                if repo_part in aliases:
                    rec.update({"system": aliases[repo_part], "map_confidence": "high", "map_reason": "container image %s is built from it" % repo_part})
                    break
                hit = [r for r in repos if r.lower() in repo_part]
                if len(hit) == 1:
                    rec.update({"system": hit[0], "map_confidence": "medium", "map_reason": "container image name contains the repository name"})
                    break
            if not rec["system"] and (rec["name"] or "").lower() in aliases:
                rec.update({"system": aliases[rec["name"].lower()], "map_confidence": "medium", "map_reason": "task family equals the repository name"})
        elif t == "aws_glue_job":
            loc = pkg.get("script_location") or ""
            base = os.path.basename(loc)
            hits = basenames.get(base, [])
            if len({r for r, _f in hits}) == 1:
                rec.update({"system": hits[0][0], "map_confidence": "medium", "map_reason": "Glue script %s exists only in this repository" % hits[0][1],
                            "handler_file": hits[0][1]})
    # ECS services inherit from their task definition
    for e in edges:
        if e["kind"] == "runs" and e["to"] in resources and resources[e["to"]]["system"]:
            svc = resources.get(e["from"])
            if svc and not svc["system"]:
                td = resources[e["to"]]
                svc.update({"system": td["system"], "map_confidence": td["map_confidence"], "map_reason": "runs task definition " + td["name"]})
    # Airflow environments run the repositories that hold DAG definitions
    dag_repos = sorted({row["repo"] for name in repos for row in read_jsonl(ws.p("scan", "facts", name + ".jsonl")) if row["category"] == "dag"})
    for rec in resources.values():
        if rec["type"] == "aws_mwaa_environment" and dag_repos:
            rec.update({"system": dag_repos[0] if len(dag_repos) == 1 else None, "runs_systems": dag_repos,
                        "map_confidence": "medium" if len(dag_repos) == 1 else "low",
                        "map_reason": "the estate's Airflow DAGs live in %s" % ", ".join(dag_repos)})


# --------------------------------------------------------------------------
# Resolving code facts to resources
# --------------------------------------------------------------------------

FACT_SERVICE = {
    ("message_producer", "sqs"): "sqs", ("message_consumer", "sqs"): "sqs",
    ("message_producer", "sns"): "sns", ("message_consumer", "sns"): "sns",
    ("message_producer", "kinesis"): "kinesis", ("message_consumer", "kinesis"): "kinesis",
    ("message_producer", "firehose"): "firehose",
    ("message_producer", "eventbridge"): "eventbridge",
}


def fact_service(f):
    c, d = f["category"], f["data"]
    if c in ("message_producer", "message_consumer"):
        return FACT_SERVICE.get((c, d.get("broker")))
    if c == "file_transfer" and d.get("protocol") == "s3":
        return "s3"
    if c == "data_access" and d.get("store") == "dynamodb":
        return "dynamodb"
    if c == "aws_call":
        return {"lambda": "lambda", "glue": "glue", "stepfunctions": "stepfunctions", "ecs": "ecs", "batch": "batch"}.get(d.get("service"))
    if c == "secret_ref":
        return d.get("store")
    return None


VALUE_KEY = {"message_producer": "channel", "message_consumer": "channel", "file_transfer": "target", "data_access": "table", "aws_call": "resource",
             "secret_ref": "name"}


class Resolver(object):
    def __init__(self, reg):
        self.reg = reg
        self.by_addr = {r["address"]: r for r in reg["resources"]}
        self.by_service_name = defaultdict(list)
        for r in reg["resources"]:
            svc = r["service"]
            for n in {(r["name"] or "").lower(), r["tf_name"].lower(), r["tf_name"].lower().replace("_", "-")}:
                if n:
                    self.by_service_name[(svc, n)].append(r["address"])
        self.compute_by_repo = defaultdict(list)
        for r in reg["resources"]:
            if r.get("system") and r["env"]:
                self.compute_by_repo[r["system"]].append(r)
        self.triggers = defaultdict(list)  # compute address -> [edge]
        for e in reg["edges"]:
            self.triggers[e["to"]].append(e)

    def by_name(self, service, value):
        if not value:
            return None, None
        v = value.lower().strip().strip("/")
        hits = self.by_service_name.get((service, v), [])
        if len(set(hits)) == 1:
            return hits[0], "name"
        cands = [r for r in self.reg["resources"] if r["service"] == service and r["named"] and
                 ((r["name"] or "").lower().endswith("-" + v) or (r["name"] or "").lower().endswith("_" + v))]
        if len(cands) == 1:
            return cands[0]["address"], "name-suffix"
        return None, None

    def env_binding(self, repo, path, var):
        comps = [c for c in self.compute_by_repo.get(repo, []) if var in c["env"]]
        if not comps:
            return None, None
        own = [c for c in comps if c.get("handler_file") == path]
        pick = own or comps
        targets = {(c["env"][var].get("ref") or "value:" + str(c["env"][var].get("value"))) for c in pick}
        if len(targets) != 1:
            return None, None
        c = pick[0]
        b = c["env"][var]
        if b.get("ref"):
            return b["ref"], "environment variable %s of %s" % (var, c["address"])
        return "value:" + str(b.get("value")), "environment variable %s of %s" % (var, c["address"])

    def resolve(self, f):
        """Return (address, name, how) for a fact, or (None, None, None)."""
        svc = fact_service(f)
        if not svc:
            return None, None, None
        key = VALUE_KEY.get(f["category"])
        raw = f["data"].get("raw") or f["data"].get(key)
        addr, how = None, None
        if isinstance(raw, str):
            m = re.search(r"\$\{(\w+)\}", raw)
            if m:
                a, why = self.env_binding(f["repo"], f["path"], m.group(1))
                if a and a.startswith("value:"):
                    addr, how = self.by_name(svc, a[6:].rsplit("/", 1)[-1].rsplit(":", 1)[-1])
                    how = why if addr else None
                elif a:
                    addr, how = a, why
            if not addr:
                last = raw.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1] if "${" not in raw else None
                if last:
                    addr, how = self.by_name(svc, last)
                    how = "resource name" if addr else None
        if not addr and svc == "s3" and not raw:
            # bucket taken from the triggering event: the function is notified by exactly one bucket
            for c in self.compute_by_repo.get(f["repo"], []) + [r for r in self.reg["resources"] if r.get("system") == f["repo"]]:
                if c.get("handler_file") == f["path"]:
                    srcs = {e["from"] for e in self.triggers.get(c["address"], []) if e["kind"] == "notifies"}
                    if len(srcs) == 1:
                        addr, how = srcs.pop(), "bucket notification that triggers %s" % c["address"]
                        break
        if not addr or addr not in self.by_addr:
            return None, None, None
        r = self.by_addr[addr]
        if r["service"] != svc and not (svc == "eventbridge" and r["service"] == "eventbridge"):
            return None, None, None
        return addr, r["name"], how


def resolve_facts(reg, facts):
    """Annotate facts in place with the resource they touch. Returns {fact id: resolution}."""
    res = Resolver(reg)
    out = {}
    for f in facts:
        addr, name, how = res.resolve(f)
        if not addr:
            continue
        key = VALUE_KEY.get(f["category"])
        d = f["data"]
        if key and d.get(key) and d.get(key) != name and "raw" not in d:
            d["raw"] = d.get(key)
        d[key] = name
        d["resource"] = addr
        d["resolved_by"] = how
        out[f["id"]] = {"resource": addr, "name": name, "how": how}
    return out


def registry_id(reg_repo, addr):
    return "R-" + short_hash("%s|%s" % (reg_repo, addr), 10)
