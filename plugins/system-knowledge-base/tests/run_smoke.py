#!/usr/bin/env python3
"""End-to-end smoke test of the toolkit, without agents.

Builds the fictional fixture estate, runs every deterministic phase and every
packet planner and the context toolkit (CLI and MCP server), drops in
simulated analyst outputs (see simulate_analysts.py), then merges, validates
and renders the HTML report. Finally runs run_context_skills.py, which
exercises the context-engineering and agent skill scripts. Fails on any validation error, missing section,
unresolved cloud wiring, secret leak or change to the analysed repositories.

Usage: python3 run_smoke.py [work-dir]      (default: a new temporary dir)
The report path is printed at the end.
"""

import json
import os
import subprocess
import sys
import tempfile
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
KBTOOL = os.path.join(HERE, "..", "skills", "kb-orchestrator", "scripts", "kbtool.py")
CTX = os.path.join(HERE, "..", "skills", "context-toolkit", "scripts", "ctx.py")
CTX_MCP = os.path.join(HERE, "..", "skills", "context-toolkit", "scripts", "ctx_mcp.py")


def run(ws, *args):
    cmd = [sys.executable, KBTOOL, "--workspace", ws] + list(args)
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(res.stdout + res.stderr)
        raise SystemExit("FAILED: kbtool %s" % " ".join(args))
    return res.stdout


def ctx(ws, *args):
    cmd = [sys.executable, CTX, "--workspace", ws, "--quiet"] + list(args)
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(res.stdout + res.stderr)
        raise SystemExit("FAILED: ctx %s" % " ".join(args))
    return res.stdout


def mcp(ws, requests):
    """Send JSON-RPC requests to the MCP server over stdio; return responses by id."""
    data = "".join(json.dumps(r) + "\n" for r in requests)
    res = subprocess.run([sys.executable, CTX_MCP, "--workspace", ws], input=data, capture_output=True, text=True, timeout=120)
    out = {}
    for line in res.stdout.splitlines():
        if line.strip():
            msg = json.loads(line)
            out[msg.get("id")] = msg
    return out


def check_context_toolkit(ws, base, failures):
    """The context toolkit on the knowledge-base workspace: maps, navigation, impact, packs, agent files, MCP."""
    out = ctx(ws, "map", "--budget", "1200")
    if "OrderService" not in out:
        failures.append("ctx map does not mention OrderService")
    out = ctx(ws, "callers", "create")
    if "OrderController" not in out:
        failures.append("ctx callers create: OrderController missing")
    out = ctx(ws, "impact", "--files", "src/main/java/com/larkspur/orders/service/OrderService.java")
    for want in ("OrderController", "PRC-place-order"):
        if want not in out:
            failures.append("ctx impact: %s missing" % want)
    out = ctx(ws, "task", "refund approval limit", "--budget", "4000")
    if "REFUND_APPROVAL_LIMIT" not in out:
        failures.append("ctx task pack: REFUND_APPROVAL_LIMIT missing")
    outdir = os.path.join(base, "ctx-out")
    ctx(ws, "pack", "--out", os.path.join(outdir, "estate.md"), "--budget", "20000")
    ctx(ws, "pack", "--style", "xml", "--out", os.path.join(outdir, "estate.xml"), "--budget", "20000")
    ctx(ws, "agents-md", "--out", os.path.join(outdir, "agents"))
    ctx(ws, "export", "--out", os.path.join(outdir, "kb-md"))
    for rel in ("estate.md", "estate.xml", os.path.join("agents", "payment-service", "AGENTS.md"), os.path.join("kb-md", "lookup.json")):
        if not os.path.isfile(os.path.join(outdir, rel)):
            failures.append("ctx output missing: %s" % rel)
    for f in ("estate.md", "estate.xml"):
        p = os.path.join(outdir, f)
        if os.path.isfile(p) and "s3cr3tPassw0rd" in open(p, encoding="utf-8").read():
            failures.append("ctx pack %s contains the fixture password" % f)
    # writing inside an analysed repository must be refused
    repo = os.path.join(base, "fixture", "repos", "payment-service")
    res = subprocess.run([sys.executable, CTX, "--workspace", ws, "--quiet", "agents-md", "--out", os.path.join(repo, "x")], capture_output=True, text=True)
    if res.returncode == 0 or os.path.exists(os.path.join(repo, "x")):
        failures.append("ctx wrote inside an analysed repository")
    resp = mcp(ws, [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "find_callers", "arguments": {"name": "create"}}},
                    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "find_definition", "arguments": {}}}])
    tools = [t["name"] for t in ((resp.get(2) or {}).get("result") or {}).get("tools", [])]
    if (resp.get(1) or {}).get("result", {}).get("serverInfo", {}).get("name") != "context-toolkit":
        failures.append("MCP initialize failed")
    if len(tools) < 20:
        failures.append("MCP tools/list returned %d tools" % len(tools))
    text = "".join(c.get("text", "") for c in ((resp.get(3) or {}).get("result") or {}).get("content", []))
    if "OrderController" not in text:
        failures.append("MCP find_callers: OrderController missing")
    if not ((resp.get(4) or {}).get("result") or {}).get("isError"):
        failures.append("MCP call with missing arguments did not report an error")
    print("ctx     map, callers, impact, task, pack (md, xml), agents-md, export, refusal; MCP %d tools" % len(tools))


class _Check(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.templates, self.external = set(), 0, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "template":
            self.templates += 1
        for k in ("src", "href"):
            v = a.get(k) or ""
            if v.startswith(("http://", "https://", "//")) and tag in ("script", "link", "img", "iframe"):
                self.external.append(v)


def check_branch_and_memory(ws, failures):
    """Master is analysed even with a feature branch checked out; context given at init is saved."""
    man = json.load(open(os.path.join(ws, "snapshots", "manifest.json"), encoding="utf-8"))
    rows = {r.get("name") or r.get("repo"): r for r in (man.get("repos") if isinstance(man, dict) else man) or []}
    pay = rows.get("payment-service") or {}
    if pay.get("ref") != "master" or pay.get("snapshot") != "archive":
        failures.append("payment-service not analysed on an exported master snapshot: %s" % {k: pay.get(k) for k in ("ref", "snapshot")})
    res = subprocess.run([sys.executable, KBTOOL, "--workspace", ws, "report", "--out", os.path.join(pay.get("source_path") or "", "kb.html")],
                         capture_output=True, text=True)
    if res.returncode == 0 or os.path.exists(os.path.join(pay.get("source_path") or "", "kb.html")):
        failures.append("report --out into the developer's working copy was not refused")
    for root, _, files in os.walk(os.path.join(ws, "snapshots")):
        if "express.py" in files:
            failures.append("feature-branch file exported into the snapshot: %s" % root)
    for sub in ("scan", "ctx"):
        for root, _, files in os.walk(os.path.join(ws, sub)):
            for f in files:
                if "express_refund_unmerged" in open(os.path.join(root, f), encoding="utf-8", errors="ignore").read():
                    failures.append("feature-branch code reached %s/%s" % (sub, f))
                    break
    mem = os.path.join(ws, "memory")
    ctxt = open(os.path.join(mem, "context.jsonl"), encoding="utf-8").read() if os.path.isfile(os.path.join(mem, "context.jsonl")) else ""
    if "approval limit" not in ctxt or "Analysis branch: master" not in ctxt:
        failures.append("context given in the config was not saved to memory")
    run(ws, "remember", "--kind", "scope", "Order cancellation is the first topic the product owner wants analysed.")
    run(ws, "remember", "--kind", "scope", "Order cancellation is the first topic the product owner wants analysed.")
    if open(os.path.join(mem, "context.jsonl"), encoding="utf-8").read().count("first topic the product owner") != 1:
        failures.append("remember saved the same context twice")
    run(ws, "correct", "Refunds above 500 are approved in the back office tool, not in this estate.", "--about", "BR-refund-approval-limit")
    run(ws, "lesson", "--category", "citation", "--trigger", "citing interface query methods",
        "--lesson", "Cite the @Query line and the method together; the query is the behaviour.", "--phase", "code")
    out = run(ws, "lessons")
    if "@Query" not in out or "correct" not in out.lower():
        failures.append("lessons do not list the recorded lesson and the correction")
    out = run(ws, "recall")
    if not os.path.isfile(os.path.join(mem, "RECALL.md")) or "approval limit" not in out:
        failures.append("recall briefing missing or without saved context")
    print("memory  context, dedupe, correction, lesson, recall; master snapshot for payment-service (%s)" % pay.get("commit", "")[:10])


def check_data_and_states(ws, failures):
    """Data dictionary columns with the functions using them; lifecycles mined from code with guards."""
    dm = json.load(open(os.path.join(ws, "insights", "data_model.json"), encoding="utf-8"))
    orders = next((t for t in dm.get("tables", []) if t.get("name") == "orders"), {})
    cols = {c["name"]: c for c in orders.get("columns", [])}
    for c in ("order_id", "status", "created_at"):
        if c not in cols:
            failures.append("data dictionary: orders.%s missing" % c)
    writers = {u.get("function") for u in (cols.get("status") or {}).get("written_by", [])}
    filters = {u.get("function") for u in (cols.get("status") or {}).get("filtered_by", [])}
    readers = {u.get("system") for u in (cols.get("status") or {}).get("read_by", [])}
    if "OrderService.cancel" not in writers or "OrderRepository.findUnpaidOlderThanHours" not in filters or "reporting-batch" not in readers:
        failures.append("data dictionary: orders.status users incomplete (writers %s, filters %s, readers %s)" % (sorted(writers), sorted(filters), sorted(readers)))
    if any(c in cols for c in ("o",)) or any(t.get("name") == "order" for t in dm.get("tables", [])):
        failures.append("data dictionary: a query alias or entity name was taken for a column or table")
    sm = json.load(open(os.path.join(ws, "insights", "state_machines.json"), encoding="utf-8"))
    om = next((m for m in sm.get("machines", []) if m.get("system") == "order-service" and "status" in (m.get("field") or "")), {})
    tr = {(t["from"], t["to"]): t for t in om.get("transitions", [])}
    if "blocked only from SHIPPED" not in ((tr.get(("PAID", "CANCELLED")) or {}).get("guard_enforcement") or ""):
        failures.append("mined lifecycle: PAID -> CANCELLED guard not 'blocked only from SHIPPED': %s" % sorted(tr))
    if "query" not in ((tr.get(("NEW", "CANCELLED")) or {}).get("guard_enforcement") or ""):
        failures.append("mined lifecycle: NEW -> CANCELLED not tied to the query filter")
    if ("SHIPPED", "CANCELLED") in tr:
        failures.append("mined lifecycle: SHIPPED -> CANCELLED present although the code rejects it")
    if not any("never set" in a for a in om.get("anomalies", [])):
        failures.append("mined lifecycle: 'declared but never set' gap not reported")
    print("data    orders: %d columns; mined lifecycles: %d" % (len(cols), len(sm.get("machines", []))))


def check_topics(ws, fx, failures):
    """Topic and section deep-dives: footprint, impact, packets, a simulated analyst, merge."""
    out = run(ws, "topic", "--name", "order cancellation")
    fp = json.load(open(os.path.join(ws, "topics", "order-cancellation", "footprint.json"), encoding="utf-8"))
    funcs = {fn["qual"] for f in fp["code"] for fn in f["functions"]}
    for want in ("OrderService.cancel", "OrderService.cancelUnpaidOrders", "OrderController.cancel", "OrderRepository.findUnpaidOlderThanHours"):
        if want not in funcs:
            failures.append("topic footprint: %s missing" % want)
    for unwanted in ("OrderService.create", "OrderController.list", "create_refund"):
        if unwanted in funcs:
            failures.append("topic footprint too broad: %s included" % unwanted)
    if {x["name"] for x in fp["systems"]} != {"order-service", "order-web"}:
        failures.append("topic systems: %s" % fp["systems"])
    if not any(c["system"] == "reporting-batch" for c in fp["impact"]["data_consumers"]):
        failures.append("topic impact: reporting-batch reading orders.status not found")
    if not fp["impact"]["schedules"]:
        failures.append("topic impact: the auto-cancel schedule not found")
    if not os.listdir(os.path.join(ws, "packets", "topic")):
        failures.append("topic packets not written")
    mds = sorted(f for f in os.listdir(os.path.join(ws, "packets", "topic")) if f.endswith(".md"))
    pk = open(os.path.join(ws, "packets", "topic", mds[0]), encoding="utf-8").read() if mds else ""
    if "Saved context and lessons learned" not in pk or "topic-analyst-brief.md" not in pk:
        failures.append("topic packet lacks the brief or the saved context and lessons")
    res = subprocess.run([sys.executable, os.path.join(HERE, "simulate_analysts.py"), ws, fx, "--topic", "order-cancellation"],
                         capture_output=True, text=True)
    if res.returncode != 0:
        failures.append("simulated topic analyst failed: %s" % res.stderr[-300:])
    else:
        outp = res.stdout.strip().splitlines()[-1]
        chk = subprocess.run([sys.executable, KBTOOL, "--workspace", ws, "check-output", outp, "--phase", "topic"], capture_output=True, text=True)
        if chk.returncode != 0:
            failures.append("topic output check: %s" % chk.stdout[-400:])
    run(ws, "check", "--phase", "topic")
    run(ws, "merge")
    an = json.load(open(os.path.join(ws, "topics", "order-cancellation", "analysis.json"), encoding="utf-8"))
    if len(an.get("walkthrough", [])) != 2 or len(an.get("impact", [])) != 2:
        failures.append("topic analysis not merged: %d walk-throughs, %d impact notes" % (len(an.get("walkthrough", [])), len(an.get("impact", []))))
    run(ws, "topic", "--name", "Payments module", "--include", "payment-service:app/**", "--no-plan")
    sp = json.load(open(os.path.join(ws, "topics", "payments-module", "footprint.json"), encoding="utf-8"))
    if sp.get("mode") != "section" or not any(u["system"] == "order-web" for u in sp["impact"]["upstream"]):
        failures.append("section mode: mode %s, upstream %s" % (sp.get("mode"), [u["system"] for u in sp["impact"]["upstream"]]))
    if any("express" in f["path"] for f in sp["code"]):
        failures.append("section footprint includes feature-branch code")
    lst = run(ws, "topics")
    if "order-cancellation" not in lst or "payments-module" not in lst:
        failures.append("topics list incomplete")
    print("topics  order cancellation: %d functions, blast radius %s; payments section: %d files" % (
        len(funcs), fp["impact"]["blast_radius"], len(sp["code"])))


def main(base):
    os.makedirs(base, exist_ok=True)
    fx, ws = os.path.join(base, "fixture"), os.path.join(base, "workspace")
    subprocess.run([sys.executable, os.path.join(HERE, "make_fixture.py"), fx], check=True, capture_output=True)
    failures = []

    run(ws, "init", "--config", os.path.join(fx, "kb.config.json"))
    for step in ("census", "scan", "index", "stitch", "ingest-docs", "ingest-jira", "git-trace", "insights", "merge"):
        run(ws, step)
    check_branch_and_memory(ws, failures)
    check_data_and_states(ws, failures)
    # every planner must run on the baseline knowledge base
    for phase in ("census", "code", "integration", "docs", "jira", "capability"):
        out = run(ws, "plan", "--phase", phase)
        print("plan %-12s %s" % (phase, out.strip().splitlines()[-1] if out.strip() else ""))

    subprocess.run([sys.executable, os.path.join(HERE, "simulate_analysts.py"), ws, fx], check=True, capture_output=True)
    raw = os.path.join(ws, "raw")
    for phase in sorted(os.listdir(raw)):
        for f in sorted(os.listdir(os.path.join(raw, phase))):
            res = subprocess.run([sys.executable, KBTOOL, "--workspace", ws, "check-output", os.path.join(raw, phase, f), "--phase", phase],
                                 capture_output=True, text=True)
            if res.returncode != 0 or not res.stdout.startswith("check-output: OK"):
                failures.append("check-output %s/%s: %s" % (phase, f, res.stdout.strip()[-300:]))
    run(ws, "merge")
    for phase in ("process", "lifecycle", "context", "verify", "narrative"):
        out = run(ws, "plan", "--phase", phase)
        print("plan %-12s %s" % (phase, out.strip().splitlines()[-1] if out.strip() else ""))
    check_context_toolkit(ws, base, failures)
    check_topics(ws, fx, failures)
    run(ws, "validate")
    run(ws, "report")

    kb = json.load(open(os.path.join(ws, "kb", "kb.json"), encoding="utf-8"))
    val = json.load(open(os.path.join(ws, "kb", "validation.json"), encoding="utf-8"))
    counts = {c: len(kb.get(c, [])) for c in ("systems", "capabilities", "processes", "screens", "apis", "integrations", "entities",
                                              "state_machines", "rules", "jobs", "roles", "doc_claims", "jira", "questions",
                                              "resources", "contexts", "findings", "decisions")}
    print("kb      " + ", ".join("%s=%d" % kv for kv in counts.items()))
    print("valid   errors=%d warnings=%d citations=%s" % (len(val.get("errors", [])), len(val.get("warnings", [])),
                                                         val.get("checks", {}).get("citations", {}).get("code_citations")))
    if val.get("errors"):
        failures.append("validation errors: %s" % json.dumps(val["errors"][:5]))
    if val.get("checks", {}).get("repos_changed_since_init"):
        failures.append("analysed repositories changed during the build")
    for c, minimum in (("systems", 6), ("processes", 3), ("rules", 4), ("integrations", 6), ("questions", 5), ("resources", 15),
                       ("contexts", 4), ("findings", 3), ("decisions", 2), ("state_machines", 3)):
        if counts[c] < minimum:
            failures.append("too few %s: %d < %d" % (c, counts[c], minimum))
    by_id = {e["id"]: e for c in kb for e in (kb[c] if isinstance(kb[c], list) else [])}
    expect = {"BR-refund-approval-limit": "CONFLICT", "PRC-place-order": "CONFIRMED", "PRC-fraud-screening": "DOC_ONLY"}
    for eid, st in expect.items():
        got = (by_id.get(eid) or {}).get("status")
        if got != st:
            failures.append("%s status %s, expected %s" % (eid, got, st))

    # Python, Airflow and AWS: cloud wiring from Terraform must join code to code
    ints = {(i.get("from"), i.get("to"), i.get("kind")) for i in kb["integrations"]}
    for want in (("payment-service", "refund-notifier", "message"), ("data-pipelines", "reporting-batch", "invoke"),
                 ("data-pipelines", "reporting-batch", "file"), ("refund-notifier", "ext:hooks.loyalty-partner.example.net", "http")):
        if want not in ints:
            failures.append("integration missing: %s -> %s (%s)" % want)
    jobs = {j["id"]: j for j in kb["jobs"]}
    dag = jobs.get("JOB-data-pipelines-daily-sales-export") or {}
    if len(dag.get("tasks") or []) < 2:
        failures.append("Airflow DAG daily_sales_export has no task graph")
    if "JOB-payment-service-larkspur-prod-nightly-receipts-cleanup" not in jobs:
        failures.append("EventBridge schedule not resolved to the payment-service cleanup function")
    if not any(a.get("system") == "refund-notifier" for a in kb["apis"]):
        failures.append("API Gateway route not resolved to refund-notifier")
    if any("payment_gateway" in json.dumps(r).lower() and "secret_string" in json.dumps(r).lower() for r in kb.get("resources", [])):
        failures.append("a sensitive Terraform attribute was stored")
    guide = next((x for x in kb["systems"] if x["id"] == "SYS-payment-service"), {})
    if not guide.get("change_guide"):
        failures.append("payment-service engineering guide not merged")
    if (by_id.get("FND-refund-approval-no-exit") or {}).get("label") != "confirmed":
        failures.append("FND-refund-approval-no-exit not merged as confirmed")

    # nothing the toolkit writes may carry the fixture's password or personal e-mail addresses
    for root, _, files in os.walk(ws):
        for f in files:
            fp = os.path.join(root, f)
            if os.path.basename(fp) == "kb.config.json":
                continue
            try:
                blob = open(fp, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            for leak in ("s3cr3tPassw0rd", "@larkspur.example"):
                if leak in blob:
                    failures.append("workspace file %s contains %s" % (os.path.relpath(fp, ws), leak))

    report = os.path.join(ws, "report")
    html_files = [f for f in os.listdir(report) if f.endswith(".html")]
    if not html_files:
        failures.append("no report written")
    else:
        path = os.path.join(report, html_files[0])
        text = open(path, encoding="utf-8").read()
        chk = _Check()
        chk.feed(text)
        for sec in ("overview", "architecture", "landscape", "context", "topics", "capabilities", "processes", "explorer", "screens", "roles",
                    "rules", "data", "dictionary", "lifecycles", "integrations", "apis", "jobs", "cloud", "config", "engineering", "docs", "jira",
                    "glossary", "questions", "repos", "memory", "method", "fig-contexts", "fig-timeline", "fig-dags", "fig-cloud"):
            if sec not in chk.ids:
                failures.append("report section missing: %s" % sec)
        if chk.external:
            failures.append("report loads external resources: %s" % chk.external[:3])
        for leak in ("s3cr3t", "hunter2", "BEGIN PRIVATE KEY", "@larkspur.example"):
            if leak in text:
                failures.append("report contains sensitive text: %s" % leak)
        for want in ("kbd-arch", "class=\"trace", "order-cancellation.html", "express_refund_unmerged"):
            present = want in text
            if present != (want != "express_refund_unmerged"):
                failures.append("report: %s %s" % (want, "missing" if not present else "present (feature-branch code leaked)"))
        print("report  %s (%.0f KB, %d detail templates)" % (path, len(text.encode("utf-8")) / 1024.0, chk.templates))
        for slug, wants in (("order-cancellation", ("t-arch", "t-how", "t-impact", "t-data", "t-states", "Supervisor cancels an order",
                                                     "OrderService.cancel", "orders")),
                            ("payments-module", ("t-arch", "t-impact", "create_refund", "Order Desk"))):
            tp = os.path.join(report, "topics", slug + ".html")
            if not os.path.isfile(tp):
                failures.append("topic document missing: %s" % slug)
                continue
            tt = open(tp, encoding="utf-8").read()
            tchk = _Check()
            tchk.feed(tt)
            for w in wants:
                if w not in tt and w not in tchk.ids:
                    failures.append("topic document %s: %s missing" % (slug, w))
            if tchk.external:
                failures.append("topic document %s loads external resources" % slug)
            for leak in ("s3cr3t", "@larkspur.example", "express_refund_unmerged"):
                if leak in tt:
                    failures.append("topic document %s contains %s" % (slug, leak))
            print("topic   %s (%.0f KB)" % (tp, len(tt.encode("utf-8")) / 1024.0))

    res = subprocess.run([sys.executable, os.path.join(HERE, "run_context_skills.py"), os.path.join(base, "context-skills")],
                         capture_output=True, text=True, timeout=900)
    print(res.stdout.rstrip())
    if res.returncode != 0:
        failures.append("context and agent skill checks failed (see above)")

    if failures:
        print("\nSMOKE TEST FAILED")
        for f in failures:
            print(" - " + f)
        return 1
    print("\nSMOKE TEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main(os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="kb-smoke-")))
