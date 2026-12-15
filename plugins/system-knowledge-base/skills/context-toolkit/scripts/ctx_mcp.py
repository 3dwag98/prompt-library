#!/usr/bin/env python3
"""Context toolkit as an MCP server over stdio (newline-delimited JSON-RPC 2.0). Standard library only.

  python3 ctx_mcp.py --workspace KB_WORKSPACE
  python3 ctx_mcp.py --repo /path/to/repo [--repo ...] [--cache DIR]

Register it in any MCP-capable agent as a stdio server with the command above. Logs go to stderr."""

import argparse
import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "kb-orchestrator", "scripts")))

from kblib.ctx import commands as C  # noqa: E402

SERVER = {"name": "context-toolkit", "version": "2.0.0"}
MAX_TEXT = 180_000
S, I, B, A = "string", "integer", "boolean", "array"
ONLY = {"only": (S, "limit to one repository by name", False)}

# tool name -> (command, description, {param: (type, description, required[, enum])})
TOOLS = {
    "code_overview": ("overview", "Languages, size, entry points, most depended-on files, import cycles and code markers of each repository.", dict(ONLY)),
    "repo_map": ("map", "Ranked map of the most important definitions (signatures with line numbers) that fits a token budget. Use first to orient.",
                 dict(ONLY, budget=(I, "token budget, default 1500", False), focus=(A, "files or words to centre the map on", False),
                      tests=(B, "include tests", False), docs=(B, "include documentation headings", False))),
    "directory_tree": ("tree", "Directory tree with file counts and token estimates.", dict(ONLY, depth=(I, "depth, default 4", False))),
    "file_outline": ("outline", "Definitions with line spans, imports, importers, tests and markers of one file ('repo/path' or 'path').",
                     {"path": (S, "file path", True)}),
    "search_code": ("search", "Identifier-aware keyword search over code and documents; returns ranked definition-sized chunks with matching lines.",
                    dict(ONLY, query=(S, "words to search for", True), k=(I, "number of results, default 10", False), tests=(B, "include tests, default true", False))),
    "find_definition": ("def", "Where a name (function, class, method, table, resource) is defined.", dict(ONLY, name=(S, "name or Class.method", True))),
    "find_references": ("refs", "Lines where a name is used.", dict(ONLY, name=(S, "name", True), limit=(I, "maximum lines, default 60", False))),
    "find_callers": ("callers", "Functions that call a name.", dict(ONLY, name=(S, "function or method name", True))),
    "find_callees": ("callees", "Functions defined in the repository that a definition calls.", dict(ONLY, name=(S, "function, method or Class.method", True))),
    "call_path": ("trace", "Shortest call path between two functions.", dict(ONLY, src=(S, "from function", True), dst=(S, "to function", True))),
    "file_dependencies": ("deps", "Imports, importers and tests of a file.", {"path": (S, "file path", True)}),
    "unreferenced_code": ("unused", "Definitions nothing else in the repository references (candidates for removal or for framework wiring).", dict(ONLY)),
    "change_impact": ("impact", "Blast radius of a change: definitions touched, dependent code, tests to run and functional knowledge affected.",
                      dict(ONLY, ref=(S, "compare with this commit/branch (default: working tree)", False), staged=(B, "staged changes only", False),
                           files=(S, "comma-separated paths instead of git", False))),
    "task_context": ("task", "Context pack for a task or ticket: relevant code, connected files, tests, notes in code and what the knowledge base says.",
                     dict(ONLY, task=(S, "task or ticket text", True), budget=(I, "token budget, default 8000", False))),
    "pack_repositories": ("pack", "Write repositories into one Markdown/XML/text file (redacted, token-counted, budget-aware). Returns a summary.",
                          dict(ONLY, out=(S, "output file outside the repositories", True), style=(S, "markdown | xml | plain", False, ["markdown", "xml", "plain"]),
                               mode=(S, "full | outline | map", False, ["full", "outline", "map"]), include=(A, "glob patterns", False), exclude=(A, "glob patterns", False),
                               budget=(I, "token budget", False), split=(I, "maximum tokens per part", False), line_numbers=(B, "add line numbers", False),
                               no_comments=(B, "strip comments", False), no_tests=(B, "leave tests out", False), no_docs=(B, "leave documents out", False),
                               history=(I, "include last N commits", False), diff=(S, "include diff against ref", False), focus=(A, "priority words", False))),
    "agent_instructions": ("agents-md", "AGENTS.md text for a repository: purpose, layout, commands, where to start, conventions, risky areas, do-nots.", dict(ONLY)),
    "instruction_drift": ("drift", "Paths and commands in existing instruction files that no longer exist.", dict(ONLY)),
    "knowledge_pack": ("ask", "Knowledge-base pack (workspace only): overview, entity, search, ticket, feature, debug, files, tests.",
                       {"pack": (S, "pack name", True, sorted(C.KP.PACKS)), "arg": (S, "entity id, words, ticket text or file paths", False)}),
    "stale_knowledge": ("changed", "Knowledge-base entries whose cited code changed since the knowledge base was built (workspace only).", {}),
    "estimate_tokens": ("tokens", "Estimated tokens of files, or of whole repositories when no path is given.", {"paths": (A, "file paths", False)}),
    "refresh_index": ("index", "Re-index changed files (incremental). Call after editing code during a session.", {}),
}


def schema(params):
    props, req = {}, []
    for k, spec in params.items():
        t, desc, required = spec[0], spec[1], spec[2]
        p = {"type": t, "description": desc}
        if t == A:
            p["items"] = {"type": S}
        if len(spec) > 3:
            p["enum"] = spec[3]
        props[k] = p
        if required:
            req.append(k)
    out = {"type": "object", "properties": props, "additionalProperties": False}
    if req:
        out["required"] = req
    return out


class Server(object):
    def __init__(self, session):
        self.s = session

    def call(self, name, args):
        if name not in TOOLS:
            raise ValueError("unknown tool %s" % name)
        cmd = TOOLS[name][0]
        kw = dict(args or {})
        kw["repo"] = kw.pop("only", None)
        if name == "refresh_index":
            self.s._idx.clear()
            self.s._search.clear()
            self.s._kb = None
            self.s._ins = None
            self.s.refresh = True
        if name == "agent_instructions":
            kw["out"] = None
        text = C.run(self.s, cmd, **kw)
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT] + "\n... [truncated: %d more characters; narrow the request or lower the budget]" % (len(text) - MAX_TEXT)
        return text

    def handle(self, msg):
        mid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "initialize":
            return self.ok(mid, {"protocolVersion": params.get("protocolVersion") or "2025-06-18", "capabilities": {"tools": {"listChanged": False}},
                                 "serverInfo": SERVER,
                                 "instructions": "Code navigation and context packing for the configured repositories. Start with repo_map or code_overview, "
                                                 "then search_code / find_definition / file_outline; use task_context for a ticket and change_impact before "
                                                 "committing. Repositories are read-only."})
        if method in ("notifications/initialized", "notifications/cancelled") or mid is None:
            return None
        if method == "ping":
            return self.ok(mid, {})
        if method == "tools/list":
            return self.ok(mid, {"tools": [{"name": n, "description": d, "inputSchema": schema(p)} for n, (_c, d, p) in TOOLS.items()]})
        if method == "tools/call":
            try:
                text = self.call(params.get("name"), params.get("arguments") or {})
                return self.ok(mid, {"content": [{"type": "text", "text": text}], "isError": False})
            except SystemExit as e:
                return self.ok(mid, {"content": [{"type": "text", "text": str(e)}], "isError": True})
            except Exception as e:  # report, keep serving
                sys.stderr.write(traceback.format_exc())
                return self.ok(mid, {"content": [{"type": "text", "text": "%s: %s" % (type(e).__name__, e)}], "isError": True})
        if method in ("resources/list", "prompts/list"):
            return self.ok(mid, {method.split("/")[0]: []})
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found: %s" % method}}

    @staticmethod
    def ok(mid, result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace", "-w")
    p.add_argument("--repo", "-r", action="append", default=[])
    p.add_argument("--cache")
    a = p.parse_args(argv)
    session = C.Session(a.workspace, a.repo, a.cache, refresh=True, quiet=True)
    srv = Server(session)
    stdin = sys.stdin.buffer if hasattr(sys.stdin, "buffer") else sys.stdin
    for raw in stdin:
        line = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            if isinstance(msg, list):
                out = [r for r in (srv.handle(m) for m in msg) if r is not None] or None
            else:
                out = srv.handle(msg)
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
