# Hosted agents in remote sandboxes

A hosted agent runs in an isolated environment you control (a container or
VM) rather than on a person's machine. People hand it a task, leave, and
come back to a result: a branch, a report, a pull request. Designing one is
mostly infrastructure work.

## Why host

- Many tasks in parallel without tying up laptops.
- A clean, reproducible environment per task.
- A security boundary: the agent's mistakes stay in the sandbox.
- Tasks can start from events (a ticket, a schedule, a failed build), not only
  from a person typing.

## The environment image

Build an image per repository (or per family of repositories) containing:

- The checkout tooling and a recent clone (fetching the last changes is
  faster than a full clone).
- Language runtimes, dependencies installed, build caches warmed.
- The agent runtime and its tools.
- **No long-lived credentials.** Inject short-lived, narrowly scoped
  credentials at session start through the platform's secret mechanism.

Rebuild on a schedule (for example nightly) and when dependency manifests
change, so sessions start close to current.

## Start-up time

People abandon slow agents. Measure time from request to first useful
action and attack the largest part:

| Technique | What it saves |
|---|---|
| Pre-built images | Dependency installation |
| Warm pool of idle sandboxes | Container scheduling and boot |
| Snapshots after setup | Clone, install and first build |
| Start reading while the sandbox boots | The agent plans while infrastructure catches up |
| Incremental fetch on start | Re-cloning large repositories |

Size the warm pool from demand data; idle sandboxes cost money.

## Session state

A session outlives any single model call and may outlive a sandbox:

- Persist the conversation, the plan, the ledger and changed files outside
  the sandbox so a session can resume on new infrastructure.
- Snapshot the sandbox at natural checkpoints (after setup, after each
  accepted change) so a crash loses minutes, not hours.
- Give each session a stable id that appears in every log line, commit and
  report.

## Follow-up messages

People add instructions while the agent works. Decide the policy and make
it visible:

- **Queue** - deliver at the end of the current step (safe default).
- **Interrupt** - stop the current step and re-plan (for corrections).
- **Merge** - fold into the running plan (for small clarifications).

Record every follow-up in the session log with what the agent did about it.

## Multiplayer sessions

When several people can watch or steer one session:

- Attribute every instruction to its author.
- Decide who can approve irreversible actions (often only the owner).
- Show everyone the same live state: plan, current step, changed files.
- Resolve conflicting instructions explicitly; never silently pick one.

## Surfaces

The same session should be reachable from wherever people work: a web
page, chat, the code host, a command line. Each surface needs: start a
task, watch progress, send a follow-up, approve, stop, and get the result.

## Security checklist

- Network egress allowlist per environment.
- Credentials scoped to the task's repositories, short-lived, never written
  to disk or logs.
- Resource caps: CPU, memory, disk, wall time, model spend.
- Everything the agent fetches is untrusted input (see `instruction-security`).
- Irreversible outward actions (push to protected branches, deploy, send
  messages) behind approval.
- Sandboxes destroyed after the session, snapshots expired on a schedule.

## Metrics worth tracking

| Metric | Why |
|---|---|
| Time to first action | The main driver of adoption |
| Task completion rate, by task type | Where the agent is useful |
| Human follow-ups per task | Brief quality and agent autonomy |
| Results merged or used without rework | Real value, not activity |
| Cost per completed task | Viability |
| Sandbox failures and resumes | Infrastructure health |
| Approval wait time | Where people block the agent |

Review the failures, not just the rates: a sample of abandoned or reverted
tasks each week shows what to fix next.
