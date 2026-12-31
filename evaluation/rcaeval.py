"""Inspect anonymous RCAEval case directories without invoking an agent."""

import argparse
import csv
import json
from pathlib import Path

from pydantic import BaseModel, Field

from pagerzero.telemetry import Snapshot, Source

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


def inspect_case(directory: Path, case_id: str) -> tuple[Snapshot, dict[Source, int]]:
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
        path = directory / filename
        if not path.exists():
            continue
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            if not required.issubset(reader.fieldnames or []) or (
                source == Source.metrics and len(reader.fieldnames or []) < 2
            ):
                raise ValueError(f"Invalid columns in {filename}")
            count = 0
            for count, row in enumerate(reader, 1):
                if None in row or None in row.values():
                    raise ValueError(f"Invalid row {count} in {filename}")
                if count == 1:
                    records[source] = (json.dumps(row, ensure_ascii=False),)
            if count:
                counts[source] = count
    if not records:
        raise ValueError("No supported telemetry rows found")
    return Snapshot(service=case_id, records=records), counts


def main() -> None:
    """Check explicit case directories without loading credentials or answers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("cases", nargs="+", help="Anonymous case directory names")
    args = parser.parse_args()
    for case_id in args.cases:
        if Path(case_id).name != case_id or case_id in {".", ".."}:
            parser.error("Expected a case directory name")
        preview, counts = inspect_case(args.root / case_id, case_id)
        print(json.dumps({"case_id": preview.service, "rows": counts}))


if __name__ == "__main__":
    main()
