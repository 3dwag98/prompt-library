# prompt-library

Prompts and Claude Code skills for understanding and documenting existing
software systems.

| Item | What it is |
|---|---|
| [`software-archeologist.md`](software-archeologist.md) | Prompt: evidence-based, offline HTML documentation of a single legacy Django + AngularJS repository. |
| [`plugins/system-knowledge-base`](plugins/system-knowledge-base/README.md) | Claude Code plugin (8 skills): a code-first functional knowledge base of a whole application estate (many repositories, SOPs, wiki, Jira) for product owners and SMEs, built by sub-agent swarms and published as one professional HTML document. |

## Installing the plugin

This repository is a Claude Code plugin marketplace (`.claude-plugin/marketplace.json`):

```
/plugin marketplace add <path-or-git-url-of-this-repository>
/plugin install system-knowledge-base@prompt-library
```

Or copy `plugins/system-knowledge-base/skills/*` into `~/.claude/skills/`.
