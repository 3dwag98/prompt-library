"""Python rule family for cloud-native and data-pipeline code.

Covers what plain web-framework rules cannot see in Python estates that run
on AWS and schedule work with Airflow:

  * Airflow DAGs: DAG definitions (classic and decorator style), schedules
    (cron, presets, intervals, data-aware), tasks and operators, task order,
    cross-DAG dependencies (sensors, triggers, datasets) and what each task
    touches (Glue, Lambda, ECS, S3, SQL, HTTP, queues).
  * AWS SDK calls: SQS, SNS, S3, Lambda, DynamoDB, Kinesis, Firehose,
    EventBridge, Step Functions, Glue, Athena, ECS, Batch, SES, Secrets
    Manager / SSM (names only), data-lake paths (s3://...) read or written by
    Spark, pandas and friends.
  * Lambda handlers and the event shape they expect (queue, bucket, topic,
    schedule, HTTP).

New fact categories (data keys in brackets):
  dag             Airflow DAG              [dag_id, schedule, schedule_kind, datasets, description, tags, catchup, retries, tasks, edges]
  dag_task        task inside a DAG        [dag_id, task_id, operator, callable, target, outlets, inlets, retries]
  dag_dependency  DAG -> DAG dependency    [dag_id, other_dag, kind, task_id, dataset]
  aws_call        call to a managed service[service, op, resource, mode, via]
  lambda_handler  serverless entry point   [function, module, triggers]
  secret_ref      secret / parameter name  [name, store]
"""

import re

from .rules import _balanced, _emit_sql, _iter_calls, _lits, _split_top

# --------------------------------------------------------------------------
# argument helpers
# --------------------------------------------------------------------------


def _args(argstr):
    """Split a call's argument string into (positional list, keyword dict) of raw expressions."""
    pos, kw = [], {}
    for part in _split_top(argstr or ""):
        p = part.strip()
        if not p:
            continue
        m = re.match(r"^([A-Za-z_]\w*)\s*=(?!=)\s*([\s\S]+)$", p)
        if m:
            kw[m.group(1)] = m.group(2).strip()
        elif p.startswith("**"):
            continue
        else:
            pos.append(p)
    return pos, kw


def _val(ctx, expr):
    """Resolve an expression to a string, or None when nothing literal is known."""
    if expr is None:
        return None
    e = expr.strip()
    if e in ("None", "True", "False", ""):
        return None
    v, _ = ctx.resolve(e)
    if v is None or v.strip("{}") == "":
        return None
    return v


def _pick(ctx, kw, pos, names, index=None):
    for n in names:
        if n in kw:
            return _val(ctx, kw[n])
    if index is not None and len(pos) > index:
        return _val(ctx, pos[index])
    return None


def _last_segment(v):
    """Queue URLs, ARNs and paths -> the resource name at their end."""
    if not v:
        return v
    if v.startswith("${") and v.endswith("}"):
        return v
    v = v.rstrip("/")
    if v.startswith("arn:"):
        return v.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
    if v.startswith(("http://", "https://")):
        return v.rsplit("/", 1)[-1]
    return v


def _s3_parts(uri):
    m = re.match(r"^s3a?://([^/]+)/?(.*)$", uri or "")
    return (m.group(1), m.group(2)) if m else (None, None)


# --------------------------------------------------------------------------
# AWS SDK
# --------------------------------------------------------------------------

CLIENT_RE = re.compile(
    r"(?m)^[ \t]*((?:self\.|cls\.)?[A-Za-z_]\w*)\s*(?::\s*[\w\[\]., ]+)?\s*=\s*(?:[\w.]+\.)?(client|resource)\s*\(\s*(?:service_name\s*=\s*)?['\"]([\w\-]+)['\"]"
)
INLINE_CLIENT_RE = re.compile(r"\b(?:boto3|aioboto3|session|[\w.]*[sS]ession)\s*\.\s*(client|resource)\s*\(\s*['\"]([\w\-]+)['\"][^()]*\)\s*\.\s*(\w+)")
TABLE_RE = re.compile(r"(?m)^[ \t]*((?:self\.)?[A-Za-z_]\w*)\s*=\s*((?:self\.)?[A-Za-z_]\w*)\s*\.\s*(Table|Bucket|Queue|Topic)\s*\(([^)\n]*)\)")

WRITE_S3 = {"put_object", "upload_file", "upload_fileobj", "copy_object", "copy", "delete_object", "delete_objects", "put", "upload_file_obj"}
READ_S3 = {"get_object", "download_file", "download_fileobj", "list_objects", "list_objects_v2", "head_object", "select_object_content",
           "generate_presigned_url", "get_paginator"}
DDB_WRITE = {"put_item", "update_item", "delete_item", "batch_write_item", "transact_write_items", "batch_writer"}
DDB_READ = {"get_item", "query", "scan", "batch_get_item", "transact_get_items"}


def aws_sdk(ctx):
    t = ctx.text
    clients = {}
    for m in CLIENT_RE.finditer(t):
        clients[m.group(1)] = (m.group(3).lower(), m.group(2))
    handles = {}  # resource handles: table = ddb.Table("x"), bucket = s3.Bucket("x"), queue = sqs.Queue(url)
    for m in TABLE_RE.finditer(t):
        parent = clients.get(m.group(2))
        if not parent and m.group(3) not in ("Table", "Bucket"):
            continue
        pos, kw = _args(m.group(4))
        name = _val(ctx, pos[0]) if pos else _pick(ctx, kw, pos, ("name", "TableName", "url"))
        service = {"Table": "dynamodb", "Bucket": "s3", "Queue": "sqs", "Topic": "sns"}[m.group(3)]
        handles[m.group(1)] = (service, name)

    def handle_call(var, service, method, argstr, start, end):
        pos, kw = _args(argstr)
        if service == "sqs":
            if method in ("send_message", "send_message_batch"):
                q = _pick(ctx, kw, pos, ("QueueUrl",))
                ctx.emit("message_producer", start, {"broker": "sqs", "channel": _last_segment(q), "raw": q}, end, "aws.sqs-send")
            elif method == "receive_message":
                q = _pick(ctx, kw, pos, ("QueueUrl",))
                ctx.emit("message_consumer", start, {"broker": "sqs", "channel": _last_segment(q), "raw": q}, end, "aws.sqs-receive")
        elif service == "sns" and method == "publish":
            if "PhoneNumber" in kw:
                ctx.emit("notification", start, {"channel": "sms", "mechanism": "SNS"}, end, "aws.sns-sms")
                return
            q = _pick(ctx, kw, pos, ("TopicArn", "TargetArn"))
            ctx.emit("message_producer", start, {"broker": "sns", "channel": _last_segment(q), "raw": q}, end, "aws.sns-publish")
        elif service == "s3":
            if method in WRITE_S3 or method in READ_S3:
                if method in ("upload_file", "upload_fileobj"):
                    bucket = _pick(ctx, kw, pos, ("Bucket",), 1)
                    key = _pick(ctx, kw, pos, ("Key",), 2)
                elif method in ("download_file", "download_fileobj"):
                    bucket = _pick(ctx, kw, pos, ("Bucket",), 0)
                    key = _pick(ctx, kw, pos, ("Key",), 1)
                elif method == "generate_presigned_url":
                    params = kw.get("Params") or ""
                    bm = re.search(r"['\"]Bucket['\"]\s*:\s*([^,}]+)", params)
                    bucket, key = (_val(ctx, bm.group(1)) if bm else None), None
                else:
                    bucket = _pick(ctx, kw, pos, ("Bucket",))
                    key = _pick(ctx, kw, pos, ("Key", "Prefix"))
                if var in handles and handles[var][0] == "s3":
                    bucket = bucket or handles[var][1]
                op = "delete" if method.startswith("delete") else ("write" if method in WRITE_S3 else "read")
                ctx.emit("file_transfer", start, {"protocol": "s3", "op": op, "target": bucket, "key": key, "method": method}, end, "aws.s3")
        elif service == "lambda" and method in ("invoke", "invoke_async", "invoke_with_response_stream"):
            fn = _pick(ctx, kw, pos, ("FunctionName",))
            it = _pick(ctx, kw, pos, ("InvocationType",))
            ctx.emit("aws_call", start, {"service": "lambda", "op": "invoke", "resource": _last_segment(fn),
                                         "mode": "async" if (it == "Event" or method == "invoke_async") else "sync"}, end, "aws.lambda-invoke")
        elif service == "dynamodb" and (method in DDB_WRITE or method in DDB_READ):
            table = _pick(ctx, kw, pos, ("TableName",))
            if var in handles and handles[var][0] == "dynamodb":
                table = table or handles[var][1]
            if table:
                ctx.emit("data_access", start, {"op": "write" if method in DDB_WRITE else "read", "table": table, "via": "dynamodb",
                                                "store": "dynamodb"}, end, "aws.dynamodb")
        elif service == "kinesis" and method in ("put_record", "put_records", "get_records", "get_shard_iterator"):
            s = _pick(ctx, kw, pos, ("StreamName", "StreamARN"))
            cat = "message_producer" if method.startswith("put") else "message_consumer"
            ctx.emit(cat, start, {"broker": "kinesis", "channel": _last_segment(s), "raw": s}, end, "aws.kinesis")
        elif service == "firehose" and method in ("put_record", "put_record_batch"):
            s = _pick(ctx, kw, pos, ("DeliveryStreamName",))
            ctx.emit("message_producer", start, {"broker": "firehose", "channel": _last_segment(s), "raw": s}, end, "aws.firehose")
        elif service == "events" and method == "put_events":
            entries = kw.get("Entries") or (pos[0] if pos else "")
            src = re.search(r"['\"]Source['\"]\s*:\s*([^,}\n]+)", entries)
            dt = re.search(r"['\"]DetailType['\"]\s*:\s*([^,}\n]+)", entries)
            bus = re.search(r"['\"]EventBusName['\"]\s*:\s*([^,}\n]+)", entries)
            sv, dv = _val(ctx, src.group(1)) if src else None, _val(ctx, dt.group(1)) if dt else None
            ctx.emit("message_producer", start, {"broker": "eventbridge", "channel": "/".join(x for x in (sv, dv) if x) or None,
                                                 "source": sv, "detail_type": dv, "bus": _val(ctx, bus.group(1)) if bus else None}, end, "aws.eventbridge")
        elif service == "stepfunctions" and method in ("start_execution", "start_sync_execution"):
            sm = _pick(ctx, kw, pos, ("stateMachineArn",))
            ctx.emit("aws_call", start, {"service": "stepfunctions", "op": "start_execution", "resource": _last_segment(sm),
                                         "mode": "sync" if method == "start_sync_execution" else "async"}, end, "aws.sfn")
        elif service == "glue" and method in ("start_job_run", "start_crawler", "start_workflow_run"):
            j = _pick(ctx, kw, pos, ("JobName", "Name"))
            ctx.emit("aws_call", start, {"service": "glue", "op": method, "resource": j, "mode": "async"}, end, "aws.glue")
        elif service == "athena" and method == "start_query_execution":
            q = kw.get("QueryString")
            lit = _lits(q or "")
            if lit:
                _emit_sql(ctx, lit[0], start, end, "aws.athena-sql")
            ctx.emit("aws_call", start, {"service": "athena", "op": "query", "resource": None, "mode": "async"}, end, "aws.athena")
        elif service in ("rds-data", "redshift-data") and method in ("execute_statement", "batch_execute_statement"):
            lit = _lits(kw.get("sql") or kw.get("Sql") or "")
            if lit:
                _emit_sql(ctx, lit[0], start, end, "aws.data-api-sql")
        elif service == "ecs" and method == "run_task":
            td = _pick(ctx, kw, pos, ("taskDefinition",))
            ctx.emit("aws_call", start, {"service": "ecs", "op": "run_task", "resource": _last_segment(td), "mode": "async"}, end, "aws.ecs")
        elif service == "batch" and method == "submit_job":
            jd = _pick(ctx, kw, pos, ("jobDefinition",))
            ctx.emit("aws_call", start, {"service": "batch", "op": "submit_job", "resource": _last_segment(jd), "mode": "async"}, end, "aws.batch")
        elif service in ("ses", "sesv2") and method.startswith("send_"):
            ctx.emit("notification", start, {"channel": "email", "mechanism": "SES"}, end, "aws.ses")
        elif service == "secretsmanager" and method == "get_secret_value":
            ctx.emit("secret_ref", start, {"name": _pick(ctx, kw, pos, ("SecretId",)), "store": "secretsmanager"}, end, "aws.secret")
        elif service == "ssm" and method in ("get_parameter", "get_parameters", "get_parameters_by_path"):
            ctx.emit("secret_ref", start, {"name": _pick(ctx, kw, pos, ("Name", "Path")), "store": "ssm"}, end, "aws.ssm")
        elif service == "sagemaker-runtime" and method == "invoke_endpoint":
            ctx.emit("aws_call", start, {"service": "sagemaker", "op": "invoke_endpoint", "resource": _pick(ctx, kw, pos, ("EndpointName",)),
                                         "mode": "sync"}, end, "aws.sagemaker")

    known = set(clients) | set(handles)
    if known:
        rx = re.compile(r"(?<![\w.])(%s)\s*\.\s*(\w+)" % "|".join(re.escape(k) for k in sorted(known, key=len, reverse=True)))
        for m, argstr, end in _iter_calls(t, rx):
            var, method = m.group(1), m.group(2)
            if var in handles:
                service = handles[var][0]
            else:
                service = clients[var][0]
            handle_call(var, service, method, argstr, m.start(), end)
    for m in INLINE_CLIENT_RE.finditer(t):
        p = m.end()
        while p < len(t) and t[p] in " \t":
            p += 1
        if p < len(t) and t[p] == "(":
            end = _balanced(t, p)
            handle_call(None, m.group(2).lower(), m.group(3), t[p + 1:end - 1], m.start(), end)

    # data-lake paths read or written by Spark, pandas, wrangler, ...
    for m in re.finditer(r"['\"](s3a?://[^'\"\s{}]+)['\"]", t):
        before = t[max(0, m.start() - 160): m.start()]
        stmt = before.rsplit("\n", 1)[-1]
        if re.search(r"Dataset\s*\(\s*$", stmt):
            continue  # Airflow dataset, handled by the DAG rules
        bucket, key = _s3_parts(m.group(1))
        if not bucket:
            continue
        low = stmt.lower()
        if re.search(r"\.write\b|\.to_\w+\s*\(|\bsave\w*\s*\(|\bput\w*\s*\(|\bupload|\bsink|\bdest", low):
            op = "write"
        elif re.search(r"\bread\w*|\bload\w*\s*\(|\bget\w*\s*\(|\bdownload|\bsource|\bopen\s*\(", low):
            op = "read"
        else:
            op = "reference"
        ctx.emit("file_transfer", m.start(), {"protocol": "s3", "op": op, "target": bucket, "key": key, "method": "path"}, m.end(), "py.s3-path")


# --------------------------------------------------------------------------
# Lambda handlers
# --------------------------------------------------------------------------

TRIGGER_HINTS = [
    ("sqs", r"\[['\"]Records['\"]\][\s\S]{0,400}\[['\"]body['\"]\]|eventSourceARN[\s\S]{0,80}sqs"),
    ("s3", r"\[['\"]s3['\"]\]\s*\[['\"](bucket|object)['\"]\]"),
    ("sns", r"\[['\"]Sns['\"]\]"),
    ("kinesis", r"\[['\"]kinesis['\"]\]"),
    ("dynamodb-stream", r"\[['\"](NewImage|OldImage)['\"]\]"),
    ("eventbridge", r"\[['\"](detail-type|detail)['\"]\]"),
    ("http", r"\[['\"](httpMethod|requestContext|routeKey|queryStringParameters|pathParameters|body)['\"]\]"),
]


def lambda_handlers(ctx):
    t = ctx.text
    for m in re.finditer(r"(?m)^(?:async\s+)?def\s+(\w+)\s*\(\s*_?event\b[^,)]*,\s*_?context\b[^)]*\)\s*(?:->[^:]+)?:", t):
        nxt = re.search(r"(?m)^(?:def|class|async\s+def)\s", t[m.end():])
        body = t[m.end(): m.end() + (nxt.start() if nxt else 20000)]
        triggers = [name for name, rx in TRIGGER_HINTS if re.search(rx, body)]
        if "http" in triggers and len(triggers) > 1 and "sqs" in triggers:
            triggers.remove("http")  # record["body"] of a queue message, not an HTTP request
        module = re.sub(r"\.py$", "", ctx.rel).replace("/", ".")
        ctx.emit("lambda_handler", m.start(), {"function": m.group(1), "module": module, "triggers": triggers}, m.end(), "py.lambda-handler")


# --------------------------------------------------------------------------
# Airflow
# --------------------------------------------------------------------------

TARGET_KEYS = (
    "job_name", "function_name", "state_machine_arn", "task_definition", "cluster", "image", "bash_command", "sql", "query", "database",
    "endpoint", "http_conn_id", "method", "bucket_name", "bucket_key", "dest_bucket", "dest_bucket_name", "source_bucket_name",
    "source_bucket_key", "dest_bucket_key", "s3_bucket", "s3_key", "key", "prefix", "sqs_queue", "target_arn", "external_dag_id",
    "external_task_id", "trigger_dag_id", "postgres_conn_id", "conn_id", "aws_conn_id", "redshift_conn_id", "snowflake_conn_id",
    "mysql_conn_id", "table", "schema", "to", "subject", "application", "job_definition", "job_queue",
)
PERSONAL_KEYS = {"to", "owner", "email"}


def _block_end(t, start):
    """End offset of an indented block whose header line contains offset `start`."""
    line_start = t.rfind("\n", 0, start) + 1
    indent = len(t[line_start:start]) - len(t[line_start:start].lstrip())
    hdr_end = t.find(":\n", start)
    if hdr_end == -1:
        return len(t)
    pos = hdr_end + 2
    for m in re.finditer(r"(?m)^([ \t]*)(\S)", t[pos:]):
        if len(m.group(1)) <= indent and m.group(2) not in (")", "]", "}", "#"):
            return pos + m.start()
    return len(t)


def _schedule(ctx, raw, datasets_vars):
    if raw is None:
        return None, "unspecified", []
    r = raw.strip()
    if r == "None":
        return None, "manual", []
    if r.startswith("[") or "Dataset(" in r or r in datasets_vars or "DatasetAll" in r or "DatasetAny" in r:
        uris = []
        for item in re.findall(r"Dataset\(\s*([^)]+)\)|\b([A-Za-z_]\w*)\b", r):
            if item[0]:
                v = _val(ctx, item[0])
                if v:
                    uris.append(v)
            elif item[1] in datasets_vars:
                uris.append(datasets_vars[item[1]])
        return ", ".join(uris) or r[:80], "dataset", uris
    if r.startswith("timedelta") or "timedelta(" in r:
        return r[:80], "interval", []
    v = _val(ctx, r)
    if v is None:
        return r[:80], "expression", []
    if v.startswith("@"):
        return v, "preset", []
    return v, "cron", []


def airflow(ctx):
    t = ctx.text
    if not re.search(r"\bfrom\s+airflow\b|\bimport\s+airflow\b", t):
        return
    datasets = {}
    for m in re.finditer(r"(?m)^([A-Za-z_]\w*)\s*=\s*Dataset\s*\(\s*([^)]+)\)", t):
        v = _val(ctx, m.group(2))
        if v:
            datasets[m.group(1)] = v
    retries_default = None
    da = re.search(r"default_args\s*=\s*\{([\s\S]{0,800}?)\}", t)
    if da:
        rm = re.search(r"['\"]retries['\"]\s*:\s*(\d+)", da.group(1))
        retries_default = int(rm.group(1)) if rm else None

    # ---- DAG definitions -------------------------------------------------
    dags = []
    for m, argstr, end in _iter_calls(t, re.compile(r"(?<![\w.])(?:models\.)?DAG\b")):
        line_start = t.rfind("\n", 0, m.start()) + 1
        prefix = t[line_start:m.start()]
        if re.search(r"\b(class|def|import)\b", prefix):
            continue
        pos, kw = _args(argstr)
        dag_id = _pick(ctx, kw, pos, ("dag_id",), 0)
        var = None
        am = re.search(r"(\w+)\s*=\s*$", prefix)
        if am:
            var = am.group(1)
        wm = re.match(r"\s*as\s+(\w+)\s*:", t[end:end + 40])
        if wm:
            var = wm.group(1)
        is_with = bool(re.search(r"\bwith\s*$", prefix))
        rng = (m.start(), _block_end(t, m.start())) if is_with else (0, len(t))
        dags.append({"dag_id": dag_id, "var": var, "kw": kw, "start": m.start(), "end": end, "range": rng, "style": "classic"})
    for m in re.finditer(r"(?m)^[ \t]*@dag\b", t):
        p = m.end()
        argstr = ""
        if p < len(t) and t[p] == "(":
            e = _balanced(t, p)
            argstr = t[p + 1:e - 1]
            p = e
        fm = re.match(r"\s*(?:async\s+)?def\s+(\w+)", t[p:p + 300])
        if not fm:
            continue
        pos, kw = _args(argstr)
        dag_id = _pick(ctx, kw, pos, ("dag_id",)) or fm.group(1)
        def_off = p + fm.start(1)
        dags.append({"dag_id": dag_id, "var": fm.group(1), "kw": kw, "start": m.start(), "end": p + fm.end(),
                     "range": (m.start(), _block_end(t, def_off)), "style": "decorator", "func": fm.group(1)})
    if not dags:
        return
    dags.sort(key=lambda d: d["start"])

    def dag_for(off, kw=None):
        if kw and kw.get("dag"):
            ref = kw["dag"].strip()
            for d in dags:
                if d["var"] == ref:
                    return d
        inside = [d for d in dags if d["range"][0] <= off < d["range"][1] and d["range"] != (0, len(t))]
        if inside:
            return inside[-1]
        if len(dags) == 1:
            return dags[0]
        before = [d for d in dags if d["start"] <= off]
        return before[-1] if before else dags[0]

    for d in dags:
        d.update({"tasks": [], "edges": [], "var_task": {}, "func_task": {}})

    # ---- tasks: classic operators ----------------------------------------
    for m, argstr, end in _iter_calls(t, re.compile(r"(?<![\w.])([A-Z]\w*(?:Operator|Sensor|SensorAsync|OperatorAsync))\b")):
        line_start = t.rfind("\n", 0, m.start()) + 1
        prefix = t[line_start:m.start()]
        if re.search(r"\b(class|def|import)\b", prefix):
            continue
        pos, kw = _args(argstr)
        task_id = _pick(ctx, kw, pos, ("task_id",))
        if not task_id:
            continue
        d = dag_for(m.start(), kw)
        var = None
        am = re.search(r"(\w+)\s*=\s*$", prefix)
        if am:
            var = am.group(1)
        op = m.group(1)
        target = {}
        for k in TARGET_KEYS:
            if k in kw and k not in PERSONAL_KEYS:
                v = _val(ctx, kw[k])
                if v is None:
                    raw = kw[k].strip()
                    if raw and raw not in ("None",):
                        v = raw[:120]
                if v is not None:
                    target[k] = v[:200]
        callable_ = kw.get("python_callable", "").strip() or None
        outlets = _dataset_list(ctx, kw.get("outlets"), datasets)
        inlets = _dataset_list(ctx, kw.get("inlets"), datasets)
        retries = kw.get("retries")
        task = {"task_id": task_id, "operator": op, "var": var, "callable": callable_, "target": target, "outlets": outlets,
                "inlets": inlets, "retries": int(retries) if retries and retries.strip().isdigit() else retries_default,
                "trigger_rule": _val(ctx, kw.get("trigger_rule")), "line": ctx.line_of(m.start())}
        d["tasks"].append(task)
        if var:
            d["var_task"][var] = task_id
        ctx.emit("dag_task", m.start(), dict({"dag_id": d["dag_id"]}, **{k: v for k, v in task.items() if k not in ("var", "line")}), end,
                 "airflow.operator")
        _task_side_effects(ctx, d, task, kw, m.start(), end)

    # ---- tasks: TaskFlow (@task) ------------------------------------------
    for m in re.finditer(r"(?m)^[ \t]*@task(\.\w+)?\b(\s*\(([^)]*)\))?\s*\n(?:[ \t]*@[^\n]*\n)*[ \t]*(?:async\s+)?def\s+(\w+)", t):
        pos, kw = _args(m.group(3) or "")
        func = m.group(4)
        task_id = _pick(ctx, kw, pos, ("task_id",)) or func
        d = dag_for(m.start(), kw)
        outlets = _dataset_list(ctx, kw.get("outlets"), datasets)
        task = {"task_id": task_id, "operator": "@task" + (m.group(1) or ""), "var": None, "callable": func, "target": {},
                "outlets": outlets, "inlets": [], "retries": retries_default, "trigger_rule": None, "line": ctx.line_of(m.start())}
        d["tasks"].append(task)
        d["func_task"][func] = task_id
        ctx.emit("dag_task", m.start(), dict({"dag_id": d["dag_id"]}, **{k: v for k, v in task.items() if k not in ("var", "line")}),
                 m.end(), "airflow.taskflow")
        for u in outlets:
            ctx.emit("dag_dependency", m.start(), {"dag_id": d["dag_id"], "kind": "produces-dataset", "dataset": u, "task_id": task_id},
                     m.end(), "airflow.dataset-out")

    # ---- task order --------------------------------------------------------
    for d in dags:
        lo, hi = d["range"]
        body = t[lo:hi]
        names = dict(d["var_task"])
        tf = d["func_task"]

        def node(expr):
            e = expr.strip().strip("()")
            if e.startswith("[") and e.endswith("]"):
                out = []
                for it in _split_top(e[1:-1]):
                    out.extend(node(it))
                return out
            cm = re.match(r"^([A-Za-z_]\w*)\s*\(", e)
            if cm and cm.group(1) in tf:
                return [tf[cm.group(1)]]
            if e in names:
                return [names[e]]
            if e in tf:
                return [tf[e]]
            return []

        for sm in re.finditer(r"(?m)^[ \t]*([^\n#]*(?:>>|<<)[^\n#]*)$", body):
            stmt = sm.group(1)
            if "'" in stmt or '"' in stmt:
                continue
            rev = "<<" in stmt and ">>" not in stmt
            parts = re.split(r"<<" if rev else r">>", stmt)
            groups = [node(p) for p in parts]
            if rev:
                groups = groups[::-1]
            for a, b in zip(groups, groups[1:]):
                for x in a:
                    for y in b:
                        d["edges"].append([x, y])
        for sm in re.finditer(r"\b(\w+)\.set_(downstream|upstream)\s*\(\s*([^)]+)\)", body):
            a = node(sm.group(1))
            b = node(sm.group(3))
            for x in a:
                for y in b:
                    d["edges"].append([x, y] if sm.group(2) == "downstream" else [y, x])
        for sm, argstr, _e in _iter_calls(body, re.compile(r"(?<![\w.])chain\b")):
            groups = [node(p) for p in _split_top(argstr)]
            for a, b in zip(groups, groups[1:]):
                for x in a:
                    for y in b:
                        d["edges"].append([x, y])
        if tf:
            assigned = {}
            for am in re.finditer(r"(?m)^[ \t]*(\w+)\s*=\s*(\w+)\s*\(", body):
                if am.group(2) in tf:
                    assigned[am.group(1)] = tf[am.group(2)]
            call_rx = re.compile(r"(?<![\w.@])(%s)\b" % "|".join(re.escape(k) for k in tf))
            for cm, argstr, _e in _iter_calls(body, call_rx):
                if re.search(r"def\s+$", body[max(0, cm.start() - 10):cm.start()]):
                    continue
                child = tf[cm.group(1)]
                for ref in re.findall(r"([A-Za-z_]\w*)\s*\(", argstr):
                    if ref in tf:
                        d["edges"].append([tf[ref], child])
                for ref in re.findall(r"\b([A-Za-z_]\w*)\b", argstr):
                    if ref in assigned:
                        d["edges"].append([assigned[ref], child])
        seen = set()
        d["edges"] = [e for e in d["edges"] if e[0] != e[1] and not (tuple(e) in seen or seen.add(tuple(e)))]

    # ---- DAG facts -------------------------------------------------------
    for d in dags:
        kw = d["kw"]
        raw_sched = kw.get("schedule") or kw.get("schedule_interval") or kw.get("timetable")
        sched, kind, uris = _schedule(ctx, raw_sched, datasets)
        tags = _lits(kw.get("tags") or "")
        data = {"dag_id": d["dag_id"], "schedule": sched, "schedule_kind": kind, "datasets": uris,
                "description": _val(ctx, kw.get("description")) or _val(ctx, kw.get("doc_md")), "tags": tags,
                "catchup": (kw.get("catchup") or "").strip() or None, "retries": retries_default, "style": d["style"],
                "tasks": [{"task_id": x["task_id"], "operator": x["operator"], "line": x["line"], "callable": x["callable"],
                           "target": x["target"], "outlets": x["outlets"]} for x in d["tasks"]][:200],
                "edges": d["edges"][:400]}
        ctx.emit("dag", d["start"], data, d["end"], "airflow.dag")
        for u in uris:
            ctx.emit("dag_dependency", d["start"], {"dag_id": d["dag_id"], "kind": "consumes-dataset", "dataset": u}, d["end"], "airflow.dataset-in")


def _dataset_list(ctx, raw, datasets):
    if not raw:
        return []
    out = []
    for item in re.findall(r"Dataset\(\s*([^)]+)\)|\b([A-Za-z_]\w*)\b", raw):
        if item[0]:
            v = _val(ctx, item[0])
            if v:
                out.append(v)
        elif item[1] in datasets:
            out.append(datasets[item[1]])
    return out


def _task_side_effects(ctx, d, task, kw, start, end):
    """Translate what an operator touches into the common fact categories used for stitching."""
    op = task["operator"]
    tg = task["target"]
    dag_id = d["dag_id"]
    if "external_dag_id" in tg:
        ctx.emit("dag_dependency", start, {"dag_id": dag_id, "other_dag": tg["external_dag_id"], "kind": "waits-for",
                                           "task_id": task["task_id"], "other_task": tg.get("external_task_id")}, end, "airflow.external-sensor")
    if "trigger_dag_id" in tg:
        ctx.emit("dag_dependency", start, {"dag_id": dag_id, "other_dag": tg["trigger_dag_id"], "kind": "triggers", "task_id": task["task_id"]},
                 end, "airflow.trigger-dagrun")
    for u in task["outlets"]:
        ctx.emit("dag_dependency", start, {"dag_id": dag_id, "kind": "produces-dataset", "dataset": u, "task_id": task["task_id"]}, end,
                 "airflow.dataset-out")
    via = "airflow:%s.%s" % (dag_id, task["task_id"])
    if "job_name" in tg and re.search(r"Glue", op):
        ctx.emit("aws_call", start, {"service": "glue", "op": "start_job_run", "resource": tg["job_name"], "mode": "sync", "via": via}, end, "airflow.glue")
    if "function_name" in tg and re.search(r"Lambda", op):
        ctx.emit("aws_call", start, {"service": "lambda", "op": "invoke", "resource": _last_segment(tg["function_name"]), "mode": "sync", "via": via},
                 end, "airflow.lambda")
    if "state_machine_arn" in tg:
        ctx.emit("aws_call", start, {"service": "stepfunctions", "op": "start_execution", "resource": _last_segment(tg["state_machine_arn"]),
                                     "mode": "async", "via": via}, end, "airflow.sfn")
    if "task_definition" in tg and re.search(r"Ecs", op):
        ctx.emit("aws_call", start, {"service": "ecs", "op": "run_task", "resource": _last_segment(tg["task_definition"]), "mode": "sync", "via": via},
                 end, "airflow.ecs")
    if "job_definition" in tg and re.search(r"Batch", op):
        ctx.emit("aws_call", start, {"service": "batch", "op": "submit_job", "resource": _last_segment(tg["job_definition"]), "mode": "sync", "via": via},
                 end, "airflow.batch")
    if "image" in tg and re.search(r"Kubernetes|Docker|Pod", op):
        ctx.emit("aws_call", start, {"service": "container", "op": "run", "resource": tg["image"], "mode": "sync", "via": via}, end, "airflow.container")
    bucket = tg.get("bucket_name") or tg.get("dest_bucket") or tg.get("dest_bucket_name") or tg.get("s3_bucket") or tg.get("source_bucket_name")
    key = tg.get("bucket_key") or tg.get("dest_bucket_key") or tg.get("source_bucket_key") or tg.get("s3_key") or tg.get("key") or tg.get("prefix")
    if not bucket and key and key.startswith("s3://"):
        bucket, key = _s3_parts(key)
    if bucket and re.search(r"S3|Redshift|Sql|Gcs|Sftp", op):
        s3op = "wait" if "Sensor" in op else ("read" if re.search(r"ToRedshift|ToSql|ToSnowflake|S3To|Download|Read|List", op) else "write")
        ctx.emit("file_transfer", start, {"protocol": "s3", "op": s3op, "target": bucket, "key": key, "method": op, "via": via}, end, "airflow.s3")
    if "sqs_queue" in tg:
        ctx.emit("message_producer", start, {"broker": "sqs", "channel": _last_segment(tg["sqs_queue"]), "raw": tg["sqs_queue"], "via": via}, end,
                 "airflow.sqs")
    if "target_arn" in tg and "Sns" in op:
        ctx.emit("message_producer", start, {"broker": "sns", "channel": _last_segment(tg["target_arn"]), "raw": tg["target_arn"], "via": via}, end,
                 "airflow.sns")
    if "endpoint" in tg and re.search(r"Http", op):
        ctx.emit("http_client", start, {"method": (tg.get("method") or "POST").upper(), "url": tg["endpoint"], "path": tg["endpoint"],
                                        "client": "Airflow " + op, "target": tg.get("http_conn_id")}, end, "airflow.http")
    if "Email" in op:
        ctx.emit("notification", start, {"channel": "email", "mechanism": "Airflow EmailOperator"}, end, "airflow.email")
    for k in ("sql", "query"):
        v = tg.get(k)
        if v and re.match(r"(?i)\s*(select|insert|update|delete|merge|with|copy|create|truncate)\b", v):
            _emit_sql(ctx, v, start, end, "airflow.sql")
    if op == "PythonOperator" and task.get("callable"):
        fm = re.search(r"(?m)^def\s+%s\s*\(" % re.escape(task["callable"]), ctx.text)
        if fm:
            task["callable_line"] = ctx.line_of(fm.start())


def python_cloud(ctx):
    t = ctx.text
    airflow(ctx)
    if "boto3" in t or "aioboto3" in t or "s3://" in t or "s3a://" in t:
        aws_sdk(ctx)
    if "context" in t and "event" in t:
        lambda_handlers(ctx)
