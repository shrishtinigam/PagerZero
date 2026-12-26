# Changelog

## 2026-12-26

- [FIX] Constrain planner decisions to the available evidence and retry malformed model output once per turn.
- [NEW] Run investigations on Groq with Qwen3.8 27B using GROQ_API_KEY.
- [UPDATE] Reports distinguish missing or rejected credentials, rate limits and invalid model output.
- [NEW] Investigate synthetic incidents with offline rules or OpenAI across five failure scenarios and one inconclusive case.
- [NEW] Save RCA reports in SQLite and retrieve cited evidence, tool calls, latency and token usage by incident ID.
