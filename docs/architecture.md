# How PagerZero investigates an incident

This describes the data layer from [PR #6](https://github.com/shrishtinigam/PagerZero/pull/6) and investigation sessions in [PR #7](https://github.com/shrishtinigam/PagerZero/pull/7). The [roadmap](roadmap.md) tracks the redesign. [Future work](future-work.md) records open questions and experiments.

PagerZero investigates an alert using evidence supplied by the caller. A completed investigation can return a probable cause, citations, alternatives and remediation. A null cause can mean abstention, offline exploration, an exhausted budget or an error. Check `stop` and `termination_reason` before interpreting it.

## Request to report

```mermaid
flowchart TD
    A["POST /incidents"] --> B["Validate submitted evidence"]
    B --> C["Temporary telemetry index and file snapshots"]
    C --> S["Initialize session and register online preview evidence"]
    S --> D["Plan"]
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
| Input | [api.py](../pagerzero/api.py), [dataset.py](../pagerzero/dataset.py) | Require caller-supplied telemetry or attachments. Service names are labels. Only local Python callers can supply paths. |
| Mapped records | [ingestion.py](../pagerzero/ingestion.py), [analysis.py](../pagerzero/analysis.py) | Map JSON, JSONL and CSV fields, retain original parsed rows, build searchable tables and expose available tools. |
| Files | [artifacts.py](../pagerzero/artifacts.py), [pdf.py](../pagerzero/pdf.py) | Snapshot originals, checksum bytes and expose UTF-8 text or extracted PDF text through a bounded inventory and paged reads. |
| Session | [session.py](../pagerzero/session.py), [agent.py](../pagerzero/agent.py) | Register visible evidence, apply investigator edits and checkpoint graph state in memory. |
| Investigation | [agent.py](../pagerzero/agent.py), [planners.py](../pagerzero/planners.py) | LangGraph routes between planning, collection and evaluation. The planner chooses among actions permitted by the current schema. |
| Validation | [models.py](../pagerzero/models.py), [telemetry.py](../pagerzero/telemetry.py), [verification.py](../pagerzero/verification.py) | Validate typed decisions, check cited evidence and challenge a proposed diagnosis in a separate model call. |
| Inference | [providers.py](../pagerzero/providers.py), [inference.py](../pagerzero/inference.py) | OpenAI and Groq share the async client and usage budget. Offline mode performs deterministic exploration and returns no diagnosis. |

## How evidence reaches the model

1. **Discover.** The first online request includes incident metadata, available operations, services, field names and bounded samples. Small files can fit in full. Larger inputs may show only selected rows, columns or shortened text.
2. **Collect.** A tool returns observations with references and text. The graph records the query, rationale, latency and references. It deduplicates evidence by reference.
3. **Replan.** Each model request receives explicit context. Later planner calls get compact inventory, collected evidence, query history, hypotheses and review feedback. Complete observations remain available across turns. Partial preview fragments drop out after a tool call.
4. **Verify.** The graph checks that citations exist. A proposed cause needs support from at least two distinct origins by default. The reviewer must support the primary hypothesis with cited evidence including a log, metric, trace or attachment. Unresolved material questions or contradictions prevent acceptance. The verifier may add valid supporting observations for the same proposal. The final finding merges those citations, while the review stores the original proposal unchanged.

**Example.** In the [auth fixture](../fixtures/synthetic/auth.json), `auth/logs/raw-3-0` shows the rejected key and `auth/deployments/raw-2-0` shows the signer change. The planner can cite both immediately. A diagnosis with zero tool calls still requires a separate review. A stale validator cache remains a hypothesis until supported.

## Session contract

- The graph allocates one UUID before planning. This is the LangGraph thread ID and the final report ID. Each run uses a fresh in-memory checkpointer unless the Python caller supplies one.
- The first planner request includes the prepared preview. A parsed planner decision registers its evidence in the session. A failed first call leaves the preview out of the report and checkpoint evidence. See [preview status](setup.md#preview-status) for the distinction between a blocked request and an uncertain delivery.
- `preview_refs` identifies observations registered after preview trimming. `preview_coverage` counts complete mapped rows against rows in scope and marks whether each listed file fit in full. For PDFs this describes extracted text. Coverage stays fixed when tools fetch more evidence.
- An observation can be both a preview and a later tool result. Resolve it through `evidence` by reference. Check `calls[].refs` for tool provenance. Only complete mapped rows and fully displayed file text qualify for direct preview citation. Partial file samples, catalog entries and shortened rows are for discovery.
- The planner can include `notes` and `hypothesis_updates` alongside a normal decision. Named Markdown and JSON documents live in `workspace`. JSON uses encoded text. A null document body deletes that name. Documents never create filesystem paths. Hypothesis IDs identify revisions in `investigator_hypotheses`. Invalid references or conflicting citation labels reject the edit batch.
- Planner notes and hypotheses cannot create evidence or overwrite budgets. The verifier receives observations, coverage, the proposal, previous review context and structured investigator concerns. It sees competing claims, questions and conflicting references as leads to check. Free-form notes and investigator status labels stay out of the review request.
- Each review has an investigation-local `proposal_id` such as `P1`. The verifier returns the ID, an assessment of the supplied cause and separate alternatives. PagerZero checks the ID and builds the primary claim from the original proposal. This prevents a substituted claim from being published as verified. The reviewer can still misinterpret evidence.
- The verifier selects one action. `accept` requires support without material questions, counterevidence or a supported competitor. Both `investigate` and `inconclusive` require a blocking question. Only `investigate` requests sources. The primary status in stored reviews is derived from the decision. Older reviews keep their original fields.
- Inconsistent structured decisions use the existing repair allowance and shared budgets. A second failure with default settings stops as `invalid_response`. No text matching on feedback can approve a diagnosis. These checks cannot establish whether the cited records actually prove the claim.
- Reviewer feedback stays in review history and replanning context. When verification ends inconclusively the report recommends collecting more evidence before making changes.
- A repeated cause needs a new citable observation since its last review. Empty queries, file listings, identical file pages and re-reading a previewed log or deployment row cannot unlock another review. A revised cause can use existing evidence. The comparison normalizes case, whitespace and trailing sentence punctuation. It cannot detect arbitrary paraphrases.
- [config.py](../pagerzero/config.py) controls the combined serialized workspace and investigator hypothesis budget via `WORKSPACE_BYTES`. Excess edits return feedback to the planner and repeated failures stop the run. This bounds repeated prompt content independently of the provider token budget.

The online planner can also require unfiltered overview queries while sources remain unexplored. Availability of `read_artifact` bypasses that opening restriction, even for an empty attachment. The remaining opening policy is [tracked](future-work.md#investigation-behavior-and-experiments).

## What survives an investigation

| Data | Location and lifetime |
|---|---|
| Original user files | Remain with the caller. Closing the index removes temporary copies, extracted files and the per-investigation SQLite index. |
| In-progress work | LangGraph checkpoints hold incident metadata, file origins, evidence, edits, reviews and usage snapshots from completed steps. The active client, timer and bulk data stay outside the checkpoints. There is no restart recovery. |
| Completed API report | The API stores serialized report JSON in the SQLite database selected by `PAGERZERO_DB`. Retrieval loads the report without resuming the graph. |
| Citations | Reports retain excerpts and file IDs, names, sizes and checksums. Reopening the complete source requires the original inputs. IDs such as `A1` are local to one investigation. |

Mapped records use an inclusive start and exclusive end. Explicit windows exclude undated rows from discovery and queries. Local original-row access retains excluded records. Unmapped files have no implicit time filter. Pages and byte-identical copies of one file count as one origin. Mapped sources are grouped by signal type.

**Privacy.** Online calls can send previews and retrieved content to the provider. Saved reports can retain complete small files, mapped rows and workspace content even after temporary copies are deleted. Use approved, sanitized inputs. The demo API has no authentication.

## Limits and evaluation

- [config.json](../pagerzero/config.json) sets the soft investigation token limit and per-call output cap. Provider usage across planning, verification and repairs counts toward the threshold. The crossing response remains usable. Missing usage blocks further calls.
- [config.py](../pagerzero/config.py) defines preview, paging, time, tool, call and validation limits. Preview byte limits control input size independently of token accounting.
- The [evaluation loader](../evaluation/fixtures.py) submits [synthetic inputs](../fixtures/synthetic/) through the public contract. Production images contain no fixtures, labels or scoring code. The [RCAEval adapter](../evaluation/rcaeval.py) maps external data outside application code. Keep expected diagnoses and scoring rules outside investigator context.

See [setup](setup.md), [telemetry](telemetry.md), [files](artifacts.md) and [benchmark results](investigation.md) for examples and measurements.
