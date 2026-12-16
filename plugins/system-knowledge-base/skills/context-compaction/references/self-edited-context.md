# Self-edited context: letting the model manage its own window

In the strongest form, the context is exposed to the model as an editable
document (or through tools such as `drop_segment`, `replace_segment`,
`summarise_range`, `pin`), and the model removes, rewrites and summarises
parts of it as it works. The harness stops scheduling compaction and
instead guarantees that editing is safe.

## Invariants the harness must enforce

1. **Pinned prefix.** Instructions, rules and the task statement cannot be
   edited or removed by the model. Edits that touch them are rejected.
2. **Edit gate.** Every edit is validated before it applies: the result
   parses, pinned content is intact, segment ids are valid, the edit does
   not remove the latest output of an open action.
3. **Receipts.** Each applied edit returns a short receipt (what changed,
   tokens before and after) and is logged with the removed content, so a
   human or a later step can see what was forgotten.
4. **Budget readout.** The model sees current usage and the limit in every
   turn; without it, models are poor judges of their own context size.
5. **Rollback.** Any edit can be undone from the log; the harness can
   restore the last good state when the task fails after an edit.
6. **Backstop.** A hard limit enforced by the harness in case the model
   does not edit in time.

## Cost: edit position

Editing early parts of the context invalidates the cached prefix from the
edit point on, so every later token is re-processed on the next call.
Prefer edits near the end; batch edits to early regions; keep a stable
pinned prefix so at least that part stays cached.

## When it is worth it

* Long tasks with many tool outputs of uneven value (exploration, research,
  debugging), where a fixed policy drops the wrong things.
* Models that measurably edit well (profile them: `compaction-control.md`).

Not worth it for short tasks, for models that edit erratically, or where
auditability of exactly what the model saw matters more than cost.

## Measuring

Compare against the harness policy on the same task set: success, tokens,
cost (including cache misses), number of edits, and how often rollback was
needed. Read a sample of receipts: are removals sensible? Is anything
needed later being dropped?

## Steering the strategy

The editing strategy can be steered by instructions ("summarise tool
outputs after you have acted on them; never remove error messages until the
error is fixed"), and refined from logs of good and bad edits. Change one
instruction at a time and re-measure.
