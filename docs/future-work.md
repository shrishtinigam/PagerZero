# PagerZero ideas for later

[Current architecture](architecture.md) · [Six-phase roadmap](roadmap.md)

These are open questions and experiments. Phase labels connect issues to the roadmap. Move resolved behavior into the architecture document when it ships.

## Files and retention

- Keep temporary snapshots disposable during benchmarks. Never remove original user files.
- Let users choose deletion after investigation or a retention period. Include derived files, search indexes, reports and evidence excerpts in the policy.
- Support resuming an investigation and asking follow-up questions. Keep durable session state separate from bulk data. Verify checksums when files are supplied again.
- Add OCR for scanned pages, diagram and graph interpretation, and structured table extraction with page references. Check extraction quality against original documents.
- Consider DOCX, spreadsheets, email attachments and safe archive inspection. Treat file contents as untrusted. Define resource limits before accepting public uploads.

## Investigation capabilities

- Give users per-investigation settings for cost, time, tool calls and context. Show when a limit prevented further checks.
- Improve generic reads with row ranges, selected columns, time filters and exact text search. Keep benchmark names, paths and labels out of application logic.
- Keep common calculations easy to call. Explore isolated read-only SQL for new questions, then sandboxed Python if needed. Preserve full intermediate results and cite the inputs and operations.
- Compare direct reading, exact computation and optional retrieval. Evaluate BM25 before adding embeddings. Test delegated extraction or summarization with GPT-OSS only when requested.
- Explore live connectors for Grafana, Loki, Kubernetes, cloud services and warehouses after the static-file contract is stable.

## Evaluation and product

- Compare full history, structured memory and adaptive compaction with recoverable evidence. Track missed facts, repeated calls, latency, cost and accuracy.
- Compare Qwen reasoning levels with fixed budgets. Check completion truncation and prompt overhead before attributing changes to reasoning quality.
- Check for disagreements between structured verdicts, candidate status and feedback. Test claims that infer missing infrastructure or treat a past incident as proof of a current condition. See the [targeted replay](investigation.md).
- Test verification against misleading clues and downstream symptoms. Evaluate new systems with held-out incidents and check for shortcuts caused by benchmark formatting.
- Compare a general-purpose agent and PagerZero under matched constraints when affordable.
- Offer a human-confirmed incident report with timeline, citations, charts and remediation after the initial diagnosis.

## Investigation behavior and experiments

- Test when independent signals in a single file can corroborate a diagnosis. Today one file counts as one source. Check for overlapping exports and reformatted copies that differ in bytes but repeat the same evidence.
- **Preview evaluation.** Measure when direct citations reduce redundant reads and when partial samples lead to unsupported generalizations. Compare evidence retention and token cost as the workspace grows.
- **Phase 5 — Forced tool use.** The opening schema can still require an unfiltered overview when evidence is sparse or feedback requests another check. An empty attachment changes the available actions. Test targeted first queries, immediate proposals, abstention and reviewer follow-up without a prescribed query order. Keep verification and measure premature conclusions separately.
- Isolate the value of initial context. Compare metadata only, bounded previews and a direct full-evidence baseline without tools on cases that fit. Keep the model, reasoning effort, cases, scoring and budgets matched. Record how much evidence each arm actually saw.
- Keep the nine small fixtures for regression testing. Add unseen cases with varying source types and sizes, unrelated deployments, delayed effects, competing causes and missing evidence. Separate diagnosis accuracy from correct abstentions.
- Check factual claims against cited records, including timestamps and values. The checkout scorer accepted a date one day early and previously rejected a plausible diagnosis missing the old pool size.
- Measure JSON repair attempts and recoveries separately from terminal invalid responses and truncated completions.
- Measure how often the final call crosses the soft token limit and by how much. Track call-limit stops separately from token stops and evaluate a per-investigation cost ceiling.

## Session and context

- **Phase 2.** Decide how to resume after temporary files disappear. Compare verified resubmission with opt-in retention. Test interruption, missing or changed inputs, checkpoint compatibility, uncertain usage after a failed request and isolation across investigations.
- **Phase 4.** Preserve open questions, contradictory evidence and recoverable result references when initial samples leave the prompt. Measure repeated queries and token duplication. Verify provider caching support and actual cache hits before claiming savings.

## Longer-term integrations

- Explore MCP and dynamic tool discovery as the registry grows. Compare exact computation, retrieval and combined approaches under matched budgets before adding hybrid search with embeddings and reciprocal rank fusion.
- Evaluate adaptive reasoning effort and model routing by task. Keep cross-incident memory separate from single-investigation recovery. Define consent and access boundaries before reusing past evidence.
- Consider PagerDuty ingestion and a dashboard after the investigation and report contracts stabilize.

## Maintenance and storage

- Separate indexing, queries and tool execution in `analysis.py`. Keep planner schemas, runtime checks and tool descriptions consistent by sharing definitions.
- Profile temporary SQLite storage and indexing time, including field discovery for bounded windows. The 99 MB RE2-OB sample used about 355 MB of temporary disk. Reduce duplication while preserving original records and stable citations.
