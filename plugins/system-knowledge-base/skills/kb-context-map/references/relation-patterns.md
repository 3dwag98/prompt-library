# Relation patterns between contexts

Pick the pattern that matches what the code does, not what the diagram on the
wiki says. Each pattern lists the evidence that identifies it.

| Pattern | Meaning | Evidence in code |
|---|---|---|
| `customer-supplier` | The downstream context needs something; the upstream context provides it and takes its needs into account. | Downstream calls an API or consumes events designed for it; upstream has consumer-specific fields or endpoints. |
| `conformist` | The downstream context adopts the upstream model as is. | Downstream uses the upstream's payloads, enums and names directly; no translation layer. |
| `anticorruption-layer` | The downstream context translates the upstream model into its own. | A client, adapter or mapper module converts external payloads (for example a partner gateway client). |
| `open-host-service` | The upstream context publishes a general protocol for many consumers. | A versioned API, a published event schema, an OpenAPI or AsyncAPI document, several consumers. |
| `published-language` | Contexts exchange a documented shared format. | Shared schemas (Avro, Protobuf, JSON Schema), file layouts agreed with partners. |
| `shared-kernel` | Two contexts share a part of the model and must change it together. | A shared library or module imported by both, a shared table both write. |
| `partnership` | Two contexts succeed or fail together and coordinate changes. | Mutual calls, matching releases, co-change across repositories. |
| `separate-ways` | No integration; duplication is accepted. | Similar logic in both, no calls between them. |
| `big-ball-of-mud` | No clear boundary; models are entangled. | Cycles between systems, many shared tables, cross-writes. |

Coupling tells *how* the relation is carried: `api`, `event`, `file`, `data`
(reads the other's database or bucket), `shared-data` (both write),
`library`, `workflow` (DAG dependencies, Step Functions, schedulers).

Flag as findings or decisions:

* `shared-data` coupling between contexts (two writers of one store).
* `conformist` relations to external partners (a partner change breaks you).
* Cycles between contexts.
* A relation carried only by a schedule (a DAG that assumes another DAG
  finished) without a sensor, dataset or trigger.
