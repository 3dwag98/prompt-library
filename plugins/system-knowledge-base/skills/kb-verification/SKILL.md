---
name: kb-verification
description: Verify a functional knowledge base before anyone relies on it - mechanically check every citation (file, line range, anchor text, document section), enforce the evidence rules, and send independent sceptic agents to re-read the code behind high-impact statements and try to falsify them. Use after analysts have written a knowledge base, before publishing the HTML report, or whenever someone asks "how do we know this is true". Part of the system knowledge base suite; normally driven by kb-orchestrator.
---

# Verification

Analysts make mistakes: a wrong line number, a rule read from dead code, a
process in the order the document gives rather than the order the code runs.
A knowledge base for product owners is only useful if they can trust it,
so nothing reaches the report without two checks:

1. **Mechanical validation** (deterministic, every citation): `kbtool.py validate`.
2. **Sceptic review** (agent swarm, high-impact statements): the `verify` phase.

Commands: `python3 <skills>/kb-orchestrator/scripts/kbtool.py --workspace <ws> ...`.

## Mechanical validation

```
kbtool.py validate          # -> kb/validation.json, summary on stdout
```

Checks:

| Check | Error or warning |
|---|---|
| Code citation: the file exists in the repository and the line range is inside it | error |
| `anchor` text occurs in the cited range (case-insensitive) | error when absent |
| Document citation: the document id and section exist | error |
| Document quote found verbatim in the normalised text | warning |
| Status rules: CONFIRMED / CORROBORATED need code evidence, DOC_ONLY must not have it (INFERRED reasoning and CONFLICT explanations are enforced earlier by `check-output`) | error |
| Dangling links between entities | error |
| `refs` that match no entity | warning |
| Secret-looking values anywhere in the KB | error (the value must be removed) |
| Speculative words ("probably", "seems to", "might") in CONFIRMED statements | warning: downgrade to INFERRED or rewrite |
| Repositories changed since `init` (read-only guarantee) | error |
| Coverage: packets done per phase, files assigned to packets | metric |

`validation.json` feeds the "Method & coverage" section of the report
(citation accuracy, read-only check, coverage). The build must not ship with
validation errors. Fix the analyst output that caused each one (or re-run
that packet), then `merge` and `validate` again.

## Sceptic review

```
kbtool.py plan --phase verify          # batches of 25 targets, at most verify_max_targets (default 400)
kbtool.py next --phase verify --n 8
# one analyst per packet (sub-agent, session, or yourself): "Read and execute packet <path>"
kbtool.py check --phase verify --finalize
kbtool.py merge
kbtool.py validate
```

Brief: `references/verifier-brief.md`. Verifiers must not be the agents who
wrote the statements. Spawn fresh agents.

Targets are chosen by impact. The order is conflicts, inferred items and
documented-only items, then confirmed ones. Within that, processes, rules,
integrations, state machines, documented-only claims, jobs, capabilities,
screens, entities and APIs come in that order. Facts that only the scanner
extracted are skipped, except integrations, because validation already
covers their citations.

Each verdict changes the knowledge base during merge:

| Verdict | Effect | Report shows |
|---|---|---|
| `verified` | `verification: verified` | "Independently verified" badge |
| `corrected` | Fields in `corrections` replace the analyst's; `verification: verified` | "Independently verified" badge; the verifier's notes in the details panel |
| `refuted` | Status becomes UNRESOLVED; an open question is raised | "Refuted" badge, question in the register |
| `insufficient` | Status becomes INFERRED (or UNRESOLVED without code evidence), with the verifier's reasoning | "Evidence insufficient" badge |

## Sampling for large estates

On very large estates, 400 targets is a sample, not a census. Report it
honestly. The "Method & coverage" section states how many statements were
independently verified per collection. Raise `verify_max_targets` in
`kb.config.json` for the processes and rules a release decision depends on,
or run a second verify round after narrowing the targets with
`kbtool.py kb --collection rules`.
