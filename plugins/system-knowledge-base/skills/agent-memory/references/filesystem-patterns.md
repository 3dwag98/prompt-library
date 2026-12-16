# Filesystem patterns for agent context

## A work folder per task

```
work/<task-id>/
  plan.md            goal, definition of done, steps with status, decisions with reasons
  notes.md           findings, each with its source; guesses marked as guesses
  summary.md         the latest handoff summary (context-compaction template)
  out/               offloaded tool outputs, named <label>-<hash>.txt
  handoff/           files exchanged with sub-agents: <worker>/brief.md, <worker>/result.json
  logs/              run and terminal logs
```

Keep it outside the repositories the agent works on, unless the user wants
it versioned with the code.

## plan.md

```markdown
# Goal
<request, definition of done>

# Steps
- [x] 1. Read app/main.py and the refund tests
- [ ] 2. Change the limit constant (in progress)
- [ ] 3. Run tests; commit on branch refund-limit

# Decisions
- 2026-12-16 Limit stays a constant in app/main.py (user: "only touch app/main.py").
```

Update it after every step. Re-read it after every compaction and at the
start of every session.

## Offloading

Offload when an output is larger than a few hundred tokens and the agent
does not need all of it right now. Keep in context: where it is, its size,
first lines, error lines, and the question it answered. The agent reads
parts of the file later with search or line ranges.

## Handoff between agents

* One writer per file. Workers write their own result files; the
  orchestrator never edits them.
* Results in a declared format (JSON with a schema, or Markdown with fixed
  headings), validated before use (`agent-orchestration`).
* Results carry sources (paths and lines, URLs, record ids).

## Discovery instead of preloading

Give the agent: a directory listing with sizes; a search tool; a ranked
map of the code (`context-toolkit map`); an index file per folder
(`README` or `index.md` with one line per file). Then let it pull.

## Naming

* Lower-case, hyphenated, dated where order matters:
  `2026-12-16-refund-limit-findings.md`.
* Content hash in offloaded file names so re-runs do not overwrite
  different outputs.

## Cleanup

* At task end: keep plan, notes, summary; archive or delete `out/` and
  `logs/` after the retention period.
* Never leave credentials or personal data in work files; redact before
  writing.
* Promote durable facts from notes to the fact store; delete the rest.
