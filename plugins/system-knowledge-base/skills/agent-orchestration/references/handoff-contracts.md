# Handoff contracts

A contract fixes what a worker returns, so the orchestrator can validate
and merge without reading transcripts. `brief_lint.py contract` validates
results against a JSON Schema subset plus `max_tokens`.

## General-purpose worker result

```json
{
  "type": "object",
  "required": ["status", "summary", "findings", "open_questions"],
  "max_tokens": 1500,
  "properties": {
    "status": {"enum": ["done", "partial", "blocked"]},
    "summary": {"type": "string", "maxLength": 600},
    "findings": {"type": "array", "items": {"type": "object", "required": ["claim", "source"],
      "properties": {"claim": {"type": "string", "maxLength": 300},
                     "source": {"type": "string", "pattern": ":|https?://"},
                     "confidence": {"enum": ["confirmed", "likely", "guess"]}}}},
    "open_questions": {"type": "array", "items": {"type": "string"}},
    "files_written": {"type": "array", "items": {"type": "string"}}
  }
}
```

## Code change worker

```json
{
  "type": "object",
  "required": ["status", "summary", "changes", "verification"],
  "properties": {
    "status": {"enum": ["done", "partial", "blocked"]},
    "summary": {"type": "string", "maxLength": 500},
    "changes": {"type": "array", "minItems": 1, "items": {"type": "object", "required": ["path", "what"],
      "properties": {"path": {"type": "string"}, "what": {"type": "string", "maxLength": 200}}}},
    "verification": {"type": "object", "required": ["command", "result"],
      "properties": {"command": {"type": "string"}, "result": {"enum": ["pass", "fail", "not run"]},
                     "output_excerpt": {"type": "string", "maxLength": 1200}}}
  }
}
```

## Reviewer verdict

```json
{
  "type": "object",
  "required": ["verdict", "checked", "problems"],
  "properties": {
    "verdict": {"enum": ["accept", "reject", "needs_changes"]},
    "checked": {"type": "array", "items": {"type": "string"}},
    "problems": {"type": "array", "items": {"type": "object", "required": ["problem", "evidence"],
      "properties": {"problem": {"type": "string"}, "evidence": {"type": "string"}}}}
  }
}
```

## Rules

* Status is honest: `partial` with what is missing beats `done` with gaps.
* Summary length is capped; detail goes into findings or files.
* Every finding has a source the orchestrator can open.
* The orchestrator rejects and re-briefs on contract violations instead of
  repairing results itself.
