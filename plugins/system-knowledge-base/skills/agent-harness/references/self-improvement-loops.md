# Unattended improvement loops

An improvement loop lets an agent change something, measure it, and keep
what works, repeatedly, without a person in each step. It works well when
the measurement is cheap, fast and trustworthy, and badly when any of those
is missing.

## Is the task a good fit?

| Good fit | Poor fit |
|---|---|
| A single number captures success (pass rate, latency, accuracy, cost) | Success is a judgement call nobody has written down |
| One evaluation takes seconds to minutes | One evaluation takes hours or needs a person |
| The editable surface is small and well bounded | Changes ripple through a large system |
| Failures are cheap and reversible | Failures are visible to users or cost money |
| Evaluation data is representative and big enough to resist overfitting | A handful of examples |

If the metric is a model judge, calibrate it against human labels before
the loop starts (see `agent-evaluation`), and re-check a sample of accepted
states by hand during the run.

## The program file

Give the loop one file that it reads at the start of every iteration and
never edits. It should state:

```markdown
# Goal
Raise <metric> on <evaluation command> from <baseline>.

# You may change
- <paths / settings>

# You must not change
- <evaluation code, data, this file, the ledger>

# How to run an experiment
1. Read `ledger status` and the last 10 entries.
2. Propose ONE change with a predicted effect. If it resembles an earlier
   attempt, say what is different or pick another idea.
3. Make the change. Run `<evaluation command>`.
4. `ledger record ...` with the result. Exit 0 keep, 2 revert (git checkout).
5. Repeat.

# Strategy
- First: cheap, high-confidence ideas from <list>.
- On plateau (8 rejects in a row): roll back to `ledger best`, then try a
  different family of idea (e.g. structure instead of wording).
- Never: <forbidden techniques>.

# Stop when
- <metric> >= <target>, or budget <N> attempts / <cost>, or 3 plateaus.
- Write a summary: best state, what worked, what did not, open questions.
```

## Measure noise before you start

Run the unchanged baseline 3 to 10 times. The spread of those scores is
the noise floor. Set `--min-gain` above it (twice the standard deviation
is a reasonable start). Without this, the loop accepts lucky runs and the
"improvements" disappear when re-measured.

If the evaluation is stochastic (sampling, a model judge), either fix the
seeds and temperature, average several runs per attempt, or both.

## Make attempts attributable

- One idea per attempt. Two simultaneous changes hide which one helped.
- Record the diff hash so the exact change can be re-applied.
- Write the hypothesis before seeing the result; a hypothesis written
  afterwards always matches.

## Changing strategy

Loops stall in predictable ways. Write the escalation into the program
file:

1. **Local tweaks** (wording, constants) until a plateau.
2. **Roll back** to the best state; try **structural** changes
   (reordering, splitting a step, a different decomposition).
3. **Widen** the editable surface only with human approval.
4. **Stop** and report if a second plateau follows.

Repetition is the main waste. The ledger's novelty check rejects attempts
whose hypothesis and change are too similar to earlier ones; the agent must
read the ledger before proposing.

## Guarding against overfitting and gaming

- Keep a held-out set the loop never sees; score accepted states on it
  every N acceptances.
- Keep guard metrics (cost, latency, output length) with hard limits.
- Hash-lock the evaluation code, data and program file; reject any
  attempt that changes them.
- Review diffs of accepted states periodically. Hard-coded answers and
  test-name branches are easy to spot by eye and hard to spot by metric.

## Reporting

At the end, or when asked, produce:

- Baseline, best, and held-out scores for both.
- The accepted changes in order, each with its gain.
- Families of idea that did not work (so nobody tries them again).
- Cost and wall time.
- Open questions and anything that looked like gaming.
