"""Inspect anonymous RCAEval case directories without invoking an agent."""

import argparse
import csv
import json
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel, Field

from pagerzero.analysis import AnalysisQuery, TelemetryIndex, Tool
from pagerzero.ingestion import Mapping, parse
from pagerzero.telemetry import Preview, Source

# Only open these telemetry files. Never enumerate case contents or read labels.
FILES = {
    Source.metrics: ("metrics.csv", {"time"}),
    Source.logs: ("logs.csv", {"timestamp", "container_name", "message"}),
    Source.traces: ("traces.csv", {"traceID", "spanID", "serviceName", "duration"}),
}


class Prediction(BaseModel):
    """One line in the external RCAEval predictions file."""

    case_id: str = Field(min_length=1)
    ranks: list[str]


def inspect_case(directory: Path, case_id: str) -> tuple[Preview, dict[Source, int]]:
    """Stream one case, retaining only a single sample row per available source.

    Args:
        directory: Directory containing telemetry CSVs.
        case_id: Anonymous identifier independent of the faulty service.

    Returns:
        A schema preview for inspection and record counts. These rows are
        intentionally insufficient for diagnosis.
    """
    records = {}
    counts = {}
    for source, (filename, required) in FILES.items():
        count = 0
        for count, row in enumerate(_rows(directory / filename, required), 1):
            if count == 1:
                records[source] = (json.dumps(row, ensure_ascii=False),)
        if count:
            counts[source] = count
    if not records:
        raise ValueError("No supported telemetry rows found")
    return Preview(service=case_id, records=records), counts


def _rows(path: Path, required: set[str]) -> Iterator[dict[str, str]]:
    if not path.exists():
        return
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if (
            not required.issubset(fields)
            or len(set(fields)) != len(fields)
            or (required == {"time"} and len(fields) < 2)
        ):
            raise ValueError(f"Invalid columns in {path.name}")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"Malformed row in {path.name}")
            yield row


def index_case(directory: Path, case_id: str) -> TelemetryIndex:
    """Open a local case using field mappings only. Never inspect answer paths."""
    config = json.loads(
        Path(__file__).with_name("rcaeval.json").read_text(encoding="utf8")
    )

    def streams():
        for spec in config:
            path = next(
                (directory / f for f in spec["files"] if (directory / f).is_file()),
                None,
            )
            if path:
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    yield Mapping.model_validate(spec["mapping"]), parse(stream, "csv")

    split = directory / "inject_time.txt"
    return TelemetryIndex(
        case_id, float(split.read_text()) if split.exists() else None, streams()
    )


def main() -> None:
    """Check explicit case directories without loading credentials or answers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("cases", nargs="+", help="Anonymous case directory names")
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="Print offline service and anomaly summaries",
    )
    args = parser.parse_args()
    for case_id in args.cases:
        if Path(case_id).name != case_id or case_id in {".", ".."}:
            parser.error("Expected a case directory name")
        if args.analyze:
            with index_case(args.root / case_id, case_id) as index:
                query = AnalysisQuery(
                    tool=Tool.rank_anomalies,
                    service="",
                    term="",
                    level="",
                    window="all",
                    offset=0,
                )
                print(
                    json.dumps(
                        {
                            "case_id": case_id,
                            "services": index.list_services(),
                            "anomalies": [r.model_dump() for r in index.search(query)],
                        }
                    )
                )
            continue
        preview, counts = inspect_case(args.root / case_id, case_id)
        print(json.dumps({"case_id": preview.service, "rows": counts}))


if __name__ == "__main__":
    main()
