# PagerZero
## Adaptive Agentic AI for Automated Incident Investigation

PagerZero is an open-source AI engineering project exploring automated root cause analysis (RCA) through adaptive reasoning, dynamic tool orchestration, and retrieval-augmented generation.

Given a production alert, the agent investigates logs, metrics, deployment history, and technical documentation to identify probable root causes and generate evidence-backed remediation recommendations.

## Architecture
<img width="1554" height="1204" alt="image" src="https://github.com/user-attachments/assets/e7541ca9-4d66-4a6a-917a-fe2bd949f4be" />

## Core Features
| Capability | Approach |
|---|---|
| Agentic Workflows | Stateful execution, hypothesis generation and verification |
| Hybrid RAG | BM25, vector embeddings and reciprocal rank fusion |
| Tool Orchestration | MCP, semantic tool discovery and function calling |
| Adaptive Inference | Model routing, dynamic reasoning budgets and early stopping |
| Agent Memory | Persistent checkpointing and experience retrieval |
| Observability | Execution traces, token usage, latency and inference costs |

## Current Implementation

The MVP investigates synthetic incidents using LangGraph and four evidence sources. It supports offline rules, OpenAI and Groq. The architecture above shows the broader project scope.

<details>
<summary>Run the MVP</summary>

Investigate a synthetic service alert through a REST API. The default offline planner uses deterministic rules. OpenAI and Groq modes let the model choose each query based on the evidence so far.

## Run locally

Use Python 3.12 in an activated virtual environment.

```sh
python -m pip install -r requirements.txt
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
  -d '{"service":"checkout","description":"Checkout requests timing out"}'
curl http://127.0.0.1:8000/incidents/REPLACE_WITH_RETURNED_ID
```

Choose `checkout`, `auth`, `worker`, `catalog`, `gateway` or `unknown` (normal signals). Service selects a fixed sandbox. Offline rules use telemetry only. The description becomes the report summary and informs planning in OpenAI mode.

## Provider setup

| PAGERZERO_MODE | Key in .env | Default model |
|---|---|---|
| offline | None | Deterministic rules |
| openai | OPENAI_API_KEY | gpt-4.1-mini |
| groq | GROQ_API_KEY | qwen/qwen3.8-27b |

For example, set `PAGERZERO_MODE=groq` and fill in `GROQ_API_KEY` in `.env`. Leave `PAGERZERO_MODEL` empty to use the provider default. Clear overrides when switching providers. Both modes use the same AsyncOpenAI chat planner. The default Groq model runs with reasoning disabled to fit the JSON response budget.

Run `python evaluate.py` once for each mode to score the six synthetic fixtures. Exported variables take precedence over `.env`. Restart Uvicorn after editing the file. For Docker, pass `--env-file .env` to `docker run` before the image name.

A saved report can have a null diagnosis. Check `stop` for `missing_credentials` or `authentication_error` (check the selected key), `rate_limited` (wait before retrying), or `invalid_response` (check model compatibility and output length). The default models use strict JSON Schema. Other model IDs use JSON mode with local validation. The planner retries malformed decisions once per turn within the existing deadline. Authentication failures and throttling stop immediately. No provider fallback occurs.

## Investigation flow

FastAPI validates the incident. LangGraph alternates planning with a typed substring query over logs, metrics, deployments or historical incidents. The graph retains hypotheses and deduplicates observations by reference. It allows six queries plus a final planning turn within a 30-second async deadline. A diagnosis requires observed references from two sources. This checks provenance only. Review the evidence for causal relevance.

SQLite stores the final report including the call trace, investigation duration and reported token usage. A null cause means no diagnosis. Inspect `stop` for uncertainty, limits or errors. This local demo has no authentication or production connectors.

`evaluate.py` keeps answer labels outside the runtime and checks keywords plus abstention. These fixed examples test regressions and cannot establish real-world accuracy.

[Long-term design](https://github.com/user-attachments/assets/e7541ca9-4d66-4a6a-917a-fe2bd949f4be) includes MCP, hybrid retrieval, routing, memory, benchmarking, a dashboard and PagerDuty. Those remain future work.

</details>
