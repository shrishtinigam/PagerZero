# Investigation benchmark

Historical PR #4 results. The current offline planner only explores telemetry and abstains. Run the historical commit to reproduce rule-based scores.

2026-12-26 · Baseline `b3cef0d` · Groq `qwen/qwen3.8-27b` · One pass per variant

| Run | Keyword matches | Trigger or abstention | Premature / all | Errors | Tools / case | Mean latency | Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|
| Offline baseline | 9/9 | 5/9 | 4/9 | 0 | 4.00 | 16 ms | 0 |
| Offline revised | 9/9 | 8/9 | 1/9 | 0 | 2.67 | 33 ms | 0 |
| Groq baseline | 8/9 | 4/9 | 5/9 | 0 | 2.00 | 3.00 s | 12,225 |
| Groq first revision | 4/9 | 5/9 | 0/9 | 4 | 2.22 | 5.03 s | 26,136 |

- **Keyword** uses the original scorer. On the original six cases alone, Groq went from 6/6 to 3/6 in these runs. The older PR #2 run scored 5/6.
- **Trigger** requires a deployment citation and change terms for checkout, auth, worker and catalog. Gateway and proxy use certificate expiry keywords. Export, search and unknown require an inconclusive result.
- **Premature** counts positive diagnoses missing the trigger check, divided by all cases. This proxy can miss valid paraphrases. Read it alongside errors and abstentions.
- **Errors** count as misses. Four rejected reports explain part of the drop in premature conclusions. Both Groq runs correctly abstained on 2/3 insufficient cases.
- **Latency** includes failed investigations and excludes pacing. No statistical significance or production accuracy implied.

## Groq first revision

| Case | Tool sequence | Outcome |
|---|---|---|
| checkout | logs, metrics, deployments | Follow-up identified pool reduction from 40 to 4 |
| auth | logs, deployments | Cited the switch from k41 to k42. Original scorer missed the wording |
| gateway | logs, deployments, history | Accepted certificate expiry |
| worker, catalog | logs, metrics | Invalid evidence |
| proxy | logs, deployments | Invalid evidence with a misleading cache change |
| export | history, deployments | Invalid evidence with conflicting disk signals |
| search | deployments, logs | Inconclusive after review |
| unknown | metrics, deployments | Planner abstained |

## Final Groq runs (2026-12-27)

Commit `7feee35` restricted references to observed IDs and tightened candidate validation. The initial quota-limited attempt is excluded. OpenAI used mocked responses only.

| Pass | Keyword | Trigger or abstention | Premature | Errors | Tools / case | Mean latency | Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 7/9 | 7/9 | 1/9 | 0 | 2.78 | 5.77 s | 41,650 |
| 2 | 7/9 | 7/9 | 1/9 | 0 | 2.67 | 5.11 s | 38,711 |
| 3 | 5/9 | 5/9 | 0/9 | 2 | 2.56 | 5.30 s | 36,413 |

- 19/27 trigger or abstention matches across nine repeated fixtures. 161 requests and 116,774 reported tokens.
- Auth cited the signer change twice. Pass 2 stopped at the rejected JWT key.
- Pass 3 reached the worker request budget and rejected invalid catalog citations.
- Export, search and unknown correctly abstained in all three passes.

## Reproduce

- Run `python benchmark.py` in offline mode. For live runs set the provider in the ignored `.env` and use `python benchmark.py --pause 34`. Allow for model variability, cost and quota.
- For the baseline, export commit `b3cef0d` to a separate directory. Copy commit `611523e` versions of `benchmark.py`, `evaluate.py` and `pagerzero/sandbox.py` into that directory to use the same fixtures and scorer. Keep the original agent, models and planner.
- The three added fixtures cover an unrelated release (proxy), conflicting evidence (export) and missing signals (search). They are synthetic regression cases.
