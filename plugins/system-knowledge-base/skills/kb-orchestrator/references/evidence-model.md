# Evidence model

The knowledge base is **code-first**. Source code and configuration are the
source of truth for how the system behaves today. Documents, wiki pages and
Jira describe intent and history; they are checked against the code, never
the other way round. Anything that cannot be confirmed is labelled, listed
as an open question, and never smoothed over.

## Status labels (every entity, every process step)

| Status | Use when | Evidence required |
|---|---|---|
| `CONFIRMED` | You read it in code or configuration. | At least one `code`, `config`, `contract` or `sql` citation. |
| `CORROBORATED` | Code shows it **and** a document or Jira issue says the same. | Code citation **and** `doc` or `jira` citation. |
| `INFERRED` | It follows from several code facts but no single line states it (for example a process order assembled from separate handlers). | Code citations plus a `reasoning` field explaining the inference. |
| `DOC_ONLY` | Only documents or Jira say it; you searched the code and did not find it. | `doc` / `jira` citations only. Never code. |
| `CONFLICT` | Documents or Jira say one thing, the code does another. | Both sides cited, plus a `conflict` field stating what the code does. |
| `UNRESOLVED` | You could not determine it from any available source (code outside scope, dynamic dispatch, runtime configuration). | Whatever you have, plus an `open_question`. |

Rules:

1. Prefer the lowest-risk honest label. If you did not open the line, it is not `CONFIRMED`.
2. `INFERRED` is not a polite word for a guess. Without code facts behind it, use `UNRESOLVED`.
3. A document that contradicts code is a `CONFLICT`, even when the document is approved. The report asks the owner which is intended.
4. A rule or step whose code lives in a repository you were not given is `UNRESOLVED` (or `DOC_ONLY` if documents describe it), with an open question naming the missing system.
5. Do not write speculative words (`probably`, `likely`, `seems to`, `should be`, `typically`) in `CONFIRMED` or `CORROBORATED` statements. The validator flags them.

## Citation format

Every evidence item is an object in the entity's `evidence` list (and in a
process step's `evidence` list).

```json
{"type": "code",     "repo": "order-service", "path": "src/main/java/.../OrderService.java", "lines": [37, 41], "anchor": "@Scheduled(cron"}
{"type": "config",   "repo": "order-service", "path": "src/main/resources/application.yml", "lines": [12, 12], "anchor": "unpaid-cancel-hours"}
{"type": "sql",      "repo": "order-service", "path": "db/migration/V1__init.sql", "lines": [1, 7]}
{"type": "contract", "repo": "api-specs", "path": "orders/openapi.yaml", "lines": [40, 72]}
{"type": "doc",      "doc": "DOC-002", "section": "s3", "quote": "Orders that are not paid within 48 hours are cancelled"}
{"type": "jira",     "key": "ORD-101", "quote": "Orders not paid within the agreed window are cancelled"}
{"type": "git",      "repo": "order-service", "commit": "43b5258b", "note": "commit message references ORD-101"}
```

* `repo` is the repository name from `kbtool.py status` / `state.json`; `path` is relative to the repository root.
* `lines` is `[start, end]` (1-based, inclusive). Keep ranges tight: the lines that prove the statement, not the whole file.
* `anchor` (recommended) is a short verbatim fragment of the cited line. The validator checks it is present in the range, which protects against off-by-N line numbers.
* `doc` is a document id from `docs/index.json` (`DOC-001` ...), `section` a section id (`s3`). `quote` is verbatim, at most about 200 characters.
* Facts from the scanner already carry `repo`, `path`, `line`, `end_line`; when you confirm one, cite it with those values (you may add `"fact": "F-..."`).
* Never quote secrets. Configuration values that look like credentials are already `<redacted>` in facts; keep them that way.

## Verification level (set by the pipeline, not by analysts)

| Level | Meaning |
|---|---|
| `scan` | Extracted by the deterministic scanner only. |
| `agent` | An analyst read the code and wrote or confirmed the entry. |
| `verified` | An independent verifier re-read the cited lines and confirmed the statement. |
| `refuted` / `insufficient-evidence` | A verifier disagreed or could not confirm; the entry is downgraded and an open question is raised. |

## Open questions

Use `open_question` on any entity (one sentence, phrased so the owner can
answer it), or add entries to the `questions` collection with `priority`
(`high` for conflicts and anything that changes money, legal or customer
outcomes; `medium` for gaps; `low` for confirmations) and a suggested
`owner` role (Product Owner / SME, Tech Lead, Integration owner, Operations).
The merge step also generates questions automatically for conflicts,
documents-only items, unresolved items, external systems, endpoints without
callers and ambiguous links.

## Forbidden

* Inventing behaviour, field names, screens, systems or numbers.
* Copying secrets, tokens, passwords, personal data, or names and e-mail addresses of people.
* Recommendations or redesign proposals. The knowledge base describes what is.
* Modifying, building, installing or running anything in the analysed repositories.
