# Context toolkit recipes

`ctx` below means `python3 <skill>/scripts/ctx.py --workspace <ws>` (or
`--repo <path>`). With MCP, use the tool of the same purpose.

## First hour in an unknown estate

1. `ctx overview`: languages, size, entry points, most depended-on files,
   cycles, markers.
2. `ctx map --budget 2000`: the definitions the rest of the code leans on.
   Read them before anything else.
3. `ctx ask overview` (workspace): systems, capabilities, processes, risks,
   open questions.
4. `ctx tree --depth 3 --only <repo>` when the layout matters.

## Starting a ticket

1. `ctx task "<ticket title and description>" --budget 8000`.
2. Read "Not confirmed in code" first: those statements need an owner's
   check before you build on them.
3. Use `outline` and `callers` on the top files; `ask entity <id>` on the
   rules and lifecycles the pack lists.
4. Before finishing: `ctx impact` and run the tests it lists.

## Investigating a bug

1. `ctx ask debug "<symptom>"`: matching risk findings with their failing
   sequence and production checks, lifecycles, flows, integrations and
   their error handling, jobs, configuration.
2. `ctx search "<error text or domain words>"`, then `callers` / `trace`
   from the entry point to the failing code.
3. `ctx impact --files <file>` to see who else is affected by a fix.

## Building a feature

1. `ctx ask feature "<feature>"`: similar existing features (reuse their
   pattern), integration points, data and lifecycles, conventions,
   extension points, rules and decisions to respect.
2. `ctx map --focus <words from the feature>` to centre the map.
3. Follow the system's change guide (Engineering guide in the report, or
   the generated AGENTS.md).

## Reviewing a change

1. `ctx impact --ref <base branch>`: definitions touched, dependents,
   tests to run, functional knowledge affected (capabilities, processes,
   rules, APIs, lifecycles, risks).
2. For each affected rule or lifecycle: `ctx ask entity <id>` and check
   the change keeps its invariants.

## Refactoring

1. `ctx deps <file>` and `ctx callers <name>` for every definition you move.
2. `ctx unused --only <repo>` for candidates; confirm none is wired by a
   framework, configuration or another repository (`ctx refs <name>` across
   the workspace).
3. `ctx overview` lists import cycles to break.

## Handing code to a long-context model

* Whole repository, best effort within a window:
  `ctx pack --out /tmp/pack.md --budget 150000 --focus <topic words>`.
* Structure only: `--mode outline` (imports and signatures; about a tenth of
  the size).
* Very large estates: `--split 100000` writes numbered parts, each with its
  own header.
* For change review: `--diff <base> --history 20`.
* XML style (`--style xml`) wraps every file in `<file path=...>` elements,
  which some models follow more reliably.

## Keeping agents' instructions current

* `ctx agents-md --out <folder>` per repository; review the draft, keep the
  sections people need, commit through normal review.
* `ctx drift` on a schedule: it lists paths and `npm run` / `make` commands
  mentioned in existing instruction files that no longer exist.
* `ctx changed` after merges: knowledge-base entries whose cited code changed,
  so the right phases can be re-run.

## Reading the outputs

* Map lines are `line  signature`; `...` marks skipped definitions between
  shown ones.
* Search results show `path:start-end  definition (score; matched terms)`
  then matching lines.
* Impact lists dependents with the reason (`imports x` or `uses Name`).
* Knowledge-base lines carry their status; anything other than CONFIRMED or
  CORROBORATED is marked "confirm before relying on it".
