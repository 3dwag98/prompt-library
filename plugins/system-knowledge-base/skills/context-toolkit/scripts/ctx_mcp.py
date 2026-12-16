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
    "code_overview": ("overview", "Returns languages, size, entry points, the most depended-on files, import cycles and TODO/FIXME-style markers of each repository. Use first on an unfamiliar codebase, before repo_map.", dict(ONLY)),
    "repo_map": ("map", "Returns a ranked map of the most important definitions (signatures with line numbers) that fits a token budget. Use to orient in a codebase or around given files or words; use file_outline for one file.",
                 dict(ONLY, budget=(I, "token budget, default 1500", False), focus=(A, "files or words to centre the map on", False),
                      tests=(B, "include tests", False), docs=(B, "include documentation headings", False))),
    "directory_tree": ("tree", "Returns the directory tree with file counts and token estimates per folder. Use to see how a repository is laid out and where the bulk of the code is; use repo_map to see what matters.", dict(ONLY, depth=(I, "folder levels to show, default 4", False))),
    "file_outline": ("outline", "Returns the definitions with line spans, imports, importers, tests and markers of one file ('repo/path' or 'path'). Use instead of reading a whole file when you need its structure.",
                     {"path": (S, "file path", True)}),
    "search_code": ("search", "Returns ranked definition-sized chunks of code and documents matching words (splits camelCase and snake_case). Use when you know what the code does but not its name; use find_definition when you know the name.",
                    dict(ONLY, query=(S, "words to search for", True), k=(I, "number of results, default 10", False), tests=(B, "include tests, default true", False))),
    "find_definition": ("def", "Returns where a name (function, class, method, table, cloud resource) is defined, with file, line span and signature. Use when you know the name and need its location.", dict(ONLY, name=(S, "name or Class.method", True))),
    "find_references": ("refs", "Returns the lines where a name is used across the repositories. Use before renaming or changing a definition; use find_callers for call sites only.", dict(ONLY, name=(S, "name", True), limit=(I, "maximum lines, default 60", False))),
    "find_callers": ("callers", "Returns the functions that call a given function or method, with file and line. Use to see who depends on a function before changing its behaviour.", dict(ONLY, name=(S, "function or method name", True))),
    "find_callees": ("callees", "Returns the functions defined in the repositories that a given definition calls. Use to understand what a function does without reading every callee.", dict(ONLY, name=(S, "function, method or Class.method", True))),
    "call_path": ("trace", "Returns the shortest call path between two functions, if one exists in the indexed code. Use to explain how an entry point reaches a piece of logic.", dict(ONLY, src=(S, "from function", True), dst=(S, "to function", True))),
    "file_dependencies": ("deps", "Returns the imports, importers and related tests of one file. Use to see what a file depends on and what would be affected by changing it.", {"path": (S, "file path", True)}),
    "unreferenced_code": ("unused", "Returns definitions that nothing else in the repository references. Use when cleaning up code; treat results as candidates, since frameworks may call them by convention.", dict(ONLY)),
    "change_impact": ("impact", "Returns the blast radius of a change: definitions touched, dependent code, tests to run and knowledge-base entries affected. Use before committing or reviewing a change (git working tree by default, or given files).",
                      dict(ONLY, ref=(S, "compare with this commit/branch (default: working tree)", False), staged=(B, "staged changes only", False),
                           files=(S, "comma-separated paths instead of git", False))),
    "task_context": ("task", "Returns a context pack for a task or ticket within a token budget: relevant code, connected files, tests, notes in code and what the knowledge base says. Use at the start of a task instead of exploring file by file.",
                     dict(ONLY, task=(S, "task or ticket text", True), budget=(I, "token budget, default 8000", False))),
    "pack_repositories": ("pack", "Writes repositories into one Markdown, XML or text file (secrets redacted, token-counted, fitted to a budget) and returns a summary. Use to hand a codebase to a long-context model or another tool; not for answering questions (use task_context).",
                          dict(ONLY, out=(S, "output file outside the repositories", True), style=(S, "markdown | xml | plain", False, ["markdown", "xml", "plain"]),
                               mode=(S, "full | outline | map", False, ["full", "outline", "map"]), include=(A, "glob patterns", False), exclude=(A, "glob patterns", False),
                               budget=(I, "token budget for the whole pack (default: no limit)", False), split=(I, "maximum tokens per output part (default: one part)", False), line_numbers=(B, "add line numbers", False),
                               no_comments=(B, "strip comments", False), no_tests=(B, "leave tests out", False), no_docs=(B, "leave documents out", False),
                               history=(I, "include the last N commits, default 0", False), diff=(S, "include diff against ref", False), focus=(A, "priority words", False))),
    "agent_instructions": ("agents-md", "Returns AGENTS.md text for a repository: purpose, layout, build and test commands, where to start, conventions, risky areas and do-nots. Use to create or refresh agent instructions; check existing ones with instruction_drift.", dict(ONLY)),
    "instruction_drift": ("drift", "Returns paths and commands mentioned in existing agent instruction files (AGENTS.md and similar) that no longer exist in the repository. Use to find stale instructions.", dict(ONLY)),
    "knowledge_pack": ("ask", "Returns a knowledge-base pack (workspace mode only): overview, entity, search, ticket, feature, debug, files or tests. Use when you need the functional meaning of code: capabilities, processes, rules, lifecycles, risks.",
                       {"pack": (S, "pack name", True, sorted(C.KP.PACKS)), "arg": (S, "entity id, words, ticket text or file paths", False)}),
    "stale_knowledge": ("changed", "Returns knowledge-base entries whose cited code changed since the knowledge base was built (workspace mode only). Use to decide what to re-verify after code changes.", {}),
    "estimate_tokens": ("tokens", "Returns estimated token counts of files, or of whole repositories when no path is given. Use to plan what fits in a context before reading or packing.", {"paths": (A, "file paths", False)}),
    "refresh_index": ("index", "Re-indexes changed files incrementally and returns what changed. Use after editing code during a session so maps, search and impact see the edits.", {}),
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
