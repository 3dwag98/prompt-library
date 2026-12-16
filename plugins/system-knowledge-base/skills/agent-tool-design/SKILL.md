---
name: agent-tool-design
description: Design the tools agents call - names and descriptions an agent can route on (what it returns, when to use it, when not), input schemas with types, units, enums and defaults, response formats sized for a context window (concise by default, detail on request, pagination, pointers to files), error messages that say how to recover, consolidating many narrow tools into fewer clear ones, per-phase tool sets, and MCP server design. Includes a linter for tool definitions in MCP, function-calling or plain JSON form, or straight from a running MCP server. Use when building or reviewing tools or an MCP server, when agents pick the wrong tool, misuse parameters or drown in tool output.
---

# Agent tool design

A tool is a contract with a reader who has never seen your code and decides
in one pass, from a name and a few sentences, whether to call it. Design for
that reader.

## Names

* `verb_object`, one style across the set: `search_code`, `get_order`,
  `list_refunds`. Letters, digits, `_` and `-` only, at most 64 characters
  (MCP clients enforce this).
* Distinct verbs for distinct actions: `get` (one item by id), `list`
  (filtered collection), `search` (ranked by relevance), `create`,
  `update`, `delete`.
* Prefix by domain when several servers are loaded together
  (`billing_get_invoice`, `crm_get_contact`).

## Descriptions

The first sentence says **what it returns**; the second says **when to use
it**; a third, if needed, says **when not to and what to use instead**.

> Returns one order with its lines and status. Use when you know the order
> id; to find ids, use `search_orders`.

Put formats, limits and examples in the parameter descriptions, not in the
tool description.

## Parameters

* Every parameter described, typed, with units and formats
  (`timeout_seconds`, ISO 8601 dates, "tokens", "rows").
* Enums for small closed sets, not prose ("one of ...").
* Defaults stated for every optional parameter.
* Positive boolean names (`include_tests`, not `no_tests`).
* The same concept has the same name everywhere (`repo`, not `repo` here and
  `repository` there).
* More than about eight parameters: split the tool or group options.

## Responses

* **Concise by default.** Return what the next step needs; offer a
  `detail` or `format` option for more.
* **Sized for a window.** Cap results; paginate with a cursor; for large
  payloads write a file and return its path, size and a preview.
* **Human-meaningful identifiers** next to opaque ids (`ORD-1001 (Acme,
  3 lines)`).
* **Stable shape** (same fields every time) so the agent can rely on it.

## Errors

An error is an instruction to the agent. Say what was wrong, with the value
received, and what to do:

> `order_id 'ACME-7' not found. Order ids look like 'ORD-1001'. Use
> search_orders with the customer name to find it.`

Never return a bare stack trace; never fail silently with an empty result
that looks like "nothing found".

## Fewer, better tools

Every loaded tool costs tokens on every call and is one more wrong choice.

* Merge tools that differ only by a filter into one with a parameter.
* Prefer one tool that does a task (`schedule_meeting`) over three the agent
  must chain (`list_users`, `list_events`, `create_event`) when the chain is
  always the same.
* Remove tools the agent never uses (check your logs); load others per
  phase.
* Sometimes the best tool set is small and general (read files, run a
  command, search) plus a few domain tools, because the model is good at
  composing general tools and bad at choosing among many similar ones.

## Lint

```bash
L=<skills>/agent-tool-design/scripts/tool_lint.py
python3 $L tools.json                          # MCP, function-calling or plain JSON definitions
python3 $L --mcp "python3 my_server.py"        # ask a running MCP server for its tools
python3 $L tools.json --min-score 0.85         # gate in CI
```

It scores each tool (name, description, parameters) and the set (overlaps,
inconsistent parameter names, mixed naming styles, total definition cost).
The context toolkit's own MCP server is linted this way.

## Test with agents

Static checks find missing parts; only agents find confusing ones.

1. Write 20-50 realistic requests, each with the tool (and arguments) a
   good agent would choose.
2. Run them; record the chosen tool, arguments, errors and retries.
3. Fix the descriptions or schemas where choices go wrong; re-run.
4. Keep the set as a regression suite (`agent-evaluation`).

`references/tool-checklist.md` is the review checklist, including MCP
server specifics.
