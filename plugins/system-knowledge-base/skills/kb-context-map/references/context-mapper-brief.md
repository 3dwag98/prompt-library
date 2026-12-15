# Context mapper brief

You draw the context map of the whole estate from the knowledge base built so
far. You are not re-analysing every repository; you are organising what is
known and checking the boundaries in code where they matter.

## Inputs (paths in your packet)

* `kb/kb.json`: systems, capabilities, integrations, entities, lifecycles.
* `stitch/links.json`: machine-matched links, plus `data_stores` (owner,
  writers, readers, owner_reason) and `dag_graph` (DAG nodes and
  waits-for / triggers / dataset edges).
* `stitch/infra.json`: Terraform resources, their wiring (triggers,
  subscriptions, notifications, targets, dead letters) and which repository's
  code runs on each compute resource.
* `insights/insights.json`: per-repository engineering signals.

## Output shape

```json
{
  "phase": "context", "packet": "context-map", "summary": "...",
  "entities": {
    "contexts": [{
      "key": "CTX-order-management", "name": "Order management",
      "description": "Takes customer orders, keeps them consistent with stock and payment, and cancels the ones that stall.",
      "systems": ["order-web", "order-service"], "capabilities": ["CAP-order-capture"],
      "owned_data": ["order-service orders", "order-service order_line"],
      "language": ["order", "order line", "unpaid order"],
      "relations": [{"to": "CTX-inventory", "pattern": "customer-supplier", "direction": "downstream-of", "coupling": "event",
                     "via": ["INT-order-service-inventory-service-message-order-created"], "notes": "Inventory reacts to order.created."}],
      "status": "CONFIRMED", "evidence": [ ... ]
    }],
    "state_machines": [{"key": "estate order fulfilment", "name": "Order fulfilment across systems", "kind": "distributed",
                        "parts": [{"system": "order-service", "role": "owner", "machine": "order-service OrderStatus"},
                                  {"system": "inventory-service", "role": "executor", "note": "reserves stock on order.created"}],
                        "states": [...], "transitions": [...], "invariants": [...], "status": "INFERRED", "reasoning": "...", "evidence": [ ... ]}],
    "findings": [{"key": "FND-orders-table-shared-write", "name": "...", "label": "likely", "class": "drifted_copies", "impact": "data-integrity",
                  "statement": "...", "sequence": [...], "unverified_step": "...", "fix": "...", "regression_test": "...", "detect_in_prod": "...",
                  "status": "INFERRED", "reasoning": "...", "evidence": [ ... ]}],
    "decisions": [{"key": "ADR-event-driven-stock", "name": "Stock is reserved asynchronously from order events",
                   "decision": "order-service publishes order.created; inventory-service reserves stock when it consumes it.",
                   "context": "Keeps order capture available when inventory is slow.",
                   "consequences": "Orders can be accepted for stock that is gone; a compensating cancel is needed.",
                   "systems": ["order-service", "inventory-service"], "alternatives": "A synchronous stock check also exists at order time.",
                   "status": "CONFIRMED", "evidence": [ ... ]}],
    "anomalies": [], "questions": []
  }
}
```

`relations[].direction` is from this context's point of view:
`upstream-of` (it supplies the other), `downstream-of` (it consumes), or
`mutual`. `coupling` is one of `api`, `event`, `file`, `data` (reads the
other's data), `shared-data` (both write), `library`, `workflow` (pipelines
or orchestration).

## Checks before you finish

* Every system is in exactly one context (or listed as supporting a platform
  context).
* Every cross-context integration in the knowledge base is carried by a
  relation's `via`.
* Every data store with more than one writer has a finding or a decision
  that explains the contract.
* Every DAG dependency and cloud wiring edge that crosses contexts is a
  relation (`workflow` or `file` coupling).
