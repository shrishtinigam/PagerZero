# PagerZero

Investigate a synthetic service alert through a REST API. The default offline planner uses deterministic rules. OpenAI mode lets the model choose each query based on the evidence so far.

## Run locally

Use Python 3.12 in an activated virtual environment.

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python evaluate.py
python -m uvicorn pagerzero.api:app --env-file .env
```

Copy `.env.example` to `.env` before starting, or omit `--env-file .env` for offline defaults. To enable paid calls, set `PAGERZERO_MODE=openai` and `OPENAI_API_KEY`. Only use synthetic descriptions. The model receives the request and investigation context. The evaluator reads exported environment variables.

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

## Model choice

The online planner uses OpenAI Chat Completions with `gpt-4.1-mini` by default. Offline mode runs rules without an LLM. A candidate for local inference is Qwen3 via Ollama. Before adding it, test JSON decisions, citation validity and abstention against the same fixtures. Local inference is unverified.

## Investigation flow

FastAPI validates the incident. LangGraph alternates planning with a typed substring query over logs, metrics, deployments or historical incidents. The graph retains hypotheses and deduplicates observations by reference. It allows six queries plus a final planning turn within a 30-second async deadline. A diagnosis requires observed references from two sources. This checks provenance only. Review the evidence for causal relevance.

SQLite stores the final report including the call trace, investigation duration and reported token usage. A null cause means no diagnosis. Inspect `stop` for uncertainty, limits or errors. This local demo has no authentication or production connectors.

`evaluate.py` keeps answer labels outside the runtime and checks keywords plus abstention. These fixed examples test regressions and cannot establish real-world accuracy.

[Long-term design](https://github.com/user-attachments/assets/e7541ca9-4d66-4a6a-917a-fe2bd949f4be) includes MCP, hybrid retrieval, routing, memory, benchmarking, a dashboard and PagerDuty. Those remain future work.
