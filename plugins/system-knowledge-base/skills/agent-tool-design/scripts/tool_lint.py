#!/usr/bin/env python3
"""Lint tool definitions the way an agent experiences them.

Input: a JSON file with tool definitions in any common shape
  * [{"name", "description", "inputSchema"}]                 (MCP tools/list)
  * [{"name", "description", "input_schema"}]
  * [{"type": "function", "function": {"name", "description", "parameters"}}]
  * {"tools": [...]} or {"result": {"tools": [...]}}
or a live MCP server over stdio:  --mcp "python3 server.py --flag"

Checks per tool: name (allowed characters, length, verb-object, consistent
style), description (present, says what it returns and when to use it, not
too long), parameters (described, typed, required declared, enums for small
choices, units and formats for times, sizes and dates, defaults stated,
not too many), and across tools: overlapping descriptions, the same concept
under different parameter names, mixed naming styles, total token cost.

Usage: tool_lint.py <tools.json> | --mcp "<command>"  [--json] [--min-score 0.75]
Python 3.8+, standard library only.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "context-engineering", "scripts"))
import ctxio as C  # noqa: E402

NAME_OK = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
VERBS = set("""get list find search read write create update delete remove add set run execute send fetch query check validate
compute estimate summarize summarise generate build open close start stop cancel move copy rename upload download analyze analyse
explain compare map trace pack export import refresh index describe inspect resolve lookup count apply plan diff merge""".split())
WHEN = re.compile(r"\b(?:use|call)\b[^.]{0,40}?\b(?:when|to|for|if|before|after|at|on|first|instead|during)\b|\bwhen you (?:need|want|know)\b|\bhelpful (?:when|for)\b|\bprefer\b", re.I)
RETURNS = re.compile(r"\b(returns?|lists?|gives?|outputs?|yields?|responds? with|produces?|shows?)\b", re.I)
NOT_WHEN = re.compile(r"\b(do not use|don't use|not for|instead use|use .* instead|rather than|not suitable)\b", re.I)
UNIT_NAMES = re.compile(r"(time|timeout|delay|duration|interval|size|limit|max|min|age|ttl|date|since|until|start|end|budget|count)", re.I)
UNIT_WORDS = re.compile(r"\b(ms|milliseconds?|seconds?|minutes?|hours?|days?|bytes?|kb|mb|tokens?|iso[ -]?8601|yyyy|utc|items?|lines?|rows?|results?|characters?|percent|%)\b", re.I)
SYNONYMS = [{"repo", "repository", "repo_name", "repository_name"}, {"path", "file", "file_path", "filepath", "filename"},
            {"query", "q", "search", "term", "keywords"}, {"limit", "max_results", "top_k", "k", "count", "n"},
            {"id", "identifier", "key"}, {"budget", "max_tokens", "token_budget"}]


def normalise(raw):
    if isinstance(raw, dict):
        raw = raw.get("tools") or (raw.get("result") or {}).get("tools") or []
    out = []
    for t in raw:
        if not isinstance(t, dict):
            continue
        if t.get("type") == "function" and isinstance(t.get("function"), dict):
            f = t["function"]
            out.append({"name": f.get("name", ""), "description": f.get("description", ""), "schema": f.get("parameters") or {}})
        else:
            out.append({"name": t.get("name", ""), "description": t.get("description", ""),
                        "schema": t.get("inputSchema") or t.get("input_schema") or t.get("parameters") or {}})
    return out


def from_mcp(command, timeout=60):
    reqs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                                                                           "clientInfo": {"name": "tool-lint", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    res = subprocess.run(shlex.split(command), input="".join(json.dumps(r) + "\n" for r in reqs), capture_output=True, text=True, timeout=timeout)
    for line in res.stdout.splitlines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("id") == 2:
            return normalise(msg.get("result", {}).get("tools", []))
    raise SystemExit("No tools/list answer from: %s\n%s" % (command, res.stderr[-800:]))


def style(name):
    if "-" in name:
        return "kebab"
    if "_" in name:
        return "snake"
    if re.search(r"[a-z][A-Z]", name):
        return "camel"
    return "flat"


def name_parts(name):
    return [p.lower() for p in re.split(r"[_\-]|(?<=[a-z])(?=[A-Z])", name) if p]


def lint_tool(t):
    issues = []
    pen = 0.0

    def issue(sev, msg, weight):
        nonlocal pen
        issues.append({"severity": sev, "message": msg})
        pen += weight

    name, desc, schema = t["name"], (t["description"] or "").strip(), t["schema"] or {}
    if not NAME_OK.match(name or ""):
        issue("high", "name must be 1-64 characters of letters, digits, '_' or '-'", 0.25)
    parts = name_parts(name)
    if parts and parts[0] not in VERBS and (len(parts) < 2 or parts[-1] not in VERBS):
        issue("low", "name does not start with a verb (verb_object names route better: search_code, get_order)", 0.05)
    if not desc:
        issue("high", "no description: the agent cannot know when to use it", 0.4)
    else:
        if len(desc) < 60:
            issue("medium", "description is very short (%d characters); say what it returns and when to use it" % len(desc), 0.15)
        if not RETURNS.search(desc):
            issue("medium", "description does not say what the tool returns", 0.1)
        if not WHEN.search(desc):
            issue("medium", "description does not say when to use it", 0.1)
        if len(desc) > 1500:
            issue("low", "description is long (~%d tokens); move detail into parameter descriptions" % C.estimate_tokens(desc), 0.05)
        if not NOT_WHEN.search(desc):
            issue("info", "consider saying when not to use it, or which tool to use instead", 0.0)
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    if schema and schema.get("type") not in (None, "object"):
        issue("medium", "input schema should be an object", 0.1)
    if len(props) > 8:
        issue("medium", "%d parameters; split the tool or group options" % len(props), 0.1)
    for p, spec in props.items():
        spec = spec if isinstance(spec, dict) else {}
        pd = (spec.get("description") or "").strip()
        if not pd:
            issue("medium", "parameter '%s' has no description" % p, 0.06)
        if not spec.get("type") and not spec.get("enum") and not spec.get("anyOf") and not spec.get("oneOf"):
            issue("low", "parameter '%s' has no type" % p, 0.03)
        if UNIT_NAMES.search(p) and spec.get("type") in ("integer", "number", "string") and not UNIT_WORDS.search(pd + " " + p) and not spec.get("format"):
            issue("low", "parameter '%s' needs a unit or format (seconds? tokens? ISO date?)" % p, 0.03)
        if p not in required and "default" not in spec and not re.search(r"\bdefault\b", pd, re.I):
            issue("info", "optional parameter '%s' does not state its default" % p, 0.0)
        if spec.get("type") == "boolean" and re.match(r"^(no|not|disable|skip)[_A-Z-]", p):
            issue("low", "boolean '%s' is phrased negatively; prefer a positive name" % p, 0.02)
        if spec.get("type") == "string" and not spec.get("enum") and re.search(r"\b(one of|either|must be (?:'|\")?\w+(?:'|\")? or)\b", pd, re.I):
            issue("low", "parameter '%s' lists allowed values in prose; use an enum" % p, 0.03)
    for r in required:
        if props and r not in props:
            issue("high", "required parameter '%s' is not defined" % r, 0.1)
    return {"name": name, "score": round(max(0.0, 1.0 - pen), 2), "tokens": C.estimate_tokens(json.dumps(t)), "issues": issues}


def lint_set(tools):
    per = [lint_tool(t) for t in tools]
    coll = []
    styles = {}
    for t in tools:
        styles.setdefault(style(t["name"]), []).append(t["name"])
    if len([s for s in styles if s != "flat"]) > 1:
        coll.append({"severity": "low", "message": "mixed naming styles: %s" % "; ".join("%s (%s)" % (k, ", ".join(v[:3])) for k, v in styles.items())})
    words = [(t["name"], set(C.content_words(t["description"] or ""))) for t in tools]
    for i in range(len(words)):
        for j in range(i + 1, len(words)):
            sim = C.jaccard(words[i][1], words[j][1])
            if sim >= 0.5:
                coll.append({"severity": "medium", "message": "'%s' and '%s' have overlapping descriptions (%d%%): merge them or say when to use each"
                             % (words[i][0], words[j][0], sim * 100)})
    used = {}
    for t in tools:
        for p in (t["schema"] or {}).get("properties", {}) or {}:
            used.setdefault(p.lower(), set()).add(t["name"])
    for group in SYNONYMS:
        present = sorted(g for g in group if g in used)
        if len(present) > 1:
            coll.append({"severity": "low", "message": "the same concept has several parameter names: %s" % ", ".join(
                "%s (%s)" % (g, ", ".join(sorted(used[g])[:3])) for g in present)})
    total = sum(p["tokens"] for p in per)
    if total > 8000:
        coll.append({"severity": "medium", "message": "definitions cost ~%d tokens on every call; load tools per phase" % total})
    score = sum(p["score"] for p in per) / float(len(per) or 1)
    return {"tools": len(per), "tokens": total, "score": round(score, 3), "per_tool": per, "collection": coll}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lint tool definitions.")
    ap.add_argument("tools", nargs="?")
    ap.add_argument("--mcp", help="command that starts an MCP server over stdio")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-score", type=float)
    a = ap.parse_args(argv)
    if a.mcp:
        tools = from_mcp(a.mcp)
    elif a.tools:
        with open(a.tools, encoding="utf-8") as fh:
            tools = normalise(json.load(fh))
    else:
        ap.error("give a tools JSON file or --mcp")
    r = lint_set(tools)
    if a.json:
        print(json.dumps(r, indent=2))
    else:
        print("%d tools, ~%d tokens of definitions, score %.2f" % (r["tools"], r["tokens"], r["score"]))
        for c in r["collection"]:
            print("  [%s] %s" % (c["severity"], c["message"]))
        for p in sorted(r["per_tool"], key=lambda x: x["score"]):
            shown = [i for i in p["issues"] if i["severity"] != "info"]
            if not shown:
                continue
            print("\n%s  (score %.2f, ~%d tokens)" % (p["name"], p["score"], p["tokens"]))
            for i in shown:
                print("  [%s] %s" % (i["severity"], i["message"]))
    if a.min_score is not None and r["score"] < a.min_score:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
