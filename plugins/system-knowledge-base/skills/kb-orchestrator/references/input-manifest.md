# Input manifest (`kb.config.json`)

The build is driven by one JSON file. Copy `templates/kb-config.example.json`,
fill it in with the requester, and save it as `<workspace>/kb.config.json`
(or pass `--config <file>` to `kbtool.py init`, which copies it into the
workspace).

The workspace is a scratch directory **outside every analysed repository**.
`init` refuses a workspace inside a repository, because the repositories are
read-only for the whole build.

## Fields

| Field | Required | Meaning |
|---|---|---|
| `system_name` | yes | Name used on the cover of the report. |
| `subtitle`, `organisation`, `audience` | no | Cover text. Audience defaults to product owners and SMEs. |
| `depth` | no | `quick`, `standard` (default) or `deep`: lines of code per code-mining packet (40k / 15k / 6k). |
| `repos` | one of `repos` / `repo_roots` | Explicit repositories: `path`, optional `name`, `role`, `display_name`, `aliases` (other names the estate uses for it), `notes`, `branch`, `snapshot`. |
| `repo_roots` | one of `repos` / `repo_roots` | Folders that contain many repositories (nested git checkouts are discovered). `role` is the default role; `roles` maps repo name to a role; `include` / `exclude` take names or globs. |
| `documents` | no | Files or folders of SOPs, BRDs, policies, manuals, specs. `type` (sop, brd, policy, manual, spec, runbook, ...), `authority` (approved, published, current, draft, archived), `owner`, `version`, `date`, `url`. |
| `wiki` | no | Confluence / wiki exports (HTML, Markdown, Word, PDF). Same fields as `documents`. |
| `include_repo_docs` | no | Also ingest README / docs folders found inside repositories (authority `repo-doc`). Default false. |
| `jira` | no | Jira exports: CSV (any column set, duplicate headers allowed), JSON (REST search output, ADF descriptions) or XML/RSS. File or folder. |
| `jira_project_keys` | no | Project keys used to recognise issue keys in commit messages. Detected from the Jira export when omitted. |
| `external_systems` | no | Systems known to exist but with no code in scope (vendors, mainframes, SaaS). They appear in the landscape as external. |
| `exclude_globs` | no | Paths to skip in every repository (generated code, vendored libraries). |
| `max_file_bytes` | no | Larger files are skipped and listed as skipped (default about 1.5 MB). |
| `packet_target_loc` | no | Overrides the depth setting for code packets. |
| `git_max_commits` | no | Commit history depth for the Jira-to-code trace. |
| `redact_emails` | no | Redact e-mail addresses in ingested documents and Jira (default true). |
| `analysis_branch` | no | The branch every repository is analysed at (default `master`). Whatever a working copy has checked out, the knowledge base describes this branch. Per repository: `branch` on a `repos` entry; on a `repo_roots` entry, `branch` for all of them or `branches` mapping repo name to branch. |
| `branch_fallbacks` | no | Tried in order when a repository has no analysis branch (default `["main", "HEAD"]`); a fallback is flagged in the report. |
| `snapshot_mode` | no | `auto` (default: analyse in place when the working copy is clean and on the analysis commit, otherwise export the branch with `git archive` into `<workspace>/snapshots/`), `archive` (always export) or `in_place` (never export; flagged when the working copy is not the analysis branch). Per repository: `snapshot`. |
| `memory_dir` | no | Where saved context and lessons live (default `<workspace>/memory`). Point several workspaces at one folder, outside every repository, to share what was learned. |
| `context_notes` | no | Context the requester gave up front (scope, rules of thumb, known facts). Saved to memory at `init` and handed to every packet that it concerns. |

## Roles

`core` (the system the knowledge base is about), `adjacent` (in scope and
connected), `upstream` (sends data or calls into core), `downstream`
(receives data or is called by core), `shared-library`, `infrastructure`,
`external` (no code). Roles only steer priority and presentation; the
upstream/downstream picture in the report is always derived from code.

## Live sources (Confluence, Jira)

When an Atlassian connector or another document connector is available in
the session, fetch pages and issues with it and save them as files:

* wiki pages: `<workspace>/docs/fetched/<space>/<page-id>-<slug>.html` (or `.md`)
  with the page URL on the first line as `<!-- source: https://... -->`
* issues: `<workspace>/jira/fetched/<project>-<n>.json` (REST search
  output, one or many issues per file)

`ingest-docs` and `ingest-jira` pick these folders up automatically. Without a
connector, ask the requester for exports (Confluence space export as HTML,
Jira CSV "all fields").

## Roles of people

The knowledge base never records individual names or e-mail addresses from
git history, documents or Jira. Owners are described by team or role.
