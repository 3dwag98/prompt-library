# Handoff summary: template and example

## Rules per section

| Section | Must contain | Must not contain |
|---|---|---|
| Goal | The request, in the user's words where wording matters; the definition of done | Your interpretation presented as theirs |
| Current state | What works, what is broken, what is half-done; branch, commit or record ids | "Good progress" |
| Decisions | Each decision, its reason, options rejected and why | Decisions without reasons |
| Artifacts | Files and records created, changed, deleted, with one line each; where the full list lives | Full file contents |
| Evidence and errors | Exact error text, failing test names, key measurements, with where they came from | Paraphrased errors |
| Constraints | User rules and limits still in force, quoted | Rules that were lifted (say they were lifted) |
| Open questions | What is unknown, why it matters, how to find out | Questions already answered |
| Next steps | 1-5 concrete actions in order; the first one startable immediately | "Continue the work" |

## Example (coding)

```markdown
## Goal
"Raise the refund approval limit to 1000 and keep the tests green." Done = limit is 1000 in
app/main.py, tests/test_refund.py passes, public API unchanged.

## Current state
Branch refund-limit, uncommitted. app/main.py:4 now reads `if refund.amount > 750`.
tests/test_refund.py::test_limit fails.

## Decisions
- Kept the limit as a constant in app/main.py instead of configuration: the user said
  "only touch app/main.py". Rejected: environment variable (needs deploy change).

## Artifacts
- app/main.py - limit constant (line 4). Full list: `git status`.

## Evidence and errors
- `FAILED tests/test_refund.py::test_limit - AssertionError: expected 1000 got 750`
  (pytest, last run).
- The system prompt still says "The refund limit is 500"; the user overrode it to 1000.

## Constraints
- "Never push to main."
- "You must not change the public API. Do not rename functions."
- "Only touch app/main.py."

## Open questions
- None blocking. (Earlier claim that `app/policy.py` holds the limit was wrong: the file
  does not exist.)

## Next steps
1. Set the constant to 1000 in app/main.py:4.
2. Run `pytest tests/test_refund.py`.
3. If green, commit on branch refund-limit; do not push to main.
```

Note what the example does: quotes rules, keeps the exact error, names the
line, records a corrected falsehood so it is not re-introduced, and gives a
first step that needs no re-reading.
