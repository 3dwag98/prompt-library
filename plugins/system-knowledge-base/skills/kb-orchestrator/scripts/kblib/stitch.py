"""Phase 3 - cross-repository stitching.

Connects the outbound side of every interaction to its inbound side across
all repositories in the estate, code first:

  * HTTP/gRPC/SOAP calls -> endpoints   (declarative client names, service
    aliases from config/compose/k8s, host names, gateway routes, then route
    template matching with parameter normalisation)
  * message producers -> consumers      (same broker family + channel name)
  * shared databases / tables / buckets (same connection target or table)
  * contracts (OpenAPI, Pact) that name consumers and providers

Whatever cannot be matched inside the estate becomes an *external system*
(upstream or downstream) or an *orphan*, and is handed to the integration
tracers and the open-questions register rather than being dropped."""

import re
from collections import Counter, defaultdict

from . import infra, wiring
from .common import now_iso, norm_path, path_segments, read_json, route_match_score, short_hash, write_json, write_jsonl
from .scanner import load_facts

BROKER_FAMILY = {
    "kafka": "kafka", "spring-cloud-stream": "stream", "rabbitmq": "rabbitmq", "jms": "jms", "sqs": "sqs", "sns": "sns",
    "pubsub": "pubsub", "nats": "nats", "azure-service-bus": "servicebus", "servicebus": "servicebus", "bullmq": "bullmq",
    "masstransit": "bus", "masstransit/nservicebus": "bus", "nservicebus": "bus", "websocket": "websocket",
    "nest-microservice": "nest", "eventhub": "eventhub", "queue": "azure-queue",
}
GENERIC_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal"}


def _ref(f):
    return {"fact": f["id"], "repo": f["repo"], "path": f["path"], "line": f["line"]}


def _host_label(host):
    if not host:
        return None
    h = host.lower()
    if h in GENERIC_HOSTS:
        return None
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", h):
        return h
    if ".svc" in h or h.endswith(".cluster.local") or h.count(".") <= 1 and not re.search(r"\.(com|net|org|io|gov|edu|co|in|uk|de|biz)$", h):
        return h.split(".")[0]
    return h


def _url_host(url):
    m = re.match(r"^[a-zA-Z][\w+.\-]*://([^/:?#\s]+)", url or "")
    return m.group(1) if m else None


def build_alias_map(ws):
    alias = {}
    # aliases confirmed by repository profilers in an earlier merge feed back into stitching
    learned = defaultdict(set)
    for sysent in (read_json(ws.p("kb", "kb.json"), {}) or {}).get("systems", []):
        if sysent.get("repo") or sysent.get("code_available") is not False:
            for a in sysent.get("aliases") or []:
                learned[sysent.get("repo") or sysent.get("key")].add(str(a))
    for r in ws.repos():
        prof = read_json(ws.p("census", "repos", r["name"] + ".json"), {}) or {}
        names = set(prof.get("aliases", [])) | {r["name"]} | set(r.get("aliases", [])) | learned.get(r["name"], set())
        for n in names:
            if not n:
                continue
            for v in {n.lower(), n.lower().replace("_", "-"), re.sub(r"[-_](service|svc|api|app|server|backend|web|ui)$", "", n.lower())}:
                alias.setdefault(v, r["name"])
    return alias


def _resolve_alias(alias, name):
    if not name:
        return None
    n = str(name).lower().strip()
    n = re.sub(r"^lb://", "", n)
    for cand in (n, n.replace("_", "-"), re.sub(r"[-_](service|svc|api|app|server|backend|web|ui)$", "", n)):
        if cand in alias:
            return alias[cand]
    return None


def run_stitch(ws):
    alias = build_alias_map(ws)
    repos = [r["name"] for r in ws.repos()]
    facts = load_facts(ws, stitched=False)
    # cloud registry first: names behind environment variables become real resource names, and
    # infrastructure-only entry points (API Gateway routes, EventBridge schedules) become derived facts
    reg = infra.build_registry(ws)
    resolutions = infra.resolve_facts(reg, facts)
    derived = wiring.derived_facts(reg, facts)
    facts = facts + derived
    endpoints = [f for f in facts if f["category"] in ("endpoint", "contract_op") and f["data"].get("path") and f["data"].get("method") not in ("SOAP",)]
    calls = [f for f in facts if f["category"] == "http_client"]
    bases = defaultdict(list)
    for f in facts:
        if f["category"] == "client_base":
            bases[(f["repo"], f["path"])].append(f)
            bases[(f["repo"], "*")].append(f)
    gw_routes = [f for f in facts if f["category"] == "gateway_route"]

    # endpoint index by literal segment
    by_seg = defaultdict(list)
    for e in endpoints:
        segs = [s for s in path_segments(e["data"]["path"]) if s not in ("{}", "{*}")]
        for s in set(segs) or {""}:
            by_seg[s].append(e)

    links = []
    externals = defaultdict(lambda: {"kinds": Counter(), "from_systems": Counter(), "calls": [], "hosts": set()})
    consumed = set()

    def add_link(kind, frm, to, from_facts, to_facts, match, confidence, **extra):
        lid = "L-" + short_hash("%s|%s|%s|%s|%s" % (kind, frm, to, [x["fact"] for x in from_facts], [x["fact"] for x in to_facts]), 10)
        d = {"id": lid, "kind": kind, "from_system": frm, "to_system": to, "from_facts": from_facts, "to_facts": to_facts,
             "match": match, "confidence": confidence}
        d.update({k: v for k, v in extra.items() if v not in (None, "", [], {})})
        links.append(d)
        for t in to_facts:
            consumed.add(t["fact"])
        return d

    def match_path(call_path, method, exclude_repo, restrict_repo=None):
        segs = [s for s in path_segments(call_path) if s not in ("{}", "{*}")]
        if not segs:
            return []
        cands = {}
        for s in segs[-2:]:
            for e in by_seg.get(s, []):
                cands[e["id"]] = e
        scored = []
        for e in cands.values():
            if restrict_repo and e["repo"] != restrict_repo:
                continue
            if not restrict_repo and e["repo"] == exclude_repo:
                continue
            em = (e["data"].get("method") or "ANY").upper()
            if method and method not in ("ANY",) and em not in ("ANY", "CRUD") and em != method:
                continue
            score, kind = route_match_score(call_path, e["data"]["path"])
            if score:
                if e["category"] == "contract_op":
                    score -= 5
                scored.append((score, kind, e))
        scored.sort(key=lambda x: -x[0])
        return scored

    for c in calls:
        d = c["data"]
        method = (d.get("method") or "ANY").upper()
        url = d.get("url") or d.get("path") or ""
        host = _url_host(url)
        target = None
        via = None
        if d.get("target"):
            target = _resolve_alias(alias, d["target"])
            via = "client-name" if target else None
        if not target and host:
            lab = _host_label(host)
            target = _resolve_alias(alias, lab) if lab else None
            via = "host-alias" if target else None
        if not target and not host:
            same_file = bases.get((c["repo"], c["path"]), [])
            repo_wide = [b for b in bases.get((c["repo"], "*"), []) if b["data"].get("client") not in ("OpenFeign", "declarative-http")]
            distinct = {(b["data"].get("base_url"), b["data"].get("name")) for b in repo_wide}
            candidates = same_file + (repo_wide[:1] if len(distinct) == 1 and not same_file else [])
            for b in candidates:
                bh = _url_host(b["data"].get("base_url") or "")
                bt = _resolve_alias(alias, b["data"].get("name")) or (_resolve_alias(alias, _host_label(bh)) if bh else None)
                if bt and bt != c["repo"]:
                    target, via, host = bt, "client-base", bh
                    break
                if bh and not bt and _host_label(bh) and b["repo"] == c["repo"] and b["path"] == c["path"]:
                    host = bh
        call_path = norm_path(url) if url else ""
        if method == "GRPC":
            tgt_name = d.get("target")
            hits = [e for e in endpoints if e["data"].get("method") == "GRPC" and tgt_name and tgt_name.lower() in e["data"]["path"].lower()]
            if hits:
                for e in hits[:3]:
                    add_link("grpc", c["repo"], e["repo"], [_ref(c)], [_ref(e)], "service-name", "high", service=tgt_name)
            else:
                ext = externals["grpc:" + (tgt_name or "?")]
                ext["kinds"]["grpc"] += 1
                ext["from_systems"][c["repo"]] += 1
                ext["calls"].append(_ref(c))
            continue
        if method == "SOAP":
            if host and not target:
                ext = externals[_host_label(host) or host]
                ext["kinds"]["soap"] += 1
                ext["from_systems"][c["repo"]] += 1
                ext["calls"].append(_ref(c))
                ext["hosts"].add(host)
            else:
                add_link("soap", c["repo"], target, [_ref(c)], [], via or "unmatched", "medium" if target else "low", url=url)
            continue
        if target and target != c["repo"]:
            scored = match_path(call_path, method, c["repo"], restrict_repo=target) if call_path not in ("", "/") else []
            if scored:
                best = scored[0]
                add_link("http", c["repo"], target, [_ref(c)], [_ref(best[2])], via + "+" + best[1], "high" if best[0] >= 70 else "medium",
                         method=method, path=call_path, endpoint_path=best[2]["data"]["path"])
            else:
                add_link("http", c["repo"], target, [_ref(c)], [], via + "+no-endpoint-match", "medium", method=method, path=call_path)
            continue
        if host and _host_label(host) and not target:
            lab = _host_label(host)
            ext = externals[lab]
            ext["kinds"]["http"] += 1
            ext["from_systems"][c["repo"]] += 1
            ext["calls"].append(_ref(c))
            ext["hosts"].add(host)
            add_link("http", c["repo"], "ext:" + lab, [_ref(c)], [], "external-host", "high", method=method, path=call_path, host=host)
            continue
        # gateway routing
        routed = False
        for g in gw_routes:
            gp = norm_path(g["data"].get("path", "")).replace("/{*}", "")
            if gp and gp != "/" and (call_path == gp or call_path.startswith(gp + "/")):
                tgt = g["data"].get("target") or ""
                tsys = _resolve_alias(alias, _host_label(_url_host(tgt)) if "://" in tgt and not tgt.startswith("lb://") else tgt)
                if tsys:
                    variants = [call_path] + ["/" + "/".join(path_segments(call_path)[k:]) for k in (1, 2) if len(path_segments(call_path)) > k]
                    best = None
                    for v in variants:
                        sc = match_path(v, method, None, restrict_repo=tsys)
                        if sc and (best is None or sc[0][0] > best[0]):
                            best = sc[0]
                    add_link("http", c["repo"], tsys, [_ref(c)], [_ref(best[2])] if best else [], "gateway" + ("+" + best[1] if best else ""),
                             "high" if best and best[0] >= 70 else "medium", method=method, path=call_path, via_system=g["repo"],
                             via_facts=[_ref(g)], endpoint_path=best[2]["data"]["path"] if best else None)
                    routed = True
                    break
        if routed:
            continue
        if call_path in ("", "/") or not [s for s in path_segments(call_path) if s not in ("{}", "{*}")]:
            add_link("http", c["repo"], None, [_ref(c)], [], "unresolved-target", "low", method=method, path=call_path, expr=d.get("expr"))
            continue
        scored = match_path(call_path, method, c["repo"])
        if not scored:
            # maybe an endpoint inside the same repo (BFF / monolith calling itself) or truly unknown
            add_link("http", c["repo"], None, [_ref(c)], [], "no-match", "low", method=method, path=call_path, expr=d.get("expr"))
            continue
        top = scored[0][0]
        tops = [s for s in scored if s[0] == top]
        if len({s[2]["repo"] for s in tops}) > 1:
            add_link("http", c["repo"], None, [_ref(c)], [_ref(s[2]) for s in tops[:6]], "ambiguous", "low", method=method, path=call_path,
                     candidates=sorted({s[2]["repo"] for s in tops}))
        else:
            best = tops[0]
            add_link("http", c["repo"], best[2]["repo"], [_ref(c)], [_ref(best[2])], "route-" + best[1],
                     "high" if top >= 100 else ("medium" if top >= 70 else "low"), method=method, path=call_path, endpoint_path=best[2]["data"]["path"])

    # ---- infrastructure wiring (queues, topics, buckets, rules -> code) ------
    cloud = [l for l in wiring.cloud_links(reg, facts, add_link, externals, _host_label) if l]
    wired = defaultdict(set)
    for l in cloud:
        if l.get("channel") and l.get("to_system"):
            wired[(BROKER_FAMILY.get(l.get("broker"), l.get("broker") or "msg"), str(l["channel"]).lower())].add(l["to_system"])
            wired[("s3:" + str(l["channel"]).lower(), "")].add(l["to_system"])

    # ---- messaging --------------------------------------------------------
    chans = defaultdict(lambda: {"producers": [], "consumers": []})
    for f in facts:
        if f["category"] not in ("message_producer", "message_consumer"):
            continue
        ch = f["data"].get("channel")
        if not ch or ch in ("?", "{}"):
            continue
        fam = BROKER_FAMILY.get(f["data"].get("broker"), f["data"].get("broker") or "msg")
        key = (fam, str(ch).lower().strip().strip("/"))
        chans[key]["producers" if f["category"] == "message_producer" else "consumers"].append(f)
    # rabbit: producer "exchange/routingKey" may match consumer queue == routingKey
    for (fam, ch), v in list(chans.items()):
        if fam == "rabbitmq" and "/" in ch and not v["consumers"]:
            rk = ch.split("/", 1)[1]
            if (fam, rk) in chans:
                chans[(fam, rk)]["producers"].extend(v["producers"])
                del chans[(fam, ch)]
    channels = []
    for (fam, ch), v in sorted(chans.items()):
        prods = sorted({p["repo"] for p in v["producers"]})
        cons = sorted({c["repo"] for c in v["consumers"]})
        wired_to = sorted(wired.get((fam, ch), set()))
        channels.append({"broker": fam, "channel": ch, "producers": [_ref(p) for p in v["producers"]][:40],
                         "consumers": [_ref(c) for c in v["consumers"]][:40], "producer_systems": prods,
                         "consumer_systems": sorted(set(cons) | set(wired_to)), "wired_consumers": wired_to,
                         "resource": next((p["data"].get("resource") for p in v["producers"] + v["consumers"] if p["data"].get("resource")), None)})
        if prods and cons:
            for ps in prods:
                for cs in cons:
                    add_link("message", ps, cs, [_ref(p) for p in v["producers"] if p["repo"] == ps][:10],
                             [_ref(c) for c in v["consumers"] if c["repo"] == cs][:10], "channel-name", "high" if ps != cs else "medium",
                             broker=fam, channel=ch, same_system=ps == cs)
        elif prods and wired_to:
            pass  # consumed by code that infrastructure wires to the channel (linked above)
        elif prods:
            for ps in prods:
                add_link("message", ps, None, [_ref(p) for p in v["producers"] if p["repo"] == ps][:10], [], "no-consumer-in-estate", "medium", broker=fam, channel=ch)
        elif cons:
            for cs in cons:
                add_link("message", None, cs, [], [_ref(c) for c in v["consumers"] if c["repo"] == cs][:10], "no-producer-in-estate", "medium", broker=fam, channel=ch)

    # ---- shared data ------------------------------------------------------
    dbs = defaultdict(list)
    for f in facts:
        if f["category"] == "db_connection":
            db = (f["data"].get("database") or "").lower()
            host = (f["data"].get("host") or "").lower()
            if db or host:
                dbs[(host if host not in GENERIC_HOSTS else "", db)].append(f)
    shared_db = []
    for (host, db), fs in dbs.items():
        systems = sorted({f["repo"] for f in fs})
        if len(systems) > 1:
            shared_db.append({"host": host, "database": db, "systems": systems, "facts": [_ref(f) for f in fs][:20]})
            for i, a in enumerate(systems):
                for b in systems[i + 1:]:
                    add_link("database", a, b, [_ref(f) for f in fs if f["repo"] == a][:3], [_ref(f) for f in fs if f["repo"] == b][:3],
                             "shared-database", "medium", database=db, host=host)
    tables = defaultdict(lambda: defaultdict(list))
    for f in facts:
        if f["category"] in ("data_access",) and f["data"].get("table"):
            tables[f["data"]["table"].lower().split(".")[-1]][f["repo"]].append(f)
        if f["category"] in ("data_entity",) and (f["data"].get("table") or f["data"].get("name")):
            tables[(f["data"].get("table") or f["data"]["name"]).lower().split(".")[-1]][f["repo"]].append(f)
        if f["category"] == "data_table" and f["data"].get("table"):
            tables[f["data"]["table"].lower().split(".")[-1]][f["repo"]].append(f)
    shared_tables = []
    for tbl, per in sorted(tables.items()):
        if len(per) > 1:
            ops = {r: sorted({x["data"].get("op") or x["category"] for x in fs}) for r, fs in per.items()}
            shared_tables.append({"table": tbl, "systems": sorted(per), "ops": ops,
                                  "facts": [_ref(x) for fs in per.values() for x in fs[:3]][:20]})
            writers = [r for r, o in ops.items() if any(x in ("insert", "update", "delete", "merge", "data_entity") for x in o)]
            readers = [r for r in per if r not in writers]
            for w in writers or sorted(per)[:1]:
                for rd in readers:
                    add_link("database", w, rd, [_ref(x) for x in per[w][:3]], [_ref(x) for x in per[rd][:3]], "shared-table", "medium", table=tbl)

    buckets = defaultdict(list)
    for f in facts:
        if f["category"] == "file_transfer" and f["data"].get("target"):
            buckets[(f["data"].get("protocol"), f["data"]["target"].lower())].append(f)
    wired_pairs = {(l.get("from_system"), l.get("to_system"), str(l.get("channel") or "").lower()) for l in cloud}
    for (proto, tgt), fs in buckets.items():
        systems = sorted({f["repo"] for f in fs})
        if len(systems) > 1:
            wr = {f["repo"] for f in fs if (f["data"].get("op") or "").lower() in wiring.WRITE_OPS}
            for i, a in enumerate(systems):
                for b in systems[i + 1:]:
                    src, dst = (b, a) if (b in wr and a not in wr) else (a, b)
                    if (src, dst, tgt) in wired_pairs or (dst, src, tgt) in wired_pairs:
                        continue
                    add_link("file", src, dst, [_ref(f) for f in fs if f["repo"] == src][:3], [_ref(f) for f in fs if f["repo"] == dst][:3],
                             "shared-storage", "medium", protocol=proto, target=tgt,
                             resource=next((f["data"].get("resource") for f in fs if f["data"].get("resource")), None))

    # ---- contracts naming consumers/providers -----------------------------
    for f in facts:
        if f["category"] == "contract_op" and f["data"].get("kind") == "pact":
            cons = _resolve_alias(alias, f["data"].get("consumer"))
            prov = _resolve_alias(alias, f["data"].get("provider"))
            if cons or prov:
                add_link("contract", cons or ("ext:" + str(f["data"].get("consumer"))), prov or ("ext:" + str(f["data"].get("provider"))),
                         [_ref(f)], [], "pact", "high", method=f["data"].get("method"), path=f["data"].get("path"))

    # ---- external URLs in config/code that no call used --------------------
    linked_pairs = {(l["from_system"], l["to_system"]) for l in links}
    transfers = defaultdict(set)  # repo -> protocols seen in file-transfer code
    for f in facts:
        if f["category"] == "file_transfer":
            transfers[f["repo"]].add(str(f["data"].get("protocol") or "file").lower())
    for f in facts:
        if f["category"] == "external_url":
            if f["path"].endswith((".tf", ".tfvars", ".hcl")) and reg["resources"]:
                continue  # infrastructure definitions: covered by the cloud registry and its wiring
            if re.match(r"(?i)^(s3a?|arn):", str(f["data"].get("url") or "")):
                continue  # a bucket or resource, not an external host
            host = f["data"].get("host")
            lab = _host_label(host)
            if not lab or _resolve_alias(alias, lab):
                continue
            # a host referenced only in configuration still marks a dependency; type it from the key / URL and the repo's code
            hint = ("%s %s" % (f["data"].get("key") or "", f["data"].get("url") or "")).lower()
            proto = next((p for p in ("sftp", "ftp", "s3", "smb") if p in hint), None)
            if proto and (proto in transfers[f["repo"]] or not transfers[f["repo"]]):
                kind, match, conf = "file", "config-host+file-transfer" if proto in transfers[f["repo"]] else "config-host", "medium" if proto in transfers[f["repo"]] else "low"
            else:
                kind, match, conf = "http", "config-url", "low"
            if (f["repo"], "ext:" + lab) not in linked_pairs:
                add_link(kind, f["repo"], "ext:" + lab, [_ref(f)], [], match, conf, host=host, protocol=proto, config_key=f["data"].get("key"))
                linked_pairs.add((f["repo"], "ext:" + lab))
            ext = externals[lab]
            ext["kinds"]["referenced-url"] += 1
            ext["from_systems"][f["repo"]] += 1
            ext["hosts"].add(host)
            if len(ext["calls"]) < 30:
                ext["calls"].append(_ref(f))

    # ---- pipelines and data ownership ----------------------------------------
    dags = wiring.dag_graph(facts, add_link)
    stores = wiring.data_stores(facts, reg)

    unconsumed = []
    for e in endpoints:
        if e["category"] == "endpoint" and e["id"] not in consumed:
            unconsumed.append({"repo": e["repo"], "method": e["data"].get("method"), "path": e["data"].get("path"), "fact": e["id"],
                               "file": e["path"], "line": e["line"]})

    ext_list = []
    for name, v in sorted(externals.items(), key=lambda kv: -sum(kv[1]["kinds"].values())):
        ext_list.append({"name": name, "hosts": sorted(v["hosts"])[:10], "kinds": dict(v["kinds"]), "from_systems": dict(v["from_systems"]),
                         "evidence": v["calls"][:30]})

    stats = Counter("%s:%s" % (l["kind"], l["match"]) for l in links)
    out = {
        "generated_at": now_iso(), "repos": repos, "aliases": alias, "links": links, "channels": channels,
        "external_systems": ext_list, "unconsumed_endpoints": unconsumed[:5000], "shared_databases": shared_db,
        "shared_tables": shared_tables, "dag_graph": dags, "data_stores": stores, "stats": dict(stats),
        "cloud": {"resources": len(reg["resources"]), "edges": len(reg["edges"]), "resolved_facts": len(resolutions), "derived_facts": len(derived),
                  "roots": reg["roots"]},
    }
    write_json(ws.p("stitch", "links.json"), out, indent=1)
    write_json(ws.p("stitch", "infra.json"), reg, indent=1)
    write_json(ws.p("stitch", "resolutions.json"), {fid: {"data": {k: v for k, v in f["data"].items() if k in ("channel", "target", "table", "resource",
                                                                                                         "name", "raw", "resolved_by")}}
                                                     for f in facts if f["id"] in resolutions for fid in [f["id"]]}, indent=1)
    write_jsonl(ws.p("stitch", "derived_facts.jsonl"), derived)
    ws.mark_phase("stitch", "done", links=len(links), externals=len(ext_list))
    print("stitch: %d links (%s), %d channels, %d external systems, %d endpoints without an in-estate consumer, %d shared tables" % (
        len(links), ", ".join("%s=%d" % kv for kv in stats.most_common(8)), len(channels), len(ext_list), len(unconsumed), len(shared_tables)))
    if reg["resources"]:
        print("stitch: cloud registry %d resources, %d wiring edges; %d facts resolved to resources; %d derived facts (endpoints/schedules); "
              "%d DAGs, %d DAG dependencies; %d data stores" % (len(reg["resources"]), len(reg["edges"]), len(resolutions), len(derived),
                                                               len([n for n in dags["nodes"] if not n.get("external")]), len(dags["edges"]), len(stores)))
    return out
