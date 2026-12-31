"""Read-only analysis tools for a single indexed incident."""

import math
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from enum import StrEnum
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, NamedTuple, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .telemetry import Evidence, Source


class Metric(NamedTuple):
    timestamp: float
    service: str
    name: str
    value: float


class Log(NamedTuple):
    timestamp: float
    service: str
    level: str
    message: str


class Span(NamedTuple):
    timestamp: float
    service: str
    trace_id: str
    span_id: str
    parent_id: str
    operation: str
    duration_ms: float


class Tool(StrEnum):
    rank_anomalies = "rank_anomalies"
    compare_metrics = "compare_metrics"
    summarize_errors = "summarize_errors"
    search_logs = "search_logs"
    get_surrounding_logs = "get_surrounding_logs"
    analyze_latency = "analyze_latency"
    get_trace_details = "get_trace_details"

    @property
    def source(self) -> Source:
        if self in (Tool.rank_anomalies, Tool.compare_metrics):
            return Source.metrics
        if self in (Tool.analyze_latency, Tool.get_trace_details):
            return Source.traces
        return Source.logs


class AnalysisQuery(BaseModel):
    """A bounded page of results. Empty filters match all records."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    tool: Tool
    service: str = Field(max_length=128)
    term: str = Field(max_length=160)
    level: str = Field(max_length=32)
    window: Literal["all", "before", "after"]
    offset: int = Field(ge=0, le=2**31 - 1)

    @model_validator(mode="after")
    def check_filters(self) -> Self:
        """Reject filters that would silently change the meaning of a query."""
        if self.level and self.tool != Tool.search_logs:
            raise ValueError("Only search_logs accepts a severity")
        if self.window != "all" and self.tool not in (
            Tool.search_logs,
            Tool.summarize_errors,
            Tool.analyze_latency,
        ):
            raise ValueError("Unsupported time window")
        if self.tool == Tool.get_surrounding_logs and (
            not self.term.isdecimal() or self.offset
        ):
            raise ValueError("Expected a numeric log ID without paging")
        if self.tool == Tool.get_trace_details and (not self.term or self.service):
            raise ValueError("Use a trace ID without a service filter")
        if self.tool == Tool.summarize_errors and self.term:
            raise ValueError("Use search_logs for message filters")
        return self

    @property
    def source(self) -> Source:
        return self.tool.source


def _percentile(values: list[float], fraction: float) -> float:
    return values[math.ceil(len(values) * fraction) - 1]


class TelemetryIndex:
    """Index normalized streams once. Use epoch seconds and millisecond durations."""

    def __init__(
        self,
        service: str,
        split: float,
        *,
        metrics: Iterable[Metric] = (),
        logs: Iterable[Log] = (),
        spans: Iterable[Span] = (),
    ) -> None:
        if not service or "/" in service or not math.isfinite(split):
            raise ValueError("Invalid incident identifier or time")
        self.service = service
        self.split = split
        self._directory = TemporaryDirectory()
        self.path = Path(self._directory.name) / "events.db"
        try:
            with closing(sqlite3.connect(self.path)) as db:
                db.executescript("""
                CREATE TABLE metrics(ts REAL NOT NULL, service TEXT NOT NULL, name TEXT, value REAL NOT NULL);
                CREATE TABLE logs(ts REAL NOT NULL, service TEXT NOT NULL, level TEXT, message TEXT);
                CREATE TABLE spans(ts REAL NOT NULL, service TEXT NOT NULL, trace TEXT, span TEXT, parent TEXT, operation TEXT, ms REAL NOT NULL CHECK(ms>=0));
                """)
                db.executemany("INSERT INTO metrics VALUES (?,?,?,?)", metrics)
                db.executemany("INSERT INTO logs VALUES (?,?,?,?)", logs)
                db.executemany("INSERT INTO spans VALUES (?,?,?,?,?,?,?)", spans)
                db.executescript("""
                CREATE INDEX metric_key ON metrics(service,name,ts);
                CREATE INDEX log_time ON logs(service,ts);
                CREATE INDEX trace_time ON spans(trace,ts);
                CREATE INDEX span_service ON spans(service,ts);
                """)
                self.sources = tuple(
                    source
                    for source, table in [
                        (Source.metrics, "metrics"),
                        (Source.logs, "logs"),
                        (Source.traces, "spans"),
                    ]
                    if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                )
                if not self.sources:
                    raise ValueError("No telemetry")
        except Exception:
            self.close()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def close(self) -> None:
        """Release the per-incident database."""
        self._directory.cleanup()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)

    def list_services(self, offset: int = 0) -> list[str]:
        """Return up to 50 distinct service names across the three signals."""
        with closing(self._connect()) as db:
            return [
                r[0]
                for r in db.execute(
                    """SELECT service FROM metrics UNION SELECT service FROM logs
                UNION SELECT service FROM spans ORDER BY service LIMIT 50 OFFSET ?""",
                    (offset,),
                )
            ]

    def search(self, query: AnalysisQuery) -> list[Evidence]:
        """Return at most five observations with stable incident-local citations."""
        if query.source not in self.sources:
            return []
        with closing(self._connect()) as db:
            rows = getattr(self, query.tool.value)(db, query)
            return [
                Evidence(
                    ref=f"{self.service}/{query.source}/{key}",
                    text=text if len(text) <= 400 else text[:397] + "...",
                )
                for key, text in rows
            ]

    def compare_metrics(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Compare means on either side of the split, excluding incomplete series."""
        return self._metrics(db, q, False)

    def rank_anomalies(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Rank mean shifts relative to the larger absolute mean."""
        return self._metrics(db, q, True)

    def _metrics(
        self, db: sqlite3.Connection, q: AnalysisQuery, rank: bool
    ) -> list[tuple[str, str]]:
        order = "shift DESC," if rank else ""
        rows = db.execute(
            f"""
            WITH stats AS (
                SELECT service,name,min(rowid) AS id,
                avg(value) FILTER(WHERE ts<:split) AS pre,
                avg(value) FILTER(WHERE ts>=:split) AS post,
                count(*) FILTER(WHERE ts<:split) AS n, count(*) AS total
                FROM metrics WHERE (:svc='' OR service=:svc) AND (:name='' OR name=:name)
                GROUP BY service,name)
            SELECT *,coalesce(abs(post-pre)/max(abs(pre),abs(post)),0) AS shift
            FROM stats WHERE pre IS NOT NULL AND post IS NOT NULL
            ORDER BY {order} service,name LIMIT 5 OFFSET :offset
        """,
            {"split": self.split, "svc": q.service, "name": q.term, "offset": q.offset},
        )
        return [
            (
                f"series-{i}",
                f"{s} {name} mean before={pre:.6g} n={n} after={post:.6g} n={total - n} shift={shift:.4g}",
            )
            for s, name, i, pre, post, n, total, shift in rows
        ]

    def _window(self, q: AnalysisQuery) -> str:
        return {"before": "ts<:split", "after": "ts>=:split", "all": "1"}[q.window]

    def _logs(self, rows: Iterable[tuple]) -> list[tuple[str, str]]:
        return [(str(i), f"{t:.6f} {s} {level} {msg}") for i, t, s, level, msg in rows]

    def search_logs(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Match literal substrings and optional service, level and time filters."""
        return self._logs(
            db.execute(
                f"""SELECT rowid,* FROM logs WHERE {self._window(q)}
            AND (:svc='' OR service=:svc) AND (:level='' OR level=:level COLLATE NOCASE)
            AND instr(lower(message),lower(:term))>0 ORDER BY ts,rowid LIMIT 5 OFFSET :offset""",
                {
                    "split": self.split,
                    "svc": q.service,
                    "level": q.level,
                    "term": q.term,
                    "offset": q.offset,
                },
            )
        )

    def get_surrounding_logs(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Show the anchor and up to two neighbors per side in the same service."""
        anchor = db.execute(
            "SELECT rowid,* FROM logs WHERE rowid=? AND (?='' OR service=?)",
            (q.term, q.service, q.service),
        ).fetchone()
        if not anchor:
            return []
        i, t, s, *_ = anchor

        def neighbors(op: str, order: str) -> list[tuple]:
            return db.execute(
                f"""SELECT rowid,* FROM logs WHERE service=? AND (ts,rowid){op}(?,?)
                ORDER BY ts {order},rowid {order} LIMIT 2""",
                (s, t, i),
            ).fetchall()

        return self._logs(
            neighbors("<", "DESC")[::-1] + [anchor] + neighbors(">", "ASC")
        )

    def summarize_errors(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Count identical error messages per service and retain a sample log ID."""
        rows = db.execute(
            f"""SELECT service,message,count(*),min(rowid) FROM logs
            WHERE {self._window(q)} AND (:svc='' OR service=:svc)
            AND lower(level) IN ('error','critical','fatal')
            GROUP BY service,message ORDER BY count(*) DESC,service,message LIMIT 5 OFFSET :offset""",
            {"split": self.split, "svc": q.service, "offset": q.offset},
        )
        return [
            (f"errors-{q.window}-{i}", f"{s} {q.window} count={n} log_id={i} {msg}")
            for s, msg, n, i in rows
        ]

    def analyze_latency(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Compute nearest-rank p50/p95 for each service and time window."""
        rows = db.execute(
            f"""SELECT service,ts>=:split AS post,ms,rowid,trace FROM spans
            WHERE {self._window(q)} AND (:svc='' OR service=:svc) AND (:op='' OR operation=:op)
            ORDER BY service,post,ms,rowid""",
            {"split": self.split, "svc": q.service, "op": q.term},
        )
        result = []
        for idx, ((s, post), group) in enumerate(groupby(rows, key=lambda r: r[:2])):
            if idx < q.offset:
                continue
            values = []
            for _, _, ms, i, trace in group:
                values.append(ms)
            period = "after" if post else "before"
            result.append(
                (
                    f"latency-{period}-{i}-{'op' if q.term else 'all'}",
                    f"{s} {period} operation={q.term or '*'} n={len(values)} p50_ms={_percentile(values, 0.5):.6g} p95_ms={_percentile(values, 0.95):.6g} slowest_trace={trace}",
                )
            )
            if len(result) == 5:
                break
        return result

    def get_trace_details(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Page through spans for one exact trace ID, including parent links."""
        rows = db.execute(
            """SELECT rowid,* FROM spans WHERE trace=? AND trace!=''
            ORDER BY ts,rowid LIMIT 5 OFFSET ?""",
            (q.term, q.offset),
        )
        return [
            (
                str(i),
                f"{t:.6f} {s} trace={trace} span={span} parent={parent} {op} ms={ms:.6g}",
            )
            for i, t, s, trace, span, parent, op, ms in rows
        ]
