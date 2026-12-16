# Briefing workers efficiently

Workers in a hierarchy can cost more than the orchestrator: every worker
re-reads instructions, background and the material for its slice. Three
ways to keep that down, in order of availability.

## 1. Text briefs (always available)

* The brief carries only what the slice needs: goal, success test,
  constraints, the slice, pointers to files, the result contract.
* Shared background lives in files workers read when needed, not in every
  brief.
* The orchestrator writes briefs from its plan and its fact store, not from
  its transcript, so its own history never leaks into workers.

## 2. A shared, cacheable prefix (hosted models with prompt caching)

Build every worker request as:

```
[shared prefix: instructions, tool definitions, common documents]   identical bytes for all workers
[worker part: slice, brief, contract]                               varies
```

Send one request first so the prefix is cached, then fan out. Keep the
prefix byte-identical (no worker names, dates or ids in it). Measure reuse
with `context_budget.py cache`.

## 3. Sharing model state directly (self-hosted inference only)

When you run the model yourself and orchestrator and workers use the same
model, the computed state for a shared prefix can be reused across workers
instead of recomputed, and in research settings it can even be compacted to
the parts relevant to each worker's task. This saves time and memory, not
quality, and it ties you to your inference stack. Consider it only when:

* you control the serving stack and the model is the same for all agents;
* the shared material is large (long documents, big codebases) and many
  workers read it;
* text briefs and prompt caching have already been applied and measured.

Otherwise the gain does not justify the engineering.

## Measuring

Per run: tokens read by all workers together, cache reuse, wall time, and
success. A briefing change is worth keeping only if success holds and total
tokens or time fall.
