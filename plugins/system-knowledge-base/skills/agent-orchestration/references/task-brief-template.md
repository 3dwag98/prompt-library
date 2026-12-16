# Launch brief template

Fill every section. Delete the guidance lines. Keep background in files the
agent can read; the brief itself should fit on a few screens.

```markdown
# Goal
<What to achieve and why it matters, in two or three sentences. Who uses the result.>

# Definitions
- "<term>" means <precise meaning, with how it is measured>.

# Success
Done when <exact, checkable predicate>.
Does not count:
- <near-miss 1, e.g. making the test pass by changing the test>
- <near-miss 2, e.g. a result on a subset of the data>
- <near-miss 3, e.g. an argument that it should work, without running it>

# Verification
<How the result will be checked, by what or whom, and what evidence the agent must leave
(commands and their output, files and lines, measurements).>

# Starting point
You have: <repositories, data, tools, credentials by reference>. Start by reading <file>.

# Constraints
- Never <...>.
- Only <...>.
- Ask before <...>.

# Budget
At most <time / tokens / attempts>. Do not stop before <effort floor: e.g. three
substantially different approaches have been tried and recorded>.

# Progress
Record each attempt in <path>: hypothesis, change, result, next idea. Keep <plan.md> current.
After a restart or compaction, read these first.

# Stop and return
Return when:
- the success test passes (with the verification evidence), or
- the budget is spent (with what was tried and the best partial result, labelled as partial), or
- you are blocked by <condition> or need a decision on <topic>.

# Deliverable
Write <path> with: <sections or JSON schema>. Keep the summary under <N> words.
```

## For a worker in a parallel run, add

```markdown
# Your slice
You take <approach / part / hypothesis>. Other workers take <...>; do not duplicate them.

# Result contract
Return JSON at <path> matching <contract.json>: status (done | blocked | partial), summary (under 400
characters), findings [{claim, source}], open_questions [].
```

## Common mistakes

* A goal without a success test ("improve performance").
* A success test without non-counting outcomes (the agent finds the
  loophole).
* "Keep going until it is perfect" without a budget or stop condition.
* No progress file (a restart loses everything).
* Background pasted into the brief instead of pointed to.
