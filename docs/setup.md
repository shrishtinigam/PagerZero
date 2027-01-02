# Run the PagerZero MVP

Submit inline telemetry or [incident files](artifacts.md) through the REST API. Offline mode returns observations. OpenAI and Groq modes let the model choose each query based on the evidence so far.

## Run locally

Use Python 3.12 in an activated virtual environment.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
python evaluate.py  # uses .env if present
python -m uvicorn pagerzero.api:app --env-file .env
```

For offline defaults, omit `--env-file .env`. For online runs, copy `.env.example` to `.env` and configure one provider below. Keep keys out of Git. Online requests send the incident and evidence to that provider and may incur charges.

Alternatively run with Docker.

```sh
docker build -t pagerzero .
docker run --rm -p 127.0.0.1:8000:8000 -v pagerzero:/data pagerzero
```

## Try an incident

Use [Swagger UI](http://127.0.0.1:8000/docs) or a POSIX shell.

```sh
curl -X POST http://127.0.0.1:8000/incidents -H 'Content-Type: application/json' \
  --data-binary @fixtures/synthetic/checkout.json
curl http://127.0.0.1:8000/incidents/REPLACE_WITH_RETURNED_ID
```

The example reads the JSON file on the client. Supply a nonempty `telemetry` or `artifacts` list for every service. Requests with only a description and service return HTTP 422. Offline mode collects observations and abstains. The description becomes the report summary and informs planning in both online modes.

## Provider setup

| PAGERZERO_MODE | Key in .env | Default model |
|---|---|---|
| offline | None | Observations only |
| openai | OPENAI_API_KEY | gpt-4.1-mini |
| groq | GROQ_API_KEY | qwen/qwen3.8-27b |

For example, set `PAGERZERO_MODE=groq` and fill in `GROQ_API_KEY` in `.env`. Leave `PAGERZERO_MODEL` empty to use the provider default. Clear overrides when switching providers. Both modes use the same AsyncOpenAI chat planner. The default Groq model runs with reasoning disabled to fit the JSON response budget.

Run `python evaluate.py` to inspect offline observations or score live diagnoses. Exported variables take precedence over `.env`. Restart Uvicorn after editing the file. For Docker, pass `--env-file .env` to `docker run` before the image name.

A saved report can have a null diagnosis. Check `stop` for `missing_credentials` or `authentication_error` (check the selected key), `rate_limited` (wait before retrying), or `invalid_response` (check model compatibility and output length). The default models use strict JSON Schema. Other model IDs use JSON mode with local validation. The planner retries malformed decisions once per turn within the existing deadline. Authentication failures and throttling stop immediately. No provider fallback occurs.

### Diagnosing invalid output

Inspect `inference_issues` in the report. Each entry identifies the planner or verifier, API call, attempt, error code, sanitized schema fields when available and retry outcome. A recovered attempt means a subsequent response parsed successfully. A diagnosis still needs evidence checks. Older reports default to an empty list.

Verifier responses use the same retry allowance for malformed JSON and inconsistent assessments. Check `inference_issues` for `duplicate_candidate_id`, `conflicting_citation` (the same reference on both sides of one claim) or `unknown_citation` (a reference outside the supplied evidence). One retry is allowed by default, subject to the remaining budget. Repeated failures end with `invalid_response`. A stale proposal ID still fails the final evidence check.

The repair request includes only schema guidance and safe validation categories. Rejected generations are inspected in memory when available. Raw provider errors, arbitrary field names and failed output text are excluded from these diagnostics. A provider rejection without usage can leave total tokens unknown.

## Investigation flow

- **Session** — Online planning starts with citable preview evidence. Inspect `preview_status`, `preview_refs`, `preview_coverage`, `workspace` and `investigator_hypotheses` on the report. Offline exploration skips model previews.
- **Plan** — Select a source based on evidence gaps. Skip searches already covered by a broader substring query.
- **Collect** — Store evidence by reference and record the query purpose in `calls[].rationale`.
- **Evaluate** — Challenge a proposed cause against alternatives, contradictions and open questions. Check cited references independently. By default, a diagnosis needs citations from two sources, including at least one log, metric, trace or attachment. The validator groups identical attachments by the SHA-256 checksum of their original bytes.
- **Replan** — Pass review feedback and candidate updates back to the planner. Return a null cause if the investigation stalls or evidence remains insufficient.
- **Inspect** — Read `reviews` for proposals, competing hypotheses, verdicts and follow-up recommendations. Existing reports can omit the new fields.

### Preview status

| `preview_status` | Meaning |
|---|---|
| `not_requested` | No planner request started, including offline runs and zero budgets. |
| `unconfirmed` | A request was attempted without a completion. Delivery is unknown. |
| `invalid_response` | A completion arrived but no valid planner decision was parsed. |
| `registered` | The first valid planner decision registered the preview, even if a later step failed. |

Older reports can omit this field. Registration records the availability of evidence to the planner. It cannot prove that the model used every observation.

### Execution limits

| Default budget | Scope |
|---|---|
| 6 queries | Executed searches |
| 12 LLM calls | Planner, evaluator and format repairs combined |
| 24,000 tokens | Soft limit on reported input and output across the investigation |
| 700 completion tokens | Output cap for each individual request |
| 30 seconds | Investigation loop after file parsing and indexing |

Edit `token_budget` and `completion_tokens` in [config.json](../pagerzero/config.json) and restart the process. For Docker, rebuild the image or mount the file at `/app/pagerzero/config.json`. A zero investigation budget disables provider calls.

PagerZero counts provider usage for planner, verifier and repair responses before parsing their content. It uses `total_tokens` or the sum of reported prompt and completion counts. The response that reaches or exceeds the threshold is processed normally. A subsequent request stops with `stop=limit` and `termination_reason=tokens`. The last request can exceed the threshold by its entire input and output, so this is not a billing cap.

A successful response without usable counts blocks subsequent inference with `usage_missing`. A provider JSON rejection still permits a bounded repair. Incomplete usage is reported as null. Timeouts and provider errors keep their existing stop codes.

Offline mode runs available summaries and searches with zero provider calls. It returns an inconclusive finding. Older reports may contain diagnoses from retired signature rules.

SQLite stores the final report including the call trace, investigation duration and reported token usage. A null cause means no diagnosis. Inspect `stop` for uncertainty, limits or errors. This local demo has no authentication or production connectors.

`evaluate.py` keeps answer labels outside the runtime and checks keywords plus abstention. These fixed examples test regressions and cannot establish real-world accuracy.

[Long-term design](https://github.com/user-attachments/assets/e7541ca9-4d66-4a6a-917a-fe2bd949f4be) includes MCP, hybrid retrieval, routing, memory, benchmarking, a dashboard and PagerDuty. Those remain future work.

## Development checks

```sh
python -m pip install -r requirements-dev.txt
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

These checks run locally without provider credentials.

## Docker CI

Pull requests to main and pushes to main run Ruff on Ubuntu and Pytest in the test image.
The offline smoke test checks that the production image excludes evaluation data, posts a fixture from the host, replaces the production container
and retrieves the same report from a shared SQLite volume. No provider secrets are required.

```sh
docker build --target test -t pagerzero-test .
docker run --rm --network none pagerzero-test
docker build -t pagerzero .
```
