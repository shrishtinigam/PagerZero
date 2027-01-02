# Changelog

## 2027-01-02 - [Investigation sessions (#7)](https://github.com/shrishtinigam/PagerZero/pull/7)

- [BREAKING] `POST /incidents` requires `telemetry` or `artifacts`. Service-only requests return 422. Submit sample JSON explicitly. Production images no longer bundle fixtures.
- [NEW] Each investigation keeps notes, hypothesis revisions and in-memory checkpoints under one report ID.
- [NEW] The investigator can cite complete preview rows and pages directly. Reports show coverage, citations, sanitized inference errors and retry outcomes.
- [UPDATE] SQLite reports may retain complete small inputs and notes after temporary files are deleted. Older reports remain readable.
- [FIX] Bind reviews to the proposed cause, retain additional verified citations and block repeat reviews without new evidence.
- [FIX] Retry inconsistent verdicts, duplicate candidate IDs and invalid verifier citations within the existing budget. Keep verifier feedback out of remediation.
- [FIX] Match planner instructions to tool arguments and recognize raw citations to the same labeled row in evaluation.

## 2027-01-01 - [Investigation data layer (#6)](https://github.com/shrishtinigam/PagerZero/pull/6)

- [UPDATE] Replaced fixture-specific lookups with a temporary SQLite index per investigation. Synthetic cases, submitted telemetry and offline RCAEval imports share the same query tools.
- [BREAKING] Offline mode now returns observations and a null diagnosis. Use Groq or OpenAI for a diagnosis.
- [BREAKING] New calls use `calls[].query.tool` in place of `calls[].query.source`. Older stored reports remain readable.
- [NEW] `POST /incidents` accepts mapped JSON, JSONL and CSV alongside text files and text-based PDFs. Supplied data takes precedence over demos. Original fields remain available.
- [NEW] The planner previews small inputs, pages through larger files and can compare metrics, search logs and follow trace spans.
- [UPDATE] Temporary indexes and file copies are deleted after investigation. Reports retain file checksums and cited excerpts. Keep originals for replay.
- [FIX] Identical files count as one source. Mapped field discovery respects the incident time window.
- [UPDATE] Provider usage replaces byte estimates. The 24,000-token investigation limit stops the next call. Set token limits in `pagerzero/config.json` and preview and paging limits in `pagerzero/config.py`.
- [NEW] Compare Qwen reasoning settings on paired synthetic cases.

## 2026-12-31

- [NEW] Check local RCAEval telemetry files offline without model calls.
- [UPDATE] Load synthetic incidents from JSON and limit queries to available sources.

## 2026-12-26

- [NEW] Review competing explanations, request follow-up evidence and record verdicts in RCA reports.
- [UPDATE] Stop stalled investigations and share request and token limits across planning and review.
- [FIX] Constrain planner decisions to the available evidence and retry malformed model output once per turn.
- [NEW] Run investigations on Groq with Qwen3.8 27B using GROQ_API_KEY.
- [UPDATE] Reports distinguish missing or rejected credentials, rate limits and invalid model output.
- [NEW] Investigate synthetic incidents with offline rules or OpenAI across five failure scenarios and one inconclusive case.
- [NEW] Save RCA reports in SQLite and retrieve cited evidence, tool calls, latency and token usage by incident ID.
