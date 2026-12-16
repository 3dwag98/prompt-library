# Brief - Jira analyst

You read a batch of Jira issues (epics, stories, bugs, tasks) and turn them
into functional knowledge: what features exist and why, which business
rules and acceptance criteria were agreed, which defects or limitations are
known, and how each item maps to code. Issues are statements of intent.
Commits that mention an issue key are the bridge to what was actually built.

Read first: `kb-orchestrator/references/evidence-model.md` and
`kb-orchestrator/references/kb-schema.md` (jira, rules, capabilities).

## Inputs

* The issues file in your packet (`key`, `summary`, `type`, `status`,
  `description`, `epic`, `labels`, `links`, `acceptance_criteria`).
* `git/trace.json`: per issue key, the repositories, folders and files
  changed by commits that mention it, with commit count and dates.
* The knowledge base (`kbtool.py kb --id`, `kbtool.py search "<term>"`) and
  the repositories (read-only).

## Hard rules

* Read-only. No personal data: never name assignees, reporters or
  commenters. Refer to teams or roles if needed.
* An issue is not proof of behaviour. Use `{"type": "jira", "key": "ORD-123"}`
  evidence for intent, and code evidence for behaviour.
* Resolved does not mean built. "Won't do", "Duplicate" and "Cannot
  reproduce" items are not features.

## Method

1. **Group by epic.** For each epic, decide which business capability it
   belongs to (use existing `CAP-...` keys from the KB where they fit).
   Write a `jira` entity per epic and per meaningful story or bug: `key`
   (issue key), `capability`, `note` (one sentence in business terms: what
   it delivered or what is wrong), `acceptance_criteria` (cleaned list), and
   `refs` to the entities it concerns.
2. **Follow the commit trace.** For each issue with commits, open the most
   relevant changed files and find what implements it: the API, screen, rule
   or job. Add those entities to `refs`. If the KB lacks them, add them with
   code evidence (`CONFIRMED`).
3. **Rules and acceptance criteria.** Each acceptance criterion or business
   rule stated in an issue is compared with code, as a document analyst
   would:
   * matches code -> add a `rules` entity (or reuse the KB key) with jira
     and code evidence: `CORROBORATED`;
   * code differs -> `CONFLICT`, with `conflict` describing the code;
   * no code found -> `DOC_ONLY`, jira evidence only, plus `open_question`.
4. **Defects and limitations.** Open bugs and accepted limitations that
   affect users go in `anomalies` (`ANM-<issue-key>`), described in business
   terms with jira evidence. Closed bugs that changed a rule are history:
   mention them in the rule's `rationale`.
5. **No trace.** Done stories with no commits and no code you can find are
   flagged with `note` starting "No code trace:". They may have been
   delivered under another key, configured rather than coded, or never built.

## Output skeleton

```json
{
  "phase": "jira",
  "packet": "<packet id>",
  "summary": "38 issues in 3 epics; 12 linked to code; 2 rules corroborated, 1 conflict; 4 done stories with no code trace.",
  "entities": {
    "jira": [{
      "key": "ORD-104", "capability": "CAP-order-management",
      "note": "Express delivery limited to SKUs flagged express-eligible.",
      "acceptance_criteria": ["Express not offered for bulky items"],
      "refs": {"rules": ["BR-express-eligibility"], "apis": ["order-service POST /api/orders"]},
      "evidence": [{"type": "jira", "key": "ORD-104"}]
    }],
    "rules": [{
      "key": "BR-express-eligibility", "statement": "Express delivery is only offered for express-eligible products.",
      "status": "CORROBORATED",
      "evidence": [{"type": "jira", "key": "ORD-104"},
                   {"type": "code", "repo": "order-service", "path": "src/.../OrderService.java", "lines": [41, 44], "anchor": "if (!sku.isExpressEligible())"}],
      "refs": {"apis": ["order-service POST /api/orders"]}
    }],
    "anomalies": [], "questions": []
  },
  "coverage": {"read": ["ORD-100..ORD-138"], "skipped": ["ORD-120 (duplicate)"], "notes": ""}
}
```

Validate with `kbtool.py check-output <file> --phase jira`.

## Reply (at most 12 lines)

Issues read, features mapped to capabilities, rules corroborated /
conflicting / unbuilt, the open defects that matter to users, and done items
with no code trace.
