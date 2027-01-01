# How PagerZero investigates an incident

This describes the implementation merged in [PR #6](https://github.com/shrishtinigam/PagerZero/pull/6). The [roadmap](roadmap.md) tracks the redesign. [Future work](future-work.md) records open questions and experiments.

PagerZero investigates an alert using evidence supplied by the caller. A completed investigation can return a probable cause, citations, alternatives and remediation. A null cause can mean abstention, offline exploration, an exhausted budget or an error. Check `stop` and `termination_reason` before interpreting it.

## Request to report

```mermaid
flowchart TD
    A["POST /incidents"] --> B["Validate submission or select demo"]
    B --> C["Temporary telemetry index and file snapshots"]
    C --> D["Plan"]
    D -->|Query| E["Collect observations"]
    E -->|New evidence or feedback| D
    D -->|Finding| F["Validate references"]
    F -->|Proposed cause| G["Review evidence and alternatives"]
    G -->|Investigate further| D
    G -->|Accept or abstain| H["Build report"]
    F -->|Abstention or invalid references| H
    D -->|Limit or error| H
    H --> I["Close temporary storage"]
    I -->|Save| J[("SQLite reports")]
    K["GET /incidents/{report_id}"] -->|Read by ID| J
```

The diagram shows the API path. Python callers can run [investigate_submission](../pagerzero/dataset.py) directly and receive a report without the API's database write.

## Where decisions are made

| Responsibility | Implementation | Behavior today |
|---|---|---|
| Input | [api.py](../pagerzero/api.py), [dataset.py](../pagerzero/dataset.py), [sandbox.py](../pagerzero/sandbox.py) | Accept inline data. Use a service demo only when both telemetry and attachments are omitted. Only local Python callers can supply paths. |
| Mapped records | [ingestion.py](../pagerzero/ingestion.py), [analysis.py](../pagerzero/analysis.py) | Map JSON, JSONL and CSV fields, retain original parsed rows, build searchable tables and expose available tools. |
| Files | [artifacts.py](../pagerzero/artifacts.py), [pdf.py](../pagerzero/pdf.py) | Snapshot originals, checksum bytes and expose UTF-8 text or extracted PDF text through a bounded inventory and paged reads. |
| Investigation | [agent.py](../pagerzero/agent.py), [planners.py](../pagerzero/planners.py) | LangGraph routes between planning, collection and evaluation. The planner chooses among actions permitted by the current schema. |
| Validation | [models.py](../pagerzero/models.py), [telemetry.py](../pagerzero/telemetry.py), [verification.py](../pagerzero/verification.py) | Validate typed decisions, check cited evidence and challenge a proposed diagnosis in a separate model call. |
| Inference | [providers.py](../pagerzero/providers.py), [inference.py](../pagerzero/inference.py) | OpenAI and Groq share the async client and usage budget. Offline mode performs deterministic exploration and returns no diagnosis. |

## How evidence reaches the model

1. **Discover.** The first online request includes incident metadata, available operations, services, field names and bounded samples. Small files can fit in full. Larger inputs may show only selected rows, columns or shortened text.
2. **Collect.** A tool returns observations with references and text. The graph records the query, rationale, latency and references. It deduplicates evidence by reference.
3. **Replan.** Each model request receives explicit context. Later planner calls get compact inventory, collected evidence, query history, hypotheses and review feedback. Initial record samples and file contents drop out after a tool call.
4. **Verify.** The graph checks that citations exist. A proposed cause needs support from at least two distinct origins by default. The reviewer must support the primary hypothesis with cited evidence including a log, metric, trace or attachment. Unresolved questions or contradictions prevent acceptance.

**Current gap.** A visible preview is separate from collected evidence. In the [auth fixture](../fixtures/synthetic/auth.json), the planner can see the signer change and the rejected key in the first request. It still has to retrieve observations to cite them. A reference proves which observation was collected. It cannot establish by itself that a claim follows from that observation.

The online planner can also require unfiltered overview queries while sources remain unexplored. Availability of `read_artifact` bypasses that opening restriction, even for an empty attachment. This behavior and preview citations are [tracked separately](future-work.md#investigation-behavior-and-experiments).

## What survives an investigation

| Data | Location and lifetime |
|---|---|
| Original user files | Remain with the caller. Closing the index removes temporary copies, extracted files and the per-investigation SQLite index. |
| In-progress work | Graph state holds observations, calls, hypotheses, reviews, feedback and stop state. The budget, index and initial preview live alongside the graph in memory. A process restart loses this work. |
| Completed API report | The API stores serialized report JSON in the SQLite database selected by `PAGERZERO_DB`. The report ID is created at completion. Retrieval loads the report without resuming the graph. |
| Citations | Reports retain excerpts and file IDs, names, sizes and checksums. Reopening the complete source requires the original inputs. IDs such as `A1` are local to one investigation. |

Mapped records use an inclusive start and exclusive end. Explicit windows exclude undated rows from discovery and queries. Local original-row access retains excluded records. Unmapped files have no implicit time filter. Pages and byte-identical copies of one file count as one origin. Mapped sources are grouped by signal type.

**Privacy.** Online calls can send previews and retrieved content to the provider. Deleting temporary copies leaves excerpts in saved reports. Use approved, sanitized inputs. The demo API has no authentication.

## Limits and evaluation

- [config.json](../pagerzero/config.json) sets the soft investigation token limit and per-call output cap. Provider usage across planning, verification and repairs counts toward the threshold. The crossing response remains usable. Missing usage blocks further calls.
- [config.py](../pagerzero/config.py) defines preview, paging, time, tool, call and validation limits. Preview byte limits control input size independently of token accounting.
- [Synthetic inputs](../fixtures/synthetic/) use the submission contract. The [RCAEval adapter](../evaluation/rcaeval.py) maps external data outside application code. Keep expected diagnoses and scoring rules outside investigator context.

See [setup](setup.md), [telemetry](telemetry.md), [files](artifacts.md) and [benchmark results](investigation.md) for examples and measurements.
