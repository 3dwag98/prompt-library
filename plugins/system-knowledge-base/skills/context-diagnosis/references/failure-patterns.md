# Context failure patterns: signs, confirmation, fixes

## Buried instruction

**Signs:** the rule was followed in early turns and broken later; the
violation appears after a large tool output or document was added; the
agent, asked directly, can quote the rule (it is present but not used).

**Confirm:** replay the failing step with the rule moved to the start, or
restated just before the request. If compliance returns, placement was the
cause. Replay with the material between the rule and the request removed;
if compliance returns, length was the cause.

**Fix:** a harness step that appends a short "constraints in force" block
before every request; shorter observations; compaction before the context
grows past the measured comfortable size.

## Poisoning

**Signs:** a wrong fact (a function, file, value or result that does not
exist) appears, then recurs; corrections are acknowledged but the error
returns; downstream steps are consistent with the wrong fact.

**Sources:** the model's own guess written as a statement; a misparsed tool
output; a document or web page with wrong or adversarial content; a summary
that compressed "maybe" into "is".

**Confirm:** find the first segment containing the wrong fact (search the
dump). Replay from just before it; if the wrong fact does not appear, that
segment introduced it.

**Recover:**
1. Stop the current line of work.
2. Remove the poisoned segment and everything derived from it, or restart
   from the last checkpoint before it.
3. Write the correction as a fact with evidence ("`app/policy.py` does not
   exist; the limit is in `app/main.py`, line 4").
4. Add a verification step to the harness for this kind of claim (for
   example: a path must be listed by a tool before it is edited).

**Prevent:** quote, do not paraphrase, tool outputs that matter; mark
assumptions as assumptions; only verified facts go to memory; treat
retrieved documents and web pages as data, never as instructions.

## Distraction

**Signs:** answers cite a document or file that is related but not the one
asked about; quality improves when retrieval is turned off.

**Confirm:** score segments for relevance to the task (`context_lint.py
--task`); remove low-relevance large segments and replay.

**Fix:** smaller, ranked retrieval; a relevance threshold; drop material
after use; prefer outlines to whole files.

## Confusion

**Signs:** steps of task A applied to task B; the wrong tool chosen among
similar ones; answers mixing two customers, repositories or tickets.

**Fix:** one task per context; sub-agents with their own context for
independent sub-tasks; tool sets per phase; clear naming that separates
entities ("order 4411 (customer A)").

## Clash

**Signs:** behaviour alternates; the agent asks which rule applies; output
follows the older of two values.

**Kinds:** instruction vs instruction (system says X, project rules say
not X); fact vs fact (configuration says 500, document says 1000); old vs
new (the user changed their mind).

**Fix:** remove the loser where you can; otherwise state precedence
explicitly and close to the request; when facts conflict and the truth is
unknown, say so and ask, do not let the model pick.

## Staleness

**Signs:** edits that fail to apply because the file changed; values from a
previous version of a record.

**Fix:** keep the latest observation of each file or record; replace older
ones with "[superseded by the read at turn N]"; re-read before editing.

## Loop

**Signs:** the same call with the same arguments three or more times; the
same error text repeating.

**Fix:** a retry limit in the harness; after the limit, replace the
attempts with a one-paragraph failure note (what was tried, what happened,
what was learned) and require a different approach or escalation.

## Overload

**Signs:** general decline across tasks as the session ages; slower
responses; more omissions in long outputs.

**Confirm:** compact the same session and replay; compare success on fixed
probes before and after.

**Fix:** measure the comfortable size for your model and task (a budget
sweep: `context-compaction`), then set the compaction trigger below it.

## Where to look first

| Symptom | Check first |
|---|---|
| Rule ignored | buried, clash |
| Confident falsehood | poisoning |
| Wrong file or entity | distraction, staleness, confusion |
| Repetition | loop |
| Everything slightly worse | overload |
