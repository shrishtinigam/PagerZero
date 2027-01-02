# Investigation benchmark

[Latest paired Groq results](#pr-7-paired-groq-evaluation) · [PR #6 results](#groq-rerun-with-provider-reported-usage-2027-01-01) · [Earlier paired run](#paired-groq-run-2027-01-01)

The trigger scorer now recognizes both formatted tool citations and raw pages from the same labeled row. A matching reference alone does not verify every claim in a diagnosis.

## PR 7 paired Groq evaluation

On 2027-01-02, PR #7 at `1d201d2` scored 14/18 compared with 12/18 in the saved PR #6 run. We alternated reasoning settings and ran each of the nine unchanged synthetic cases once per setting. Both runs used Groq `qwen/qwen3.8-27b`, a 24,000-token soft budget and 700 output tokens per call. Rescoring PR #6 with the updated citation rules preserved every result.

| Run | Trigger or abstention | Diagnoses | Correct abstentions | Attempts | Tools | Mean time | Reported tokens | Estimated USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| #6 none | 6/9 | 4/6 | 2/3 | 60 | 36 | 6.23 s | 68,228 | 0.0792 |
| #7 none | 7/9 | 5/6 | 2/3 | 21 | 1 | 4.82 s | 38,343 | 0.0523 |
| #6 low | 6/9 | 4/6 | 2/3 | 69 | 37 | 13.31 s | 107,156 | 0.1681 |
| #7 low | 7/9 | 5/6 | 2/3 | 27 | 2 | 6.62 s | 54,881* | 0.0851* |

\* Proxy low had incomplete usage. Estimates apply the same $0.80 input and $4 output per million rates as PR #6 to returned usage only.

| Case | #6 none | #7 none | #6 low | #7 low |
|---|---|---|---|---|
| checkout | Diagnosis | Diagnosis | Diagnosis | Diagnosis |
| worker | Diagnosis | Diagnosis | Diagnosis | Diagnosis |
| auth | Diagnosis | Diagnosis | Diagnosis | Diagnosis |
| gateway | insufficient_evidence | invalid_review | Diagnosis | Diagnosis |
| catalog | Diagnosis | Diagnosis | stalled | Diagnosis |
| proxy | invalid_response | Diagnosis | stalled | invalid_review |
| export | llm_calls | invalid_review | Unsupported diagnosis | Unsupported diagnosis |
| search | Correct abstention | Correct abstention | Correct abstention | Correct abstention |
| unknown | Correct abstention | Correct abstention | Correct abstention | Correct abstention |

### Review notes

- Every PR #7 preview included all 12 records. The reduced tool count does not measure retrieval quality on large inputs.
- Gateway none and proxy low failed verifier evidence checks. The logs do not distinguish conflicting citations from unknown references. Export none failed candidate ID validation. Five other validation issues recovered on retry.
- Export low assumed a separate full mount after rereading the same logs. Its first review correctly flagged the missing mount mapping. Both auth diagnoses identify rotation but make an unsupported claim about current JWKS state.
- This is one paired pass. A trigger match can include other factual errors. Historical runs cannot isolate the effect of the new verifier.

## Citation and candidate ID follow-up · 2027-01-02

After moving citation and candidate ID checks into the bounded retry step, we repeated only the three `invalid_review` runs from the paired evaluation. All returned valid reports. Two matched the expected outcome.

| Case | Effort | Result | Attempts | Tokens |
|---|---|---|---:|---:|
| Gateway | none | Matched certificate expiry after a conflicting acceptance was corrected. Feedback incorrectly dated expiry to 10:05, although the log already reported expiry at 10:02. | 3 | 4,973 |
| Proxy | low | Matched certificate expiry. | 2 | 3,802 |
| Export | none | Accepted local disk exhaustion without establishing which filesystem the utilization metric measured. Expected abstention. | 2 | 3,543 |

Zero tool calls, 12,318 reported tokens, 5.51 s mean latency and $0.0181 estimated cost. The original ID and citation errors did not recur. Mocked tests cover recovery, repeated invalid replies and budget exhaustion for those errors. The reruns include new planner decisions and do not replace the full-run scores.

## Verifier follow-up · 2027-01-02

We repeated only the three misses from the targeted replay once each on Groq `qwen/qwen3.8-27b` at `low`. All three passed the trigger or abstention check. The planner ran again, so this small sample cannot isolate the verifier change or estimate overall accuracy.

| Case | Decision | Attempts | Reported tokens | Latency |
|---|---|---:|---:|---:|
| Checkout | Accepted the pool limit reduction from 40 to 4 | 2 | 3,745 | 5.79 s |
| Export | Abstained because the backing device and utilization of `/spool` were unknown | 2 | 3,974 | 4.54 s |
| Gateway | Requested a check of the expiry time, then accepted certificate expiry after the planner removed the unsupported time range | 5 | Incomplete | 13.16 s |

No tools ran. Gateway revised its claim using existing evidence. Groq rejected one planner response missing `hypothesis` and `query`. The retry succeeded. Estimated cost from returned usage was $0.0268, excluding any unreported usage. Mean latency was 7.83 s. No verifier repairs were needed in these three runs. Mocked tests exercise correction, repeated inconsistency and budget exhaustion.

## Targeted Groq replay · 2027-01-02

At `481b3db`, the full paired run scored 5/9 at `none` and 3/9 at `low`. Seven runs ended with invalid responses and one with an invalid review. The original reports lacked the rejected fields. We corrected conflicting tool argument instructions, added field-specific repairs and allowed the verifier to cite additional observed evidence.

We repeated only those eight failures once with the original settings on Groq `qwen/qwen3.8-27b`. All eight returned valid reports without format repairs, truncation or budget stops. The original validation failures did not recur, so their exact causes remain unconfirmed.

| Case | Effort | Result | Review finding |
|---|---|---|---|
| Auth | none | Match | Found signer rotation. The current JWKS refresh failure was inferred from history. |
| Export | none | Correct abstention | Follow-up review ended inconclusive. |
| Catalog | low | Match | Identified the cache capacity reduction. |
| Checkout | low | Miss | Feedback endorsed the pool reduction but the structured verdict was inconclusive. |
| Export | low | Miss | Accepted a separate full mount without mount-specific measurements. |
| Gateway | low | Miss | Feedback endorsed certificate expiry but the verdict was inconclusive and a competing cause was marked supported. |
| Search | low | Correct abstention | Planner abstained directly. |
| Worker | low | Match | Identified the deployment change. |

Five of eight passed the trigger or abstention check. A match can still contain unsupported details. PagerZero follows the structured verdict even when feedback disagrees. The replay used 17 model calls, zero tool calls, 32,397 reported tokens and 4.56 s mean latency. Estimated cost was $0.0485 using [Groq rates](https://console.groq.com/docs/models). This selected subset cannot establish overall accuracy or a change from baseline. No RCAEval cases ran.

## PR #4 baseline

The current offline planner only explores telemetry and abstains. Run the historical commit to reproduce rule-based scores.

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

## Early PR #6 diagnostics

Iterations used different prompts and schemas. The three-pass row covers three runs of the same nine cases. Short debugging probes are excluded.

| Iteration | Keyword | Trigger or abstention | Errors | Reported tokens |
|---|---:|---:|---:|---:|
| Initial 3 passes combined | 4/27 | 4/27 | 14 | 52,047 |
| Overview filters constrained | 1/9 | 1/9 | 8 | 45,293 |
| Per-tool schemas | 3/9 | 3/9 | 0 | 39,510 |
| Earlier follow-up guard | 3/9 | 2/9 | 3 | 72,286 |

The per-tool schema pass abstained on all nine cases. In the follow-up guard run, checkout identified the new pool size but omitted the old value required by the scorer. Earlier PR #5 runs recorded 22/36 trigger or abstention matches on a different representation.

## Paired Groq run, 2027-01-01

One investigation per setting for each of nine synthetic fixtures, alternating which setting ran first. The model was `qwen/qwen3.8-27b`. Both arms used the same fixtures, prompts, tools, scorer and limits (6 queries, 12 requests, 24,000 tokens, 700 tokens per completion and 30 seconds per investigation).

| Effort | Keyword or abstention | Trigger or abstention | Budget stops | Mean tools | Mean latency | Input tokens | Output tokens | Estimated USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| none | 7/9 | 7/9 | 1 | 4.44 | 6.73 s | 76,414 | 10,471 | 0.1030 |
| low | 6/9 | 6/9 | 2 | 4.11 | 10.39 s | 79,119 | 24,569 | 0.1616 |

| Case | none | low |
|---|---|---|
| checkout | Trigger match | Trigger match |
| worker | Token budget | Stalled |
| auth | Trigger match | Token budget |
| gateway | Abstained | Token budget |
| catalog | Trigger match | Trigger match |
| proxy | Trigger match | Trigger match |
| export | Correct abstention | Correct abstention |
| search | Correct abstention | Correct abstention |
| unknown | Correct abstention | Correct abstention |

- Across both settings, the provider reported 0 length-truncated completions. This historical run used a byte-based reservation that could stop investigations below 24,000 reported tokens. See [current budget behavior](setup.md) before comparing later runs.
- The scorer checks specific phrases, citations on four change cases and expected abstentions. It misses factual errors. For example, checkout with `none` got the pool change right but dated it December 25 instead of December 26.
- Estimates use [Groq pricing](https://console.groq.com/docs/models) of $0.80 per million input and $4.00 per million output tokens. One pair per case cannot establish a reliable ranking.
- Reproduce with `python benchmark.py --compare-effort` in Groq mode with the default model. This runs 18 billable investigations and emits one JSON line per result.

## Groq rerun with provider-reported usage, 2027-01-01

Repeated the paired run above using the same nine fixtures and model. The 24,000-token budget now checks reported usage before the next request. Each call still allows 700 output tokens. No live RCAEval data was sent.

| Effort | Trigger or abstention | Diagnoses | Correct abstentions | Token stops | Mean tools | Mean seconds | Tokens | Est. USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| none | 6/9 | 4/6 | 2/3 | 0 | 4.00 | 6.23 | 68,228 | 0.0792 |
| low | 6/9 | 4/6 | 2/3 | 0 | 4.11 | 13.31 | 107,156 | 0.1681 |

| Case | none | low |
|---|---|---|
| checkout | Match | Match |
| worker | Match | Match |
| auth | Match | Match |
| gateway | insufficient evidence | Match |
| catalog | Match | stalled |
| proxy | invalid response | stalled |
| export | 12-call limit | Unsupported diagnosis |
| search | Correct abstention | Correct abstention |
| unknown | Correct abstention | Correct abstention |

Both settings saw all 12 telemetry rows in the initial preview for each case. The run tests diagnosis on small inputs. It does not establish large-file retrieval quality or isolate the effect of budget accounting. Each setting ran once per case. The scorer can accept unsupported details, such as the assertion in the low-effort auth response that validators skipped a JWKS refresh. The evidence shows a key change and rejection, but does not directly record a refresh failure.

- The earlier run had three token stops. This run had none, and no case reached 24,000 reported tokens. The provider reported zero length-truncated completions. The proxy failure under `none` was an invalid model response. Its exact validation error was not logged.
- Export under `low` claimed a separate full spool volume despite no volume-level telemetry. This is a false positive on an expected abstention.
- Usage for `none` was 60 calls, 60,530 input tokens and 7,698 output tokens. Usage for `low` was 69 calls, 81,422 input tokens and 25,734 output tokens. Estimates use the [Groq rates](https://console.groq.com/docs/models) above.

## Reproduce

- Run `python benchmark.py` in offline mode. For live runs set the provider in the ignored `.env` and use `python benchmark.py --pause 34`. Allow for model variability, cost and quota.
- For the baseline, export commit `b3cef0d` to a separate directory. Copy commit `611523e` versions of `benchmark.py`, `evaluate.py` and `pagerzero/sandbox.py` into that directory to use the same fixtures and scorer. Keep the original agent, models and planner.
- The three added fixtures cover an unrelated release (proxy), conflicting evidence (export) and missing signals (search). They are synthetic regression cases.
