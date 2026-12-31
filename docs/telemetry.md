# Telemetry

## Synthetic cases

- Add `fixtures/synthetic/<service>.json` using [auth](../fixtures/synthetic/auth.json) as a template. The filename must match the service.
- Each array contains observations in citation order. Omit unavailable sources. Reordering rows changes references.
- Add keywords and optional trigger checks to [ground truth](../evaluation/synthetic/ground_truth.json). Empty keywords expect abstention.
- Restart the API to reload fixtures. The REST endpoint accepts registered sandbox services. Python callers can supply `investigate(incident, telemetry=snapshot)` for other services.

## Offline RCAEval check

Place the downloaded anonymous RE2-OB case under `data/rcaeval/case-001/` or supply its existing parent directory.

```sh
python -m evaluation.rcaeval data/rcaeval case-001
```

Append additional anonymous directory names to inspect more cases. Keep answers outside case directories. Raw dataset paths can reveal the fault.

The command streams available `metrics.csv`, `logs.csv` and `traces.csv` files, checks headers and row widths, and prints counts. It keeps one sample per source for schema inspection only. No diagnosis, scoring, download or provider call occurs.

The [external evaluator](https://github.com/phamquiluan/RCAEval) expects JSONL predictions with a matching case ID and ranked guesses. Example mock record:

```json
{"case_id":"case-001","ranks":["api_cpu","worker"]}
```

Use IDs from the official blind export for benchmark runs. The local demo ID is only for inspection.
