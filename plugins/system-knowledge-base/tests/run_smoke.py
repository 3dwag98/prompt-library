#!/usr/bin/env python3
"""End-to-end smoke test of the toolkit, without agents.

Builds the fictional fixture estate, runs every deterministic phase and every
packet planner, drops in simulated analyst outputs (see simulate_analysts.py),
then merges, validates and renders the HTML report. Fails on any validation
error, missing section, secret leak or change to the analysed repositories.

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


def run(ws, *args):
    cmd = [sys.executable, KBTOOL, "--workspace", ws] + list(args)
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(res.stdout + res.stderr)
        raise SystemExit("FAILED: kbtool %s" % " ".join(args))
    return res.stdout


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
    for step in ("census", "scan", "stitch", "ingest-docs", "ingest-jira", "git-trace", "merge"):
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
    for phase in ("process", "verify", "narrative"):
        run(ws, "plan", "--phase", phase)
    run(ws, "validate")
    run(ws, "report")

    kb = json.load(open(os.path.join(ws, "kb", "kb.json"), encoding="utf-8"))
    val = json.load(open(os.path.join(ws, "kb", "validation.json"), encoding="utf-8"))
    counts = {c: len(kb.get(c, [])) for c in ("systems", "capabilities", "processes", "screens", "apis", "integrations", "entities",
                                              "state_machines", "rules", "jobs", "roles", "doc_claims", "jira", "questions")}
    print("kb      " + ", ".join("%s=%d" % kv for kv in counts.items()))
    print("valid   errors=%d warnings=%d citations=%s" % (len(val.get("errors", [])), len(val.get("warnings", [])),
                                                         val.get("checks", {}).get("citations", {}).get("code_citations")))
    if val.get("errors"):
        failures.append("validation errors: %s" % json.dumps(val["errors"][:5]))
    if val.get("checks", {}).get("repos_changed_since_init"):
        failures.append("analysed repositories changed during the build")
    for c, minimum in (("systems", 6), ("processes", 3), ("rules", 4), ("integrations", 6), ("questions", 5)):
        if counts[c] < minimum:
            failures.append("too few %s: %d < %d" % (c, counts[c], minimum))
    by_id = {e["id"]: e for c in kb for e in (kb[c] if isinstance(kb[c], list) else [])}
    expect = {"BR-refund-approval-limit": "CONFLICT", "PRC-place-order": "CONFIRMED", "PRC-fraud-screening": "DOC_ONLY"}
    for eid, st in expect.items():
        got = (by_id.get(eid) or {}).get("status")
        if got != st:
            failures.append("%s status %s, expected %s" % (eid, got, st))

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
        for sec in ("overview", "landscape", "capabilities", "processes", "screens", "roles", "rules", "data", "integrations",
                    "apis", "jobs", "config", "docs", "jira", "glossary", "questions", "repos", "method"):
            if sec not in chk.ids:
                failures.append("report section missing: %s" % sec)
        if chk.external:
            failures.append("report loads external resources: %s" % chk.external[:3])
        for leak in ("s3cr3t", "hunter2", "BEGIN PRIVATE KEY", "@larkspur.example"):
            if leak in text:
                failures.append("report contains sensitive text: %s" % leak)
        print("report  %s (%.0f KB, %d detail templates)" % (path, len(text.encode("utf-8")) / 1024.0, chk.templates))

    if failures:
        print("\nSMOKE TEST FAILED")
        for f in failures:
            print(" - " + f)
        return 1
    print("\nSMOKE TEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main(os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="kb-smoke-")))
