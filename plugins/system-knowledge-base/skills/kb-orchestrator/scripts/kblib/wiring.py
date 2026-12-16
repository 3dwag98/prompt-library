"""Cloud wiring, pipeline dependencies and data ownership (part of the stitch phase).

Uses the Terraform registry (infra.py) and the scanned facts to add what plain
name matching cannot see:

  * links created by infrastructure wiring - a queue that triggers a function,
    a bucket that notifies one, a topic with subscribers, a rule that targets
    something - from every system that writes to the source to the system whose
    code runs on the target (`match: aws-wiring`);
  * direct invocations - Lambda invoke, Glue job runs, Step Functions
    executions, ECS tasks - resolved to the system whose code they run;
  * derived facts: HTTP endpoints served by functions behind API Gateway, and
    jobs scheduled by EventBridge rules, each citing the handler code and the
    Terraform line;
  * the DAG-of-DAGs: Airflow sensors, triggers and datasets between DAGs, with
    cross-repository dependency links;
  * the data-store register: every table, bucket, queue and topic with the
    systems that write and read it, and its owner (or "shared").
"""

import re
from collections import defaultdict

from .common import norm_path, short_hash


def _ref(f):
    return {"fact": f["id"], "repo": f["repo"], "path": f["path"], "line": f["line"]}


def _host(url):
    m = re.match(r"^[a-z][a-z0-9+.\-]*://([^/:?#]+)", url or "", re.I)
    return m.group(1).lower() if m else None


def _infra_ev(repo, path, line):
    return [{"repo": repo, "path": path, "line": line}]


WRITE_OPS = {"write", "insert", "update", "delete", "merge", "upsert", "create", "put", "truncate", "copy"}


def _handlers(facts):
    h = {}
    for f in facts:
        if f["category"] == "lambda_handler":
            h.setdefault((f["repo"], f["path"]), f)
    return h


def derived_facts(reg, facts):
    """Facts implied by infrastructure: endpoints behind API Gateway, jobs scheduled by EventBridge."""
    res = {r["address"]: r for r in reg["resources"]}
    out_edges = defaultdict(list)
    for e in reg["edges"]:
        out_edges[e["from"]].append(e)
    handlers = _handlers(facts)
    out = []

    def compute_of(addr, depth=0):
        r = res.get(addr)
        if not r or depth > 3:
            return None
        if r.get("system") and r["service"] in ("lambda", "ecs", "batch", "glue", "airflow"):
            return r
        for e in out_edges.get(addr, []):
            if e["kind"] in ("integrates", "routes", "runs"):
                c = compute_of(e["to"], depth + 1)
                if c:
                    return c
        return None

    def anchor(comp):
        h = handlers.get((comp["system"], comp.get("handler_file")))
        if h:
            return h["path"], h["line"], h["data"].get("function"), h.get("snippet")
        if comp.get("handler_file"):
            return comp["handler_file"], 1, (comp.get("package") or {}).get("handler"), None
        return None

    def mk(category, comp, data, rule, key):
        a = anchor(comp)
        if not a:
            return
        path, line, fn, snip = a
        f = {"id": "F-" + short_hash("derived|%s|%s" % (category, key), 10), "repo": comp["system"], "path": path, "line": line,
             "end_line": line, "lang": None, "category": category, "rule": rule, "data": data, "snippet": snip or "", "derived": True}
        out.append(f)

    for r in reg["resources"]:
        if r["type"] in ("aws_apigatewayv2_route", "aws_api_gateway_integration", "aws_api_gateway_method"):
            comp = compute_of(r["address"])
            if not comp:
                continue
            name = r["name"] or ""
            method, _, path = name.partition(" ") if " " in name else ("ANY", "", name)
            if path in ("", "$default"):
                path = "/"
            api = next((x for x in reg["resources"] if x["type"] in ("aws_apigatewayv2_api", "aws_api_gateway_rest_api") and x["repo"] == r["repo"]), None)
            mk("endpoint", comp, {"method": method.upper(), "path": path, "norm_path": norm_path(path), "framework": "API Gateway -> " + comp["service"],
                                  "handler": (comp.get("package") or {}).get("handler"), "gateway": api["name"] if api else None,
                                  "infra": {"repo": r["repo"], "path": r["file"], "line": r["line"], "resource": r["address"]}},
               "tf.apigateway-route", r["address"] + "|" + comp["address"])
        sched = r["attrs"].get("schedule_expression")
        if sched and r["type"] in ("aws_cloudwatch_event_rule", "aws_scheduler_schedule"):
            for e in out_edges.get(r["address"], []):
                if e["kind"] != "targets":
                    continue
                comp = compute_of(e["to"])
                if not comp:
                    continue
                mk("job", comp, {"name": r["name"], "schedule": sched, "scheduler": "Amazon EventBridge (Terraform)",
                                 "handler": (comp.get("package") or {}).get("handler"), "description": r["attrs"].get("description"),
                                 "target": comp["address"], "infra": {"repo": r["repo"], "path": r["file"], "line": r["line"], "resource": r["address"],
                                                                      "target_line": e["line"]}},
                   "tf.eventbridge-schedule", r["address"] + "|" + comp["address"])
    return out


def cloud_links(reg, facts, add_link, externals, host_label):
    """Links that exist because infrastructure wires a source resource to code in another system."""
    res = {r["address"]: r for r in reg["resources"]}
    writers = defaultdict(list)
    for f in facts:
        a = f["data"].get("resource")
        if not a:
            continue
        c, op = f["category"], (f["data"].get("op") or "").lower()
        if c == "message_producer" or (c in ("file_transfer", "data_access") and op in WRITE_OPS):
            writers[a].append(f)
    handlers = _handlers(facts)
    feeds = defaultdict(list)
    for e in reg["edges"]:
        feeds[e["to"]].append(e)

    def producers_of(addr, seen=None):
        seen = seen if seen is not None else set()
        if addr in seen:
            return []
        seen.add(addr)
        out = list(writers.get(addr, []))
        for e in feeds.get(addr, []):
            src = res.get(e["from"])
            if e["kind"] in ("subscribes", "notifies", "targets", "triggers") and src and src["service"] in ("sns", "sqs", "s3", "eventbridge", "kinesis"):
                out += producers_of(e["from"], seen)
        return out

    def cons(comp):
        h = handlers.get((comp["system"], comp.get("handler_file")))
        return [_ref(h)] if h else []

    kind_of = {"sqs": "message", "sns": "message", "kinesis": "message", "eventbridge": "message", "s3": "file", "dynamodb": "database"}
    made = []
    for e in reg["edges"]:
        if e["kind"] not in ("triggers", "notifies", "subscribes", "targets"):
            continue
        src = res.get(e["from"])
        if not src:
            continue
        if e["to"].startswith("external:"):
            url = e["to"][len("external:"):]
            host = _host(url) or url
            lab = host_label(host) or host
            prods = producers_of(src["address"])
            for sysname in sorted({p["repo"] for p in prods}):
                l = add_link("http", sysname, "ext:" + lab, [_ref(p) for p in prods if p["repo"] == sysname][:10], [], "aws-wiring", "high",
                             broker=src["service"], channel=src["name"], resource=src["address"], wiring="%s subscription (%s)" % (src["service"], e.get("detail") or "push"),
                             host=host, infra_evidence=_infra_ev(e["repo"], e["file"], e["line"]))
                made.append(l)
            ext = externals[lab]
            ext["kinds"]["subscription"] += 1
            ext["hosts"].add(host)
            for p in prods:
                ext["from_systems"][p["repo"]] += 1
                if len(ext["calls"]) < 30:
                    ext["calls"].append(_ref(p))
            continue
        tgt = res.get(e["to"])
        if not tgt or not tgt.get("system"):
            continue
        if src["service"] == "sns" and tgt["service"] == "sqs":
            continue  # followed through the queue's own consumers
        if src["service"] == "eventbridge" and src["attrs"].get("schedule_expression"):
            continue  # a schedule, not a data flow: becomes a job
        kind = kind_of.get(src["service"], "message")
        prods = producers_of(src["address"])
        by_sys = defaultdict(list)
        for p in prods:
            by_sys[p["repo"]].append(p)
        extra = dict(broker=src["service"], channel=src["name"], resource=src["address"], target_resource=tgt["address"],
                     wiring="%s %s %s" % (src["kind"], e["kind"], tgt["kind"]), filter=e.get("detail"),
                     infra_evidence=_infra_ev(e["repo"], e["file"], e["line"]), sync=False)
        conf = tgt.get("map_confidence") or "medium"
        if by_sys:
            for sysname, fs in sorted(by_sys.items()):
                made.append(add_link(kind, sysname, tgt["system"], [_ref(x) for x in fs][:10], cons(tgt), "aws-wiring", conf,
                                     same_system=sysname == tgt["system"], **extra))
        else:
            made.append(add_link(kind, None, tgt["system"], [], cons(tgt), "aws-wiring:no-producer-in-estate", "medium", **extra))

    # direct invocations from code / DAG tasks
    orchestrates = defaultdict(list)
    for e in reg["edges"]:
        if e["kind"] == "orchestrates":
            orchestrates[e["from"]].append(e["to"])
    for f in facts:
        if f["category"] != "aws_call" or not f["data"].get("resource"):
            continue
        r = res.get(f["data"]["resource"])
        if not r:
            continue
        targets = [r] if r.get("system") else []
        if r["service"] == "stepfunctions":
            targets = [res[a] for a in orchestrates.get(r["address"], []) if a in res and res[a].get("system")]
        for t in targets:
            made.append(add_link("invoke", f["repo"], t["system"], [_ref(f)], cons(t), "aws-wiring", t.get("map_confidence") or "medium",
                                 service=r["service"], resource=r["address"], channel=r["name"], mode=f["data"].get("mode"), via=f["data"].get("via"),
                                 sync=f["data"].get("mode") == "sync", same_system=f["repo"] == t["system"],
                                 infra_evidence=_infra_ev(r["repo"], r["file"], r["line"])))
    return made


def dag_graph(facts, add_link):
    """Nodes and edges between Airflow DAGs; cross-repository edges also become links."""
    dags = {}
    for f in facts:
        if f["category"] == "dag" and f["data"].get("dag_id"):
            dags.setdefault(f["data"]["dag_id"], f)
    nodes = [{"dag_id": k, "repo": f["repo"], "schedule": f["data"].get("schedule"), "schedule_kind": f["data"].get("schedule_kind"),
              "tasks": len(f["data"].get("tasks") or []), "fact": f["id"], "path": f["path"], "line": f["line"]} for k, f in sorted(dags.items())]
    edges = []
    produces, consumes = defaultdict(list), defaultdict(list)
    for f in facts:
        if f["category"] != "dag_dependency":
            continue
        d = f["data"]
        k = d.get("kind")
        if k == "waits-for" and d.get("other_dag"):
            edges.append({"from": d["other_dag"], "to": d["dag_id"], "kind": "waits-for", "task": d.get("task_id"), "fact": f})
        elif k == "triggers" and d.get("other_dag"):
            edges.append({"from": d["dag_id"], "to": d["other_dag"], "kind": "triggers", "task": d.get("task_id"), "fact": f})
        elif k == "produces-dataset" and d.get("dataset"):
            produces[d["dataset"]].append(f)
        elif k == "consumes-dataset" and d.get("dataset"):
            consumes[d["dataset"]].append(f)
    for uri, ps in produces.items():
        for p in ps:
            for c in consumes.get(uri, []):
                if p["data"]["dag_id"] != c["data"]["dag_id"]:
                    edges.append({"from": p["data"]["dag_id"], "to": c["data"]["dag_id"], "kind": "dataset", "dataset": uri, "fact": p, "fact2": c})
    out_edges, seen = [], set()
    for e in edges:
        k = (e["from"], e["to"], e["kind"], e.get("dataset"))
        if k in seen:
            continue
        seen.add(k)
        a, b = dags.get(e["from"]), dags.get(e["to"])
        rec = {"from": e["from"], "to": e["to"], "kind": e["kind"], "dataset": e.get("dataset"), "task": e.get("task"),
               "from_repo": a["repo"] if a else None, "to_repo": b["repo"] if b else None, "evidence": [_ref(e["fact"])] + ([_ref(e["fact2"])] if e.get("fact2") else []),
               "external": not (a and b)}
        out_edges.append(rec)
        if a and b and a["repo"] != b["repo"]:
            add_link("dependency", a["repo"], b["repo"], [_ref(e["fact"])], [_ref(b)], "dag-" + e["kind"], "high", channel=e.get("dataset"),
                     dag_from=e["from"], dag_to=e["to"], dependency=e["kind"], sync=False)
    for d in sorted({e["from"] for e in out_edges if e["from"] not in dags} | {e["to"] for e in out_edges if e["to"] not in dags}):
        nodes.append({"dag_id": d, "repo": None, "external": True})
    return {"nodes": nodes, "edges": out_edges}


def data_stores(facts, reg):
    """Register of data stores with writers, readers and owner."""
    res = {r["address"]: r for r in reg["resources"]} if reg else {}
    stores = {}

    def get(kind, name, resource=None):
        key = (kind, name.lower())
        s = stores.get(key)
        if s is None:
            s = stores[key] = {"kind": kind, "name": name, "resource": None, "defined_in": None, "declared_by": set(), "writers": defaultdict(list),
                               "readers": defaultdict(list)}
        if resource and resource in res and not s["resource"]:
            s["resource"] = resource
            s["defined_in"] = {"repo": res[resource]["repo"], "path": res[resource]["file"], "line": res[resource]["line"]}
        return s

    entity_table = defaultdict(dict)  # repo -> ORM entity name -> table
    for f in facts:
        if f["category"] == "data_entity" and f["data"].get("name") and f["data"].get("table"):
            entity_table[f["repo"]][f["data"]["name"].lower()] = f["data"]["table"]
    for f in facts:
        c, d = f["category"], f["data"]
        if c == "data_table" and d.get("table"):
            s = get("table", d["table"].split(".")[-1])
            s["declared_by"].add(f["repo"])
            s["writers"][f["repo"]].append(f)
            continue
        if c == "data_entity" and (d.get("table") or d.get("name")):
            s = get("table", (d.get("table") or d["name"]).split(".")[-1])
            s["declared_by"].add(f["repo"])
            s["writers"][f["repo"]].append(f)
        elif c in ("data_access", "data_table") and d.get("table"):
            kind = "dynamodb table" if d.get("store") == "dynamodb" else "table"
            tname = d["table"].split(".")[-1]
            tname = entity_table[f["repo"]].get(tname.lower(), tname)
            s = get(kind, tname, d.get("resource"))
            op = (d.get("op") or "").lower()
            (s["writers"] if op in WRITE_OPS else s["readers"])[f["repo"]].append(f)
        elif c == "file_transfer" and d.get("protocol") == "s3" and d.get("target") and "${" not in d["target"]:
            s = get("bucket", d["target"], d.get("resource"))
            op = (d.get("op") or "").lower()
            (s["writers"] if op in WRITE_OPS else s["readers"])[f["repo"]].append(f)
        elif c in ("message_producer", "message_consumer") and d.get("channel") and "${" not in str(d["channel"]):
            kind = {"sqs": "queue", "sns": "topic", "kinesis": "stream", "kafka": "topic", "rabbitmq": "queue", "eventbridge": "event"}.get(
                d.get("broker"), "channel")
            s = get(kind, str(d["channel"]), d.get("resource"))
            (s["writers"] if c == "message_producer" else s["readers"])[f["repo"]].append(f)
    # registry resources that code never names still appear (unused, or used only by infrastructure)
    for r in (reg or {}).get("resources", []):
        kind = {"aws_s3_bucket": "bucket", "aws_dynamodb_table": "dynamodb table", "aws_sqs_queue": "queue", "aws_sns_topic": "topic",
                "aws_kinesis_stream": "stream"}.get(r["type"])
        if kind:
            hit = [s for s in stores.values() if s["resource"] == r["address"]]
            if not hit:
                get(kind, r["name"], r["address"])
    # code that infrastructure wires to a store (queue triggers, bucket notifications) reads from it
    wired_readers = defaultdict(set)
    for e in (reg or {}).get("edges", []):
        t = res.get(e["to"])
        if e["kind"] in ("triggers", "notifies") and t and t.get("system"):
            wired_readers[e["from"]].add(t["system"])
    out = []
    for s in stores.values():
        for sysname in wired_readers.get(s["resource"], ()):
            s["readers"].setdefault(sysname, [])
        writers = sorted(s["writers"])
        readers = sorted(x for x in s["readers"] if x not in s["writers"])
        if len(s["declared_by"]) == 1:
            owner, why = next(iter(s["declared_by"])), "declares the data model"
        elif len(writers) == 1:
            owner, why = writers[0], "only writer"
        elif len(writers) > 1:
            owner, why = "shared", "written by %d systems" % len(writers)
        else:
            owner, why = None, "no writer found in the estate"
        ev = []
        for grp in (s["writers"], s["readers"]):
            for repo, fs in sorted(grp.items()):
                ev.extend(_ref(x) for x in fs[:2])
        out.append({"id": "DS-" + short_hash("%s|%s" % (s["kind"], s["name"].lower()), 8), "kind": s["kind"], "name": s["name"], "resource": s["resource"],
                    "defined_in": s["defined_in"], "owner": owner, "owner_reason": why, "writers": writers, "readers": readers,
                    "ops": {r: sorted({(x["data"].get("op") or x["category"]) for x in fs}) for grp in (s["writers"], s["readers"]) for r, fs in grp.items()},
                    "evidence": ev[:12]})
    out.sort(key=lambda x: (x["kind"], x["name"].lower()))
    return out
