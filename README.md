# PagerZero
**Adaptive Agentic AI for Automated Incident Investigation**

PagerZero is an open-source AI engineering project exploring automated root cause analysis (RCA) through adaptive reasoning, dynamic tool orchestration, and retrieval-augmented generation.

- **Inputs** — Production alerts, logs, metrics, deployment history and technical documentation.
- **Output** — Probable root causes, supporting evidence, alternative hypotheses and remediation steps.

## Architecture

[Current implementation](docs/architecture.md) · [Roadmap](docs/roadmap.md) · [Future work](docs/future-work.md)

<img width="1554" height="1204" alt="image" src="https://github.com/user-attachments/assets/e7541ca9-4d66-4a6a-917a-fe2bd949f4be" />

## Core Features

| Capability | Available in the MVP | Planned |
|---|---|---|
| Agentic Workflows | Stateful LangGraph execution, hypothesis verification, follow-up queries and citation checks | — |
| Hybrid RAG | Literal search over supplied incident history | BM25, vector embeddings and reciprocal rank fusion |
| Tool Orchestration | Read-only queries across logs, metrics, traces, deployments and incidents | MCP, semantic tool discovery and function calling |
| Adaptive Inference | Offline exploration, OpenAI or Groq, early stopping and fixed budgets | Model routing and dynamic reasoning budgets |
| Persistence & Memory | In-memory LangGraph checkpoints, investigator notes and SQLite reports | Durable recovery and experience retrieval |
| Observability | Execution traces, token usage and latency | Inference costs |

## Quick Start

**Python 3.12** · **FastAPI** · **Pydantic** · **LangGraph** · **SQLite**

```sh
python -m pip install -r requirements.txt
python -m uvicorn pagerzero.api:app --reload
```

[Swagger UI](http://127.0.0.1:8000/docs) · `POST /incidents` · `GET /incidents/{report_id}`

```json
{"service": "checkout", "description": "Checkout requests timing out", "telemetry": [{"source": "logs", "data": [{"message": "Connection timed out"}]}]}
```

Supply `telemetry` or `artifacts`. To try a bundled case from the repository, run `curl --json @fixtures/synthetic/auth.json http://127.0.0.1:8000/incidents`.

## Providers

| `PAGERZERO_MODE` | Default model | API key |
|---|---|---|
| `offline` (default) | Observations only | None |
| `openai` | `gpt-4.1-mini` | `OPENAI_API_KEY` |
| `groq` | `qwen/qwen3.8-27b` | `GROQ_API_KEY` |

[Setup & Docker](docs/setup.md) · [Nine synthetic fixtures](evaluate.py) · [Tests](tests/) · [Changelog](changelog.md) · [Investigation benchmark](docs/investigation.md)

[Fixture JSON](fixtures/synthetic/) | [Offline RCAEval data check](docs/telemetry.md) | [Telemetry tools](docs/telemetry.md#analysis-tools)

[Submit JSON, JSONL or CSV telemetry](docs/telemetry.md#ingestion) | [Incident files and previews](docs/artifacts.md) | [Token limits](pagerzero/config.json) | [Other limits](pagerzero/config.py) | [Future ideas](docs/future-work.md)
