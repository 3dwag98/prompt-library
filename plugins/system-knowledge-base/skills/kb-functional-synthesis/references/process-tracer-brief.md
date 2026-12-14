# Brief - process tracer

You trace one business process end to end through the code, across every
repository it touches, and write it as ordered steps that a product owner
can follow and a developer can verify line by line. Your packet names the
process: its key, name, trigger and the systems a domain analyst proposed.
The proposal may be wrong. The code decides.

Read first: `kb-orchestrator/references/evidence-model.md` and
`kb-orchestrator/references/kb-schema.md` (processes and process steps).

## Hard rules

* Read-only. Read code, configuration and git history; run nothing.
* **Every step cites code** (or is marked `UNRESOLVED` with a question).
  Documents may corroborate a step, but cannot replace code evidence.
* Steps are in the order the code executes them, not the order a document
  lists them. Parallel or asynchronous work is shown as separate steps,
  with `async: true` and the channel.
* Business language in `action` ("Checks that enough stock is available").
  Class and method names go in the evidence `anchor`, not in the action.
* Stop at the edge of the estate. If the trail goes into a vendor system, a
  library you do not have, or manual work, write one `UNRESOLVED` step
  saying what is known, and add an open question.

## Method

1. **Find the entry point.** This is the screen action, API, consumer, job or
   file watcher that starts the process. Use the KB (`kbtool.py kb --id`,
   `kbtool.py search`) and the stitched links to find it, then open it.
2. **Walk forward**, one hop at a time:
   UI action -> API call (through the gateway if there is one) ->
   controller -> service logic -> validations and rules -> data reads and
   writes -> outbound calls and events -> consumers in other repositories ->
   their effects -> notifications, files, reports. Follow the happy path
   first.
3. **At every branch**, record `decision` (the business question) and
   `branches` (condition -> outcome). Link the rule: reuse a `BR-...` key
   from the KB, or add a new `rules` entity with the evidence.
4. **Exceptions**: failures the code handles (validation errors, a
   downstream system down, timeouts, compensation), in `exceptions`, each
   with `condition`, `handling` (the outcome for the user or the business),
   `status` and `evidence`.
5. **State changes**: every status assignment on the way, as `from -> to`,
   with the triggering step. They must agree with the state machine in the
   KB. If they do not, say so in `anomalies`.
6. **Downstream effects**: events consumed elsewhere, nightly jobs that pick
   up the data, files sent onward. A process often ends later than the HTTP
   response; include those steps and mark them `async: true`.
7. **Check what you have**: the trigger is real, every system in `systems`
   appears in a step, no step is claimed beyond its evidence, and the
   outcome matches the last steps.

## Step fields

`n`, `actor` (role or system), `system` (repository or `ext:` name),
`action`, and where they apply: `screen`, `api`, `rule`, `integration`,
`entity` (use KB keys or ids), `decision`, `branches`, `async`, `channel`,
`status`, `evidence`.

The report draws an arrow from the step's `system` to the system that
receives the call, so set `api` (the receiving API's key) or `integration`
(the integration key) on every step that crosses a system boundary.

## Output skeleton

```json
{
  "phase": "process",
  "packet": "<packet id>",
  "summary": "Place order traced across 4 systems in 9 steps; 2 decisions, 3 exception paths; fraud screening not found in code.",
  "entities": {
    "processes": [{
      "key": "PRC-place-order", "name": "Place an order",
      "description": "A clerk records a customer order; stock is checked and the order is saved as NEW.",
      "trigger": "Clerk submits the new-order screen", "actors": ["CLERK"],
      "systems": ["order-web", "api-gateway", "order-service", "inventory-service"],
      "outcome": "Order stored with status NEW; confirmation shown to the clerk",
      "status": "CONFIRMED",
      "steps": [
        {"n": 1, "actor": "CLERK", "system": "order-web", "action": "Enters customer number, product and quantity and submits",
         "screen": "order-web /orders/new", "api": "order-service POST /api/orders", "status": "CONFIRMED",
         "evidence": [{"type": "code", "repo": "order-web", "path": "src/pages/NewOrder.tsx", "lines": [20, 27], "anchor": "api.post('/api/orders'"}]},
        {"n": 2, "actor": "order-service", "system": "order-service", "action": "Rejects quantities above 50 per line",
         "rule": "BR-max-quantity-per-line", "decision": "Quantity above 50?",
         "branches": [{"condition": "yes", "outcome": "Request refused with a validation message"}],
         "status": "CONFIRMED", "evidence": [ ... ]}
      ],
      "exceptions": [{"condition": "Inventory service unavailable", "handling": "Order request fails; nothing is saved", "status": "CONFIRMED", "evidence": [ ... ]}],
      "state_changes": [{"entity": "order", "from": null, "to": "NEW", "step": 5}],
      "evidence": [ ... ]
    }],
    "rules": [], "questions": [], "anomalies": []
  },
  "coverage": {"read": ["order-web:src/pages/NewOrder.tsx", "order-service:src/**/OrderService.java"], "skipped": [], "notes": ""}
}
```

Validate with `kbtool.py check-output <file> --phase process`.

## Reply (at most 12 lines)

Steps and systems traced, decisions and exception paths, where the trail
stopped and why, and any difference from the proposal or the documents
(steps in another order, missing steps, extra systems).
