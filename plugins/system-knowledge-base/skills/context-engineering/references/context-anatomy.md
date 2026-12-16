# Context anatomy: each part, how to write it, where to put it

Order below is the recommended order in the window: stable at the top,
volatile at the bottom.

## 1. Instructions

**Purpose:** who the agent is working for, the goal, the rules that bind
every step, and the shape of a good result.

**Write it as:**
* one paragraph of purpose and audience (why the work matters, for whom);
* the rules as a short list, each testable ("never push to main", not "be
  careful with git");
* the output contract (format, length, where to write files);
* what to do when stuck (ask, stop, or proceed with a stated assumption).

**Avoid:** long lists of "important" items (when everything is important,
nothing is); rules that depend on information the model cannot see;
examples that contradict the rules; timestamps or ids at the top (they
change every call and defeat caching).

**Size:** as short as it can be while every rule is still there. If it
grows past a few screens, move reference material into files the agent
reads when needed.

**Test:** fixed cases that exercise each rule; re-run them whenever the
instructions change (`agent-evaluation`).

## 2. Tool definitions

**Purpose:** what the agent can do, and when each tool is the right one.

**Write it as:** a verb-object name, a description whose first sentence
says what it returns and when to use it (and when not to), parameters with
types, units, formats and examples, and errors that say how to recover
(`agent-tool-design`).

**Size:** load the tools for the current phase. Dozens of tools cost
thousands of tokens and raise the chance of the wrong pick.

## 3. Memory and notes

**Purpose:** facts, decisions and preferences that outlive one step or one
session.

**Write it as:** short statements, each with a source and a date, grouped
by subject; superseded facts removed or marked (`agent-memory`).

**Placement:** after instructions and tools, before retrieved material.
Only the memory relevant to this task; the rest stays in the store.

## 4. Retrieved material

**Purpose:** the code, documents or records this step needs.

**Write it as:** ranked, deduplicated, each piece labelled with where it
came from (path and line range, document and section), trimmed to the
relevant part. For code: a ranked map first, then outlines, then the
functions being changed (`context-toolkit`).

**Size:** the largest variable part. Cap it; prefer more, smaller, better-
ranked pieces over a few whole files.

## 5. History

**Purpose:** continuity: what was asked, decided and done.

**Write it as:** recent turns verbatim; older turns replaced by a
structured summary that keeps goals, decisions, artifacts, errors, rules
and next steps (`context-compaction`).

## 6. Observations

**Purpose:** what the last actions returned.

**Write it as:** the latest outputs in full when small; large outputs
written to a file with a summary and a pointer in context; older outputs
masked to one line once acted on (`context-budgeting`).

## 7. The request

**Purpose:** what to do now.

**Placement:** last. Restate the binding constraints next to it when the
context is long ("Remember: only touch app/main.py; tests must pass").

## Checks before sending a context

* Is the goal stated in plain words near the top?
* Is the request the last thing?
* Does any fact appear twice with different values?
* Is anything here only because it was here last time?
* Could a capable colleague do the step from this context alone?
* What would break if the largest segment were removed?
