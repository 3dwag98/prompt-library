#!/usr/bin/env python3
"""Context toolkit command line. Standard library only; repositories are read, never written.

  ctx.py --repo PATH [--repo PATH ...] <command> [options]
  ctx.py --workspace KB_WORKSPACE <command> [options]

Run 'ctx.py --help' or 'ctx.py <command> --help'."""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "kb-orchestrator", "scripts")))

from kblib.ctx import commands as C  # noqa: E402


def parser():
    p = argparse.ArgumentParser(prog="ctx.py", description="Context engineering toolkit for code estates.")
    p.add_argument("--workspace", "-w", help="knowledge-base workspace (uses all its repositories, its knowledge base and insights)")
    p.add_argument("--repo", "-r", action="append", default=[], help="repository folder (repeatable)")
    p.add_argument("--cache", help="index cache folder for --repo mode (default: ~/.cache/context-toolkit)")
    p.add_argument("--no-refresh", action="store_true", help="use cached indexes as they are")
    p.add_argument("--quiet", "-q", action="store_true")
    sub = p.add_subparsers(dest="cmd", metavar="command")
    for name, (_fn, help_) in C.COMMANDS.items():
        sp = sub.add_parser(name, help=help_, description=help_)
        if name in ("overview", "map", "tree", "search", "def", "refs", "callers", "callees", "trace", "unused", "impact", "task", "pack", "agents-md", "drift"):
            sp.add_argument("--only", help="limit to one repository by name")
        if name == "map":
            sp.add_argument("--budget", type=int, default=1500, help="token budget (default 1500)")
            sp.add_argument("--focus", nargs="*", default=[], help="files or words to centre the map on")
            sp.add_argument("--tests", action="store_true", help="include test files")
            sp.add_argument("--docs", action="store_true", help="include documentation headings")
        elif name == "tree":
            sp.add_argument("--depth", type=int, default=4)
        elif name in ("outline", "deps"):
            sp.add_argument("path")
        elif name == "search":
            sp.add_argument("query")
            sp.add_argument("-k", type=int, default=10)
            sp.add_argument("--no-tests", dest="tests", action="store_false")
        elif name in ("def", "refs", "callers", "callees"):
            sp.add_argument("name")
        elif name == "trace":
            sp.add_argument("src")
            sp.add_argument("dst")
        elif name == "impact":
            sp.add_argument("--ref", help="compare with this commit, branch or tag (default: working tree)")
            sp.add_argument("--staged", action="store_true")
            sp.add_argument("--files", help="comma-separated paths instead of git")
            sp.add_argument("--json", dest="as_json", action="store_true")
        elif name == "task":
            sp.add_argument("task")
            sp.add_argument("--budget", type=int, default=8000)
        elif name == "pack":
            sp.add_argument("--out", required=True, help="output file (outside the repositories)")
            sp.add_argument("--style", choices=["markdown", "xml", "plain"], default="markdown")
            sp.add_argument("--mode", choices=["full", "outline", "map"], default="full", help="full text, signatures only, or file list")
            sp.add_argument("--include", nargs="*", default=[], help="glob patterns to include")
            sp.add_argument("--exclude", nargs="*", default=[], help="glob patterns to exclude")
            sp.add_argument("--budget", type=int, help="token budget: important files first, others degrade to signatures or are listed")
            sp.add_argument("--split", type=int, help="maximum tokens per output part")
            sp.add_argument("--line-numbers", action="store_true")
            sp.add_argument("--no-comments", action="store_true", help="strip comments")
            sp.add_argument("--no-tests", action="store_true")
            sp.add_argument("--no-docs", action="store_true")
            sp.add_argument("--history", type=int, default=0, help="include the last N commits (subjects and files, no authors)")
            sp.add_argument("--diff", help="include the diff against this ref")
            sp.add_argument("--focus", nargs="*", default=[], help="words that raise the priority of matching files under a budget")
        elif name == "agents-md":
            sp.add_argument("--out", help="output folder (default: print)")
        elif name in ("memory-bank", "export"):
            sp.add_argument("--out", required=True, help="output folder (outside the repositories)")
        elif name == "ask":
            sp.add_argument("pack", choices=sorted(C.KP.PACKS))
            sp.add_argument("arg", nargs="?", default="")
        elif name == "changed":
            sp.add_argument("--json", dest="as_json", action="store_true")
        elif name == "tokens":
            sp.add_argument("paths", nargs="*")
    return p


def main(argv=None):
    p = parser()
    a = p.parse_args(argv)
    if not a.cmd:
        p.print_help()
        return 2
    s = C.Session(a.workspace, a.repo, a.cache, refresh=not a.no_refresh, quiet=a.quiet)
    kw = {k: v for k, v in vars(a).items() if k not in ("workspace", "repo", "cache", "no_refresh", "quiet", "cmd")}
    kw["repo"] = kw.pop("only", None)
    out = C.run(s, a.cmd, **kw)
    sys.stdout.write(out + ("\n" if not out.endswith("\n") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
