# Changelog

## 2027-01-01

- [FIX] Count identical attachments once and limit mapped field discovery to the requested time window.
- [UPDATE] Set soft investigation and per-call output limits in `pagerzero/config.json`. Provider usage replaces byte estimates.
- [NEW] Attach text files and PDFs, browse the file inventory and cite evidence from individual files.
- [NEW] Compare Qwen reasoning effort on paired synthetic incidents.
- [UPDATE] Configure preview sizes, paging and call limits in `pagerzero/config.py`.
- [NEW] Submit mapped JSON, JSONL or CSV records and inspect original fields during investigation.
- [BREAKING] Offline reports now return observations and a null diagnosis. New calls use typed tool arguments. Stored reports remain readable.

## 2026-12-31

- [NEW] Compare metric shifts, inspect exact log matches and follow trace spans in indexed telemetry.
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
