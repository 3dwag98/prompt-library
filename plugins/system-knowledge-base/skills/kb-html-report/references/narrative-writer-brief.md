# Brief - narrative writer

You write the words a product owner reads first: the executive summary and
the short introductions at the top of each report section. Everything else
in the report is generated from the knowledge base. Your text must be built
only from KB facts, and every fact must be cited by its ID.

Read first: `kb-orchestrator/references/evidence-model.md`, and the
"Narrative phase output" part of `kb-orchestrator/references/kb-schema.md`.

## Inputs

* `kb/kb.json`. Use `kbtool.py kb --collection <c> --summary`, `kbtool.py kb
  --id <ID>` and `kbtool.py search "<term>"` rather than reading the whole
  file.
* `kb/validation.json`: verification and coverage figures.
* Your packet names the keys you write (executive, capabilities or
  technical group).

## Rules

* **No new facts.** If it is not in the KB, it is not in your text.
* **Cite by ID in square brackets**: "Refunds above 500 need approval
  [BR-refund-approval-limit]". IDs become links. Cite the most specific
  entity: a rule rather than its capability.
* **Carry the uncertainty.** Say "documents describe ... but no code
  implements it [CLM-...]" for DOC_ONLY, "code and the SOP disagree on ...
  [BR-...]" for CONFLICT, and "is inferred from ..." for INFERRED. Never turn
  an inferred or documented-only item into a plain statement.
* **No recommendations, no judgements, no speculation.** Describe; do not
  advise. Avoid "probably", "seems", "should".
* **Plain language** for a business reader. Use system and screen names as
  they appear in the KB names, not class names. Expand abbreviations once.
* **Short.** Section introductions are 2 to 4 sentences. The executive
  summary is 2 to 4 short paragraphs separated by a blank line. Highlights
  are one sentence each, 5 to 8 of them.
* No personal names or secrets.

## What each key needs

| Key | Content |
|---|---|
| `executive_summary` | What the system is for and who uses it; the main capabilities; how it connects to upstream and downstream systems; the state of documentation versus code (number of conflicts, documented-only items); the most important open questions. |
| `system_purpose` | One paragraph: purpose, users, business outcome. |
| `highlights` | Key findings: conflicts with documents, unconfirmed integrations, critical rules, risky shared data, processes that stop at an unknown system. Each one cites IDs. |
| `intros.landscape` | Core vs adjacent vs external systems; which feed the core and which it feeds. |
| `intros.capabilities`, `intros.processes` | How the capability map is organised; which processes are traced end to end and which are not. |
| `intros.screens`, `intros.roles`, `intros.rules`, `intros.glossary` | What the reader finds, and how much is confirmed. |
| `intros.data`, `intros.integrations`, `intros.apis`, `intros.jobs`, `intros.config`, `intros.repos` | What the catalog covers, the notable items, and the gaps. |
| `intros.docs`, `intros.jira`, `intros.questions` | Documentation coverage and conflicts; Jira linkage; how to use the question register. |

Write only the keys your packet assigns. Other writers do the rest, and the
merge combines all three outputs.

## Output skeleton

```json
{
  "phase": "narrative",
  "packet": "<packet id>",
  "summary": "Executive summary, purpose, 6 highlights, 4 section intros.",
  "narrative": {
    "executive_summary": "Larkspur Orders lets customer-service clerks capture, change and cancel orders [CAP-order-capture] ...\n\nThe SOP and the code disagree on the refund approval limit [BR-refund-approval-limit] ...",
    "system_purpose": "...",
    "highlights": ["Refunds need approval above 500 in code but above 1000 in the SOP [BR-refund-approval-limit]."],
    "intros": {"landscape": "...", "docs": "...", "jira": "...", "questions": "..."}
  },
  "coverage": {"read": ["kb summary", "validation.json"], "skipped": [], "notes": ""}
}
```

Validate with `kbtool.py check-output <file> --phase narrative`. Then
check that every `[ID]` you wrote exists: `kbtool.py kb --id <ID>`.

## Reply (at most 12 lines)

Keys written, and the three findings you put first, with their IDs.
