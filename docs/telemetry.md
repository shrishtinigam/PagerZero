# Telemetry

## Ingestion

POST /incidents accepts inline batches. Omit both `telemetry` and [artifacts](artifacts.md) to select a bundled demo by service. Supplied data always takes precedence.

```json
{
  "description": "Order processing slowed down",
  "alert_time": 120,
  "telemetry": [
    {
      "source": "logs",
      "fields": {"service": "app", "message": "body"},
      "data": [{"app":"orders","body":"retrying","attributes":{"pod":"pod-77"}}]
    },
    {
      "source": "metrics",
      "format": "csv",
      "wide_separator": "_",
      "data": "timestamp,orders_cpu\n100,3\n130,38"
    }
  ]
}
```

- Each batch supplies an array of JSON objects or text with format json, jsonl or csv. The API never opens user-supplied paths. Use Python streams for large files.
- Map canonical keys to source column names using fields. Use default_service when missing. Extra keys and nested objects remain in the parsed row. CSV cells remain strings. Source order determines record IDs.
- Timestamps accept timezone-aware ISO 8601 or epoch values with timestamp_unit of s, ms, us or ns. Optional start_time (inclusive) and end_time (exclusive) scope timestamped records. Undated records stay outside an explicit range. Discovery lists only field names and attribute keys present within the requested range. Filter sensitive columns before submission. Alert time splits comparisons. Without one, cross-window tools are unavailable.
- Python callers can use Submission.model_validate(payload) and await investigate_submission(submission) from pagerzero.dataset. Online mode can expose retrieved data including raw fields to the provider. Use approved, sanitized telemetry only.

| Source | Canonical keys |
|---|---|
| logs | message, level |
| metrics | name, value, unit, kind (default gauge) or wide columns named service + separator + metric |
| traces | trace_id, span_id, parent_id, operation, duration_ms (set duration_unit to convert) |
| deployments, history | message, with optional metadata such as version or incident ID |

Only gauge series with samples on both sides are compared. Blank wide cells and NaN strings stay in the original row and are skipped in calculations. Wide columns split at the first configured separator. Use long form for ambiguous names.

## Synthetic cases

Add a request under fixtures/synthetic with the service as the JSON filename. Keep expected keywords and references in evaluation/synthetic/ground_truth.json. The fixtures use a common synthetic date and a 10:02 UTC alert.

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
| inspect_record | source/record-number | Original object in 400-character chunks |
| filter_attributes | source/key=value | Top-level or attributes scalar matches |
| get_deployments, search_historical_incidents | Literal filter | Matching events |
| list_metrics | Optional service and metric | Names, units and counts |
| list_services (Python helper) | Optional offset | Up to 50 distinct names across signals |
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

Python callers can pass the index to `investigate(incident, telemetry=index)` with the case ID as `incident.service`. The API uses the same graph. Offline mode collects summaries and abstains. Online planning receives service names and can request available tools under the existing budgets. Only use approved data with external providers.

By default, evidence pages contain up to five rows of 400 characters each. Advance offset by five for another page. Log context always centers on the anchor. Use inspect_record for full text in pages.

The temporary index retains parsed originals for the investigation only. Call index.raw_record(source, row_number) locally for the whole row. The stored report contains collected evidence. Retain source files for later inspection.
