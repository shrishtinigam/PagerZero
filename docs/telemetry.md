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

## Analysis tools

Run the offline summary against an existing case with `inject_time.txt`:

```sh
python -m evaluation.rcaeval data/rcaeval case-001 --analyze
```

The RE2-OB adapter reads `simple_metrics.csv` when present, otherwise `metrics.csv`. It skips missing and nonfinite metric values. It converts log nanoseconds and span microseconds to epoch seconds, and span durations to milliseconds. No answer file or provider is used.

| Tool | Input | Result |
|---|---|---|
| list_services | Optional offset | Up to 50 distinct names across signals |
| rank_anomalies | Optional service and metric | Series ordered by relative mean shift |
| compare_metrics | Optional service and metric | Means and counts on each side of the split |
| summarize_errors | Service, window | Counts of identical error, fatal or critical messages and a sample ID |
| search_logs | Service, level, window, literal substring | Chronological log rows |
| get_surrounding_logs | Numeric log ID | Anchor and two neighbors per side within the same service |
| analyze_latency | Service, window, operation | Nearest-rank p50/p95 and slowest trace ID |
| get_trace_details | Trace ID | Time-ordered spans with parent IDs |

The split belongs to the after window. Shift is `abs(after - before) / max(abs(before), abs(after))`, zero for two zero means. Series need observations on both sides. Tiny baselines can produce large scores. Check counts and absolute values before interpreting a shift.

```python
from pathlib import Path
from evaluation.rcaeval import index_case
from pagerzero.analysis import AnalysisQuery

with index_case(Path("data/rcaeval/case-001"), "case-001") as index:
    query = AnalysisQuery(
        tool="analyze_latency",
        service="emailservice",
        term="",
        level="",
        window="after",
        offset=0,
    )
    for row in index.search(query):
        print(row.ref, row.text)
```

For other data, construct `TelemetryIndex` with a case ID, split time and iterables of `Metric`, `Log` and `Span`. The temporary SQLite database is removed on context exit. Keep source ordering stable to reproduce row references.

Python callers can pass the index to `investigate(incident, telemetry=index)` with the case ID as `incident.service`. The REST endpoint still accepts sandbox fixtures only. Offline mode collects summaries and abstains. Online planning receives service names and can request available tools under the existing budgets. Only use approved data with external providers.

Evidence pages contain up to five rows of 400 characters each. Advance offset by five for another page. Log context always centers on the anchor. Use the original file for full text of clipped records.
