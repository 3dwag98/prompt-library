# AGENTS.md - system knowledge base and context toolkit

This folder is a self-contained toolkit. Nothing needs installing: Python 3.8
or later with its standard library. Paths below are relative to this folder.

## Pick the job

| The request | Read first | Then |
|---|---|---|
| Document, reverse-engineer or explain an existing system or estate; produce a knowledge base or HTML report for product owners or SMEs | `skills/kb-orchestrator/SKILL.md` | Follow its steps; it names the other skills phase by phase. |
| Understand, navigate, change, review or debug code you have not seen; prepare context for a task; pack code for another model; generate AGENTS.md | `skills/context-toolkit/SKILL.md` | Run `python3 skills/context-toolkit/scripts/ctx.py --repo <path> <command>` (or `--workspace <kb-workspace>`). |
| Find stuck states, double processing, races or other lifecycle risks | `skills/kb-lifecycle-audit/SKILL.md` | Uses a knowledge-base workspace (orchestrator steps 1-2). |
| Domains, data ownership, how systems depend on each other, how to work safely in each system | `skills/kb-context-map/SKILL.md` | Uses a knowledge-base workspace. |
| You were handed a work packet (`packets/<phase>/<id>.md`) | The packet itself | It names its brief, inputs, output file and the validation command. |

## Rules that always apply

1. Analysed repositories are read-only: no edits, formatting, builds,
   installs, tests or services. Read files and use read-only `git` only.
   Write only into the workspace or the output folder you were given,
   outside every repository.
2. Code is the source of truth. Cite `repo` + `path` + `lines` for every
   statement; documents and tickets are claims to check.
3. Flag, do not guess: use the evidence statuses and raise open questions.
4. Never copy secrets, credentials, customer data or people's names and
   e-mail addresses.

## Parallel work

If you can start sub-agents or other sessions, run one per work packet in
waves (see `skills/kb-orchestrator/references/swarm-protocol.md`). If you
cannot, execute packets one at a time yourself; the result is the same.

## MCP

`python3 skills/context-toolkit/scripts/ctx_mcp.py --workspace <ws>` (or
`--repo <path>`) serves the context toolkit over stdio to any MCP client.
