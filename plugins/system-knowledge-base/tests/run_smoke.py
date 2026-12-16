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


def main(base):
    os.makedirs(base, exist_ok=True)
    fx, ws = os.path.join(base, "fixture"), os.path.join(base, "workspace")
    subprocess.run([sys.executable, os.path.join(HERE, "make_fixture.py"), fx], check=True, capture_output=True)
    failures = []

    run(ws, "init", "--config", os.path.join(fx, "kb.config.json"))
    for step in ("census", "scan", "index", "stitch", "ingest-docs", "ingest-jira", "git-trace", "insights", "merge"):
        run(ws, step)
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
        for sec in ("overview", "landscape", "context", "capabilities", "processes", "screens", "roles", "rules", "data", "lifecycles",
                    "integrations", "apis", "jobs", "cloud", "config", "engineering", "docs", "jira", "glossary", "questions", "repos", "method",
                    "fig-contexts", "fig-timeline", "fig-dags", "fig-cloud"):
            if sec not in chk.ids:
                failures.append("report section missing: %s" % sec)
        if chk.external:
            failures.append("report loads external resources: %s" % chk.external[:3])
        for leak in ("s3cr3t", "hunter2", "BEGIN PRIVATE KEY", "@larkspur.example"):
            if leak in text:
                failures.append("report contains sensitive text: %s" % leak)
        print("report  %s (%.0f KB, %d detail templates)" % (path, len(text.encode("utf-8")) / 1024.0, chk.templates))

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
