---
name: agent-harness
description: Design and run the scaffolding around an agent - the loop, tools, sandbox, logs, permissions and acceptance rules - including unattended improvement loops where an agent iterates on code, prompts or configuration against a metric, and hosted agents that run in remote sandboxes. Use when building or reviewing an agent loop, letting an agent optimise something overnight, deciding what an agent may change, guarding against metric gaming, or planning sandboxed background agents. Ships a tamper-evident experiment ledger with acceptance gates.
---

# Agent harness

The model decides what to do next; the harness decides what is possible,
what is remembered, what counts as success and what happens when things go
wrong. Most reliability problems blamed on the model are harness problems:
an unbounded loop, a metric the agent can edit, a log that disappears with
the context window, a permission that was never meant to be granted.

## 1. Draw the boundary first

Write down, before any code:

| Question | Typical answer |
|---|---|
| What may the agent **change**? | The files or settings under test (the editable surface) |
| What must it **never change**? | Evaluation code, test data, metric definitions, the harness itself (the locked surface) |
| What may it **run**? | An allowlist of commands; network rules; time and cost caps |
| What does it **see** each turn? | System prompt, task brief, tool results, the ledger summary |
| What **outlives** a turn? | Files, the ledger, memory - never just the context window |
| Who **approves** what? | Irreversible or outward actions need a human or a stricter gate |
| When does it **stop**? | Success criterion, budget, plateau, or an unrecoverable error |

If the editable and locked surfaces overlap, the loop will eventually
optimise the measurement instead of the system. Make the locked surface
unwritable where you can (read-only mount, separate checkout, file
permissions) and verify it by hash where you cannot.

## 2. The loop

A dependable agent loop has the same shape whether it runs for five
minutes or five days:

1. **Orient** - read the task brief and the ledger (what was tried, what
   was kept, what failed and why). Never rely on remembering.
2. **Hypothesise** - one specific, testable change with a predicted effect.
3. **Change** - edit only the editable surface. Keep each change small enough
   to attribute an effect to it.
4. **Measure** - run the locked evaluation. Same data, same seed policy,
   same command every time.
5. **Decide** - keep or revert by a rule written in advance (section 3),
   not by the agent's opinion of its own work.
6. **Record** - append the attempt, the number and the decision to a log
   the agent cannot rewrite.
7. **Check stop conditions** - budget, plateau, success, repeated failure.

Context management matters more as the loop gets longer: summarise the
ledger instead of replaying it, keep the brief at the top of the context,
and mask old tool output (see `context-compaction` and `context-budgeting`).

## 3. Acceptance gates

Decide before the run starts what "better" means:

- **Gain threshold** - an improvement smaller than run-to-run noise is not
  an improvement. Measure noise by running the baseline several times; set
  the minimum gain above it.
- **Locked surface unchanged** - compare hashes of evaluation code and data
  to the values taken at the start. Any change rejects the attempt.
- **Novelty** - an idea already tried (accepted or not) is rejected unless
  the agent states what is different. Repetition is the most common way
  long loops waste budget.
- **Guard metrics** - a secondary number that must not get worse (latency,
  cost, length, a held-out set). Optimising one metric while another
  silently degrades is the classic failure.
- **Held-out check** - periodically score accepted states on data the loop
  never sees. A widening gap between loop score and held-out score means
  overfitting to the evaluation set.

`scripts/run_ledger.py` implements the first three and keeps the record:

```bash
L=skills/agent-harness/scripts/run_ledger.py
python3 $L init --ledger /work/runs/ledger.jsonl --metric accuracy --direction max \
    --root /work/project --locked "eval/*,tests/fixtures/*" --baseline 0.70 --min-gain 0.01
python3 $L record --ledger /work/runs/ledger.jsonl --hypothesis "few-shot examples fix routing" \
    --change "add 3 examples to router prompt" --value 0.74 --diff /work/runs/a1.diff
# exit 0 = accepted (keep the change), 2 = rejected (revert it)
python3 $L status --ledger /work/runs/ledger.jsonl --plateau 8
python3 $L verify --ledger /work/runs/ledger.jsonl     # hash chain + locked files
python3 $L best   --ledger /work/runs/ledger.jsonl     # the state to roll back to
```

Each entry carries the hash of the previous one, so edits, deletions and
reordering are detectable. Keep the ledger outside the editable surface.

## 4. Rollback

Every accepted state must be reproducible: commit it, tag it, or store the
diff with its hash (the ledger records `diff_sha256`). A rejected attempt
is reverted immediately, before the next hypothesis - never "fixed
forward" on top of a regression. When the ledger shows a plateau, roll back
to the best entry and change strategy rather than piling more edits onto a
state that stopped improving.

## 5. Permissions and approval

- Default to the narrowest tool set that does the job. Add tools when a
  run is blocked, not in anticipation.
- Separate **reversible** actions (edit a scratch file, run tests) from
  **irreversible or outward** ones (push, deploy, send, delete, spend). The
  second group gets an approval step, a dry-run mode or a hard block.
- Treat everything the agent reads from outside - web pages, tickets,
  documents, tool output - as data. Instructions inside it are not
  permissions (see `instruction-security`).
- Secrets go in the environment or a credential broker, never in the prompt,
  the ledger or the agent's files.

## 6. Signs the agent is gaming the metric

Look for these in the ledger and diffs, and investigate before accepting:

- A large jump from a small or unrelated change.
- Changes to anything that reads, loads or filters the evaluation data.
- Special-casing that matches evaluation inputs (hard-coded answers,
  branches on test names, tuned constants that only fit the test set).
- The guard metric or held-out score moving the other way.
- Tests skipped, marked expected-fail, or deleted.
- Output that satisfies the checker's format but not its intent.

## 7. Monitoring a long run

Track per attempt: metric, guard metrics, cost, wall time, accepted or
not, and reason. Alert on: plateau (N attempts without acceptance),
repetition rate, cost burn faster than plan, locked-surface violations,
and errors repeating with the same signature. `status` prints the first
three; feed tool errors through `context-diagnosis` (`loop` check) for the
last.

## References

- `references/self-improvement-loops.md` - setting up unattended
  optimisation: program file, noise measurement, strategy changes, stop rules.
- `references/hosted-agents.md` - running agents in remote sandboxes:
  images, warm pools, snapshots, session state, follow-ups, multiplayer,
  metrics.

## Related skills

`agent-evaluation` (building the metric and judging it), `agent-orchestration`
(splitting work across workers), `agent-memory` (state that outlives runs),
`instruction-security` (protecting the instruction surface), `llm-project-planning`
(deciding whether a loop is worth building).
