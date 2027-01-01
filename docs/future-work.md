# PagerZero ideas for later

These are open questions and experiments, not committed milestones. Update this file as decisions change.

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
- Test verification against misleading clues and downstream symptoms. Evaluate new systems with held-out incidents and check for shortcuts caused by benchmark formatting.
- Compare a general-purpose agent and PagerZero under matched constraints when affordable.
- Offer a human-confirmed incident report with timeline, citations, charts and remediation after the initial diagnosis.
