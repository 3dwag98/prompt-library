"""Rule families for the static fact extractor.

Each family receives a Ctx (see scanner.py) and emits candidate facts with
ctx.emit(category, offset, data, end_offset, rule). Families are selected by
language; every family is written to be cheap on files it does not apply to
(substring gates before regular expressions).

Fact categories (data keys in brackets):
  endpoint            inbound HTTP/RPC route        [method, path, handler, framework, prefix]
  route_mount         router mounted under prefix   [prefix, router, module, framework]
  http_client         outbound HTTP call            [method, path, url, client, target, base]
  client_base         base URL of a client          [base_url, client, name]
  message_producer    publishes to channel          [broker, channel, raw]
  message_consumer    consumes from channel         [broker, channel, group, raw]
  domain_event        in-process event              [event, action]
  ui_route            screen / page route           [path, component, framework, name, guard]
  ui_elements         fields/buttons/labels of view [fields, buttons, labels, headings, api_calls]
  form_submit         server-rendered form action   [action, method]
  data_entity         ORM entity / model            [name, table, orm, fields]
  data_table          DDL table                     [table, columns, references]
  data_access         SQL / repository access       [op, table, via]
  repository          data repository interface     [name, entity]
  stored_procedure    SQL routine define / call     [name, action]
  job                 scheduled / batch job         [name, schedule, scheduler, handler]
  async_task          background task definition    [name, framework]
  security            role / permission check       [kind, value, scope]
  config_key          interesting config entry      [key, value, file_kind]
  env_var             environment variable read     [name]
  external_url        URL literal                   [url, host]
  db_connection       datasource / connection       [kind, host, database, key]
  validation          field validation constraint   [target, constraint, params, message]
  business_exception  thrown error with message     [exception, message]
  business_constant   named business parameter      [name, value]
  status_enum         status/state enumeration      [name, values]
  status_transition   assignment of a status value  [target, value]
  notification        email / sms / push sending    [channel, mechanism]
  report_export       document / report generation  [format, library]
  file_transfer       file exchange                 [protocol, op, target]
  feature_flag        feature toggle check          [name, provider]
  gateway_route       API gateway / proxy route     [path, target, framework]
  contract_op         operation in a contract file  [kind, method, path, name]
  deploy_unit         deployable / runtime unit     [kind, name, image, ports, schedule]
  bdd_scenario        Gherkin feature / scenario    [feature, scenario]
  test_spec           behaviour described by tests  [names]
  workflow_def        BPMN / rules-engine artefact  [kind, name]
"""

import re

from .common import norm_path, join_paths

HTTP_METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _lits(s):
    return [m.group(2) for m in re.finditer(r"([\"'`])((?:\\.|(?!\1).)*)\1", s or "")]


def _named_arg(args, names):
    """Value(s) of a named annotation argument, or the first positional literal."""
    for n in names:
        m = re.search(r"\b%s\s*[=:]\s*(\{[^}]*\}|\[[^\]]*\]|[^,)]+)" % n, args or "")
        if m:
            return m.group(1).strip()
    return None


def _ann_values(ctx, args, names=("value", "path")):
    """Return list of resolved string values of an annotation argument."""
    if args is None:
        return []
    raw = _named_arg(args, names)
    if raw is None:
        # first positional argument
        stripped = args.strip()
        if not stripped or re.match(r"^\w+\s*=", stripped):
            return []
        raw = _split_top(stripped)[0]
    raw = raw.strip()
    if raw.startswith(("{", "[")):
        items = _split_top(raw[1:-1])
    else:
        items = [raw]
    out = []
    for it in items:
        it = it.strip()
        if not it:
            continue
        v, _ = ctx.resolve(it)
        if v is not None:
            out.append(v)
    return out


def _split_top(s):
    parts, depth, cur, q = [], 0, "", None
    for ch in s:
        if q:
            cur += ch
            if ch == q:
                q = None
            continue
        if ch in "\"'`":
            q = ch
            cur += ch
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        cur += ch
    parts.append(cur)
    return parts


def _balanced(text, start, open_ch="(", close_ch=")"):
    """Return index just after the matching close bracket for text[start]==open_ch."""
    depth = 0
    q = None
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if q:
            if ch == "\\":
                i += 2
                continue
            if ch == q:
                q = None
        elif ch in "\"'`":
            q = ch
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
        if i - start > 4000:
            break
    return min(n, start + 4000)


def _iter_calls(text, regex):
    """Yield (match, args_string, end_offset) for regex ending just before '('."""
    for m in regex.finditer(text):
        p = m.end()
        while p < len(text) and text[p] in " \t<":
            if text[p] == "<":  # generic type args e.g. http.get<Order[]>(
                close = text.find(">", p)
                if close == -1 or close - p > 200:
                    break
                p = close + 1
                continue
            p += 1
        if p < len(text) and text[p] == "(":
            end = _balanced(text, p)
            yield m, text[p + 1:end - 1], end


def _first_arg(args):
    parts = _split_top(args or "")
    return parts[0].strip() if parts else ""


def _host_of(url):
    m = re.match(r"^[a-zA-Z][\w+.\-]*://([^/:?#\s]+)", url or "")
    return m.group(1) if m else None


def _class_prefix(text, ann_regex, group=1):
    """Find a class-level route prefix: an annotation occurring before the
    first class/interface declaration."""
    cm = re.search(r"\b(class|interface|object|record)\s+\w+", text)
    if not cm:
        return None, None
    best = None
    for m in ann_regex.finditer(text, 0, cm.start()):
        best = m
    return best, cm.start()


def _enclosing_name(text, off, kind="method"):
    """Best-effort name of the method/function declared after an annotation."""
    seg = text[off: off + 600]
    m = re.search(r"(?:public|protected|private|internal|static|async|suspend|fun|def|function|override|virtual|\s)+"
                  r"[\w<>\[\],.?\s]*?\b([A-Za-z_]\w*)\s*\(", seg)
    if m:
        return m.group(1)
    return None


SQL_KEYWORDS = {"select", "where", "set", "values", "from", "into", "table", "on", "as", "join", "the", "a", "an",
                "dual", "lateral", "unnest", "each", "row", "new", "old", "all", "distinct", "this", "that", "your",
                "our", "my", "which", "what", "and", "or", "not", "null", "true", "false", "to", "by", "with", "in"}


# --------------------------------------------------------------------------
# JVM (Java / Kotlin / Scala / Groovy)
# --------------------------------------------------------------------------

SPRING_MAP_RE = re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping\b\s*(\(|)")
SPRING_CLASS_RE = re.compile(r"@RequestMapping\s*\(([^)]*)\)|@RequestMapping\b")
JAXRS_PATH_RE = re.compile(r"@Path\s*\(\s*([^)]*)\)")
JAXRS_VERB_RE = re.compile(r"@(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\b(?!\s*\()")
MICRONAUT_VERB_RE = re.compile(r"@(Get|Post|Put|Delete|Patch)\s*\(\s*([^)]*)\)")


def rules_jvm(ctx):
    t = ctx.text
    is_feign = "@FeignClient" in t
    is_http_iface = "@HttpExchange" in t or "@RegisterRestClient" in t or "retrofit2" in t
    feign_name = feign_url = None
    if is_feign:
        m = re.search(r"@FeignClient\s*\(([^)]*)\)", t)
        if m:
            vals = _ann_values(ctx, m.group(1), ("name", "value"))
            feign_name = vals[0] if vals else None
            u = _named_arg(m.group(1), ("url",))
            feign_url = ctx.resolve(u)[0] if u else None
            p = _named_arg(m.group(1), ("path",))
            feign_path = ctx.resolve(p)[0] if p else ""
            ctx.emit("client_base", m.start(), {"client": "OpenFeign", "name": feign_name, "base_url": feign_url,
                                                "path": feign_path}, m.end(), "jvm.feign")
    # --- Spring MVC / WebFlux (+ Feign method mappings as outbound) --------
    if "Mapping" in t:
        prefix = ""
        cls_m, cls_start = _class_prefix(t, re.compile(r"@RequestMapping\s*\(([^)]*)\)"))
        if cls_m:
            vals = _ann_values(ctx, cls_m.group(1))
            prefix = vals[0] if vals else ""
        if is_feign:
            m = re.search(r"@FeignClient\s*\(([^)]*)\)", t)
            p = _named_arg(m.group(1), ("path",)) if m else None
            if p:
                prefix = join_paths(ctx.resolve(p)[0] or "", prefix)
        controller = "@RestController" in t or "@Controller" in t or is_feign or is_http_iface
        for m in SPRING_MAP_RE.finditer(t):
            if cls_m and m.start() == cls_m.start():
                continue
            if cls_start is not None and m.start() < cls_start:
                continue
            verb = m.group(1)
            args = ""
            end = m.end()
            if m.group(2) == "(":
                end = _balanced(t, m.end() - 1)
                args = t[m.end():end - 1]
            if verb == "Request":
                mm = re.search(r"RequestMethod\.(\w+)", args)
                methods = [mm.group(1)] if mm else ["ANY"]
            else:
                methods = [verb.upper()]
            paths = _ann_values(ctx, args) or [""]
            handler = _enclosing_name(t, end)
            for p in paths:
                full = join_paths(prefix, p)
                for meth in methods:
                    if is_feign or is_http_iface:
                        ctx.emit("http_client", m.start(), {
                            "method": meth, "path": full, "client": "OpenFeign" if is_feign else "declarative-http",
                            "target": feign_name, "url": feign_url, "handler": handler,
                        }, end, "jvm.feign-method")
                    elif controller:
                        ctx.emit("endpoint", m.start(), {
                            "method": meth, "path": full, "handler": handler, "framework": "Spring MVC",
                            "prefix": prefix, "view_controller": ("@RestController" not in t and "@ResponseBody" not in t),
                        }, end, "jvm.spring-mapping")
    if "@GetExchange" in t or "@PostExchange" in t or "@PutExchange" in t or "@DeleteExchange" in t:
        for m in re.finditer(r"@(Get|Post|Put|Delete|Patch)Exchange\s*\(([^)]*)\)", t):
            for p in _ann_values(ctx, m.group(2), ("value", "url")) or [""]:
                ctx.emit("http_client", m.start(), {"method": m.group(1).upper(), "path": p, "client": "HttpExchange"},
                         m.end(), "jvm.http-exchange")
    # --- JAX-RS / Retrofit ----------------------------------------------------
    if "@Path" in t and ("javax.ws.rs" in t or "jakarta.ws.rs" in t or "@GET" in t or "@POST" in t):
        cls_m, cls_start = _class_prefix(t, JAXRS_PATH_RE)
        prefix = (_ann_values(ctx, cls_m.group(1)) or [""])[0] if cls_m else ""
        outbound = "@RegisterRestClient" in t
        for m in JAXRS_VERB_RE.finditer(t):
            if cls_start is not None and m.start() < cls_start:
                continue
            window = t[max(0, m.start() - 300): m.end() + 300]
            pm = None
            for cand in JAXRS_PATH_RE.finditer(window):
                pm = cand
                if cand.start() > 300:
                    break
            sub = (_ann_values(ctx, pm.group(1)) or [""])[0] if pm and (not cls_m or pm.group(0) != cls_m.group(0)) else ""
            full = join_paths(prefix, sub)
            cat = "http_client" if outbound else "endpoint"
            ctx.emit(cat, m.start(), {"method": m.group(1), "path": full, "handler": _enclosing_name(t, m.end()),
                                      "framework": "JAX-RS", "prefix": prefix}, m.end(), "jvm.jaxrs")
    if "retrofit2" in t:
        for m in re.finditer(r"@(GET|POST|PUT|DELETE|PATCH)\s*\(\s*\"([^\"]*)\"", t):
            ctx.emit("http_client", m.start(), {"method": m.group(1), "path": m.group(2), "client": "Retrofit"},
                     m.end(), "jvm.retrofit")
    # --- Micronaut -------------------------------------------------------------
    if "io.micronaut" in t and "@Controller" in t:
        cm = re.search(r"@Controller\s*\(\s*([^)]*)\)", t)
        prefix = (_ann_values(ctx, cm.group(1)) or [""])[0] if cm else ""
        client = "@Client" in t
        for m in MICRONAUT_VERB_RE.finditer(t):
            p = (_ann_values(ctx, m.group(2), ("value", "uri")) or [""])[0]
            ctx.emit("http_client" if client else "endpoint", m.start(), {
                "method": m.group(1).upper(), "path": join_paths(prefix, p), "framework": "Micronaut",
                "handler": _enclosing_name(t, m.end())}, m.end(), "jvm.micronaut")
    # --- Spring functional routes / WebFlux router ----------------------------
    if "RouterFunction" in t or "route()" in t:
        for m in re.finditer(r"\b(GET|POST|PUT|DELETE|PATCH)\s*\(\s*\"([^\"]+)\"", t):
            ctx.emit("endpoint", m.start(), {"method": m.group(1), "path": m.group(2), "framework": "Spring WebFlux functional"},
                     m.end(), "jvm.router-function")
    # --- SOAP -----------------------------------------------------------------
    if "@WebService" in t or "@PayloadRoot" in t or "@WebMethod" in t:
        for m in re.finditer(r"@WebService\s*(\(([^)]*)\))?", t):
            name = (_ann_values(ctx, m.group(2) or "", ("serviceName", "name")) or [None])[0]
            ctx.emit("endpoint", m.start(), {"method": "SOAP", "path": name or "", "framework": "JAX-WS",
                                             "handler": _class_name(t)}, m.end(), "jvm.soap-service")
        for m in re.finditer(r"@PayloadRoot\s*\(([^)]*)\)", t):
            lp = _named_arg(m.group(1), ("localPart",))
            ctx.emit("endpoint", m.start(), {"method": "SOAP", "path": ctx.resolve(lp)[0] if lp else "",
                                             "framework": "Spring-WS", "handler": _enclosing_name(t, m.end())},
                     m.end(), "jvm.spring-ws")
        for m in re.finditer(r"@WebMethod\s*(\(([^)]*)\))?", t):
            ctx.emit("endpoint", m.start(), {"method": "SOAP", "path": (_ann_values(ctx, m.group(2) or "", ("operationName",)) or [_enclosing_name(t, m.end()) or ""])[0],
                                             "framework": "JAX-WS operation"}, m.end(), "jvm.soap-op")
    if "WebServiceTemplate" in t or "marshalSendAndReceive" in t or "@WebServiceClient" in t:
        for m in re.finditer(r"marshalSendAndReceive\s*\(", t):
            end = _balanced(t, m.end() - 1)
            args = t[m.end():end - 1]
            first = _first_arg(args)
            url = ctx.resolve(first)[0] if first.startswith(("\"", "'")) or "Url" in first or "URL" in first else None
            ctx.emit("http_client", m.start(), {"method": "SOAP", "url": url, "client": "Spring WebServiceTemplate"}, end, "jvm.soap-client")
        for m in re.finditer(r"@WebServiceClient\s*\(([^)]*)\)", t):
            ctx.emit("http_client", m.start(), {"method": "SOAP", "client": "JAX-WS client",
                                                "url": (_ann_values(ctx, m.group(1), ("wsdlLocation",)) or [None])[0],
                                                "target": (_ann_values(ctx, m.group(1), ("name",)) or [None])[0]}, m.end(), "jvm.jaxws-client")
    # --- RestTemplate / WebClient / OkHttp / Apache / JDK HttpClient ----------
    if "RestTemplate" in t or "restTemplate" in t or "TestRestTemplate" in t:
        rx = re.compile(r"\b\w*[rR]est[tT]emplate\w*\s*\.\s*(getForObject|getForEntity|postForObject|postForEntity|postForLocation|put|delete|patchForObject|exchange|headForHeaders|optionsForAllow)\b")
        for m, args, end in _iter_calls(t, rx):
            fn = m.group(1)
            parts = _split_top(args)
            url, meta = ctx.resolve(parts[0]) if parts else (None, {})
            method = {"getForObject": "GET", "getForEntity": "GET", "postForObject": "POST", "postForEntity": "POST",
                      "postForLocation": "POST", "put": "PUT", "delete": "DELETE", "patchForObject": "PATCH",
                      "headForHeaders": "HEAD", "optionsForAllow": "OPTIONS"}.get(fn)
            if fn == "exchange" and len(parts) > 1:
                mm = re.search(r"HttpMethod\.(\w+)", parts[1])
                method = mm.group(1) if mm else "ANY"
            ctx.emit("http_client", m.start(), {"method": method, "url": url, "path": url, "client": "RestTemplate",
                                                "expr": parts[0].strip()[:120] if parts else None,
                                                "unresolved": meta.get("unresolved")}, end, "jvm.resttemplate")
    if "WebClient" in t or "webClient" in t or "RestClient" in t:
        for m in re.finditer(r"\.baseUrl\s*\(", t):
            end = _balanced(t, m.end() - 1)
            url, _ = ctx.resolve(t[m.end():end - 1])
            ctx.emit("client_base", m.start(), {"client": "WebClient", "base_url": url}, end, "jvm.webclient-base")
        for m in re.finditer(r"\.(get|post|put|delete|patch)\s*\(\s*\)\s*\.\s*uri\s*\(", t):
            end = _balanced(t, m.end() - 1)
            args = t[m.end():end - 1]
            first = _first_arg(args)
            url, meta = ctx.resolve(first) if not first.startswith(("uriBuilder", "b ->", "u ->", "builder")) else (None, {})
            if url is None:
                pm = re.search(r"\.path\s*\(\s*\"([^\"]+)\"", args)
                url = pm.group(1) if pm else None
            ctx.emit("http_client", m.start(), {"method": m.group(1).upper(), "url": url, "path": url,
                                                "client": "WebClient/RestClient", "unresolved": meta.get("unresolved")}, end, "jvm.webclient")
    if "HttpRequest.newBuilder" in t or "new HttpGet" in t or "new HttpPost" in t or "Request.Builder" in t:
        for m in re.finditer(r"(?:URI\.create|new\s+Http(Get|Post|Put|Delete|Patch)|\.url)\s*\(", t):
            end = _balanced(t, m.end() - 1)
            url, meta = ctx.resolve(_first_arg(t[m.end():end - 1]))
            if url and ("/" in url or "{}" in url):
                ctx.emit("http_client", m.start(), {"method": (m.group(1) or "ANY").upper(), "url": url, "path": url,
                                                    "client": "JDK/Apache/OkHttp"}, end, "jvm.http-lowlevel")
    # --- gRPC client stubs ------------------------------------------------------
    for m in re.finditer(r"\b(\w+)Grpc\.new(Blocking|Future)?Stub\s*\(", t):
        ctx.emit("http_client", m.start(), {"method": "GRPC", "target": m.group(1), "client": "gRPC stub"}, m.end(), "jvm.grpc-client")
    for m in re.finditer(r"class\s+(\w+)\s+extends\s+(\w+)Grpc\.\w+ImplBase", t):
        ctx.emit("endpoint", m.start(), {"method": "GRPC", "path": m.group(2), "handler": m.group(1), "framework": "gRPC"},
                 m.end(), "jvm.grpc-service")
    _jvm_messaging(ctx)
    _jvm_jobs(ctx)
    _jvm_data(ctx)
    _jvm_security(ctx)
    _jvm_rules(ctx)
    _jvm_side_effects(ctx)


def _class_name(t):
    m = re.search(r"\b(?:class|interface|object|record)\s+(\w+)", t)
    return m.group(1) if m else None


def _jvm_messaging(ctx):
    t = ctx.text
    if "@KafkaListener" in t:
        for m in re.finditer(r"@KafkaListener\s*\(", t):
            end = _balanced(t, m.end() - 1)
            args = t[m.end():end - 1]
            topics = _ann_values(ctx, args, ("topics", "topicPattern"))
            group = (_ann_values(ctx, args, ("groupId", "id")) or [None])[0]
            for tp in topics or ["?"]:
                ctx.emit("message_consumer", m.start(), {"broker": "kafka", "channel": tp, "group": group,
                                                         "handler": _enclosing_name(t, end)}, end, "jvm.kafka-listener")
    if "KafkaTemplate" in t or "kafkaTemplate" in t or "ProducerRecord" in t:
        for m, args, end in _iter_calls(t, re.compile(r"\b\w*[kK]afka[tT]emplate\w*\s*\.\s*send(Default)?\b")):
            first = _first_arg(args)
            v, meta = ctx.resolve(first)
            ctx.emit("message_producer", m.start(), {"broker": "kafka", "channel": v, "raw": first[:100],
                                                     "unresolved": meta.get("unresolved")}, end, "jvm.kafka-send")
        for m, args, end in _iter_calls(t, re.compile(r"new\s+ProducerRecord\s*")):
            first = _first_arg(args)
            v, _ = ctx.resolve(first)
            ctx.emit("message_producer", m.start(), {"broker": "kafka", "channel": v, "raw": first[:100]}, end, "jvm.kafka-record")
    if "@RabbitListener" in t:
        for m in re.finditer(r"@RabbitListener\s*\(", t):
            end = _balanced(t, m.end() - 1)
            args = t[m.end():end - 1]
            qs = _ann_values(ctx, args, ("queues", "queuesToDeclare"))
            if not qs:
                qm = re.search(r"@Queue\s*\(\s*(?:value\s*=\s*)?([^,)]+)", args)
                if qm:
                    qs = [ctx.resolve(qm.group(1))[0]]
            for q in qs or ["?"]:
                ctx.emit("message_consumer", m.start(), {"broker": "rabbitmq", "channel": q,
                                                         "handler": _enclosing_name(t, end)}, end, "jvm.rabbit-listener")
    if "RabbitTemplate" in t or "rabbitTemplate" in t or "AmqpTemplate" in t:
        for m, args, end in _iter_calls(t, re.compile(r"\b\w*(?:[rR]abbit|[aA]mqp)[tT]emplate\w*\s*\.\s*(convertAndSend|send|convertSendAndReceive)\b")):
            parts = [p.strip() for p in _split_top(args)]
            if len(parts) >= 3:
                ex, _ = ctx.resolve(parts[0])
                rk, _ = ctx.resolve(parts[1])
                ch = "%s/%s" % (ex or "?", rk or "?")
            else:
                ch, _ = ctx.resolve(parts[0]) if parts else (None, {})
            ctx.emit("message_producer", m.start(), {"broker": "rabbitmq", "channel": ch, "raw": args[:120]}, end, "jvm.rabbit-send")
    if "BindingBuilder" in t:
        for m in re.finditer(r"BindingBuilder\s*\.\s*bind\s*\(([^)]*)\)\s*\.\s*to\s*\(([^)]*)\)(?:\s*\.\s*with\s*\(([^)]*)\))?", t):
            ctx.emit("config_key", m.start(), {"key": "rabbit.binding", "value": "%s -> %s [%s]" % (m.group(1), m.group(2), m.group(3) or "")},
                     m.end(), "jvm.rabbit-binding")
    if "@JmsListener" in t:
        for m in re.finditer(r"@JmsListener\s*\(", t):
            end = _balanced(t, m.end() - 1)
            for d in _ann_values(ctx, t[m.end():end - 1], ("destination",)) or ["?"]:
                ctx.emit("message_consumer", m.start(), {"broker": "jms", "channel": d, "handler": _enclosing_name(t, end)}, end, "jvm.jms-listener")
    if "JmsTemplate" in t or "jmsTemplate" in t:
        for m, args, end in _iter_calls(t, re.compile(r"\b\w*[jJ]ms[tT]emplate\w*\s*\.\s*(convertAndSend|send)\b")):
            first = _first_arg(args)
            v, _ = ctx.resolve(first)
            ctx.emit("message_producer", m.start(), {"broker": "jms", "channel": v, "raw": first[:100]}, end, "jvm.jms-send")
    if "@SqsListener" in t:
        for m in re.finditer(r"@SqsListener\s*\(([^)]*)\)", t):
            for q in _ann_values(ctx, m.group(1), ("value", "queueNames")) or ["?"]:
                ctx.emit("message_consumer", m.start(), {"broker": "sqs", "channel": q}, m.end(), "jvm.sqs-listener")
    if "sendMessage" in t and ("SqsClient" in t or "AmazonSQS" in t or "SqsTemplate" in t or "queueUrl" in t):
        for m in re.finditer(r"\.(sendMessage|send)\s*\(", t):
            win = t[max(0, m.start() - 400): m.start() + 400]
            qm = re.search(r"queueUrl\s*\(\s*([^)]+)\)|QueueUrl\s*\(\s*([^)]+)\)", win)
            if qm:
                v, _ = ctx.resolve(qm.group(1) or qm.group(2))
                ctx.emit("message_producer", m.start(), {"broker": "sqs", "channel": (v or "").rsplit("/", 1)[-1] or v}, m.end(), "jvm.sqs-send")
    if "SnsClient" in t or "AmazonSNS" in t:
        for m in re.finditer(r"topicArn\s*\(\s*([^)]+)\)|TopicArn\s*\(\s*([^)]+)\)", t):
            v, _ = ctx.resolve(m.group(1) or m.group(2))
            ctx.emit("message_producer", m.start(), {"broker": "sns", "channel": (v or "").rsplit(":", 1)[-1] or v}, m.end(), "jvm.sns-publish")
    if "ServiceBus" in t:
        for m in re.finditer(r"\.(queueName|topicName|subscriptionName)\s*\(\s*([^)]+)\)", t):
            v, _ = ctx.resolve(m.group(2))
            cat = "message_consumer" if ("processor" in t[max(0, m.start() - 300):m.start()].lower() or "receiver" in t[max(0, m.start() - 300):m.start()].lower()) else "message_producer"
            ctx.emit(cat, m.start(), {"broker": "azure-service-bus", "channel": v}, m.end(), "jvm.servicebus")
    if "@StreamListener" in t:
        for m in re.finditer(r"@StreamListener\s*\(([^)]*)\)", t):
            for b in _ann_values(ctx, m.group(1), ("value", "target")) or ["?"]:
                ctx.emit("message_consumer", m.start(), {"broker": "spring-cloud-stream", "channel": b, "binding": b}, m.end(), "jvm.stream-listener")
    if "StreamBridge" in t or "streamBridge" in t:
        for m, args, end in _iter_calls(t, re.compile(r"\b\w*[sS]treamBridge\s*\.\s*send\b")):
            v, _ = ctx.resolve(_first_arg(args))
            ctx.emit("message_producer", m.start(), {"broker": "spring-cloud-stream", "channel": v, "binding": v}, end, "jvm.stream-bridge")
    if "publishEvent" in t:
        for m in re.finditer(r"\.publishEvent\s*\(\s*(?:new\s+)?(\w+)", t):
            ctx.emit("domain_event", m.start(), {"event": m.group(1), "action": "publish"}, m.end(), "jvm.app-event")
    if "@EventListener" in t or "@TransactionalEventListener" in t:
        for m in re.finditer(r"@(Transactional)?EventListener\b[^\n]*\n(?:\s*@[^\n]*\n)*\s*(?:public\s+)?\w+\s+(\w+)\s*\(\s*(?:final\s+)?(\w+)", t):
            ctx.emit("domain_event", m.start(), {"event": m.group(3), "action": "listen", "handler": m.group(2)}, m.end(), "jvm.app-event-listener")


def _jvm_jobs(ctx):
    t = ctx.text
    if "@Scheduled" in t:
        for m in re.finditer(r"@Scheduled\s*\(([^)]*)\)", t):
            args = m.group(1)
            sched = None
            for key in ("cron", "fixedRate", "fixedDelay", "fixedRateString", "fixedDelayString"):
                v = _named_arg(args, (key,))
                if v:
                    sched = "%s=%s" % (key, ctx.resolve(v)[0])
                    break
            ctx.emit("job", m.start(), {"name": _enclosing_name(t, m.end()), "schedule": sched, "scheduler": "Spring @Scheduled",
                                        "handler": "%s.%s" % (_class_name(t), _enclosing_name(t, m.end()))}, m.end(), "jvm.scheduled")
    if "cronSchedule" in t or "JobBuilder.newJob" in t:
        for m in re.finditer(r"cronSchedule\s*\(\s*([^)]+)\)", t):
            ctx.emit("job", m.start(), {"schedule": ctx.resolve(m.group(1))[0], "scheduler": "Quartz", "name": _class_name(t)}, m.end(), "jvm.quartz-cron")
        for m in re.finditer(r"JobBuilder\.newJob\s*\(\s*(\w+)\.class", t):
            ctx.emit("job", m.start(), {"name": m.group(1), "scheduler": "Quartz", "handler": m.group(1)}, m.end(), "jvm.quartz-job")
    if "implements Job" in t and "execute(JobExecutionContext" in t:
        m = re.search(r"class\s+(\w+)", t)
        if m:
            ctx.emit("job", m.start(), {"name": m.group(1), "scheduler": "Quartz", "handler": m.group(1)}, m.end(), "jvm.quartz-impl")
    if "JobBuilder" in t or "jobBuilderFactory" in t or "StepBuilder" in t:
        for m in re.finditer(r"(?:new\s+JobBuilder|jobBuilderFactory\s*\.\s*get|jobs\s*\.\s*get)\s*\(\s*\"([^\"]+)\"", t):
            ctx.emit("job", m.start(), {"name": m.group(1), "scheduler": "Spring Batch"}, m.end(), "jvm.spring-batch-job")
        for m in re.finditer(r"(?:new\s+StepBuilder|stepBuilderFactory\s*\.\s*get|steps\s*\.\s*get)\s*\(\s*\"([^\"]+)\"", t):
            ctx.emit("async_task", m.start(), {"name": m.group(1), "framework": "Spring Batch step"}, m.end(), "jvm.spring-batch-step")
    if "@Async" in t:
        for m in re.finditer(r"@Async\b", t):
            ctx.emit("async_task", m.start(), {"name": _enclosing_name(t, m.end()), "framework": "Spring @Async"}, m.end(), "jvm.async")


JPA_REL_RE = re.compile(r"@(OneToMany|ManyToOne|OneToOne|ManyToMany)\b")


def _jvm_data(ctx):
    t = ctx.text
    if re.search(r"@(Entity|Document|Table)\b", t) and re.search(r"\bclass\s+\w+", t):
        em = re.search(r"@(Entity|Document)\b(\s*\(([^)]*)\))?", t)
        tm = re.search(r"@Table\s*\(([^)]*)\)", t)
        cm = re.search(r"\b(?:class|data\s+class)\s+(\w+)", t)
        if (em or tm) and cm:
            table = None
            if tm:
                table = (_ann_values(ctx, tm.group(1), ("name", "value")) or [None])[0]
            elif em and em.group(3):
                table = (_ann_values(ctx, em.group(3), ("collection", "value", "name")) or [None])[0]
            fields = _jvm_fields(t, cm.end())
            ctx.emit("data_entity", (em or tm).start(), {
                "name": cm.group(1), "table": table or None, "orm": "JPA/Hibernate" if (em and em.group(1) == "Entity") or tm else "Spring Data (document)",
                "fields": fields[:80],
            }, cm.end(), "jvm.entity")
    for m in re.finditer(r"interface\s+(\w+)\s+extends\s+(?:Jpa|Crud|PagingAndSorting|Mongo|Reactive\w*|R2dbc|ListCrud)Repository\s*<\s*(\w+)", t):
        ctx.emit("repository", m.start(), {"name": m.group(1), "entity": m.group(2)}, m.end(), "jvm.repository")
        for qm in re.finditer(r"\b(find|read|get|query|count|exists|delete|remove|stream)(?:All|First\d*|Top\d*|Distinct)?By(\w+?)\s*\(", t):
            crit = re.sub(r"(OrderBy\w+)$", "", qm.group(2))
            cols = []
            for part in re.split(r"And|Or", crit):
                part = re.sub(r"(IsNull|IsNotNull|NotNull|Null|Not|In|NotIn|Between|LessThanEqual|LessThan|GreaterThanEqual|GreaterThan|Before|After|Like|Containing|StartingWith|EndingWith|IgnoreCase|True|False|Is|Equals)$", "", part)
                if part:
                    cols.append(re.sub(r"(?<!^)([A-Z])", r"_\1", part).lower())
            if cols:
                ctx.emit("data_access", qm.start(), {"op": "delete" if qm.group(1) in ("delete", "remove") else "read", "entity": m.group(2),
                                                     "via": "spring-data", "where": cols, "method": qm.group(0).rstrip("( ")}, qm.end(), "jvm.derived-query")
    for m in re.finditer(r"@Query\s*\(\s*(?:value\s*=\s*)?\"((?:[^\"\\]|\\.)*)\"", t):
        _emit_sql(ctx, m.group(1), m.start(), m.end(), "jvm.query")
    if "jdbcTemplate" in t or "JdbcTemplate" in t or "createNativeQuery" in t or "prepareStatement" in t or "createQuery" in t:
        for m, args, end in _iter_calls(t, re.compile(r"\.(query|queryForObject|queryForList|queryForMap|update|batchUpdate|execute|createNativeQuery|createQuery|prepareStatement)\b")):
            first = _first_arg(args)
            sql, _ = ctx.resolve(first)
            if sql and re.search(r"(?i)\b(select|insert|update|delete|merge)\b", sql):
                _emit_sql(ctx, sql, m.start(), end, "jvm.jdbc")
    if "SimpleJdbcCall" in t or "{call" in t or "StoredProcedureQuery" in t or "@Procedure" in t:
        for m in re.finditer(r"withProcedureName\s*\(\s*\"([^\"]+)\"|\{\s*\??=?\s*call\s+([\w.]+)|createStoredProcedureQuery\s*\(\s*\"([^\"]+)\"|@Procedure\s*\(\s*(?:procedureName\s*=\s*)?\"([^\"]+)\"", t):
            name = next(g for g in m.groups() if g)
            ctx.emit("stored_procedure", m.start(), {"name": name, "action": "call"}, m.end(), "jvm.proc-call")


def _jvm_fields(t, start):
    body_start = t.find("{", start)
    if body_start == -1:
        return []
    body_end = _balanced(t, body_start, "{", "}")
    body = t[body_start + 1: body_end - 1]
    fields = []
    # Java style
    for m in re.finditer(r"((?:\s*@[\w.]+(?:\([^)]*\))?\s*)*)\s*(?:private|protected|public)\s+(?!static|final\s+static)(?:final\s+)?([\w<>\[\], .?]+?)\s+(\w+)\s*(?:=[^;]*)?;", body):
        anns = m.group(1) or ""
        ftype = m.group(2).strip()
        name = m.group(3)
        f = {"name": name, "type": ftype}
        cm = re.search(r"@Column\s*\(([^)]*)\)", anns)
        if cm:
            col = re.search(r"name\s*=\s*\"([^\"]+)\"", cm.group(1))
            if col:
                f["column"] = col.group(1)
            if re.search(r"nullable\s*=\s*false", cm.group(1)):
                f["required"] = True
            ln = re.search(r"length\s*=\s*(\d+)", cm.group(1))
            if ln:
                f["length"] = int(ln.group(1))
        jm = re.search(r"@JoinColumn\s*\(([^)]*)\)", anns)
        if jm:
            col = re.search(r"name\s*=\s*\"([^\"]+)\"", jm.group(1))
            if col:
                f["column"] = col.group(1)
        if "@Id" in anns:
            f["key"] = "PK"
        rm = JPA_REL_RE.search(anns)
        if rm:
            f["relation"] = rm.group(1)
            gm = re.search(r"<\s*(\w+)\s*>", ftype)
            f["target"] = gm.group(1) if gm else ftype
        if "@Enumerated" in anns:
            f["enum"] = True
        if re.search(r"@(NotNull|NotBlank|NotEmpty)\b", anns):
            f["required"] = True
        fields.append(f)
    if not fields:
        # Kotlin data class / constructor properties
        head = t[start: body_start] if body_start > start else ""
        for m in re.finditer(r"(?:val|var)\s+(\w+)\s*:\s*([\w<>?, .]+)", head + body):
            fields.append({"name": m.group(1), "type": m.group(2).strip()})
    return fields


_SQL_IDENT = re.compile(r"^[\w\".\[\]`]+$")
_SQL_FUNCS = {"count", "sum", "min", "max", "avg", "coalesce", "nvl", "case", "distinct", "cast", "lower", "upper", "now", "current_timestamp"}


def _col(c):
    c = c.strip().strip("\"[]`")
    c = re.split(r"\s+as\s+|\s+", c, flags=re.I)[0]
    if "." in c:
        c = c.split(".")[-1]
    c = c.strip("\"[]`")
    if not c or c == "*" or c.lower() in SQL_KEYWORDS or c.lower() in _SQL_FUNCS or not re.match(r"^[A-Za-z_]\w*$", c):
        return None
    return c


def _lit(v):
    v = v.strip()
    m = re.match(r"^'([^']*)'$|^\"([^\"]*)\"$", v)
    if m:
        return m.group(1) if m.group(1) is not None else m.group(2)
    if re.match(r"^-?\d+(\.\d+)?$", v):
        return v
    if re.match(r"^[A-Za-z_]\w*\.[A-Z][A-Z0-9_]+$", v):
        return v.split(".")[-1]
    return None


def _sql_columns(op, s):
    """Columns read, written and filtered by one SQL statement, with literal values."""
    out = {"columns": [], "where": [], "set_values": {}, "where_values": {}}
    m = re.search(r"(?i)\bwhere\b(.*?)(?:\border\s+by\b|\bgroup\s+by\b|\blimit\b|\breturning\b|$)", s)
    if m:
        for cm in re.finditer(r"([\w.\"`\[\]]+)\s*(=|<>|!=|>=|<=|>|<|\bin\b|\blike\b|\bis\b)\s*(\([^)]*\)|'[^']*'|[\w.:?$]+)", m.group(1), re.I):
            c = _col(cm.group(1))
            if not c:
                continue
            if c not in out["where"]:
                out["where"].append(c)
            if cm.group(2) == "=":
                v = _lit(cm.group(3))
                if v is not None:
                    out["where_values"].setdefault(c, []).append(v)
            elif cm.group(2).lower() == "in" and cm.group(3).startswith("("):
                vals = [_lit(x) for x in cm.group(3)[1:-1].split(",")]
                vals = [v for v in vals if v is not None]
                if vals:
                    out["where_values"].setdefault(c, []).extend(vals)
    aliases = {a.lower() for a in re.findall(r"(?i)\b(?:from|join)\s+[\w.\"`\[\]]+\s+(?:as\s+)?(\w+)", s)
               if a.lower() not in ("where", "join", "inner", "left", "right", "outer", "on", "order", "group", "limit", "set", "cross", "full")}
    if aliases:
        out["where"] = [c for c in out["where"] if c.lower() not in aliases]
        out["where_values"] = {c: v for c, v in out["where_values"].items() if c.lower() not in aliases}
    if op == "read":
        sm = re.search(r"(?i)\bselect\s+(.*?)\s+from\b", s)
        if sm:
            for part in _split_top(sm.group(1)):
                c = _col(part)
                if c and c not in out["columns"] and c.lower() not in aliases:
                    out["columns"].append(c)
    elif op == "insert":
        im = re.search(r"(?i)\binsert\s+into\s+[\w.\"\[\]`]+\s*\(([^)]*)\)\s*values\s*\((.*)\)", s)
        if im:
            cols = [_col(c) for c in im.group(1).split(",")]
            vals = _split_top(im.group(2))
            for i, c in enumerate(cols):
                if c:
                    out["columns"].append(c)
                    if i < len(vals) and _lit(vals[i]) is not None:
                        out["set_values"][c] = _lit(vals[i])
    elif op == "update":
        um = re.search(r"(?i)\bset\s+(.*?)(?:\bwhere\b|$)", s)
        if um:
            for part in _split_top(um.group(1)):
                if "=" not in part:
                    continue
                c, _, v = part.partition("=")
                c = _col(c)
                if c:
                    out["columns"].append(c)
                    if _lit(v) is not None:
                        out["set_values"][c] = _lit(v)
    return {k: v for k, v in out.items() if v}


STATUS_COL_RE = re.compile(r"(?i)^(status|state|stage|phase|.*_status|.*_state|.*status)$")


def _emit_sql(ctx, sql, start, end, rule):
    s = re.sub(r"\s+", " ", sql)
    found = False
    lead = re.match(r"(?i)\s*(?:with\b.*?\)\s*)?(select|insert|update|delete|merge)\b", s)
    main_op = {"select": "read"}.get(lead.group(1).lower(), lead.group(1).lower()) if lead else "read"
    main_done = [False]
    for op, rx in (("insert", r"(?i)\binsert\s+into\s+([\w.\"\[\]`]+)"),
                   ("update", r"(?i)\bupdate\s+([\w.\"\[\]`]+)\s+set\b"),
                   ("delete", r"(?i)\bdelete\s+from\s+([\w.\"\[\]`]+)"),
                   ("merge", r"(?i)\bmerge\s+into\s+([\w.\"\[\]`]+)"),
                   ("read", r"(?i)\bfrom\s+([\w.\"\[\]`]+)"),
                   ("read", r"(?i)\bjoin\s+([\w.\"\[\]`]+)")):
        for m in re.finditer(rx, s):
            tbl = m.group(1).strip("\"[]`")
            if tbl.lower() in SQL_KEYWORDS or tbl.startswith(("(", ":", "?", "$", "{")) or len(tbl) < 2:
                continue
            if op == "read" and re.search(r"(?i)\bdelete\s+from\s+" + re.escape(m.group(1)), s):
                continue
            found = True
            cols = {}
            if not main_done[0] and op == main_op:
                cols = _sql_columns(op, s)
                main_done[0] = True
            data = {"op": op, "table": tbl, "via": "sql", "sql": s[:200]}
            data.update(cols)
            ctx.emit("data_access", start, data, end, rule)
            for c, v in (cols.get("set_values") or {}).items():
                if STATUS_COL_RE.match(c):
                    frm = (cols.get("where_values") or {}).get(c)
                    ctx.emit("status_transition", start, {"target": c, "table": tbl, "value": v, "from": frm, "via": "sql-" + op}, end, rule + "-status")
    return found


def _jvm_security(ctx):
    t = ctx.text
    for m in re.finditer(r"@(PreAuthorize|PostAuthorize|Secured|RolesAllowed)\s*\(([^)]*(?:\([^)]*\)[^)]*)*)\)", t):
        expr = m.group(2)
        roles = re.findall(r"has(?:Any)?(?:Role|Authority|Permission)\s*\(([^)]*)\)", expr)
        vals = []
        for r in roles:
            vals += _lits(r)
        if not vals:
            vals = _lits(expr)
        cls_level = m.start() < (re.search(r"\b(class|interface)\s+\w+", t) or re.search(r"$", t)).start()
        ctx.emit("security", m.start(), {"kind": "role-check", "value": ", ".join(vals) or expr.strip()[:120],
                                         "expr": expr.strip()[:200], "scope": "class" if cls_level else "method",
                                         "handler": None if cls_level else _enclosing_name(t, m.end())}, m.end(), "jvm.method-security")
    if "authorizeRequests" in t or "authorizeHttpRequests" in t or "antMatchers" in t or "requestMatchers" in t or "mvcMatchers" in t:
        for m in re.finditer(r"\.(antMatchers|requestMatchers|mvcMatchers|pathMatchers)\s*\(([^)]*)\)\s*\.\s*(hasRole|hasAnyRole|hasAuthority|hasAnyAuthority|permitAll|authenticated|denyAll|access|anonymous)\s*\(([^)]*)\)", t):
            paths = _lits(m.group(2))
            meth = re.search(r"HttpMethod\.(\w+)", m.group(2))
            ctx.emit("security", m.start(), {"kind": "route-rule", "value": m.group(3) + ("(" + ", ".join(_lits(m.group(4))) + ")" if m.group(4).strip() else ""),
                                             "paths": paths, "method": meth.group(1) if meth else None, "scope": "route"}, m.end(), "jvm.http-security")
    for m in re.finditer(r"\"(ROLE_[A-Z0-9_]+)\"", t):
        ctx.emit("security", m.start(), {"kind": "role-name", "value": m.group(1), "scope": "literal"}, m.end(), "jvm.role-literal")


VALIDATION_ANN_RE = re.compile(r"@(NotNull|NotBlank|NotEmpty|Size|Min|Max|DecimalMin|DecimalMax|Pattern|Email|Past|PastOrPresent|Future|FutureOrPresent|Positive|PositiveOrZero|Negative|Digits|AssertTrue|AssertFalse|Valid\w+)\b(\s*\(([^)]*)\))?")


def _jvm_rules(ctx):
    t = ctx.text
    if "javax.validation" in t or "jakarta.validation" in t or "@NotNull" in t or "@Size" in t:
        for m in VALIDATION_ANN_RE.finditer(t):
            after = t[m.end(): m.end() + 300]
            fm = re.search(r"(?:private|protected|public|val|var)?\s*(?:final\s+)?[\w<>\[\], .?]*?\b(\w+)\s*[;:=,)]", after)
            msg = re.search(r"message\s*=\s*\"([^\"]*)\"", m.group(3) or "")
            ctx.emit("validation", m.start(), {"constraint": m.group(1), "params": (m.group(3) or "").strip()[:160],
                                               "target": fm.group(1) if fm else None, "class": _class_name(t),
                                               "message": msg.group(1) if msg else None}, m.end(), "jvm.bean-validation")
    for m in re.finditer(r"throw\s+new\s+(\w*(?:Exception|Error|Violation|Failure))\s*\(\s*(\"(?:[^\"\\]|\\.)*\"(?:\s*\+\s*[^;]{0,120})?)", t):
        msg = m.group(2)
        lit = " ".join(_lits(msg))
        if len(lit) >= 6 and not re.match(r"(?i)^(null|todo|not implemented)", lit):
            ctx.emit("business_exception", m.start(), {"exception": m.group(1), "message": lit[:240],
                                                       "method": _enclosing_back(t, m.start())}, m.end(), "jvm.throw")
    for m in re.finditer(r"(?:static\s+final|final\s+static|const\s+val)\s+(?:int|long|double|float|short|BigDecimal|Integer|Long|Double|String|Duration)?\s*([A-Z][A-Z0-9_]*(?:LIMIT|MAX|MIN|THRESHOLD|RATE|FEE|DAYS|HOURS|MONTHS|YEARS|PERCENT|PCT|TAX|DISCOUNT|PENALTY|AMOUNT|CAP|CEILING|FLOOR|AGE|GRACE|EXPIRY|TTL|RETRY|RETRIES|ATTEMPTS|QUOTA|TOLERANCE|PERIOD|WINDOW|SLA)[A-Z0-9_]*)\s*=\s*([^;]{1,80});", t):
        ctx.emit("business_constant", m.start(), {"name": m.group(1), "value": m.group(2).strip()}, m.end(), "jvm.business-constant")
    for m in re.finditer(r"\benum\s+(\w*(?:Status|State|Stage|Phase|Step|Type|Category|Mode|Level|Priority|Kind|Reason|Outcome|Decision|Action))\s*(?:\([^)]*\))?\s*(?:implements[^{]*)?\{([^;}]*)", t):
        vals = [re.match(r"\s*([A-Z][A-Z0-9_]*)", v).group(1) for v in m.group(2).split(",") if re.match(r"\s*(@\w+\s*)?([A-Z][A-Z0-9_]*)", v) and re.match(r"\s*([A-Z][A-Z0-9_]*)", v)]
        if vals:
            ctx.emit("status_enum", m.start(), {"name": m.group(1), "values": vals[:60]}, m.end(), "jvm.enum")
    for m in re.finditer(r"\b(\w+)\.set(Status|State|Stage|Phase)\s*\(\s*(\w+)\.(\w+)\s*\)", t):
        ctx.emit("status_transition", m.start(), {"target": m.group(2).lower(), "owner": m.group(1), "enum": m.group(3), "value": m.group(4),
                                                  "method": _enclosing_back(t, m.start())}, m.end(), "jvm.status-set")


def _enclosing_back(t, off):
    """Name of the method that contains offset (look backwards)."""
    seg = t[max(0, off - 4000): off]
    best = None
    for m in re.finditer(r"(?:public|protected|private|internal|static|override|fun|def|async|function)\s+[\w<>\[\],.?\s]*?\b([a-zA-Z_]\w*)\s*\([^;{]*\)\s*(?::\s*[\w<>?, .]+)?\s*(?:throws[^{]*)?\{", seg):
        best = m.group(1)
    return best


def _jvm_side_effects(ctx):
    t = ctx.text
    if "JavaMailSender" in t or "MimeMessageHelper" in t or "SimpleMailMessage" in t or "Transport.send" in t:
        m = re.search(r"JavaMailSender|MimeMessageHelper|SimpleMailMessage|Transport\.send", t)
        subj = re.search(r"setSubject\s*\(\s*([^)]+)\)", t)
        ctx.emit("notification", m.start(), {"channel": "email", "mechanism": "Java Mail",
                                             "subject": ctx.resolve(subj.group(1))[0] if subj else None}, m.end(), "jvm.mail")
    for lib, rx in (("Apache POI (Excel)", r"new\s+(XSSFWorkbook|HSSFWorkbook|SXSSFWorkbook)"), ("JasperReports", r"JasperFillManager|JasperExportManager|JasperCompileManager"),
                    ("PDF (iText/OpenPDF/PDFBox)", r"PdfWriter|PdfDocument|PDDocument|PdfPTable"), ("CSV", r"CSVPrinter|CSVWriter|CsvMapper|CSVFormat")):
        m = re.search(rx, t)
        if m:
            ctx.emit("report_export", m.start(), {"format": lib.split(" ")[0], "library": lib, "class": _class_name(t)}, m.end(), "jvm.report")
    for proto, rx in (("sftp", r"ChannelSftp|SftpSession|DefaultSftpSessionFactory|SftpInboundFileSynchronizer|SftpOutboundGateway"), ("ftp", r"\bFTPClient\b|FtpSession"),
                      ("s3", r"putObject|PutObjectRequest|getObject\s*\(|S3Client|AmazonS3"), ("azure-blob", r"BlobClient|BlobContainerClient"),
                      ("gcs", r"\bStorage\b\s*\.\s*(create|get)|StorageOptions"), ("smb", r"SmbFile|jcifs")):
        m = re.search(rx, t)
        if m:
            bm = re.search(r"bucket\s*\(\s*([^)]+)\)|withBucketName\s*\(\s*([^)]+)\)|containerName\s*\(\s*([^)]+)\)", t)
            target = ctx.resolve(next(g for g in bm.groups() if g))[0] if bm else None
            ctx.emit("file_transfer", m.start(), {"protocol": proto, "target": target, "class": _class_name(t)}, m.end(), "jvm.file-transfer")
    for m in re.finditer(r"\b(isEnabled|isActive|isFeatureEnabled|getBooleanValue|boolVariation)\s*\(\s*\"([\w.\-]+)\"", t):
        if re.search(r"(?i)feature|toggle|flag|unleash|ff4j|launchdarkly|togglz", t):
            ctx.emit("feature_flag", m.start(), {"name": m.group(2), "provider": "code"}, m.end(), "jvm.feature-flag")
    if "@Value" in t:
        for m in re.finditer(r"@Value\s*\(\s*\"\$\{([^}:]+)(?::([^}]*))?\}\"\s*\)", t):
            ctx.emit("config_key", m.start(), {"key": m.group(1), "default": m.group(2), "usage": "injected", "file_kind": "code"}, m.end(), "jvm.value")
    if "@ConfigurationProperties" in t:
        for m in re.finditer(r"@ConfigurationProperties\s*\(\s*(?:prefix\s*=\s*)?\"([^\"]+)\"", t):
            ctx.emit("config_key", m.start(), {"key": m.group(1) + ".*", "usage": "properties-class", "class": _class_name(t), "file_kind": "code"}, m.end(), "jvm.config-props")


# --------------------------------------------------------------------------
# C# / .NET
# --------------------------------------------------------------------------


def rules_csharp(ctx):
    t = ctx.text
    if "[Route" in t or "[Http" in t or "ApiController" in t or "Controller" in t:
        prefix = ""
        cm = re.search(r"\[(?:Route|RoutePrefix)\s*\(\s*\"([^\"]*)\"\s*\)\]\s*(?:\[[^\]]*\]\s*)*(?:public\s+)?(?:sealed\s+|abstract\s+|partial\s+)*class\s+(\w+)", t)
        ctrl = None
        if cm:
            prefix = cm.group(1)
            ctrl = cm.group(2)
        else:
            k = re.search(r"class\s+(\w+)Controller\b", t)
            ctrl = k.group(1) + "Controller" if k else None
        if ctrl:
            prefix = prefix.replace("[controller]", re.sub(r"Controller$", "", ctrl).lower())
        for m in re.finditer(r"\[Http(Get|Post|Put|Delete|Patch|Head|Options)(?:\s*\(\s*(?:template\s*:\s*)?\"([^\"]*)\"[^)]*\))?\]", t):
            sub = m.group(2) or ""
            after = t[m.end(): m.end() + 400]
            rm = re.match(r"\s*(?:\[[^\]]*\]\s*)*\[Route\s*\(\s*\"([^\"]*)\"\s*\)\]", after)
            if rm and not sub:
                sub = rm.group(1)
            action = re.search(r"(?:public|private|protected|internal)\s+(?:async\s+)?(?:virtual\s+)?[\w<>\[\],. ?]+\s+(\w+)\s*\(", after)
            full = sub if sub.startswith("/") or sub.startswith("~/") else join_paths(prefix, sub)
            if action:
                full = full.replace("[action]", action.group(1).lower())
            ctx.emit("endpoint", m.start(), {"method": m.group(1).upper(), "path": full.lstrip("~"), "framework": "ASP.NET",
                                             "handler": "%s.%s" % (ctrl, action.group(1) if action else "?"), "prefix": prefix}, m.end(), "cs.aspnet")
    for m in re.finditer(r"\.Map(Get|Post|Put|Delete|Patch|Methods)\s*\(\s*\"([^\"]+)\"", t):
        ctx.emit("endpoint", m.start(), {"method": m.group(1).upper(), "path": m.group(2), "framework": "ASP.NET minimal API"}, m.end(), "cs.minimal-api")
    for m in re.finditer(r"\[(?:ServiceContract|OperationContract)\b[^\]]*\]\s*(?:public\s+)?(?:interface\s+(\w+)|[\w<>\[\]]+\s+(\w+)\s*\()", t):
        ctx.emit("endpoint", m.start(), {"method": "SOAP", "path": m.group(1) or m.group(2), "framework": "WCF"}, m.end(), "cs.wcf")
    # outbound
    for m, args, end in _iter_calls(t, re.compile(r"\.(Get|Post|Put|Delete|Patch|Send)(?:Async|FromJsonAsync|AsJsonAsync|StringAsync|StreamAsync|ByteArrayAsync)\b")):
        first = _first_arg(args)
        if not first or first.startswith(("new HttpRequestMessage", "request", "req", "msg", "message")):
            continue
        url, meta = ctx.resolve(first)
        if url is None or not ("/" in url or "{}" in url):
            continue
        meth = m.group(1).upper()
        ctx.emit("http_client", m.start(), {"method": "ANY" if meth == "SEND" else meth, "url": url, "path": url, "client": "HttpClient",
                                            "unresolved": meta.get("unresolved")}, end, "cs.httpclient")
    for m in re.finditer(r"new\s+HttpRequestMessage\s*\(\s*HttpMethod\.(\w+)\s*,\s*([^)]+)\)", t):
        url, _ = ctx.resolve(m.group(2))
        ctx.emit("http_client", m.start(), {"method": m.group(1).upper(), "url": url, "path": url, "client": "HttpClient"}, m.end(), "cs.httprequest")
    for m in re.finditer(r"new\s+RestRequest\s*\(\s*([^,)]+)(?:\s*,\s*Method\.(\w+))?", t):
        url, _ = ctx.resolve(m.group(1))
        ctx.emit("http_client", m.start(), {"method": (m.group(2) or "ANY").upper(), "url": url, "path": url, "client": "RestSharp"}, m.end(), "cs.restsharp")
    for m in re.finditer(r"\[(Get|Post|Put|Delete|Patch)\s*\(\s*\"([^\"]+)\"\s*\)\]", t):
        if "Refit" in t:
            ctx.emit("http_client", m.start(), {"method": m.group(1).upper(), "path": m.group(2), "client": "Refit"}, m.end(), "cs.refit")
    for m in re.finditer(r"BaseAddress\s*=\s*new\s+Uri\s*\(\s*([^)]+)\)|AddHttpClient(?:<[^>]+>)?\s*\(\s*\"([^\"]+)\"", t):
        if m.group(1):
            ctx.emit("client_base", m.start(), {"client": "HttpClient", "base_url": ctx.resolve(m.group(1))[0]}, m.end(), "cs.base-address")
        else:
            ctx.emit("client_base", m.start(), {"client": "HttpClient", "name": m.group(2)}, m.end(), "cs.named-client")
    # messaging
    for m in re.finditer(r"class\s+(\w+)\s*:\s*[^{]*\bIConsumer<\s*(\w+)\s*>", t):
        ctx.emit("message_consumer", m.start(), {"broker": "masstransit", "channel": m.group(2), "handler": m.group(1)}, m.end(), "cs.masstransit-consumer")
    for m in re.finditer(r"\.(Publish|Send)\s*(?:<\s*(\w+)\s*>)?\s*\(\s*(?:new\s+(\w+))?", t):
        if "MassTransit" in t or "NServiceBus" in t or "IBus" in t or "IPublishEndpoint" in t:
            ev = m.group(2) or m.group(3)
            if ev:
                ctx.emit("message_producer", m.start(), {"broker": "masstransit/nservicebus", "channel": ev}, m.end(), "cs.bus-publish")
    for m in re.finditer(r"class\s+(\w+)\s*:\s*[^{]*\bIHandleMessages<\s*(\w+)\s*>", t):
        ctx.emit("message_consumer", m.start(), {"broker": "nservicebus", "channel": m.group(2), "handler": m.group(1)}, m.end(), "cs.nsb-handler")
    for m in re.finditer(r"Create(Sender|Receiver|Processor)\s*\(\s*([^,)]+)", t):
        v, _ = ctx.resolve(m.group(2))
        ctx.emit("message_producer" if m.group(1) == "Sender" else "message_consumer", m.start(), {"broker": "azure-service-bus", "channel": v}, m.end(), "cs.servicebus")
    for m in re.finditer(r"\[(ServiceBusTrigger|QueueTrigger|EventHubTrigger|TimerTrigger|HttpTrigger|BlobTrigger|KafkaTrigger)\s*\(([^)]*)\)", t):
        kind = m.group(1)
        lit = _lits(m.group(2))
        if kind == "TimerTrigger":
            ctx.emit("job", m.start(), {"schedule": lit[0] if lit else None, "scheduler": "Azure Functions timer", "name": _cs_function_name(t, m.start())}, m.end(), "cs.timer-trigger")
        elif kind == "HttpTrigger":
            route = re.search(r"Route\s*=\s*\"([^\"]*)\"", m.group(2))
            meths = re.findall(r"\"(get|post|put|delete|patch)\"", m.group(2), re.I)
            ctx.emit("endpoint", m.start(), {"method": (meths[0] if meths else "ANY").upper(), "path": route.group(1) if route else _cs_function_name(t, m.start()),
                                             "framework": "Azure Functions"}, m.end(), "cs.http-trigger")
        else:
            ctx.emit("message_consumer", m.start(), {"broker": kind.replace("Trigger", "").lower(), "channel": lit[0] if lit else None}, m.end(), "cs.trigger")
    for m in re.finditer(r"RecurringJob\.AddOrUpdate(?:<\s*(\w+)\s*>)?\s*\(\s*(\"[^\"]*\")?[^;]*?(Cron\.\w+\([^)]*\)|\"[^\"]*\")\s*\)", t):
        ctx.emit("job", m.start(), {"name": (m.group(2) or "").strip("\"") or m.group(1), "schedule": m.group(3), "scheduler": "Hangfire"}, m.end(), "cs.hangfire")
    for m in re.finditer(r"WithCronSchedule\s*\(\s*\"([^\"]+)\"", t):
        ctx.emit("job", m.start(), {"schedule": m.group(1), "scheduler": "Quartz.NET"}, m.end(), "cs.quartz")
    # data
    for m in re.finditer(r"DbSet<\s*(\w+)\s*>\s+(\w+)", t):
        ctx.emit("data_entity", m.start(), {"name": m.group(1), "table": m.group(2), "orm": "Entity Framework"}, m.end(), "cs.dbset")
    for m in re.finditer(r"\[Table\s*\(\s*\"([^\"]+)\"[^)]*\)\]\s*(?:public\s+)?(?:partial\s+)?class\s+(\w+)", t):
        ctx.emit("data_entity", m.start(), {"name": m.group(2), "table": m.group(1), "orm": "Entity Framework",
                                            "fields": _cs_props(t, m.end())}, m.end(), "cs.table")
    for m in re.finditer(r"\"((?:SELECT|INSERT|UPDATE|DELETE|MERGE|EXEC)\b[^\"]{8,})\"", t, re.I):
        _emit_sql(ctx, m.group(1), m.start(), m.end(), "cs.sql")
        pm = re.match(r"(?i)exec(?:ute)?\s+([\w.\[\]]+)", m.group(1))
        if pm:
            ctx.emit("stored_procedure", m.start(), {"name": pm.group(1).strip("[]"), "action": "call"}, m.end(), "cs.proc")
    for m in re.finditer(r"CommandType\.StoredProcedure", t):
        pm = re.search(r"\"([\w.\[\]]+)\"", t[max(0, m.start() - 300): m.start()])
        if pm:
            ctx.emit("stored_procedure", m.start(), {"name": pm.group(1).strip("[]"), "action": "call"}, m.end(), "cs.proc-type")
    # security / rules
    for m in re.finditer(r"\[Authorize(?:\s*\(([^)]*)\))?\]", t):
        args = m.group(1) or ""
        roles = re.search(r"Roles\s*=\s*\"([^\"]*)\"", args)
        pol = re.search(r"Policy\s*=\s*\"([^\"]*)\"", args)
        ctx.emit("security", m.start(), {"kind": "role-check" if roles else ("policy" if pol else "authenticated"),
                                         "value": (roles or pol).group(1) if (roles or pol) else "authenticated", "scope": "attribute"}, m.end(), "cs.authorize")
    for m in re.finditer(r"\[AllowAnonymous\]", t):
        ctx.emit("security", m.start(), {"kind": "public", "value": "anonymous", "scope": "attribute"}, m.end(), "cs.anonymous")
    for m in re.finditer(r"\[(Required|StringLength|MaxLength|MinLength|Range|RegularExpression|EmailAddress|Phone|Compare|CreditCard)\b(\s*\(([^)]*)\))?\]", t):
        after = t[m.end(): m.end() + 200]
        pm = re.search(r"public\s+[\w<>\[\]?]+\s+(\w+)\s*\{", after)
        msg = re.search(r"ErrorMessage\s*=\s*\"([^\"]*)\"", m.group(3) or "")
        ctx.emit("validation", m.start(), {"constraint": m.group(1), "params": (m.group(3) or "")[:160], "target": pm.group(1) if pm else None,
                                           "message": msg.group(1) if msg else None}, m.end(), "cs.data-annotation")
    for m in re.finditer(r"RuleFor\s*\(\s*\w+\s*=>\s*\w+\.(\w+)\s*\)([^;]{0,400});", t):
        msgs = re.findall(r"WithMessage\s*\(\s*\"([^\"]*)\"", m.group(2))
        ctx.emit("validation", m.start(), {"constraint": "FluentValidation", "target": m.group(1), "params": re.sub(r"\s+", " ", m.group(2))[:200],
                                           "message": "; ".join(msgs)[:240]}, m.end(), "cs.fluent-validation")
    for m in re.finditer(r"throw\s+new\s+(\w*(?:Exception|Error))\s*\(\s*(\$?\"(?:[^\"\\]|\\.)*\")", t):
        lit = " ".join(_lits(m.group(2)))
        if len(lit) >= 6:
            ctx.emit("business_exception", m.start(), {"exception": m.group(1), "message": lit[:240]}, m.end(), "cs.throw")
    for m in re.finditer(r"\benum\s+(\w*(?:Status|State|Stage|Phase|Type|Category|Mode|Level|Priority|Kind|Reason))\s*(?::\s*\w+)?\s*\{([^}]*)\}", t):
        vals = [re.match(r"\s*(?:\[[^\]]*\]\s*)*(\w+)", v).group(1) for v in m.group(2).split(",") if re.match(r"\s*(?:\[[^\]]*\]\s*)*(\w+)", v)]
        ctx.emit("status_enum", m.start(), {"name": m.group(1), "values": vals[:60]}, m.end(), "cs.enum")
    for m in re.finditer(r"\.(Status|State|Stage)\s*=\s*(\w+)\.(\w+)\s*;", t):
        ctx.emit("status_transition", m.start(), {"target": m.group(1).lower(), "enum": m.group(2), "value": m.group(3)}, m.end(), "cs.status-set")
    if "SmtpClient" in t or "SendGrid" in t or "MailMessage" in t:
        m = re.search(r"SmtpClient|SendGrid|MailMessage", t)
        ctx.emit("notification", m.start(), {"channel": "email", "mechanism": m.group(0)}, m.end(), "cs.mail")
    for m in re.finditer(r"Configuration\s*\[\s*\"([^\"]+)\"\s*\]|GetValue<[^>]+>\s*\(\s*\"([^\"]+)\"|GetSection\s*\(\s*\"([^\"]+)\"", t):
        key = next(g for g in m.groups() if g)
        ctx.emit("config_key", m.start(), {"key": key.replace(":", "."), "usage": "read", "file_kind": "code"}, m.end(), "cs.config-read")


def _cs_function_name(t, off):
    seg = t[max(0, off - 600): off]
    m = None
    for m in re.finditer(r"\[Function(?:Name)?\s*\(\s*\"([^\"]+)\"", seg):
        pass
    return m.group(1) if m else None


def _cs_props(t, start):
    body_start = t.find("{", start)
    if body_start == -1:
        return []
    body = t[body_start: _balanced(t, body_start, "{", "}")]
    out = []
    for m in re.finditer(r"((?:\s*\[[^\]]*\])*)\s*public\s+(?:virtual\s+)?([\w<>\[\]?, .]+)\s+(\w+)\s*\{\s*get;", body):
        f = {"name": m.group(3), "type": m.group(2).strip()}
        if "[Key]" in m.group(1):
            f["key"] = "PK"
        if "[Required]" in m.group(1):
            f["required"] = True
        if "[ForeignKey" in m.group(1):
            f["relation"] = "ForeignKey"
        gm = re.search(r"(?:ICollection|IList|List|IEnumerable)<\s*(\w+)\s*>", m.group(2))
        if gm:
            f["relation"] = "OneToMany"
            f["target"] = gm.group(1)
        out.append(f)
    return out[:80]


# --------------------------------------------------------------------------
# JavaScript / TypeScript (Node back ends and browser front ends)
# --------------------------------------------------------------------------

JS_ROUTE_RE = re.compile(r"\b(app|router|server|api|routes|route|r|\w+Router|\w+Routes|fastify|instance)\s*\.\s*(get|post|put|delete|patch|all|head|options)\s*\(\s*([`'\"])([^`'\"]*)\3")
JS_CLIENT_RE = re.compile(r"\b(axios|http|\$http|this\.http|this\.\$http|this\.httpClient|httpClient|client|api|apiClient|request|superagent|got|ky|instance|\$axios|this\.\$axios|this\.api|_http|this\._http|Restangular)\s*\.\s*(get|post|put|delete|patch|head|request)\b")


def rules_js(ctx):
    t = ctx.text
    rel = ctx.rel
    is_server = bool(re.search(r"require\(\s*['\"](express|koa|koa-router|@koa/router|fastify|restify|hapi|@hapi/hapi)['\"]\s*\)|from\s+['\"](express|koa|koa-router|@koa/router|fastify|restify|@hapi/hapi)['\"]|express\.Router\(|Router\(\)", t))
    # --- server routes ---------------------------------------------------
    if is_server:
        for m in JS_ROUTE_RE.finditer(t):
            recv = m.group(1)
            if recv in ("api",) and "express" not in t:
                continue
            ctx.emit("endpoint", m.start(), {"method": m.group(2).upper() if m.group(2) != "all" else "ANY", "path": m.group(4),
                                             "framework": "Express/Koa/Fastify", "handler": _js_handler_name(t, m.end())}, m.end(), "js.server-route")
        for m in re.finditer(r"\b(app|router|server)\s*\.\s*use\s*\(\s*['\"`]([^'\"`]+)['\"`]\s*,\s*(?:[\w.]+\s*,\s*)*([A-Za-z_$][\w$]*)\s*\)", t):
            var = m.group(3)
            mod = None
            im = re.search(r"(?:const|let|var)\s+" + re.escape(var) + r"\s*=\s*require\(\s*['\"]([^'\"]+)['\"]\s*\)", t) or \
                re.search(r"import\s+" + re.escape(var) + r"\s+from\s+['\"]([^'\"]+)['\"]", t) or \
                re.search(r"import\s*\{[^}]*\b" + re.escape(var) + r"\b[^}]*\}\s*from\s+['\"]([^'\"]+)['\"]", t)
            if im and im.group(1).startswith("."):
                mod = im.group(1)
            ctx.emit("route_mount", m.start(), {"prefix": m.group(2), "router": var, "module": mod, "framework": "Express"}, m.end(), "js.mount")
        for m in re.finditer(r"\.route\s*\(\s*\{([^}]*method\s*:[^}]*)\}", t):
            body = m.group(1)
            mm = re.search(r"method\s*:\s*['\"](\w+)['\"]", body)
            pm = re.search(r"(?:path|url)\s*:\s*['\"]([^'\"]+)['\"]", body)
            if pm:
                ctx.emit("endpoint", m.start(), {"method": (mm.group(1) if mm else "ANY").upper(), "path": pm.group(1), "framework": "Hapi/Fastify"}, m.end(), "js.route-object")
    # --- NestJS ------------------------------------------------------------
    if "@Controller" in t and "@nestjs" in t:
        cm = re.search(r"@Controller\s*\(\s*(?:\{[^}]*path\s*:\s*)?(?:['\"`]([^'\"`]*)['\"`])?", t)
        prefix = (cm.group(1) or "") if cm else ""
        for m in re.finditer(r"@(Get|Post|Put|Delete|Patch|All|Head|Options)\s*\(\s*(?:['\"`]([^'\"`]*)['\"`])?\s*\)", t):
            ctx.emit("endpoint", m.start(), {"method": m.group(1).upper() if m.group(1) != "All" else "ANY", "path": join_paths(prefix, m.group(2) or ""),
                                             "framework": "NestJS", "handler": _enclosing_name(t, m.end()), "prefix": prefix}, m.end(), "js.nest-route")
    if "@nestjs" in t:
        for m in re.finditer(r"@(EventPattern|MessagePattern)\s*\(\s*['\"`]([^'\"`]+)['\"`]", t):
            ctx.emit("message_consumer", m.start(), {"broker": "nest-microservice", "channel": m.group(2), "handler": _enclosing_name(t, m.end())}, m.end(), "js.nest-pattern")
        for m in re.finditer(r"@Cron\s*\(\s*([^)]+)\)", t):
            ctx.emit("job", m.start(), {"schedule": m.group(1).strip()[:80], "scheduler": "NestJS @Cron", "name": _enclosing_name(t, m.end())}, m.end(), "js.nest-cron")
        for m in re.finditer(r"@(Roles|Permissions|RequirePermissions|HasRoles)\s*\(([^)]*)\)", t):
            ctx.emit("security", m.start(), {"kind": "role-check", "value": ", ".join(_lits(m.group(2))) or m.group(2).strip(), "scope": "method"}, m.end(), "js.nest-roles")
        for m in re.finditer(r"@UseGuards\s*\(([^)]*)\)", t):
            ctx.emit("security", m.start(), {"kind": "guard", "value": m.group(1).strip()[:120], "scope": "method"}, m.end(), "js.nest-guard")
    # --- Next.js API routes & pages (file-system routing) -------------------
    is_next = "Next.js" in ctx.frameworks or "from 'next/" in t or 'from "next/' in t
    nm = re.search(r"(?:^|/)pages/(api/.+?)\.(js|ts)$", rel) if is_next else None
    if nm:
        route = "/" + re.sub(r"/index$", "", nm.group(1))
        ctx.emit("endpoint", 0, {"method": "ANY", "path": route, "framework": "Next.js API route"}, None, "js.next-api", allow_commented=True)
    am = re.search(r"(?:^|/)app/(.*?)/?route\.(js|ts)$", rel) if is_next else None
    if am:
        for m in re.finditer(r"export\s+(?:async\s+)?function\s+(GET|POST|PUT|DELETE|PATCH)\b", t):
            ctx.emit("endpoint", m.start(), {"method": m.group(1), "path": "/" + _strip_route_groups(am.group(1)), "framework": "Next.js route handler"}, m.end(), "js.next-route")
    pm = re.search(r"(?:^|/)pages/((?!api/|_app|_document|_error)[^.]+)\.(jsx|tsx|js|ts)$", rel) if is_next else None
    if pm and ("export default" in t):
        route = "/" + re.sub(r"(^|/)index$", "", pm.group(1))
        ctx.emit("ui_route", 0, {"path": route or "/", "component": _default_export(t), "framework": "Next.js pages"}, None, "js.next-page", allow_commented=True)
    ap = re.search(r"(?:^|/)app/(.*?)/?page\.(jsx|tsx|js|ts)$", rel) if is_next else None
    if ap:
        ctx.emit("ui_route", 0, {"path": "/" + _strip_route_groups(ap.group(1)), "component": _default_export(t), "framework": "Next.js app router"}, None, "js.next-app-page", allow_commented=True)
    # --- SPA routes ---------------------------------------------------------
    if "<Route" in t:
        for m in re.finditer(r"<Route\b([^>]*?)/?>", t, re.S):
            attrs = m.group(1)
            p = re.search(r"\bpath\s*=\s*(?:\{\s*)?['\"`]([^'\"`]+)['\"`]", attrs)
            c = re.search(r"\b(?:element|component|render)\s*=\s*\{\s*<?\s*([A-Z]\w*)", attrs)
            if p:
                ctx.emit("ui_route", m.start(), {"path": p.group(1), "component": c.group(1) if c else None, "framework": "React Router"}, m.end(), "js.react-route")
    if re.search(r"Routes\s*=|RouterModule\.(forRoot|forChild)|provideRouter|createBrowserRouter|createRouter|new\s+VueRouter|createHashRouter|routes\s*:\s*\[|const\s+routes", t):
        fw = "Angular Router" if ("@angular/router" in t or "RouterModule" in t) else ("Vue Router" if ("vue-router" in t or "VueRouter" in t) else "React Router (object)")
        for m in re.finditer(r"\{\s*path\s*:\s*['\"`]([^'\"`]*)['\"`]", t):
            blk_end = _balanced(t, m.start(), "{", "}")
            blk = t[m.start(): blk_end]
            head = blk[: blk.find("children")] if "children" in blk else blk
            comp = re.search(r"\b(?:component|element|loadComponent)\s*:\s*(?:<\s*)?(?:\(\)\s*=>\s*import\(\s*['\"]([^'\"]+)['\"]\)[^,}]*|([A-Z]\w*))", head)
            lazy = re.search(r"loadChildren\s*:\s*(?:\(\)\s*=>\s*import\(\s*['\"]([^'\"]+)['\"]|['\"]([^'\"]+)['\"])", head)
            guard = re.search(r"canActivate\w*\s*:\s*\[([^\]]*)\]", head)
            roles = re.search(r"(?:roles|permissions|authorities)\s*:\s*\[([^\]]*)\]", head)
            title = re.search(r"\b(?:title|name|breadcrumb)\s*:\s*['\"`]([^'\"`]+)['\"`]", head)
            redirect = re.search(r"redirectTo\s*:\s*['\"`]([^'\"`]*)['\"`]", head)
            ctx.emit("ui_route", m.start(), {
                "path": m.group(1), "component": (comp.group(2) or comp.group(1)) if comp else None,
                "lazy_module": (lazy.group(1) or lazy.group(2)) if lazy else None, "framework": fw,
                "guard": guard.group(1).strip() if guard else None, "roles": _lits(roles.group(1)) if roles else None,
                "title": title.group(1) if title else None, "redirect": redirect.group(1) if redirect else None,
            }, m.end(), "js.route-config")
    if "$routeProvider" in t or "$stateProvider" in t:
        for m in re.finditer(r"\.when\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*\{([^}]*)\}", t):
            body = m.group(2)
            ctrl = re.search(r"controller\s*:\s*['\"]?([\w$.]+)", body)
            tpl = re.search(r"templateUrl\s*:\s*['\"]([^'\"]+)['\"]", body)
            ctx.emit("ui_route", m.start(), {"path": m.group(1), "component": ctrl.group(1) if ctrl else None, "template": tpl.group(1) if tpl else None,
                                             "framework": "AngularJS ngRoute"}, m.end(), "js.ngroute")
        for m in re.finditer(r"\.state\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*\{", t):
            end = _balanced(t, m.end() - 1, "{", "}")
            body = t[m.end(): end]
            url = re.search(r"\burl\s*:\s*['\"]([^'\"]+)['\"]", body)
            ctrl = re.search(r"controller\s*:\s*['\"]?([\w$.]+)", body)
            tpl = re.search(r"templateUrl\s*:\s*['\"]([^'\"]+)['\"]", body)
            ctx.emit("ui_route", m.start(), {"path": url.group(1) if url else None, "name": m.group(1), "component": ctrl.group(1) if ctrl else None,
                                             "template": tpl.group(1) if tpl else None, "framework": "AngularJS ui-router"}, end, "js.uirouter")
    # --- outbound HTTP --------------------------------------------------------
    for m, args, end in _iter_calls(t, JS_CLIENT_RE):
        recv, verb = m.group(1), m.group(2)
        if is_server and recv in ("app", "router", "server"):
            continue
        parts = _split_top(args)
        first = parts[0].strip() if parts else ""
        if verb == "request":
            um = re.search(r"url\s*:\s*([^,}]+)", args)
            mm = re.search(r"method\s*:\s*['\"](\w+)['\"]", args)
            if not um:
                continue
            first = um.group(1)
            verb = mm.group(1) if mm else "ANY"
        if not first or first.startswith(("{", "(")):
            continue
        url, meta = ctx.resolve(first)
        if url is None:
            continue
        if not ("/" in url or "{}" in url or "http" in url):
            continue
        ctx.emit("http_client", m.start(), {"method": verb.upper(), "url": url, "path": url, "client": recv.replace("this.", ""),
                                            "expr": first[:120], "unresolved": meta.get("unresolved")}, end, "js.http-client")
    for m, args, end in _iter_calls(t, re.compile(r"(?<![\w.])(fetch|\$fetch|useFetch|ofetch)\b")):
        first = _first_arg(args)
        url, meta = ctx.resolve(first)
        if url is None or not ("/" in url or "{}" in url):
            continue
        mm = re.search(r"method\s*:\s*['\"](\w+)['\"]", args)
        ctx.emit("http_client", m.start(), {"method": (mm.group(1) if mm else "GET").upper(), "url": url, "path": url, "client": m.group(1),
                                            "expr": first[:120], "unresolved": meta.get("unresolved")}, end, "js.fetch")
    for m, args, end in _iter_calls(t, re.compile(r"\$resource\b")):
        first = _first_arg(args)
        url, _ = ctx.resolve(first)
        if url:
            ctx.emit("http_client", m.start(), {"method": "ANY", "url": url, "path": url, "client": "$resource"}, end, "js.ngresource")
    for m in re.finditer(r"(?:axios\.create|create)\s*\(\s*\{[^}]*?\bbaseURL\s*:\s*([^,}\n]+)", t):
        url, _ = ctx.resolve(m.group(1))
        ctx.emit("client_base", m.start(), {"client": "axios", "base_url": url}, m.end(), "js.axios-base")
    for m in re.finditer(r"\b(apiUrl|apiBaseUrl|baseUrl|baseURL|API_URL|API_BASE_URL|BASE_URL|serviceUrl|endpoint)\s*[:=]\s*([`'\"][^`'\"]+[`'\"]|process\.env\.\w+|environment\.\w+)", t):
        url, _ = ctx.resolve(m.group(2))
        ctx.emit("client_base", m.start(), {"client": "config", "name": m.group(1), "base_url": url or m.group(2)}, m.end(), "js.base-url")
    # --- messaging ---------------------------------------------------------------
    if "kafkajs" in t or "producer.send" in t or "consumer.subscribe" in t:
        for m in re.finditer(r"\.send\s*\(\s*\{\s*topic\s*:\s*([^,}\n]+)", t):
            v, _ = ctx.resolve(m.group(1))
            ctx.emit("message_producer", m.start(), {"broker": "kafka", "channel": v}, m.end(), "js.kafkajs-send")
        for m in re.finditer(r"\.subscribe\s*\(\s*\{\s*topics?\s*:\s*(\[[^\]]*\]|[^,}\n]+)", t):
            raw = m.group(1)
            vals = _lits(raw) if raw.startswith("[") else [ctx.resolve(raw)[0]]
            for v in vals:
                ctx.emit("message_consumer", m.start(), {"broker": "kafka", "channel": v}, m.end(), "js.kafkajs-subscribe")
    if "amqplib" in t or "amqp-connection-manager" in t:
        for m in re.finditer(r"\.(sendToQueue|assertQueue)\s*\(\s*([^,)]+)", t):
            v, _ = ctx.resolve(m.group(2))
            if m.group(1) == "sendToQueue":
                ctx.emit("message_producer", m.start(), {"broker": "rabbitmq", "channel": v}, m.end(), "js.amqp-send")
        for m in re.finditer(r"\.publish\s*\(\s*([^,]+),\s*([^,]+),", t):
            ex, _ = ctx.resolve(m.group(1))
            rk, _ = ctx.resolve(m.group(2))
            ctx.emit("message_producer", m.start(), {"broker": "rabbitmq", "channel": "%s/%s" % (ex, rk)}, m.end(), "js.amqp-publish")
        for m in re.finditer(r"\.consume\s*\(\s*([^,)]+)", t):
            v, _ = ctx.resolve(m.group(1))
            ctx.emit("message_consumer", m.start(), {"broker": "rabbitmq", "channel": v}, m.end(), "js.amqp-consume")
    if "bullmq" in t or "bull" in t:
        for m in re.finditer(r"new\s+(Queue|Worker)\s*\(\s*([^,)]+)", t):
            v, _ = ctx.resolve(m.group(2))
            ctx.emit("message_producer" if m.group(1) == "Queue" else "message_consumer", m.start(), {"broker": "bullmq", "channel": v}, m.end(), "js.bullmq")
    if "@aws-sdk/client-sqs" in t or "SendMessageCommand" in t or "sqs.sendMessage" in t:
        for m in re.finditer(r"(SendMessageCommand|sendMessage|ReceiveMessageCommand|receiveMessage)\s*\(\s*\{([^}]*)\}", t):
            q = re.search(r"QueueUrl\s*:\s*([^,}\n]+)", m.group(2))
            v = ctx.resolve(q.group(1))[0] if q else None
            ctx.emit("message_producer" if "end" in m.group(1).lower() and "receive" not in m.group(1).lower() else "message_consumer", m.start(),
                     {"broker": "sqs", "channel": (v or "").rsplit("/", 1)[-1] or v}, m.end(), "js.sqs")
    if "@aws-sdk/client-sns" in t or "PublishCommand" in t:
        for m in re.finditer(r"TopicArn\s*:\s*([^,}\n]+)", t):
            v, _ = ctx.resolve(m.group(1))
            ctx.emit("message_producer", m.start(), {"broker": "sns", "channel": (v or "").rsplit(":", 1)[-1] or v}, m.end(), "js.sns")
    if "@google-cloud/pubsub" in t:
        for m in re.finditer(r"\.topic\s*\(\s*([^)]+)\)", t):
            ctx.emit("message_producer", m.start(), {"broker": "pubsub", "channel": ctx.resolve(m.group(1))[0]}, m.end(), "js.pubsub-topic")
        for m in re.finditer(r"\.subscription\s*\(\s*([^)]+)\)", t):
            ctx.emit("message_consumer", m.start(), {"broker": "pubsub", "channel": ctx.resolve(m.group(1))[0]}, m.end(), "js.pubsub-sub")
    if "socket.io" in t or "io.emit" in t or "socket.on" in t:
        for m in re.finditer(r"\b(?:socket|io|client)\s*\.\s*(emit|on)\s*\(\s*['\"]([\w:.\-]+)['\"]", t):
            if m.group(2) in ("connection", "connect", "disconnect", "error"):
                continue
            ctx.emit("message_producer" if m.group(1) == "emit" else "message_consumer", m.start(), {"broker": "websocket", "channel": m.group(2)}, m.end(), "js.socketio")
    # --- schedules -----------------------------------------------------------------
    for m in re.finditer(r"\b(?:cron|nodeCron|schedule)\s*\.\s*(?:schedule|scheduleJob)\s*\(\s*['\"`]([^'\"`]+)['\"`]", t):
        ctx.emit("job", m.start(), {"schedule": m.group(1), "scheduler": "node-cron/node-schedule"}, m.end(), "js.cron")
    for m in re.finditer(r"new\s+CronJob\s*\(\s*['\"`]([^'\"`]+)['\"`]", t):
        ctx.emit("job", m.start(), {"schedule": m.group(1), "scheduler": "cron"}, m.end(), "js.cronjob")
    for m in re.finditer(r"agenda\s*\.\s*(define|every)\s*\(\s*['\"`]([^'\"`]+)['\"`](?:\s*,\s*['\"`]([^'\"`]+)['\"`])?", t):
        ctx.emit("job", m.start(), {"name": m.group(2) if m.group(1) == "define" else m.group(3), "schedule": m.group(2) if m.group(1) == "every" else None,
                                    "scheduler": "Agenda"}, m.end(), "js.agenda")
    _js_data(ctx)
    _js_ui(ctx)
    _js_rules(ctx)
    _js_status(ctx)


def _strip_route_groups(p):
    p = re.sub(r"\([^)]*\)/?", "", p)
    return p.strip("/")


def _default_export(t):
    m = re.search(r"export\s+default\s+(?:function\s+|class\s+)?([A-Z]\w*)", t)
    return m.group(1) if m else None


def _js_handler_name(t, off):
    seg = t[off: off + 300]
    m = re.match(r"\s*,\s*(?:[\w.]+\s*,\s*)*([\w.]+)\s*\)", seg)
    if m:
        return m.group(1)
    return None


def _js_data(ctx):
    t = ctx.text
    if "@Entity" in t and "typeorm" in t:
        for m in re.finditer(r"@Entity\s*\(\s*(?:['\"]([^'\"]+)['\"]|\{[^}]*name\s*:\s*['\"]([^'\"]+)['\"][^}]*\})?\s*\)\s*(?:@\w+\([^)]*\)\s*)*export\s+class\s+(\w+)", t):
            body_start = t.find("{", m.end())
            body = t[body_start: _balanced(t, body_start, "{", "}")] if body_start != -1 else ""
            fields = []
            for fm in re.finditer(r"@(PrimaryGeneratedColumn|PrimaryColumn|Column|ManyToOne|OneToMany|OneToOne|ManyToMany|CreateDateColumn|UpdateDateColumn)\s*\(([^)]*(?:\([^)]*\)[^)]*)*)\)\s*(?:@\w+\([^)]*\)\s*)*(\w+)\s*[!?]?\s*:\s*([\w<>\[\] |]+)", body):
                f = {"name": fm.group(3), "type": fm.group(4).strip()}
                if fm.group(1).startswith("Primary"):
                    f["key"] = "PK"
                if fm.group(1) in ("ManyToOne", "OneToMany", "OneToOne", "ManyToMany"):
                    f["relation"] = fm.group(1)
                    tm = re.search(r"=>\s*(\w+)", fm.group(2))
                    f["target"] = tm.group(1) if tm else None
                fields.append(f)
            ctx.emit("data_entity", m.start(), {"name": m.group(3), "table": m.group(1) or m.group(2), "orm": "TypeORM", "fields": fields[:80]}, m.end(), "js.typeorm")
    for m in re.finditer(r"mongoose\.model\s*\(\s*['\"](\w+)['\"]\s*,\s*(\w+)", t):
        fields = []
        sm = re.search(re.escape(m.group(2)) + r"\s*=\s*new\s+(?:mongoose\.)?Schema\s*\(\s*\{", t)
        if sm:
            body = t[sm.end() - 1: _balanced(t, sm.end() - 1, "{", "}")]
            for fm in re.finditer(r"^\s{2,4}(\w+)\s*:\s*(\{[^}]*\}|\[[^\]]*\]|\w+)", body, re.M):
                f = {"name": fm.group(1), "type": re.sub(r"\s+", " ", fm.group(2))[:60]}
                rm = re.search(r"ref\s*:\s*['\"](\w+)['\"]", fm.group(2))
                if rm:
                    f["relation"] = "ref"
                    f["target"] = rm.group(1)
                if "required: true" in fm.group(2):
                    f["required"] = True
                fields.append(f)
        ctx.emit("data_entity", m.start(), {"name": m.group(1), "orm": "Mongoose", "fields": fields[:80]}, m.end(), "js.mongoose")
    for m in re.finditer(r"sequelize\.define\s*\(\s*['\"](\w+)['\"]|(\w+)\.init\s*\(\s*\{[^;]*?tableName\s*:\s*['\"](\w+)['\"]", t, re.S):
        ctx.emit("data_entity", m.start(), {"name": m.group(1) or m.group(2), "table": m.group(3), "orm": "Sequelize"}, m.start() + 40, "js.sequelize")
    if ctx.lang in ("javascript", "typescript"):
        for m in re.finditer(r"[`'\"]((?:SELECT|INSERT|UPDATE|DELETE)\s[^`'\"]{10,})[`'\"]", t, re.I):
            _emit_sql(ctx, m.group(1), m.start(), m.end(), "js.sql")
        for m in re.finditer(r"prisma\.(\w+)\.(findMany|findUnique|findFirst|create|createMany|update|updateMany|upsert|delete|deleteMany|count|aggregate)\b", t):
            op = "read" if m.group(2).startswith(("find", "count", "aggregate")) else ("delete" if "delete" in m.group(2) else ("insert" if "create" in m.group(2) else "update"))
            ctx.emit("data_access", m.start(), {"op": op, "table": m.group(1), "via": "prisma"}, m.end(), "js.prisma")


UI_INPUT_RE = re.compile(r"<(input|select|textarea|mat-select|mat-checkbox|mat-radio-group|p-dropdown|p-calendar|el-input|el-select|v-text-field|v-select|TextField|Select|Checkbox|DatePicker|Input|Form\.Item|FormControl|Autocomplete)\b([^>]*)>", re.I)
UI_BUTTON_RE = re.compile(r"<(button|Button|mat-button|a\s[^>]*class=\"[^\"]*btn|v-btn|el-button|p-button)\b([^>]*)>([\s\S]{0,160}?)</(?:button|Button|a|v-btn|el-button|p-button)>", re.I)
UI_LABEL_RE = re.compile(r"<(label|mat-label|th|legend|h[1-4]|dt|InputLabel|FormLabel)\b[^>]*>([^<{]{2,80})<", re.I)


def _js_ui(ctx):
    """Collect form fields, buttons, labels, headings and API calls per view file."""
    t = ctx.text
    if ctx.lang not in ("javascript", "typescript", "vue", "svelte", "html", "jsp", "jsf", "razor", "aspx", "erb", "template"):
        return
    if not re.search(r"<(input|select|textarea|button|form|label|table|h1|h2|mat-|v-|el-|[A-Z]\w+)", t):
        return
    fields, buttons, labels, headings = [], [], [], []
    for m in UI_INPUT_RE.finditer(t):
        attrs = m.group(2)
        name = re.search(r"\b(?:formControlName|name|ng-model|v-model|\[\(ngModel\)\]|th:field|asp-for|path|id|label|bind:value|\{\.\.\.register\()\s*=?\s*[\"'{(]*\s*['\"]?([\w.$\[\]*{}]+)", attrs)
        typ = re.search(r"\btype\s*=\s*[\"']([\w-]+)", attrs)
        req = bool(re.search(r"\brequired\b|\[required\]|Validators\.required|ng-required", attrs))
        ph = re.search(r"\bplaceholder\s*=\s*[\"']([^\"']{1,60})", attrs)
        lab = re.search(r"\blabel\s*=\s*[\"']([^\"']{1,60})", attrs)
        pattern = re.search(r"\b(?:pattern|ng-pattern|maxlength|minlength|max|min)\s*=\s*[\"']([^\"']{1,60})", attrs)
        f = {"element": m.group(1), "name": name.group(1) if name else None, "type": typ.group(1) if typ else None}
        if req:
            f["required"] = True
        if ph:
            f["placeholder"] = ph.group(1)
        if lab:
            f["label"] = lab.group(1)
        if pattern:
            f["constraint"] = pattern.group(0)[:80]
        if f["name"] or f.get("label") or f.get("placeholder"):
            fields.append(f)
    for m in UI_BUTTON_RE.finditer(t):
        txt = re.sub(r"<[^>]+>|\{\{[^}]*\}\}|\{[^}]*\}", " ", m.group(3))
        txt = re.sub(r"\s+", " ", txt).strip()
        act = re.search(r"\b(?:\(click\)|ng-click|@click|v-on:click|onClick|on:click|type)\s*=\s*[\"'{]+\s*([^\"'}]{1,80})", m.group(2))
        if txt or act:
            buttons.append({"text": txt[:60], "action": act.group(1).strip() if act else None})
    for m in UI_LABEL_RE.finditer(t):
        txt = re.sub(r"\s+", " ", m.group(2)).strip()
        if txt and not txt.startswith(("{{", "@", "$")):
            (headings if m.group(1).lower().startswith("h") else labels).append(txt[:80])
    i18n_keys = re.findall(r"(?:\|\s*translate|\bt\(\s*|\$t\(\s*|i18n\.t\(\s*|translate\.instant\(\s*|<FormattedMessage[^>]*id=)\s*['\"]([\w.\-]+)['\"]", t)
    forms = re.findall(r"<form\b[^>]*>", t, re.I)
    if fields or buttons or labels or headings:
        ctx.emit("ui_elements", 0, {
            "fields": fields[:60], "buttons": buttons[:40], "labels": list(dict.fromkeys(labels))[:60],
            "headings": list(dict.fromkeys(headings))[:20], "i18n_keys": list(dict.fromkeys(i18n_keys))[:80],
            "forms": len(forms), "component": _component_name(ctx),
        }, None, "ui.elements", allow_commented=True)
    for m in re.finditer(r"<form\b([^>]*)>", t, re.I):
        act = re.search(r"\b(?:action|th:action|asp-action|asp-controller|ng-submit|\(ngSubmit\)|@submit|onSubmit)\s*=\s*[\"'{]+\s*([^\"'}]+)", m.group(1))
        meth = re.search(r"\bmethod\s*=\s*[\"'](\w+)", m.group(1))
        if act:
            ctx.emit("form_submit", m.start(), {"action": act.group(1).strip()[:120], "method": (meth.group(1) if meth else "POST").upper()}, m.end(), "ui.form")


def _component_name(ctx):
    m = re.search(r"export\s+(?:default\s+)?(?:function|class|const)\s+([A-Z]\w*)", ctx.text)
    if m:
        return m.group(1)
    m = re.search(r"selector\s*:\s*['\"]([\w-]+)['\"]", ctx.text)
    if m:
        return m.group(1)
    return ctx.rel.rsplit("/", 1)[-1]


def _js_status(ctx):
    t = ctx.text
    if not re.search(r"\b(status|state|stage)\b", t):
        return
    for m in re.finditer(r"\b(\w+)\.(status|state|stage|phase)\s*=\s*(?:(\w+)\.([A-Z][A-Z0-9_]*)|['\"]([\w\-]+)['\"])(?!\s*[=])", t):
        ctx.emit("status_transition", m.start(), {"target": m.group(2), "owner": m.group(1), "enum": m.group(3), "value": m.group(4) or m.group(5)},
                 m.end(), "js.status-set")
    for m in re.finditer(r"\.(update|updateOne|updateMany|findByIdAndUpdate|set|save|create|insert)\w*\s*\(([^;]{0,300}?)\b(status|state|stage)\s*:\s*['\"]([\w\-]+)['\"]", t):
        ctx.emit("status_transition", m.start(), {"target": m.group(3), "value": m.group(4), "via": m.group(1)},
                 m.end(), "js.status-update")


def _js_rules(ctx):
    t = ctx.text
    for m in re.finditer(r"throw\s+new\s+(\w*Error|\w*Exception|HttpException|BadRequestException|ForbiddenException|NotFoundException|ConflictException|UnprocessableEntityException)\s*\(\s*([`'\"][^`'\"]{6,}[`'\"])", t):
        ctx.emit("business_exception", m.start(), {"exception": m.group(1), "message": _lits(m.group(2))[0][:240] if _lits(m.group(2)) else m.group(2)}, m.end(), "js.throw")
    for m in re.finditer(r"\.(required|min|max|matches|email|oneOf|length|positive|integer|test)\s*\(([^)]*['\"`][^)]*)\)", t):
        if "yup" in t or "zod" in t or "Joi" in t:
            ctx.emit("validation", m.start(), {"constraint": m.group(1), "params": m.group(2).strip()[:160], "message": (_lits(m.group(2)) or [None])[-1]}, m.end(), "js.schema-validation")
    for m in re.finditer(r"Validators\.(required|requiredTrue|email|min|max|minLength|maxLength|pattern)(\s*\(([^)]*)\))?", t):
        ctx.emit("validation", m.start(), {"constraint": m.group(1), "params": (m.group(3) or "").strip()[:120], "framework": "Angular forms"}, m.end(), "js.ng-validators")
    for m in re.finditer(r"(?:export\s+)?enum\s+(\w*(?:Status|State|Stage|Phase|Type|Category|Mode|Level|Priority|Kind|Reason))\s*\{([^}]*)\}", t):
        vals = [re.match(r"\s*['\"]?(\w+)", v).group(1) for v in m.group(2).split(",") if re.match(r"\s*['\"]?(\w+)", v)]
        ctx.emit("status_enum", m.start(), {"name": m.group(1), "values": vals[:60]}, m.end(), "js.enum")
    for m in re.finditer(r"(?:export\s+)?type\s+(\w*(?:Status|State|Stage|Phase))\s*=\s*((?:\s*\|?\s*['\"][\w\- ]+['\"])+)", t):
        ctx.emit("status_enum", m.start(), {"name": m.group(1), "values": _lits(m.group(2))[:60]}, m.end(), "js.union-type")
    for m in re.finditer(r"\b(isEnabled|isFeatureEnabled|variation|boolVariation|useFlag|useFeatureFlag|getFeatureFlag|isOn)\s*\(\s*['\"]([\w.\-]+)['\"]", t):
        ctx.emit("feature_flag", m.start(), {"name": m.group(2), "provider": "code"}, m.end(), "js.feature-flag")
    for m in re.finditer(r"process\.env\.([A-Z_][A-Z0-9_]*)|process\.env\[\s*['\"]([A-Z_][A-Z0-9_]*)['\"]\s*\]|import\.meta\.env\.(\w+)", t):
        ctx.emit("env_var", m.start(), {"name": m.group(1) or m.group(2) or m.group(3)}, m.end(), "js.env")
    if "nodemailer" in t or "sendMail" in t or "@sendgrid/mail" in t or "SESClient" in t:
        m = re.search(r"nodemailer|sendMail|@sendgrid/mail|SESClient", t)
        ctx.emit("notification", m.start(), {"channel": "email", "mechanism": m.group(0)}, m.end(), "js.mail")
    if "twilio" in t:
        m = re.search(r"twilio", t)
        ctx.emit("notification", m.start(), {"channel": "sms", "mechanism": "twilio"}, m.end(), "js.sms")
    for lib, rx in (("Excel", r"xlsx|exceljs|SheetJS"), ("PDF", r"pdfkit|jspdf|pdfmake|puppeteer\.pdf|\.pdf\("), ("CSV", r"json2csv|papaparse|csv-writer|fast-csv")):
        m = re.search(r"(?:require\(|from\s+)['\"](?:%s)" % rx, t)
        if m:
            ctx.emit("report_export", m.start(), {"format": lib, "library": m.group(0)[-30:]}, m.end(), "js.report")
    for m in re.finditer(r"\b(?:canActivate|canLoad|canMatch|beforeEnter|requireAuth|requireRole|hasRole|hasPermission|checkRole|authorize|isAuthorized)\s*\(\s*(?:\[\s*)?['\"]([\w:\-.]+)['\"]", t):
        ctx.emit("security", m.start(), {"kind": "role-check", "value": m.group(1), "scope": "code"}, m.end(), "js.role-check")
    if "localStorage" in t or "sessionStorage" in t:
        for m in re.finditer(r"(localStorage|sessionStorage)\.setItem\s*\(\s*['\"]([\w.\-]+)['\"]", t):
            ctx.emit("config_key", m.start(), {"key": m.group(2), "usage": m.group(1), "file_kind": "browser-storage"}, m.end(), "js.storage")


# --------------------------------------------------------------------------
# Python
# --------------------------------------------------------------------------


def rules_python(ctx):
    t = ctx.text
    rel = ctx.rel
    # Flask / FastAPI / Starlette routes
    prefix = ""
    pm = re.search(r"APIRouter\s*\([^)]*prefix\s*=\s*['\"]([^'\"]+)['\"]", t) or re.search(r"Blueprint\s*\([^)]*url_prefix\s*=\s*['\"]([^'\"]+)['\"]", t)
    if pm:
        prefix = pm.group(1)
    for m in re.finditer(r"@(\w+)\.route\s*\(\s*['\"]([^'\"]*)['\"]([^)]*)\)", t):
        methods = re.findall(r"['\"](GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)['\"]", m.group(3), re.I) or ["GET"]
        for meth in methods:
            ctx.emit("endpoint", m.start(), {"method": meth.upper(), "path": join_paths(prefix, m.group(2)), "framework": "Flask",
                                             "handler": _py_func(t, m.end())}, m.end(), "py.flask-route")
    if "fastapi" in t.lower() or "APIRouter" in t or re.search(r"@\w+\.(get|post|put|delete|patch)\(", t):
        for m in re.finditer(r"@(\w+)\.(get|post|put|delete|patch|head|options|api_route)\s*\(\s*['\"]([^'\"]*)['\"]", t):
            if m.group(1) in ("pytest", "mock", "patch", "click"):
                continue
            ctx.emit("endpoint", m.start(), {"method": m.group(2).upper() if m.group(2) != "api_route" else "ANY", "path": join_paths(prefix, m.group(3)),
                                             "framework": "FastAPI/Flask", "handler": _py_func(t, m.end())}, m.end(), "py.fastapi-route")
    for m in re.finditer(r"include_router\s*\(\s*([\w.]+)\s*,[^)]*prefix\s*=\s*['\"]([^'\"]+)['\"]", t):
        ctx.emit("route_mount", m.start(), {"prefix": m.group(2), "router": m.group(1), "framework": "FastAPI"}, m.end(), "py.include-router")
    for m in re.finditer(r"register_blueprint\s*\(\s*([\w.]+)[^)]*url_prefix\s*=\s*['\"]([^'\"]+)['\"]", t):
        ctx.emit("route_mount", m.start(), {"prefix": m.group(2), "router": m.group(1), "framework": "Flask"}, m.end(), "py.blueprint")
    # Django
    if rel.endswith("urls.py") or "urlpatterns" in t:
        for m in re.finditer(r"\b(path|re_path|url)\s*\(\s*r?['\"]([^'\"]*)['\"]\s*,\s*([^,)]+(?:\([^)]*\))?)", t):
            target = m.group(3).strip()
            if target.startswith("include"):
                im = re.search(r"include\(\s*['\"]([\w.]+)['\"]", target)
                ctx.emit("route_mount", m.start(), {"prefix": m.group(2), "module": None, "router": im.group(1) if im else target[:80], "framework": "Django"}, m.end(), "py.django-include")
            else:
                ctx.emit("endpoint", m.start(), {"method": "ANY", "path": m.group(2), "handler": target[:100], "framework": "Django"}, m.end(), "py.django-url")
        for m in re.finditer(r"router\.register\s*\(\s*r?['\"]([^'\"]+)['\"]\s*,\s*(\w+)", t):
            ctx.emit("endpoint", m.start(), {"method": "CRUD", "path": m.group(1), "handler": m.group(2), "framework": "Django REST framework router"}, m.end(), "py.drf-router")
    for m in re.finditer(r"@action\s*\(([^)]*)\)", t):
        meths = re.findall(r"['\"](get|post|put|delete|patch)['\"]", m.group(1), re.I) or ["GET"]
        up = re.search(r"url_path\s*=\s*['\"]([^'\"]+)['\"]", m.group(1))
        ctx.emit("endpoint", m.start(), {"method": meths[0].upper(), "path": up.group(1) if up else _py_func(t, m.end()), "framework": "DRF @action",
                                         "handler": _py_func(t, m.end())}, m.end(), "py.drf-action")
    # outbound
    for m, args, end in _iter_calls(t, re.compile(r"\b(requests|httpx|session|self\.session|self\._session|client|self\.client|s|http)\s*\.\s*(get|post|put|delete|patch|head|request)\b")):
        parts = _split_top(args)
        if not parts:
            continue
        verb = m.group(2)
        first = parts[0].strip()
        if verb == "request" and len(parts) > 1:
            verb = (_lits(parts[0]) or ["ANY"])[0]
            first = parts[1].strip()
        if first.startswith(("url=",)):
            first = first[4:]
        url, meta = ctx.resolve(first)
        if url is None or not ("/" in url or "{}" in url):
            continue
        ctx.emit("http_client", m.start(), {"method": verb.upper(), "url": url, "path": url, "client": m.group(1).replace("self.", ""),
                                            "unresolved": meta.get("unresolved")}, end, "py.http-client")
    for m in re.finditer(r"zeep\.Client\s*\(\s*([^)]+)\)|Client\s*\(\s*(?:wsdl\s*=\s*)?['\"]([^'\"]+\?wsdl|[^'\"]+\.wsdl)['\"]", t, re.I):
        ctx.emit("http_client", m.start(), {"method": "SOAP", "url": (m.group(2) or ctx.resolve(m.group(1) or "")[0]), "client": "zeep"}, m.end(), "py.soap")
    # messaging
    if "kafka" in t.lower():
        for m in re.finditer(r"\.(produce|send)\s*\(\s*(?:topic\s*=\s*)?([^,)]+)", t):
            v, _ = ctx.resolve(m.group(2))
            if v and "{}" not in v:
                ctx.emit("message_producer", m.start(), {"broker": "kafka", "channel": v}, m.end(), "py.kafka-produce")
        for m in re.finditer(r"\.subscribe\s*\(\s*\[([^\]]+)\]|KafkaConsumer\s*\(\s*([^,)]+)", t):
            raw = m.group(1) or m.group(2)
            for v in (_lits(raw) or [ctx.resolve(raw)[0]]):
                ctx.emit("message_consumer", m.start(), {"broker": "kafka", "channel": v}, m.end(), "py.kafka-consume")
    if "pika" in t:
        for m in re.finditer(r"basic_publish\s*\(([^)]*)\)", t):
            rk = re.search(r"routing_key\s*=\s*([^,)]+)", m.group(1))
            ex = re.search(r"exchange\s*=\s*([^,)]+)", m.group(1))
            ch = "%s/%s" % (ctx.resolve(ex.group(1))[0] if ex else "", ctx.resolve(rk.group(1))[0] if rk else "?")
            ctx.emit("message_producer", m.start(), {"broker": "rabbitmq", "channel": ch.strip("/")}, m.end(), "py.pika-publish")
        for m in re.finditer(r"basic_consume\s*\(([^)]*)\)", t):
            q = re.search(r"queue\s*=\s*([^,)]+)", m.group(1))
            ctx.emit("message_consumer", m.start(), {"broker": "rabbitmq", "channel": ctx.resolve(q.group(1))[0] if q else None}, m.end(), "py.pika-consume")
    # AWS SDK, Lambda handlers and Airflow DAGs (cloud and data-pipeline rule family)
    from .rules_cloud import python_cloud
    python_cloud(ctx)
    # tasks & schedules
    uses_airflow = bool(re.search(r"\bfrom\s+airflow\b|\bimport\s+airflow\b", t))
    for m in re.finditer(r"@(?:\w+\.)?(task|shared_task)\b(\s*\([^)]*\))?\s*\n\s*def\s+(\w+)", t):
        if uses_airflow and m.group(0).startswith("@task"):
            continue  # Airflow TaskFlow task, handled by the DAG rules
        ctx.emit("async_task", m.start(), {"name": m.group(3), "framework": "Celery"}, m.end(), "py.celery-task")
    for m in re.finditer(r"['\"]([\w.\-]+)['\"]\s*:\s*\{\s*['\"]task['\"]\s*:\s*['\"]([\w.]+)['\"]\s*,\s*['\"]schedule['\"]\s*:\s*([^,}]+)", t):
        ctx.emit("job", m.start(), {"name": m.group(1), "handler": m.group(2), "schedule": m.group(3).strip(), "scheduler": "Celery beat"}, m.end(), "py.celery-beat")
    for m in re.finditer(r"(?:add_job|scheduled_job)\s*\(\s*([^,]+)\s*,\s*['\"](cron|interval|date)['\"]([^)]*)\)", t):
        ctx.emit("job", m.start(), {"name": m.group(1).strip()[:60], "schedule": "%s %s" % (m.group(2), m.group(3).strip()[:80]), "scheduler": "APScheduler"}, m.end(), "py.apscheduler")
    # data
    for m in re.finditer(r"class\s+(\w+)\s*\(\s*(?:models\.Model|[\w.]*Base|db\.Model|SQLModel|Document|DeclarativeBase)[^)]*\)\s*:", t):
        body_end = re.search(r"\n(?=\S)", t[m.end():])
        body = t[m.end(): m.end() + (body_end.start() if body_end else 8000)]
        tbl = re.search(r"__tablename__\s*=\s*['\"](\w+)['\"]|db_table\s*=\s*['\"](\w+)['\"]|__collection__\s*=\s*['\"](\w+)['\"]", body)
        fields = []
        for fm in re.finditer(r"^\s{4}(\w+)\s*(?::\s*[\w\[\], .|]+)?\s*=\s*(?:models|db|sa|mapped_column|Column|fields)?\.?(\w+)\s*\(([^\n]*)", body, re.M):
            ftype = fm.group(2)
            if ftype in ("Meta",):
                continue
            f = {"name": fm.group(1), "type": ftype}
            if ftype in ("ForeignKey", "OneToOneField", "ManyToManyField", "relationship", "ReferenceField"):
                f["relation"] = ftype
                tg = re.match(r"\s*['\"]?([\w.]+)", fm.group(3))
                f["target"] = tg.group(1).split(".")[-1] if tg else None
            elif "ForeignKey(" in fm.group(3):
                f["relation"] = "ForeignKey"
                tg = re.search(r"ForeignKey\(\s*['\"]([\w.]+)", fm.group(3))
                f["target"] = tg.group(1).split(".")[0] if tg else None
            if "primary_key=True" in fm.group(3):
                f["key"] = "PK"
            ch = re.search(r"choices\s*=\s*(\w+)", fm.group(3))
            if ch:
                f["choices"] = ch.group(1)
            fields.append(f)
        ctx.emit("data_entity", m.start(), {"name": m.group(1), "table": next((g for g in tbl.groups() if g), None) if tbl else None,
                                            "orm": "Django ORM" if "models.Model" in m.group(0) else "SQLAlchemy/ODM", "fields": fields[:80]}, m.end(), "py.model")
    for m in re.finditer(r"['\"]{1,3}\s*((?:SELECT|INSERT|UPDATE|DELETE)\s[^'\"]{10,})['\"]{1,3}", t, re.I):
        _emit_sql(ctx, m.group(1), m.start(), m.end(), "py.sql")
    if "op.create_table" in t or "op.add_column" in t:
        for m, args, end in _iter_calls(t, re.compile(r"\bop\.(create_table|add_column)\b")):
            parts = _split_top(args)
            if not parts:
                continue
            table = (_lits(parts[0]) or [None])[0]
            cols = []
            for cm in re.finditer(r"(?:sa\.)?Column\(\s*['\"](\w+)['\"]\s*,\s*(?:sa\.)?(\w+)(?:\([^)]*\))?([^)]*)", args):
                c = {"name": cm.group(1), "type": cm.group(2)}
                if "primary_key=True" in cm.group(3):
                    c["key"] = "PK"
                if "nullable=False" in cm.group(3):
                    c["required"] = True
                fk = re.search(r"ForeignKey\(\s*['\"]([\w.]+)", cm.group(3))
                if fk:
                    c.update({"relation": "FK", "target": fk.group(1).split(".")[0]})
                cols.append(c)
            if table:
                ctx.emit("data_table", m.start(), {"table": table, "columns": cols, "source": "alembic"}, end, "py.alembic")
    for m in re.finditer(r"\b([A-Z]\w+)\.objects\.(filter|exclude|get|update|create|get_or_create|update_or_create)\(([^)]*)\)", t):
        kw = re.findall(r"(\w+?)(?:__\w+)?\s*=\s*([^,]+)", m.group(3))
        if not kw:
            continue
        op = "update" if m.group(2) in ("update",) else ("insert" if m.group(2) in ("create", "get_or_create") else "read")
        data = {"op": op, "entity": m.group(1), "via": "django-orm", "columns": sorted({k for k, _ in kw})}
        if op == "read":
            data["where"] = data.pop("columns")
        else:
            sv = {k: _lit(v) for k, v in kw if _lit(v) is not None}
            if sv:
                data["set_values"] = sv
        ctx.emit("data_access", m.start(), data, m.end(), "py.django-orm")
    for m in re.finditer(r"\.objects\.(filter|get|create|update|delete|all|exclude|bulk_create|get_or_create|update_or_create)\b", t):
        pass  # model-level reads/writes are summarised by agents (too noisy for facts)
    # security / rules
    for m in re.finditer(r"@(permission_required|login_required|user_passes_test|staff_member_required|roles_required|roles_accepted|requires_permission)\b(\s*\(([^)]*)\))?", t):
        ctx.emit("security", m.start(), {"kind": m.group(1), "value": ", ".join(_lits(m.group(3) or "")) or m.group(1), "scope": "view", "handler": _py_func(t, m.end())}, m.end(), "py.decorator-security")
    for m in re.finditer(r"permission_classes\s*=\s*\[([^\]]*)\]", t):
        ctx.emit("security", m.start(), {"kind": "permission-classes", "value": m.group(1).strip()[:120], "scope": "view"}, m.end(), "py.drf-permissions")
    for m in re.finditer(r"raise\s+(\w*(?:Error|Exception|ValidationError|Invalid\w*|Denied))\s*\(\s*(f?['\"][^'\"]{6,}['\"])", t):
        ctx.emit("business_exception", m.start(), {"exception": m.group(1), "message": _lits(m.group(2).lstrip("f"))[0][:240] if _lits(m.group(2).lstrip("f")) else m.group(2)}, m.end(), "py.raise")
    for m in re.finditer(r"class\s+(\w*(?:Status|State|Stage|Phase|Type|Category|Choices))\s*\(\s*(?:str\s*,\s*)?(?:Enum|IntEnum|StrEnum|models\.TextChoices|models\.IntegerChoices|TextChoices)\s*\)\s*:([\s\S]{0,1500}?)(?=\n\S|\Z)", t):
        vals = re.findall(r"^\s{4}([A-Z][A-Z0-9_]*)\s*=", m.group(2), re.M)
        if vals:
            ctx.emit("status_enum", m.start(), {"name": m.group(1), "values": vals[:60]}, m.end(), "py.enum")
    for m in re.finditer(r"(?m)^([A-Z][A-Z0-9_]*(?:LIMIT|MAX|MIN|THRESHOLD|RATE|FEE|DAYS|HOURS|PERCENT|TAX|DISCOUNT|PENALTY|AMOUNT|GRACE|EXPIRY|TTL|RETRIES|ATTEMPTS|QUOTA|SLA)[A-Z0-9_]*)\s*=\s*([^\n#]{1,60})", t):
        ctx.emit("business_constant", m.start(), {"name": m.group(1), "value": m.group(2).strip()}, m.end(), "py.business-constant")
    for m in re.finditer(r"\b(\w+)\.(status|state|stage|phase)\s*=\s*([\w.]+\.[A-Z_]+|['\"][\w\-]+['\"])", t):
        ctx.emit("status_transition", m.start(), {"target": m.group(2), "owner": m.group(1), "value": m.group(3).strip("'\"").split(".")[-1],
                                                  "method": _py_func(t, m.start())}, m.end(), "py.status-set")
    for m in re.finditer(r"os\.environ(?:\.get)?\s*[\[(]\s*['\"]([A-Z_][A-Z0-9_]*)['\"]|os\.getenv\s*\(\s*['\"]([A-Z_][A-Z0-9_]*)['\"]|env\(\s*['\"]([A-Z_][A-Z0-9_]*)['\"]", t):
        ctx.emit("env_var", m.start(), {"name": m.group(1) or m.group(2) or m.group(3)}, m.end(), "py.env")
    if "send_mail" in t or "EmailMessage" in t or "smtplib" in t:
        m = re.search(r"send_mail|EmailMessage|smtplib", t)
        ctx.emit("notification", m.start(), {"channel": "email", "mechanism": m.group(0)}, m.end(), "py.mail")
    for lib, rx in (("Excel", r"openpyxl|xlsxwriter|xlwt"), ("PDF", r"reportlab|weasyprint|fpdf|pdfkit|xhtml2pdf"), ("CSV", r"csv\.writer|csv\.DictWriter|to_csv\(")):
        m = re.search(rx, t)
        if m:
            ctx.emit("report_export", m.start(), {"format": lib, "library": m.group(0)}, m.end(), "py.report")
    if "paramiko" in t or "pysftp" in t or "ftplib" in t:
        m = re.search(r"paramiko|pysftp|ftplib", t)
        ctx.emit("file_transfer", m.start(), {"protocol": "sftp" if m.group(0) != "ftplib" else "ftp"}, m.end(), "py.sftp")


def _py_func(t, off):
    m = re.search(r"(?:async\s+)?def\s+(\w+)", t[off: off + 400])
    return m.group(1) if m else None


# --------------------------------------------------------------------------
# Go
# --------------------------------------------------------------------------


def rules_go(ctx):
    t = ctx.text
    for m in re.finditer(r"\b(\w+)\s*\.\s*(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS|Any|Get|Post|Put|Delete|Patch|Head|Options|HandleFunc|Handle|Method)\s*\(\s*\"([^\"]+)\"", t):
        recv, verb, path = m.group(1), m.group(2), m.group(3)
        if recv in ("http",) and verb in ("Get", "Post", "Head"):
            continue  # client calls http.Get(url)
        if recv in ("client", "c", "resty", "req", "request", "r2") and verb in ("Get", "Post", "Put", "Delete", "Patch"):
            if path.startswith(("http", "/")) and recv in ("client", "resty", "req", "request"):
                ctx.emit("http_client", m.start(), {"method": verb.upper(), "url": path, "path": path, "client": "resty/http"}, m.end(), "go.client-call")
            continue
        meth = verb.upper() if verb.upper() in HTTP_METHODS else "ANY"
        if verb in ("HandleFunc", "Handle"):
            after = t[m.end(): m.end() + 200]
            mm = re.search(r"\.Methods\s*\(\s*\"(\w+)\"", after)
            meth = mm.group(1) if mm else "ANY"
            pm = re.match(r"(?:GET|POST|PUT|DELETE|PATCH)\s+(/\S*)", path)
            if pm:
                meth, path = path.split(" ", 1)[0], pm.group(1)
        if not path.startswith("/"):
            continue
        ctx.emit("endpoint", m.start(), {"method": meth, "path": path, "framework": "Go (gin/echo/chi/mux/net-http)", "handler": _go_handler(t, m.end())}, m.end(), "go.route")
    for m in re.finditer(r"\b(\w+)\s*:?=\s*\w+\.Group\s*\(\s*\"([^\"]+)\"", t):
        ctx.emit("route_mount", m.start(), {"prefix": m.group(2), "router": m.group(1), "framework": "Go router group"}, m.end(), "go.group")
    for m in re.finditer(r"http\.(Get|Post|Head|PostForm)\s*\(\s*([^,)]+)", t):
        url, meta = ctx.resolve(m.group(2))
        ctx.emit("http_client", m.start(), {"method": m.group(1).upper().replace("POSTFORM", "POST"), "url": url, "path": url, "client": "net/http"}, m.end(), "go.http-client")
    for m in re.finditer(r"http\.NewRequest(?:WithContext)?\s*\(\s*(?:\w+\s*,\s*)?(?:\"(\w+)\"|http\.Method(\w+))\s*,\s*([^,]+),", t):
        url, meta = ctx.resolve(m.group(3))
        ctx.emit("http_client", m.start(), {"method": (m.group(1) or m.group(2) or "ANY").upper(), "url": url, "path": url, "client": "net/http"}, m.end(), "go.new-request")
    for m in re.finditer(r"SetBaseURL\s*\(\s*([^)]+)\)|SetHostURL\s*\(\s*([^)]+)\)", t):
        ctx.emit("client_base", m.start(), {"client": "resty", "base_url": ctx.resolve(m.group(1) or m.group(2))[0]}, m.end(), "go.resty-base")
    for m in re.finditer(r"kafka\.(?:NewWriter|Writer)\s*\(?\s*(?:kafka\.WriterConfig)?\s*\{[^}]*Topic\s*:\s*([^,}\n]+)", t):
        ctx.emit("message_producer", m.start(), {"broker": "kafka", "channel": ctx.resolve(m.group(1))[0]}, m.end(), "go.kafka-writer")
    for m in re.finditer(r"kafka\.NewReader\s*\(\s*kafka\.ReaderConfig\s*\{[^}]*Topic\s*:\s*([^,}\n]+)", t):
        ctx.emit("message_consumer", m.start(), {"broker": "kafka", "channel": ctx.resolve(m.group(1))[0]}, m.end(), "go.kafka-reader")
    for m in re.finditer(r"\.(Publish|Subscribe|QueueSubscribe)\s*\(\s*\"([\w.\->*]+)\"", t):
        if "nats" in t:
            ctx.emit("message_producer" if m.group(1) == "Publish" else "message_consumer", m.start(), {"broker": "nats", "channel": m.group(2)}, m.end(), "go.nats")
    for m in re.finditer(r"type\s+(\w+)\s+struct\s*\{([^}]*gorm:[^}]*)\}", t):
        fields = [{"name": fm.group(1), "type": fm.group(2)} for fm in re.finditer(r"^\s*(\w+)\s+([\w.*\[\]]+)", m.group(2), re.M)]
        tbl = re.search(r"func\s*\(\s*\w*\s*\*?" + m.group(1) + r"\s*\)\s*TableName\s*\(\s*\)\s*string\s*\{\s*return\s+\"(\w+)\"", t)
        ctx.emit("data_entity", m.start(), {"name": m.group(1), "table": tbl.group(1) if tbl else None, "orm": "GORM", "fields": fields[:80]}, m.end(), "go.gorm")
    for m in re.finditer(r"[`\"]((?:SELECT|INSERT|UPDATE|DELETE)\s[^`\"]{10,})[`\"]", t, re.I):
        _emit_sql(ctx, m.group(1), m.start(), m.end(), "go.sql")
    for m in re.finditer(r"os\.Getenv\s*\(\s*\"(\w+)\"|viper\.Get\w*\s*\(\s*\"([\w.]+)\"", t):
        if m.group(1):
            ctx.emit("env_var", m.start(), {"name": m.group(1)}, m.end(), "go.env")
        else:
            ctx.emit("config_key", m.start(), {"key": m.group(2), "usage": "viper", "file_kind": "code"}, m.end(), "go.viper")
    for m in re.finditer(r"(?:errors\.New|fmt\.Errorf)\s*\(\s*\"([^\"]{8,})\"", t):
        ctx.emit("business_exception", m.start(), {"exception": "error", "message": m.group(1)[:240]}, m.end(), "go.error")
    for m in re.finditer(r"\.AddFunc\s*\(\s*\"([^\"]+)\"", t):
        ctx.emit("job", m.start(), {"schedule": m.group(1), "scheduler": "robfig/cron"}, m.end(), "go.cron")


def _go_handler(t, off):
    m = re.match(r"\s*,\s*([\w.]+)", t[off: off + 200])
    return m.group(1) if m else None


# --------------------------------------------------------------------------
# Ruby / PHP
# --------------------------------------------------------------------------


def rules_ruby(ctx):
    t = ctx.text
    if ctx.rel.endswith("routes.rb"):
        for m in re.finditer(r"^\s*(get|post|put|patch|delete|match)\s+['\"]([^'\"]+)['\"](?:\s*,\s*to:\s*['\"]([^'\"]+)['\"])?", t, re.M):
            ctx.emit("endpoint", m.start(), {"method": m.group(1).upper(), "path": m.group(2), "handler": m.group(3), "framework": "Rails"}, m.end(), "rb.route")
        for m in re.finditer(r"^\s*resources?\s+:(\w+)", t, re.M):
            ctx.emit("endpoint", m.start(), {"method": "CRUD", "path": "/" + m.group(1), "handler": m.group(1) + "#*", "framework": "Rails resources"}, m.end(), "rb.resources")
    for m in re.finditer(r"class\s+(\w+)\s*<\s*(?:ApplicationRecord|ActiveRecord::Base)", t):
        rels = [{"name": rm.group(2), "relation": rm.group(1), "target": rm.group(2)} for rm in re.finditer(r"^\s*(belongs_to|has_many|has_one|has_and_belongs_to_many)\s+:(\w+)", t, re.M)]
        ctx.emit("data_entity", m.start(), {"name": m.group(1), "orm": "ActiveRecord", "fields": rels}, m.end(), "rb.model")
    for m in re.finditer(r"create_table\s+[:\"'](\w+)", t):
        ctx.emit("data_table", m.start(), {"table": m.group(1)}, m.end(), "rb.create-table")
    for m in re.finditer(r"validates?\s+:(\w+)\s*,\s*([^\n]+)", t):
        ctx.emit("validation", m.start(), {"target": m.group(1), "constraint": m.group(2).strip()[:160]}, m.end(), "rb.validates")
    for m in re.finditer(r"(Faraday|HTTParty|RestClient|Net::HTTP)\.?\s*(get|post|put|delete|patch|new)\s*\(?\s*([^,)\n]+)", t):
        url, _ = ctx.resolve(m.group(3))
        if url and ("/" in url or "{}" in url):
            ctx.emit("http_client", m.start(), {"method": m.group(2).upper() if m.group(2) != "new" else "ANY", "url": url, "path": url, "client": m.group(1)}, m.end(), "rb.http")
    for m in re.finditer(r"class\s+(\w+)\s*(?:<\s*ApplicationJob|\n\s*include\s+Sidekiq::(?:Worker|Job))", t):
        ctx.emit("async_task", m.start(), {"name": m.group(1), "framework": "ActiveJob/Sidekiq"}, m.end(), "rb.job")


def rules_php(ctx):
    t = ctx.text
    for m in re.finditer(r"Route::(get|post|put|patch|delete|any|match|resource|apiResource)\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*([^)]{0,160})", t):
        ctx.emit("endpoint", m.start(), {"method": m.group(1).upper() if m.group(1) not in ("resource", "apiResource") else "CRUD", "path": m.group(2),
                                         "handler": m.group(3).strip()[:100], "framework": "Laravel"}, m.end(), "php.laravel-route")
    for m in re.finditer(r"#\[Route\s*\(\s*['\"]([^'\"]+)['\"]([^\]]*)\]|@Route\s*\(\s*\"([^\"]+)\"([^)]*)\)", t):
        meths = re.findall(r"['\"](GET|POST|PUT|DELETE|PATCH)['\"]", (m.group(2) or m.group(4) or ""))
        ctx.emit("endpoint", m.start(), {"method": meths[0] if meths else "ANY", "path": m.group(1) or m.group(3), "framework": "Symfony"}, m.end(), "php.symfony-route")
    for m in re.finditer(r"->(get|post|put|delete|patch|request)\s*\(\s*(['\"][^'\"]+['\"])", t):
        if "Guzzle" in t or "Http::" in t or "$client" in t:
            url, _ = ctx.resolve(m.group(2))
            if url and ("/" in url):
                ctx.emit("http_client", m.start(), {"method": m.group(1).upper(), "url": url, "path": url, "client": "Guzzle/Http"}, m.end(), "php.http")
    for m in re.finditer(r"class\s+(\w+)\s+extends\s+(?:Model|Eloquent)", t):
        tbl = re.search(r"\$table\s*=\s*['\"](\w+)['\"]", t)
        ctx.emit("data_entity", m.start(), {"name": m.group(1), "table": tbl.group(1) if tbl else None, "orm": "Eloquent"}, m.end(), "php.eloquent")
    for m in re.finditer(r"Schema::create\s*\(\s*['\"](\w+)['\"]", t):
        ctx.emit("data_table", m.start(), {"table": m.group(1)}, m.end(), "php.schema")
    for m in re.finditer(r"->(cron|daily|hourly|weekly|monthly|everyMinute|everyFiveMinutes|dailyAt)\s*\(([^)]*)\)", t):
        ctx.emit("job", m.start(), {"schedule": "%s(%s)" % (m.group(1), m.group(2)), "scheduler": "Laravel scheduler"}, m.end(), "php.schedule")


# --------------------------------------------------------------------------
# SQL
# --------------------------------------------------------------------------


def rules_sql(ctx):
    t = ctx.text
    for m in re.finditer(r"(?i)create\s+(?:or\s+replace\s+)?(?:global\s+temporary\s+|temporary\s+|temp\s+)?table\s+(?:if\s+not\s+exists\s+)?([\w.\"\[\]`]+)\s*\(", t):
        start = m.end() - 1
        end = _balanced(t, start)
        body = t[start + 1: end - 1]
        cols, refs = [], []
        for part in _split_top(body):
            p = part.strip()
            if not p:
                continue
            fk = re.search(r"(?i)foreign\s+key\s*\(([^)]*)\)\s*references\s+([\w.\"\[\]`]+)", p)
            if fk:
                refs.append({"columns": fk.group(1).strip(), "table": fk.group(2).strip("\"[]`")})
                continue
            if re.match(r"(?i)(constraint|primary\s+key|unique|index|key|check)\b", p):
                pk = re.search(r"(?i)primary\s+key\s*\(([^)]*)\)", p)
                if pk:
                    for c in cols:
                        if c["name"].lower() in [x.strip().strip("\"[]`").lower() for x in pk.group(1).split(",")]:
                            c["key"] = "PK"
                continue
            cm = re.match(r"([\w\"\[\]`]+)\s+([\w]+(?:\s*\([^)]*\))?)(.*)", p, re.S)
            if cm:
                c = {"name": cm.group(1).strip("\"[]`"), "type": cm.group(2)}
                rest = cm.group(3)
                if re.search(r"(?i)primary\s+key", rest):
                    c["key"] = "PK"
                if re.search(r"(?i)not\s+null", rest):
                    c["required"] = True
                rf = re.search(r"(?i)references\s+([\w.\"\[\]`]+)", rest)
                if rf:
                    c["relation"] = "FK"
                    c["target"] = rf.group(1).strip("\"[]`")
                    refs.append({"columns": c["name"], "table": c["target"]})
                ck = re.search(r"(?i)check\s*\((.*)\)", rest)
                if ck:
                    c["check"] = ck.group(1)[:120]
                df = re.search(r"(?i)default\s+('[^']*'|-?\d+(?:\.\d+)?|\w+)", rest)
                if df:
                    c["default"] = df.group(1).strip("'")
                cols.append(c)
        ctx.emit("data_table", m.start(), {"table": m.group(1).strip("\"[]`"), "columns": cols[:120], "references": refs[:60]}, end, "sql.create-table")
    for m in re.finditer(r"(?i)alter\s+table\s+([\w.\"\[\]`]+)\s+add\s+(?:constraint\s+\w+\s+)?foreign\s+key\s*\(([^)]*)\)\s*references\s+([\w.\"\[\]`]+)", t):
        ctx.emit("data_table", m.start(), {"table": m.group(1).strip("\"[]`"), "references": [{"columns": m.group(2), "table": m.group(3).strip("\"[]`")}]}, m.end(), "sql.alter-fk")
    for m in re.finditer(r"(?i)alter\s+table\s+([\w.\"\[\]`]+)\s+add\s+(?:column\s+)?(?:if\s+not\s+exists\s+)?(?!constraint|foreign|primary|unique|index|check)([\w\"`]+)\s+(\w+(?:\s*\([^)]*\))?)([^;,]*)", t):
        c = {"name": m.group(2).strip("\"`"), "type": m.group(3)}
        if re.search(r"(?i)not\s+null", m.group(4)):
            c["required"] = True
        rf = re.search(r"(?i)references\s+([\w.\"\[\]`]+)", m.group(4))
        if rf:
            c.update({"relation": "FK", "target": rf.group(1).strip("\"[]`")})
        ctx.emit("data_table", m.start(), {"table": m.group(1).strip("\"[]`"), "columns": [c], "source": "migration"}, m.end(), "sql.add-column")
    for m in re.finditer(r"(?i)create\s+(?:or\s+replace\s+|or\s+alter\s+)?(procedure|function|trigger|view|package(?:\s+body)?|materialized\s+view)\s+([\w.\"\[\]`]+)", t):
        ctx.emit("stored_procedure", m.start(), {"name": m.group(2).strip("\"[]`"), "kind": m.group(1).lower(), "action": "define"}, m.end(), "sql.routine")
    for m in re.finditer(r"(?i)create\s+(?:unique\s+)?index\s+(\w+)\s+on\s+([\w.\"\[\]`]+)", t):
        ctx.emit("config_key", m.start(), {"key": "index." + m.group(1), "value": m.group(2), "file_kind": "ddl"}, m.end(), "sql.index")
    for m in re.finditer(r"(?i)\binsert\s+into\s+([\w.\"\[\]`]+)\s*(?:\([^)]*\))?\s*values", t):
        ctx.emit("data_access", m.start(), {"op": "seed", "table": m.group(1).strip("\"[]`"), "via": "sql-script"}, m.end(), "sql.seed")


# --------------------------------------------------------------------------
# Markup / XML
# --------------------------------------------------------------------------


def rules_markup(ctx):
    t = ctx.text
    _js_ui(ctx)
    # AngularJS / server templates calling APIs or linking screens
    for m in re.finditer(r"\b(?:href|th:href|ui-sref|routerLink|\[routerLink\]|to|asp-page|asp-action|ng-href)\s*=\s*[\"']([^\"'#][^\"']{0,120})[\"']", t):
        val = m.group(1)
        if val.startswith(("http", "mailto:", "javascript:", "tel:")) or val.endswith((".css", ".js", ".png", ".svg", ".ico")):
            continue
        ctx.emit("ui_route", m.start(), {"path": None, "link": val, "kind": "navigation-link"}, m.end(), "ui.link")


def rules_xml(ctx):
    t = ctx.text
    rel = ctx.rel
    if "databaseChangeLog" in t:
        for m in re.finditer(r"<createTable\b[^>]*tableName=\"(\w+)\"[^>]*>([\s\S]*?)</createTable>", t):
            cols = []
            for cm in re.finditer(r"<column\b[^>]*name=\"(\w+)\"[^>]*type=\"([^\"]+)\"[^>]*?(/>|>([\s\S]*?)</column>)", m.group(2)):
                c = {"name": cm.group(1), "type": cm.group(2)}
                inner = cm.group(4) or ""
                if "primaryKey=\"true\"" in inner:
                    c["key"] = "PK"
                if "nullable=\"false\"" in inner:
                    c["required"] = True
                rf = re.search(r"references=\"(\w+)", inner) or re.search(r"referencedTableName=\"(\w+)\"", inner)
                if rf:
                    c["relation"] = "FK"
                    c["target"] = rf.group(1)
                cols.append(c)
            ctx.emit("data_table", m.start(), {"table": m.group(1), "columns": cols, "source": "liquibase"}, m.end(), "xml.liquibase")
        for m in re.finditer(r"<addForeignKeyConstraint\b[^>]*baseTableName=\"(\w+)\"[^>]*referencedTableName=\"(\w+)\"", t):
            ctx.emit("data_table", m.start(), {"table": m.group(1), "references": [{"table": m.group(2)}], "source": "liquibase"}, m.end(), "xml.liquibase-fk")
    if "<hibernate-mapping" in t:
        for m in re.finditer(r"<class\b[^>]*name=\"([\w.]+)\"[^>]*table=\"(\w+)\"", t):
            ctx.emit("data_entity", m.start(), {"name": m.group(1).split(".")[-1], "table": m.group(2), "orm": "Hibernate XML"}, m.end(), "xml.hbm")
    if "<mapper" in t and "namespace" in t:
        for m in re.finditer(r"<(select|insert|update|delete)\b[^>]*id=\"(\w+)\"[^>]*>([\s\S]*?)</\1>", t):
            _emit_sql(ctx, re.sub(r"<[^>]+>", " ", m.group(3)), m.start(), m.end(), "xml.mybatis")
    if rel.endswith("AndroidManifest.xml"):
        for m in re.finditer(r"<activity\b[^>]*android:name=\"([\w.$]+)\"", t):
            ctx.emit("ui_route", m.start(), {"path": None, "component": m.group(1).split(".")[-1], "framework": "Android activity"}, m.end(), "xml.android")
    if rel.endswith("web.xml"):
        for m in re.finditer(r"<servlet-mapping>\s*<servlet-name>([^<]+)</servlet-name>\s*<url-pattern>([^<]+)</url-pattern>", t):
            ctx.emit("endpoint", m.start(), {"method": "ANY", "path": m.group(2), "handler": m.group(1), "framework": "Servlet (web.xml)"}, m.end(), "xml.servlet")
        for m in re.finditer(r"<security-constraint>([\s\S]*?)</security-constraint>", t):
            roles = re.findall(r"<role-name>([^<]+)</role-name>", m.group(1))
            urls = re.findall(r"<url-pattern>([^<]+)</url-pattern>", m.group(1))
            ctx.emit("security", m.start(), {"kind": "route-rule", "value": ", ".join(roles), "paths": urls, "scope": "web.xml"}, m.end(), "xml.security-constraint")
    if "struts" in rel.lower() or "<struts" in t:
        for m in re.finditer(r"<action\b[^>]*(?:path|name)=\"([^\"]+)\"[^>]*(?:type|class)=\"([\w.]+)\"", t):
            ctx.emit("endpoint", m.start(), {"method": "ANY", "path": m.group(1), "handler": m.group(2).split(".")[-1], "framework": "Struts"}, m.end(), "xml.struts")
    if "<bpmn" in t or rel.endswith(".bpmn"):
        for m in re.finditer(r"<(?:bpmn2?:)?process\b[^>]*id=\"([^\"]+)\"(?:[^>]*name=\"([^\"]+)\")?", t):
            tasks = re.findall(r"<(?:bpmn2?:)?(?:userTask|serviceTask|task|scriptTask|businessRuleTask|sendTask|receiveTask)\b[^>]*name=\"([^\"]+)\"", t)
            ctx.emit("workflow_def", m.start(), {"kind": "BPMN process", "name": m.group(2) or m.group(1), "tasks": tasks[:60]}, m.end(), "xml.bpmn")
    if "<beans" in t and ("<task:scheduled" in t or "<int-" in t or "jms:listener" in t):
        for m in re.finditer(r"<task:scheduled\b[^>]*ref=\"(\w+)\"[^>]*method=\"(\w+)\"[^>]*cron=\"([^\"]+)\"", t):
            ctx.emit("job", m.start(), {"name": "%s.%s" % (m.group(1), m.group(2)), "schedule": m.group(3), "scheduler": "Spring XML task"}, m.end(), "xml.task")
        for m in re.finditer(r"<jms:listener\b[^>]*destination=\"([^\"]+)\"[^>]*ref=\"(\w+)\"", t):
            ctx.emit("message_consumer", m.start(), {"broker": "jms", "channel": m.group(1), "handler": m.group(2)}, m.end(), "xml.jms")
    if rel.endswith(".wsdl") or "<wsdl:definitions" in t or "<definitions" in t and "wsdl" in t:
        for m in re.finditer(r"<(?:wsdl:)?operation\b[^>]*name=\"(\w+)\"", t):
            ctx.emit("contract_op", m.start(), {"kind": "wsdl", "method": "SOAP", "name": m.group(1)}, m.end(), "xml.wsdl-op")
        for m in re.finditer(r"<(?:soap|soap12):address\b[^>]*location=\"([^\"]+)\"", t):
            ctx.emit("external_url", m.start(), {"url": m.group(1), "host": _host_of(m.group(1)), "context": "wsdl service address"}, m.end(), "xml.wsdl-address")
    if rel.endswith(".jrxml"):
        m = re.search(r"<jasperReport\b[^>]*name=\"([^\"]+)\"", t)
        if m:
            q = re.search(r"<queryString[^>]*>\s*<!\[CDATA\[([\s\S]*?)\]\]>", t)
            ctx.emit("report_export", m.start(), {"format": "Jasper report", "library": "JasperReports", "name": m.group(1)}, m.end(), "xml.jrxml")
            if q:
                _emit_sql(ctx, q.group(1), q.start(), q.end(), "xml.jrxml-sql")
    if rel.endswith(".rdl"):
        m = re.search(r"<Report\b", t)
        if m:
            ctx.emit("report_export", m.start(), {"format": "SSRS report", "library": "SSRS", "name": rel.rsplit("/", 1)[-1]}, m.end(), "xml.rdl")
    for m in re.finditer(r"<add\s+key=\"([^\"]+)\"\s+value=\"([^\"]*)\"", t):
        ctx.emit("config_key", m.start(), {"key": m.group(1), "value": m.group(2), "file_kind": "xml-appsettings"}, m.end(), "xml.appsettings")
    for m in re.finditer(r"<add\s+name=\"([^\"]+)\"\s+connectionString=\"([^\"]*)\"", t):
        db = re.search(r"(?i)(?:Initial Catalog|Database)=([^;]+)", m.group(2))
        host = re.search(r"(?i)(?:Data Source|Server)=([^;]+)", m.group(2))
        ctx.emit("db_connection", m.start(), {"kind": "connection-string", "key": m.group(1), "database": db.group(1) if db else None,
                                              "host": host.group(1) if host else None}, m.end(), "xml.connection-string")


# --------------------------------------------------------------------------
# Configuration (yaml / properties / json / env)
# --------------------------------------------------------------------------

INTERESTING_KEY_RE = re.compile(
    r"(?i)(url|uri|host|endpoint|base-?path|topic|queue|exchange|routing|destination|binding|subject|channel|cron|schedule|"
    r"feature|flag|toggle|enabled|datasource|jdbc|database|schema|bucket|container|sftp|ftp|smtp|mail|realm|issuer|tenant|"
    r"client-?id|audience|scope|limit|threshold|max|min|rate|days|timeout|retry|retries|ttl|expiry|currency|country|locale|"
    r"region|application\.name|service|api)"
)


def rules_config(ctx):
    from .configmap import flatten_config_file
    t = ctx.text
    rel = ctx.rel
    flat = flatten_config_file(rel, t) if ctx.lang in ("yaml", "properties", "json", "dotenv") else {}
    if ctx.lang == "json" and not re.search(r"(?i)(appsettings|config|settings|ocelot|environment|\.env|launch|values)", rel):
        flat = {k: v for k, v in flat.items() if re.search(r"https?://|jdbc:", str(v))}
    lines = t.split("\n")

    def line_off(key, value):
        last = key.split(".")[-1].split("[")[0]
        for i, ln in enumerate(lines):
            if last and last in ln and (not value or str(value)[:20] in ln or value == "<redacted>"):
                return sum(len(x) + 1 for x in lines[:i])
        for i, ln in enumerate(lines):
            if last and last in ln:
                return sum(len(x) + 1 for x in lines[:i])
        return 0

    for k, v in list(flat.items())[:4000]:
        sv = str(v)
        off = None
        if re.search(r"^[a-z][\w+.\-]*://", sv) or sv.startswith("jdbc:"):
            off = line_off(k, v)
            if sv.startswith("jdbc:") or re.match(r"^(mongodb|postgres|postgresql|mysql|redis|sqlserver|oracle|amqp|amqps)(\+\w+)?://", sv):
                jm = re.match(r"^jdbc:(\w+):(?:thin:@)?(?://)?([^/;:?]+)?(?::\d+)?[/:;]?(?:databaseName=)?([\w\-]+)?", sv)
                um = re.match(r"^(\w+)(?:\+\w+)?://(?:[^@/]+@)?([^/:?]+)(?::\d+)?/?([\w\-]+)?", sv)
                mm = jm or um
                ctx.emit("db_connection", off, {"kind": mm.group(1) if mm else "db", "host": mm.group(2) if mm else None,
                                                "database": mm.group(3) if mm else None, "key": k}, None, "cfg.db")
            else:
                ctx.emit("external_url", off, {"url": sv, "host": _host_of(sv), "key": k}, None, "cfg.url")
        if (off is None and re.search(r"(?i)(host|hostname|server|endpoint)$", k) and re.match(r"^[a-z0-9][a-z0-9\-]*(\.[a-z0-9\-]+)+$", sv, re.I)
                and not re.match(r"^\d+(\.\d+)*$", sv) and sv.lower() not in ("localhost", "127.0.0.1", "0.0.0.0")):
            off = line_off(k, v)
            ctx.emit("external_url", off, {"url": sv, "host": sv, "key": k, "context": "host name in configuration"}, None, "cfg.host")
        if INTERESTING_KEY_RE.search(k):
            if off is None:
                off = line_off(k, v)
            ctx.emit("config_key", off, {"key": k, "value": sv[:200], "file_kind": ctx.lang}, None, "cfg.key")
        if (re.search(r"(?i)(cron|schedule)$", k) and re.match(r"^[\d*/?,\-LW# A-Z]{9,}$|^(rate|cron)\(", sv)
                and not (k == "spec.schedule" and re.search(r"(?m)^kind:\s*CronJob", ctx.text))):  # k8s CronJob handled by deploy rule
            ctx.emit("job", off if off is not None else line_off(k, v), {"name": k, "schedule": sv, "scheduler": "config"}, None, "cfg.cron")
        if re.search(r"(?i)spring\.cloud\.stream\.bindings\.([\w\-]+)\.destination$", k):
            b = re.search(r"bindings\.([\w\-]+)\.destination", k).group(1)
            cat = "message_consumer" if re.search(r"(?i)(-in-\d+|input|in$|consumer)", b) else "message_producer"
            ctx.emit(cat, off if off is not None else line_off(k, v), {"broker": "spring-cloud-stream", "channel": sv, "binding": b}, None, "cfg.stream-binding")
        if re.search(r"(?i)\.(feature|features|flags|toggles?)\.", "." + k + ".") or re.search(r"(?i)(feature|flag|toggle)[\w\-]*\.?enabled$", k):
            ctx.emit("feature_flag", off if off is not None else line_off(k, v), {"name": k, "value": sv, "provider": "config"}, None, "cfg.flag")
    # Spring Cloud Gateway / Zuul routes
    for k, v in flat.items():
        m = re.match(r"(.*routes\[\d+\])\.uri$", k)
        if m:
            base = m.group(1)
            preds = [flat[x] for x in flat if x.startswith(base + ".predicates") and "Path=" in str(flat[x])]
            for p in preds:
                for path in str(p).split("=", 1)[1].split(","):
                    ctx.emit("gateway_route", line_off(k, v), {"path": path.strip(), "target": v, "framework": "Spring Cloud Gateway",
                                                              "id": flat.get(base + ".id")}, None, "cfg.scg-route")
        m = re.match(r"zuul\.routes\.([\w\-]+)\.path$", k)
        if m:
            tgt = flat.get("zuul.routes.%s.serviceId" % m.group(1)) or flat.get("zuul.routes.%s.url" % m.group(1)) or m.group(1)
            ctx.emit("gateway_route", line_off(k, v), {"path": v, "target": tgt, "framework": "Zuul"}, None, "cfg.zuul-route")
    if rel.lower().endswith(".json") and "Routes" in t and "DownstreamPathTemplate" in t:
        for m in re.finditer(r"\"UpstreamPathTemplate\"\s*:\s*\"([^\"]+)\"", t):
            blk = t[max(0, m.start() - 800): m.end() + 800]
            dp = re.search(r"\"DownstreamPathTemplate\"\s*:\s*\"([^\"]+)\"", blk)
            host = re.search(r"\"Host\"\s*:\s*\"([^\"]+)\"", blk)
            ctx.emit("gateway_route", m.start(), {"path": m.group(1), "target": "%s%s" % (host.group(1) if host else "", dp.group(1) if dp else ""),
                                                  "framework": "Ocelot"}, m.end(), "cfg.ocelot")
    # Kubernetes / compose / serverless deployables
    if ctx.lang == "yaml":
        for doc in re.split(r"(?m)^---\s*$", t):
            km = re.search(r"(?m)^kind:\s*(\w+)", doc)
            if not km:
                continue
            nm = re.search(r"(?ms)^metadata:\s*\n(?:[ \t]+.*\n)*?[ \t]+name:\s*['\"]?([\w\-.]+)", doc)
            off = t.find(doc[:60]) if doc.strip() else 0
            kind = km.group(1)
            if kind in ("Deployment", "StatefulSet", "DaemonSet", "CronJob", "Job", "Service", "Ingress", "ConfigMap", "Route"):
                data = {"kind": "k8s-" + kind, "name": nm.group(1) if nm else None}
                im = re.search(r"image:\s*['\"]?([^\s'\"]+)", doc)
                if im:
                    data["image"] = im.group(1)
                sm = re.search(r"(?m)^\s*schedule:\s*['\"]?([^'\"\n]+)", doc)
                if sm:
                    data["schedule"] = sm.group(1).strip()
                    ctx.emit("job", max(off, 0), {"name": data["name"], "schedule": data["schedule"], "scheduler": "Kubernetes CronJob"}, None, "cfg.k8s-cron")
                if kind == "Ingress":
                    for pm in re.finditer(r"path:\s*['\"]?([^\s'\"]+)['\"]?[\s\S]{0,300}?(?:serviceName|service:\s*\n\s*name):\s*['\"]?([\w\-]+)", doc):
                        ctx.emit("gateway_route", max(off, 0), {"path": pm.group(1), "target": pm.group(2), "framework": "Kubernetes Ingress"}, None, "cfg.ingress")
                ctx.emit("deploy_unit", max(off, 0), data, None, "cfg.k8s")
        if re.search(r"(?m)^services:\s*$", t) and re.search(r"compose", rel, re.I):
            sec = t[re.search(r"(?m)^services:\s*$", t).end():]
            for m in re.finditer(r"(?m)^  ([\w\-.]+):\s*$", sec):
                blk_end = re.search(r"(?m)^  [\w\-.]+:\s*$|^\S", sec[m.end():])
                blk = sec[m.end(): m.end() + (blk_end.start() if blk_end else len(sec))]
                im = re.search(r"image:\s*['\"]?([^\s'\"]+)", blk)
                ports = re.findall(r"['\"]?(\d+:\d+)['\"]?", blk)
                deps = re.findall(r"(?m)^\s+-\s*([\w\-.]+)\s*$", blk.split("depends_on:", 1)[1]) if "depends_on:" in blk else []
                ctx.emit("deploy_unit", t.find(m.group(0).strip()), {"kind": "compose-service", "name": m.group(1), "image": im.group(1) if im else None,
                                                                    "ports": ports[:6], "depends_on": deps[:20]}, None, "cfg.compose")
        if rel.endswith(("serverless.yml", "serverless.yaml")):
            for m in re.finditer(r"(?m)^  ([\w\-]+):\s*\n\s+handler:\s*([\w./\-]+)", t):
                ctx.emit("deploy_unit", m.start(), {"kind": "serverless-function", "name": m.group(1), "handler": m.group(2)}, m.end(), "cfg.serverless")
            for m in re.finditer(r"(?m)^\s+- http:\s*\n\s+path:\s*([^\n]+)\n\s+method:\s*(\w+)", t):
                ctx.emit("endpoint", m.start(), {"method": m.group(2).upper(), "path": m.group(1).strip(), "framework": "Serverless http event"}, m.end(), "cfg.serverless-http")
            for m in re.finditer(r"schedule:\s*['\"]?((?:rate|cron)\([^)]*\))", t):
                ctx.emit("job", m.start(), {"schedule": m.group(1), "scheduler": "Serverless schedule"}, m.end(), "cfg.serverless-schedule")


def rules_nginx(ctx):
    t = ctx.text
    for m in re.finditer(r"location\s+[~=^*\s]*([^\s{]+)\s*\{([^}]*)\}", t):
        pp = re.search(r"proxy_pass\s+([^;]+);", m.group(2))
        if pp:
            ctx.emit("gateway_route", m.start(), {"path": m.group(1), "target": pp.group(1).strip(), "framework": "nginx"}, m.end(), "cfg.nginx")


def rules_docker(ctx):
    t = ctx.text
    frm = re.search(r"(?im)^FROM\s+(\S+)", t)
    exp = re.findall(r"(?im)^EXPOSE\s+([\d\s/a-z]+)", t)
    ent = re.search(r"(?im)^(ENTRYPOINT|CMD)\s+(.+)$", t)
    ctx.emit("deploy_unit", frm.start() if frm else 0, {"kind": "docker-image", "name": ctx.rel, "image": frm.group(1) if frm else None,
                                                        "ports": [p.strip() for p in exp][:5], "entry": ent.group(2)[:160] if ent else None}, None, "docker.file", allow_commented=True)
    for m in re.finditer(r"(?im)^ENV\s+([A-Z_][A-Z0-9_]*)[= ]", t):
        ctx.emit("env_var", m.start(), {"name": m.group(1), "source": "Dockerfile"}, m.end(), "docker.env")


def rules_terraform(ctx):
    """Non-AWS cloud resources only. AWS Terraform is parsed as a whole (variables, locals, modules and wiring)
    by infra.py during stitching, which produces the cloud resource registry."""
    t = ctx.text
    for m in re.finditer(r"resource\s+\"(azurerm_servicebus_queue|azurerm_servicebus_topic|azurerm_storage_container|azurerm_function_app|azurerm_linux_function_app|google_pubsub_topic|google_pubsub_subscription|google_cloud_scheduler_job|google_cloudfunctions_function|google_cloud_run_service)\"\s+\"([\w\-]+)\"\s*\{", t):
        end = _balanced(t, m.end() - 1, "{", "}")
        body = t[m.end(): end]
        nm = re.search(r"\bname\s*=\s*\"([^\"]+)\"", body)
        sch = re.search(r"\bschedule(?:_expression)?\s*=\s*\"([^\"]+)\"", body)
        data = {"kind": "terraform:" + m.group(1), "name": nm.group(1) if nm else m.group(2)}
        if sch:
            data["schedule"] = sch.group(1)
            ctx.emit("job", m.start(), {"name": data["name"], "schedule": sch.group(1), "scheduler": "cloud scheduler (terraform)"}, end, "tf.schedule")
        ctx.emit("deploy_unit", m.start(), data, end, "tf.resource")


# --------------------------------------------------------------------------
# Contracts
# --------------------------------------------------------------------------


def rules_contracts(ctx):
    t = ctx.text
    rel = ctx.rel
    if ctx.lang in ("yaml", "json") and re.search(r"(?m)^\s*[\"']?(openapi|swagger)[\"']?\s*:", t[:3000]):
        if ctx.lang == "json":
            import json as _j
            try:
                spec = _j.loads(t)
            except ValueError:
                spec = {}
            base = spec.get("basePath", "") if isinstance(spec, dict) else ""
            servers = [s.get("url") for s in (spec.get("servers") or []) if isinstance(s, dict)] if isinstance(spec, dict) else []
            for p, ops in ((spec.get("paths") or {}).items() if isinstance(spec, dict) else []):
                for meth, op in (ops or {}).items():
                    if meth.upper() in HTTP_METHODS:
                        off = t.find('"%s"' % p)
                        ctx.emit("contract_op", max(off, 0), {"kind": "openapi", "method": meth.upper(), "path": join_paths(base, p),
                                                             "name": (op or {}).get("operationId") or (op or {}).get("summary"),
                                                             "servers": servers[:3], "tags": (op or {}).get("tags")}, None, "contract.openapi-json")
        else:
            in_paths = False
            cur_path = None
            path_indent = None
            for m in re.finditer(r"(?m)^( *)([^\s#][^:\n]*?):\s*(.*)$", t):
                ind, key = len(m.group(1)), m.group(2).strip().strip("'\"")
                if ind == 0:
                    in_paths = key == "paths"
                    continue
                if not in_paths:
                    continue
                if key.startswith("/"):
                    cur_path, path_indent = key, ind
                elif cur_path and key.lower() in [x.lower() for x in HTTP_METHODS] and ind > path_indent:
                    tail = t[m.end(): m.end() + 600]
                    oid = re.search(r"operationId:\s*['\"]?([\w\-.]+)", tail)
                    summ = re.search(r"summary:\s*['\"]?([^\n'\"]+)", tail)
                    ctx.emit("contract_op", m.start(), {"kind": "openapi", "method": key.upper(), "path": cur_path,
                                                       "name": oid.group(1) if oid else (summ.group(1).strip() if summ else None)}, m.end(), "contract.openapi-yaml")
    if ctx.lang in ("yaml", "json") and re.search(r"(?m)^\s*[\"']?asyncapi[\"']?\s*:", t[:2000]):
        for m in re.finditer(r"(?m)^  ([\w.\-/{}]+):\s*\n((?:    .*\n|\s*\n)*)", t[t.find("channels:"):] if "channels:" in t else ""):
            ops = re.findall(r"(?m)^    (publish|subscribe|send|receive):", m.group(2))
            base = t.find("channels:")
            ctx.emit("contract_op", base + m.start(), {"kind": "asyncapi", "name": m.group(1), "method": "/".join(ops) or "channel"}, None, "contract.asyncapi")
    if ctx.lang == "proto":
        for sm in re.finditer(r"service\s+(\w+)\s*\{", t):
            end = _balanced(t, sm.end() - 1, "{", "}")
            for m in re.finditer(r"rpc\s+(\w+)\s*\(\s*(stream\s+)?([\w.]+)\s*\)\s*returns\s*\(\s*(stream\s+)?([\w.]+)\s*\)", t[sm.end():end]):
                ctx.emit("contract_op", sm.end() + m.start(), {"kind": "grpc", "method": "GRPC", "path": "%s/%s" % (sm.group(1), m.group(1)),
                                                              "name": m.group(1), "request": m.group(3), "response": m.group(5)}, None, "contract.proto")
        for m in re.finditer(r"message\s+(\w+)\s*\{", t):
            pass
    if ctx.lang == "graphql":
        for tm in re.finditer(r"(?:extend\s+)?type\s+(Query|Mutation|Subscription)\s*\{", t):
            end = _balanced(t, tm.end() - 1, "{", "}")
            for m in re.finditer(r"(?m)^\s*(\w+)\s*(\([^)]*\))?\s*:\s*([\w!\[\]]+)", t[tm.end():end]):
                ctx.emit("contract_op", tm.end() + m.start(), {"kind": "graphql", "method": tm.group(1).upper(), "name": m.group(1), "path": "graphql:" + m.group(1),
                                                              "returns": m.group(3)}, None, "contract.graphql")
    if ctx.lang == "avro":
        m = re.search(r"\"name\"\s*:\s*\"(\w+)\"", t)
        if m:
            ctx.emit("contract_op", m.start(), {"kind": "avro-schema", "name": m.group(1)}, m.end(), "contract.avro")
    if re.search(r"(?i)pacts?/", rel) and ctx.lang == "json" and "\"consumer\"" in t and "\"provider\"" in t:
        c = re.search(r"\"consumer\"\s*:\s*\{\s*\"name\"\s*:\s*\"([^\"]+)\"", t)
        p = re.search(r"\"provider\"\s*:\s*\{\s*\"name\"\s*:\s*\"([^\"]+)\"", t)
        for m in re.finditer(r"\"method\"\s*:\s*\"(\w+)\"\s*,\s*\"path\"\s*:\s*\"([^\"]+)\"", t):
            ctx.emit("contract_op", m.start(), {"kind": "pact", "method": m.group(1).upper(), "path": m.group(2),
                                               "consumer": c.group(1) if c else None, "provider": p.group(1) if p else None}, m.end(), "contract.pact")


def rules_gherkin(ctx):
    t = ctx.text
    fm = re.search(r"(?m)^\s*Feature:\s*(.+)$", t)
    feature = fm.group(1).strip() if fm else ctx.rel
    for m in re.finditer(r"(?m)^\s*(Scenario(?: Outline)?|Scenario Template|Example):\s*(.+)$", t):
        steps = re.findall(r"(?m)^\s*(?:Given|When|Then|And|But)\s+(.+)$", t[m.end(): m.end() + 1500].split("Scenario", 1)[0])
        ctx.emit("bdd_scenario", m.start(), {"feature": feature, "scenario": m.group(2).strip(), "steps": [s.strip() for s in steps][:15]}, m.end(), "bdd.scenario")


def rules_tests(ctx):
    t = ctx.text
    names = []
    for m in re.finditer(r"@DisplayName\s*\(\s*\"([^\"]+)\"|\b(?:it|test|describe|context)\s*\(\s*['\"`]([^'\"`]{8,160})['\"`]|def\s+(test_\w+)|\[(?:Fact|Theory)[^\]]*\]\s*public\s+\w+\s+(\w+)|void\s+(should\w+|test\w+|when\w+|given\w+)\s*\(", t):
        names.append(next(g for g in m.groups() if g))
    if names:
        ctx.emit("test_spec", 0, {"names": names[:80], "count": len(names)}, None, "test.names", allow_commented=True)


# --------------------------------------------------------------------------
# Cross-language rules
# --------------------------------------------------------------------------

URL_RE = re.compile(r"(?<![\w$])([a-z][a-z0-9+.\-]{1,10}://[^\s\"'`<>(){}\\,;]+)")
URL_NOISE = re.compile(r"(?i)(w3\.org|xmlns|schemas?\.|apache\.org/licenses|example\.(com|org)|localhost:\d+/?$|json-schema\.org|"
                       r"springframework\.org/schema|maven\.apache\.org|github\.com/[\w\-]+/[\w\-]+/(blob|tree|issues)|"
                       r"stackoverflow\.com|wikipedia\.org|opensource\.org|gnu\.org|mozilla\.org/MPL|creativecommons|"
                       r"fonts\.googleapis|cdnjs|unpkg|jsdelivr|googletagmanager|google-analytics|purl\.org|ogp\.me|xml\.org|"
                       r"yaml\.org|swagger\.io|openapis\.org|npmjs|pypi\.org|nuget\.org|docs\.oracle|microsoft\.com/(en|dotnet)|"
                       r"tools\.ietf\.org|rfc-editor)")


def rules_common(ctx):
    t = ctx.text
    if ctx.lang in ("markdown", "text", "rst", "asciidoc", "html", "css", "csv"):
        return
    seen = set()
    for m in URL_RE.finditer(t):
        url = m.group(1).rstrip(".")
        if URL_NOISE.search(url) or url in seen:
            continue
        seen.add(url)
        if ctx.lang in ("yaml", "properties", "json", "dotenv"):
            continue  # already handled by config rules with the key name
        host = _host_of(url)
        if not host:
            continue
        ctx.emit("external_url", m.start(), {"url": url[:240], "host": host}, m.end(), "common.url")
    if ctx.lang in ("java", "kotlin", "scala", "groovy", "csharp"):
        for m in re.finditer(r"System\.getenv\s*\(\s*\"(\w+)\"|Environment\.GetEnvironmentVariable\s*\(\s*\"(\w+)\"", t):
            ctx.emit("env_var", m.start(), {"name": m.group(1) or m.group(2)}, m.end(), "common.env")


# --------------------------------------------------------------------------
# Dispatcher
# --------------------------------------------------------------------------

TEST_PATH_RE = re.compile(r"(?i)(^|/)(test|tests|__tests__|spec|specs|e2e|it|integration-test|testing)/|(Test|Tests|IT|Spec)\.(java|kt|cs|scala|groovy)$|(\.test|\.spec)\.(js|jsx|ts|tsx|mjs)$|(^|/)test_[\w]+\.py$|_test\.(py|go|rb)$")


# Lifecycle signals: where state is written, guarded, retried, de-duplicated or timed. One fact per file and
# signal kind (with a count), used to rank files for the lifecycle audit; they are leads, not findings.
STATE_SIGNALS = [
    ("status write", re.compile(r"\.(?:status|state|phase|stage|step)\s*=(?!=)|\bset(?:Status|State|Phase|Stage)\s*\(|\bupdate\w*\([^)\n]*\b(?:status|state)\s*=|"
                                r"\bSET\s+(?:status|state)\s*=|[\"'](?:status|state)[\"']\s*:\s*[\"'][A-Za-z_]+[\"']", re.I)),
    ("lock / version guard", re.compile(r"select_for_update|FOR\s+UPDATE|@Version\b|@Lock\s*\(|optimistic|PESSIMISTIC_|compare_and_set|ConditionExpression|"
                                        r"SETNX|advisory_lock|with_lock|\block!|RowVersion|ConcurrencyCheck")),
    ("retry / lease", re.compile(r"@Retryable|\bretr(?:y|ies)\s*[=:(]|max_attempts|maxAttempts|backoff|visibility_timeout|locked_until|\blease\b|heartbeat|"
                                 r"\battempt(?:s|_count)\b|maxReceiveCount|retry_on", re.I)),
    ("idempotency", re.compile(r"idempoten|dedup|processed_(?:events|messages)|exactly[ _-]once|\bupsert\b|ON\s+CONFLICT|get_or_create|update_or_create|"
                               r"attribute_not_exists", re.I)),
    ("timer / expiry", re.compile(r"setTimeout|setInterval|expires?_at|\bttl\b|@Scheduled|sweeper|reaper|\bdeadline\b|retention", re.I)),
    ("cancel / compensate", re.compile(r"\b(?:cancel|abort|rollback|compensat|revert)\w*\s*\(", re.I)),
]
SIGNAL_LANGS = {"java", "kotlin", "scala", "groovy", "csharp", "javascript", "typescript", "python", "go", "ruby", "php", "sql"}


def rules_state_signals(ctx):
    for kind, rx in STATE_SIGNALS:
        hits = [m for m in rx.finditer(ctx.text) if not ctx.is_commented(m.start())]
        if hits:
            lines = sorted({ctx.line_of(m.start()) for m in hits})
            ctx.emit("state_signal", hits[0].start(), {"kind": kind, "count": len(hits), "lines": lines[:8]}, hits[0].end(), "state-signal")


def run_all(ctx):
    lang = ctx.lang
    rel = ctx.rel
    is_test = bool(TEST_PATH_RE.search(rel))
    if is_test:
        if lang == "gherkin":
            rules_gherkin(ctx)
        elif lang in ("java", "kotlin", "javascript", "typescript", "python", "csharp", "go", "ruby", "scala", "groovy"):
            rules_tests(ctx)
        if re.search(r"(?i)pacts?/", rel):
            rules_contracts(ctx)
        return
    if lang in ("java", "kotlin", "scala", "groovy"):
        rules_jvm(ctx)
    elif lang == "csharp":
        rules_csharp(ctx)
    elif lang in ("javascript", "typescript", "vue", "svelte"):
        rules_js(ctx)
    elif lang == "python":
        rules_python(ctx)
    elif lang == "go":
        rules_go(ctx)
    elif lang == "ruby":
        rules_ruby(ctx)
    elif lang == "php":
        rules_php(ctx)
    elif lang == "sql":
        rules_sql(ctx)
    elif lang in ("html", "jsp", "jsf", "razor", "aspx", "erb", "template"):
        rules_markup(ctx)
    elif lang in ("xml", "wsdl", "jasper", "rdl", "bpmn"):
        rules_xml(ctx)
    elif lang == "gherkin":
        rules_gherkin(ctx)
    elif lang == "docker":
        rules_docker(ctx)
    elif lang == "terraform":
        rules_terraform(ctx)
    if lang in SIGNAL_LANGS:
        rules_state_signals(ctx)
    if lang in ("yaml", "properties", "json", "dotenv"):
        rules_config(ctx)
    if lang in ("yaml", "json", "proto", "graphql", "avro"):
        rules_contracts(ctx)
    if lang == "config" and "proxy_pass" in ctx.text:
        rules_nginx(ctx)
    if lang in ("javascript", "typescript") and ("$routeProvider" in ctx.text or "angular.module" in ctx.text):
        pass  # AngularJS handled inside rules_js
    if lang == "drools" or rel.endswith(".dmn"):
        for m in re.finditer(r"(?m)^\s*rule\s+\"([^\"]+)\"", ctx.text):
            ctx.emit("workflow_def", m.start(), {"kind": "Drools rule", "name": m.group(1)}, m.end(), "rules.drools")
    rules_common(ctx)
