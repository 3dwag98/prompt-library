# Tool review checklist

## Each tool

- [ ] Name: `verb_object`, consistent style, at most 64 characters of `[A-Za-z0-9_-]`.
- [ ] Description, sentence 1: what it returns.
- [ ] Description, sentence 2: when to use it.
- [ ] Description: when not to use it, and the alternative, if a similar tool exists.
- [ ] Every parameter: description, type, unit or format, example for non-obvious formats.
- [ ] Closed sets as enums; defaults stated; positive boolean names.
- [ ] Required parameters listed and defined.
- [ ] Response: concise by default, capped, paginated or written to a file when large.
- [ ] Response: stable fields; readable names beside ids.
- [ ] Errors: what was wrong, the value received, how to recover.
- [ ] Side effects stated (writes, sends, deletes, costs money); destructive tools ask for confirmation
      or take a `dry_run` option.
- [ ] Idempotent where possible; otherwise accepts an idempotency key.

## The set

- [ ] No two tools whose descriptions could both match the same request.
- [ ] One name per concept across all tools.
- [ ] Total definition tokens measured; per-phase loading if large.
- [ ] Every tool used in the logs of the last month, or a reason to keep it.

## MCP servers

- [ ] Server name and version in `initialize`; tools listed with `inputSchema` objects.
- [ ] Tool failures returned as results with `isError: true` and a helpful message, not as
      protocol errors, so the agent can read and recover.
- [ ] Output size capped; large output written to a file or truncated with a note saying so.
- [ ] Reads only what it must; writes only where the user allowed; refuses paths outside its scope.
- [ ] No secrets in tool descriptions, results or logs.
- [ ] Startup is fast and has no network side effects.
- [ ] Works with stdio newline-delimited JSON-RPC 2.0; ignores notifications it does not handle.

## Testing

- [ ] A request set with expected tool choices; choice accuracy measured.
- [ ] Error paths exercised: wrong id, missing parameter, empty result, oversized result.
- [ ] Re-run after every description or schema change.
