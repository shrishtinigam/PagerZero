"""Map external records into queryable columns without replacing the source rows."""

import csv
import io
import json
import math
import sqlite3
from collections.abc import Iterable, Iterator
from datetime import datetime
from typing import Literal, TextIO

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from .telemetry import Source

SCALE = {"s": 1, "ms": 1_000, "us": 1_000_000, "ns": 1_000_000_000}
type Unit = Literal["s", "ms", "us", "ns"]
type Row = dict[str, JsonValue]


def seconds(value: object, unit: Unit = "s") -> float:
    """Accept epoch values or ISO 8601 timestamps with an explicit timezone."""
    try:
        result = float(str(value)) / SCALE[unit]
    except ValueError:
        stamp = datetime.fromisoformat(str(value))
        if stamp.tzinfo is None:
            raise ValueError("ISO timestamps need a timezone") from None
        result = stamp.timestamp()
    if not math.isfinite(result):
        raise ValueError("Nonfinite timestamp")
    return result


class Mapping(BaseModel):
    """Map canonical names to source keys. Unmapped keys remain available."""

    model_config = ConfigDict(extra="forbid")
    source: Literal[
        Source.logs, Source.metrics, Source.traces, Source.history, Source.deployments
    ]
    fields: dict[str, str] = Field(default_factory=dict)
    timestamp_unit: Unit = "s"
    duration_unit: Unit = "ms"
    wide_separator: str | None = Field(None, min_length=1)
    default_service: str = ""


class Batch(Mapping):
    """Inline records or file contents. Never accept a server file path."""

    format: Literal["json", "jsonl", "csv"] = "json"
    data: list[Row] | str

    def rows(self) -> Iterator[Row]:
        if isinstance(self.data, list):
            if self.format != "json":
                raise ValueError("CSV and JSONL require text")
            yield from self.data
        else:
            yield from parse(io.StringIO(self.data), self.format)


def parse(stream: TextIO, fmt: str) -> Iterator[Row]:
    """Stream CSV and JSONL or read a JSON array."""
    if fmt == "csv":
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if not fields or len(fields) != len(set(fields)) or "" in fields:
            raise ValueError("Invalid CSV header")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("Malformed CSV row")
            yield row
        return
    if fmt == "jsonl":
        rows = (json.loads(line) for line in stream if line.strip())
    elif fmt == "json":
        rows = json.load(stream)
        if not isinstance(rows, list):
            raise ValueError("Expected a JSON array")
    else:
        raise ValueError("Unsupported format")
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("Expected object records")
        yield row


def normalize(
    db: sqlite3.Connection, mapping: Mapping, records: Iterable[Row], start: int
) -> int:
    """Retain each source object once, including wide rows with many samples."""
    source = mapping.source
    count = start
    names = set()
    for count, row in enumerate(records, start + 1):
        _insert(db, mapping, row, count, names)
    db.executemany(
        "INSERT OR IGNORE INTO fields VALUES (?,?)", ((source, k) for k in names)
    )
    return count


def _insert(
    db: sqlite3.Connection, mapping: Mapping, row: Row, count: int, names: set[str]
) -> None:
    source = mapping.source

    def get(key: str, default=""):
        value = row.get(mapping.fields.get(key, key), default)
        return default if value is None else value

    def required(key: str) -> str:
        value = get(key)
        if not str(value).strip():
            raise ValueError(f"Missing {key} in {source} row {count}")
        return str(value)

    timestamp = get("timestamp")
    ts = seconds(timestamp, mapping.timestamp_unit) if timestamp != "" else None
    svc = str(get("service", mapping.default_service))
    raw = json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    attrs = row.get("attributes")
    names.update(row)
    if isinstance(attrs, dict):
        names.update(attrs)
    db.execute(
        "INSERT INTO originals VALUES (?,?,?,?,?)", (source, count, svc, ts, raw)
    )
    if source == Source.logs:
        db.execute(
            "INSERT INTO logs VALUES (?,?,?,?,?)",
            (count, ts, svc, str(get("level")), required("message")),
        )
    elif source == Source.traces:
        duration = get("duration_ms")
        ms = (
            None
            if duration == ""
            else float(duration) * 1000 / SCALE[mapping.duration_unit]
        )
        if ms is not None and (ms < 0 or not math.isfinite(ms)):
            raise ValueError("Invalid duration")
        db.execute(
            "INSERT INTO spans VALUES (?,?,?,?,?,?,?,?)",
            (
                count,
                ts,
                svc,
                str(get("trace_id")),
                str(get("span_id")),
                str(get("parent_id")),
                str(get("operation")),
                ms,
            ),
        )
    elif source == Source.metrics:
        unit = str(get("unit"))
        kind = str(get("kind", "gauge"))

        def samples():
            if mapping.wide_separator:
                for column, value in row.items():
                    if column in {
                        mapping.fields.get(k, k)
                        for k in (
                            "timestamp",
                            "service",
                            "unit",
                            "kind",
                            "attributes",
                        )
                    }:
                        continue
                    service, sep, name = column.partition(mapping.wide_separator)
                    if sep and name and value not in (None, "", "NaN", "nan"):
                        yield service, name, value
            else:
                yield svc, required("name"), required("value")

        for service, name, value in samples():
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("Invalid metric value")
            db.execute(
                "INSERT INTO metrics VALUES (?,?,?,?,?,?,?)",
                (count, ts, service, name, number, unit, kind),
            )
    else:
        db.execute(
            "INSERT INTO events VALUES (?,?,?,?,?)",
            (source, count, ts, svc, required("message")),
        )
