---
name: kb-docs-ingestion
description: Ingest SOPs, business requirement documents, policies, manuals, Confluence/wiki pages and Jira issues, then reconcile every functional claim they make against the code - corroborated, contradicted or documented-only. Use when a functional knowledge base must show where documentation agrees with the running system, where it is outdated, and what the documents describe that no code implements. Part of the system knowledge base suite; normally driven by kb-orchestrator.
---

# Documents, wiki and Jira ingestion

Documents describe intent; code describes behaviour. A product owner needs
both, and above all needs to know **where they disagree**. This skill turns
every document and issue into small, citable claims and checks each claim
against the knowledge base built from code. It never treats a document as
proof of behaviour: a claim no code supports stays `DOC_ONLY` and is listed
for follow-up.

All commands are `python3 <skills>/kb-orchestrator/scripts/kbtool.py
--workspace <ws> ...`. Run this after the code phase has been merged (see
kb-orchestrator). Claims can only be reconciled against a knowledge base that
already exists.

## Step 1 - collect sources

| Source | How to get it in |
|---|---|
| Files and folders (SOP, BRD, policy, manual, spec, runbook) | List them under `documents` in `kb.config.json`, with `type`, `authority` (approved, published, current, draft, archived), `owner` (team, not person), `version`, `date`. |
| Confluence or wiki | Preferred: a space export (HTML or Word) listed under `wiki`. With a connected Atlassian or document connector: fetch pages and save each to `<ws>/docs/fetched/<space>/<page-id>-<slug>.html` (or `.md`), starting with `<!-- source: <page url> -->`. |
| Jira | Preferred: a CSV export with all fields, or the JSON from the REST search endpoint, listed under `jira`. With a connector: save search results to `<ws>/jira/fetched/<project>-<n>.json`. |
| Docs inside repositories | `"include_repo_docs": true` adds READMEs, `docs/` folders and ADRs at authority `repo-doc`. |

When fetching with a connector, fetch only the spaces and projects the
requester named, and keep the page hierarchy in the folder names. Never
fetch people directories or personal spaces.

## Step 2 - normalise (deterministic)

```
kbtool.py ingest-docs     # -> docs/index.json, docs/text/DOC-nnn.md
kbtool.py ingest-jira     # -> jira/issues.json
kbtool.py git-trace       # -> git/trace.json (issue keys in commit messages -> repos, folders, files)
```

* Supported without extra packages: `.md .txt .rst .adoc .html .docx .xlsx
  .pptx .csv .json`. `.pdf` uses `pdftotext` when it is installed. Otherwise,
  and for legacy formats (`.doc .xls .ppt .rtf .vsdx .msg`), the document
  is indexed with `parse_status: needs-agent-read`. A document analyst reads
  the original file directly (page by page), or the requester supplies a
  newer format.
* Every document gets an id (`DOC-001`) and section ids (`s1`, `s2`, ...),
  with line ranges, so claims are cited as `DOC-002 §s4`.
* Secrets and e-mail addresses are redacted on the way in. Jira assignee
  and reporter names are dropped.
* Documents are ordered by authority. When two documents disagree, the more
  authoritative one is reconciled first, and the disagreement itself is
  reported.

## Step 3 - analyst swarms (docs and Jira in the same waves)

```
kbtool.py plan --phase docs     # batches of documents, about 60k characters each
kbtool.py plan --phase jira     # batches of up to 150 issues, grouped by epic
kbtool.py next --phase docs --n 6
kbtool.py next --phase jira --n 6
```

Spawn one general-purpose agent per packet (`Read and execute packet
<path>`). The packet links the brief:

* `references/doc-analyst-brief.md`: turn documents into claims and
  reconcile each one against code.
* `references/jira-analyst-brief.md`: turn issues into features, rules,
  acceptance criteria and known defects, linked to code through the commit
  trace.

Then:

```
kbtool.py check --phase docs --finalize
kbtool.py check --phase jira --finalize
kbtool.py merge
```

## How reconciliation lands in the knowledge base

| Claim status | Effect on the linked entity (via `refs`) | In the report |
|---|---|---|
| `CORROBORATED` | Document evidence is added. A code-confirmed entity becomes CORROBORATED. | Green "code + docs" badge and a quote in the evidence list. |
| `CONFLICT` | A conflict is recorded on the entity, which becomes CONFLICT. | Red badge, conflict panel, an open question for the owner. |
| `DOC_ONLY` | No entity is changed. The claim stands alone. | Documentation check section: "described but not found in code". |

Jira issues with no commit trace and no linked entity are flagged "no code
trace" in the Jira section. They are features that may not have been built,
or were built under another key.

## Quality bar

* One claim = one testable statement, with a short verbatim quote (at most 200
  characters) and the section id.
* Numbers, time limits, roles and status names in documents are the most
  valuable claims. Always check them against code constants and
  configuration.
* A `CONFLICT` names both sides: the quote, and the code line with the
  value it actually uses.
* Outdated documents are not errors to fix. Report them; the product owner
  decides which side is right.
