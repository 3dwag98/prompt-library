---
name: context-toolkit
description: Context engineering for large and multi-repository codebases - builds a code index (symbols, references, calls, imports, ranks) and answers with exactly the context a task needs - a ranked repository map within a token budget, file outlines, identifier-aware search, definitions, references, callers, callees and call paths, change impact (blast radius, tests to run, business rules affected), task packs for a ticket, repository packs for long-context models (redacted, token-counted, budget-aware), AGENTS.md generation with drift checks, memory-bank files, and knowledge-base packs. Command line and MCP server; standard-library Python. Use whenever an agent or engineer must understand, navigate, change or review code it has not seen, or hand code to another model.
---

# Context toolkit

Agents fail on large codebases for one reason: the wrong context. Reading
files one by one wastes the window; pasting a whole repository drowns the
signal. This toolkit gives the right slice for the question: the few
definitions everything depends on, the files a ticket touches, the tests a
change needs, the business rules behind the code.

It works on any repository folder, and much better on a knowledge-base
workspace built by the orchestrator, where the code is linked to
capabilities, processes, rules, lifecycles and risks.

## Run it

```bash
T=<this skill folder>/scripts
python3 $T/ctx.py --repo /path/to/repo <command> [options]           # one or more --repo
python3 $T/ctx.py --workspace /path/to/kb-workspace <command> ...      # every repository in the workspace + its knowledge base
python3 $T/ctx_mcp.py --workspace /path/to/kb-workspace                # the same, as an MCP server over stdio
```

Python 3.8 or later, standard library only. Repositories are read, never
written: indexes live in the workspace (`ctx/`) or in
`~/.cache/context-toolkit` (override with `--cache` or
`CONTEXT_TOOLKIT_CACHE`), and every output path inside an analysed
repository is refused. The first command indexes; later ones re-read only
changed files.

## Commands

| Need | Command |
|---|---|
| Orient in an unknown codebase | `overview`, then `map --budget 1500` (add `--focus <file or word> ...` to centre it) |
| See one file without reading it | `outline <path>` (definitions with line spans, imports, importers, tests, markers) |
| Find code by meaning-ish words | `search "refund approval limit" -k 10` (splits camelCase and snake_case, ranks definitions) |
| Navigate | `def <name>`, `refs <name>`, `callers <name>`, `callees <name>`, `trace <from> <to>`, `deps <path>` |
| Start a ticket | `task "<ticket text>" --budget 8000` (relevant code, neighbours, tests, notes in code, knowledge-base context) |
| Before committing or reviewing | `impact` (working tree), `impact --ref main`, `impact --files a,b` (definitions touched, dependents, tests to run, functional knowledge affected) |
| Hand code to another model | `pack --out /tmp/x.md [--style xml|plain] [--mode outline] [--budget N] [--split N] [--focus words] [--no-comments] [--history N] [--diff ref]` |
| Instructions for coding agents | `agents-md --out <folder>` (purpose, layout, commands from manifests and CI, start-here files, conventions, risky areas, do-nots), `drift` (stale paths and commands in existing instruction files) |
| Long-running work | `memory-bank --out <folder>` (project brief, product and system patterns, tech context, active context, progress) |
| Ask the knowledge base | `ask overview`, `ask entity BR-...`, `ask search "<words>"`, `ask ticket "<text>"`, `ask feature "<text>"`, `ask debug "<symptom>"`, `ask files "<paths>"`, `ask tests <system>` |
| Share the knowledge base with tools | `export --out <folder>` (Markdown per collection, `lookup.json`, `llms.txt`) |
| Is the knowledge base still current? | `changed` (knowledge citing code changed since the build) |
| Budgeting | `tokens [paths]` (estimated) |

Add `--only <repo>` to limit a command to one repository in a workspace.

## How it decides what matters

* **Index.** Python is parsed with the standard syntax tree (exact
  definitions, spans, docstrings, calls). Java, Kotlin, Scala, C#,
  JavaScript, TypeScript, Go, Rust, Ruby, PHP, C/C++, SQL, Terraform, shell
  and Markdown headings use language patterns with brace or indentation
  matching (marked `pattern` in outlines). Imports are resolved per
  language. Markers such as `TODO`, `FIXME`, `INVARIANT`, `CONTRACT`,
  `SECURITY` are kept.
* **Rank.** Files form a weighted graph: an edge for every use of a name
  defined in another file (long, specific names weigh more than `get` or
  `run`; references stay within a language family) and for every import.
  A PageRank over that graph, optionally restarted from focus files or
  words, ranks files; definitions inherit rank from the files that use
  them.
* **Budget.** Maps are fitted to the budget by binary search over the ranked
  definitions. Packs under a budget take files in importance order and
  degrade each file from full text to signatures only to "listed".
* **Safety.** Secret-looking values are redacted in every output; secret
  stores (`.env`, key files, credential files, Terraform state) are never
  packed; git is used read-only and without author information.

## Use it from any agent

* **Command line:** any agent with a shell runs `ctx.py` directly. Put the
  `map` output and the `task` pack at the start of the work, and `impact`
  before finishing.
* **MCP:** register `python3 <skill>/scripts/ctx_mcp.py --workspace <ws>`
  (or `--repo <path>`) as a stdio server in the agent's MCP configuration.
  Tools: `code_overview`, `repo_map`, `directory_tree`, `file_outline`,
  `search_code`, `find_definition`, `find_references`, `find_callers`,
  `find_callees`, `call_path`, `file_dependencies`, `unreferenced_code`,
  `change_impact`, `task_context`, `pack_repositories`, `agent_instructions`,
  `instruction_drift`, `knowledge_pack`, `stale_knowledge`,
  `estimate_tokens`, `refresh_index`.
* **Files:** `agents-md`, `memory-bank` and `export` write plain Markdown that
  any agent reads; copy the generated `AGENTS.md` into a repository only
  through your normal review process.

See `references/recipes.md` for step-by-step uses (onboarding, a ticket, a
bug, a feature, a review, a refactor, a long-context hand-off) and how to
read the outputs.

## Limits (say them when they matter)

* Calls and references outside Python are found by patterns: calls through
  interfaces, dependency injection, reflection, events or another repository
  are not followed by `trace` (the knowledge base's integrations cover
  cross-repository links).
* `unused` lists candidates: framework entry points, configuration-wired code
  and other repositories can still use them.
* Token counts are estimates (about 5-10% of common tokenizers).

## Related skills

`context-engineering` (principles and a router), `context-budgeting` (fitting a
pack into a window and keeping prefixes cacheable), `context-compaction`
(summaries and handoffs), `agent-tool-design` (lints this server's own tool
list: `tool_lint.py --mcp "python3 scripts/ctx_mcp.py --repo <path>"`).
