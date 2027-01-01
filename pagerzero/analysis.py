"""Read-only analysis tools for a single indexed incident."""

import json
import math
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from enum import StrEnum
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, NamedTuple, Self
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import config
from .artifacts import ArtifactStore, Attachment
from .ingestion import Mapping, Row, normalize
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
    list_artifacts = "list_artifacts"
    read_artifact = "read_artifact"
    rank_anomalies = "rank_anomalies"
    compare_metrics = "compare_metrics"
    summarize_errors = "summarize_errors"
    search_logs = "search_logs"
    get_surrounding_logs = "get_surrounding_logs"
    analyze_latency = "analyze_latency"
    get_trace_details = "get_trace_details"

    list_metrics = "list_metrics"
    get_deployments = "get_deployments"
    search_historical_incidents = "search_historical_incidents"
    inspect_record = "inspect_record"
    filter_attributes = "filter_attributes"

    @property
    def source(self) -> Source | None:
        if self in (Tool.read_artifact, Tool.list_artifacts):
            return Source.artifacts
        if self in (Tool.inspect_record, Tool.filter_attributes):
            return None
        if self == Tool.get_deployments:
            return Source.deployments
        if self == Tool.search_historical_incidents:
            return Source.history
        if self == Tool.list_metrics:
            return Source.metrics
        if self in (Tool.rank_anomalies, Tool.compare_metrics):
            return Source.metrics
        if self in (Tool.analyze_latency, Tool.get_trace_details):
            return Source.traces
        return Source.logs


class AnalysisQuery(BaseModel):
    """A bounded page of results. Empty filters match all records."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    tool: Tool
    service: str = Field(max_length=config.SERVICE_CHARS)
    term: str = Field(max_length=config.TERM_CHARS)
    level: str = Field(max_length=config.SEVERITY_CHARS)
    window: Literal["all", "before", "after"]
    offset: int = Field(ge=0, le=config.MAX_OFFSET)

    @model_validator(mode="before")
    @classmethod
    def fill_unused(cls, data):
        """Expand compact tool-specific model replies into a uniform call record."""
        if isinstance(data, dict):
            return {
                "level": "",
                "window": "all",
                "term": "",
                "service": "",
                "offset": 0,
                **data,
            }
        return data

    @model_validator(mode="after")
    def check_filters(self) -> Self:
        """Reject filters that would silently change the meaning of a query."""
        if self.tool == Tool.list_artifacts and (self.service or self.term):
            raise ValueError("list_artifacts takes only an offset")
        if self.tool == Tool.read_artifact and (
            self.service
            or not self.term.startswith("A")
            or not self.term[1:].isdecimal()
        ):
            raise ValueError("Use an artifact ID in term")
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
        if self.tool.source is None:
            signal, sep, key = self.term.partition("/")
            Source(signal)
            if not sep or not key:
                raise ValueError("Specify source/key")
            if self.tool == Tool.inspect_record and (
                not key.isdecimal() or self.service
            ):
                raise ValueError("Expected source/row_number")
            if self.tool == Tool.filter_attributes and "=" not in key:
                raise ValueError("Expected source/field=value")
        return self

    @property
    def source(self) -> Source:
        return self.tool.source or Source(self.term.partition("/")[0])


def _time(t: float | None) -> str:
    return "time unknown" if t is None else f"{t:.6f}"


def _percentile(values: list[float], fraction: float) -> float:
    return values[math.ceil(len(values) * fraction) - 1]


class TelemetryIndex:
    """Index normalized streams once. Use epoch seconds and millisecond durations."""

    def __init__(
        self,
        service: str,
        split: float | None = None,
        streams: Iterable[tuple[Mapping, Iterable[Row]]] = (),
        start: float | None = None,
        end: float | None = None,
        *,
        artifacts: Iterable[Attachment | Path] = (),
        metrics: Iterable[Metric] = (),
        logs: Iterable[Log] = (),
        spans: Iterable[Span] = (),
    ) -> None:
        if (
            not service
            or "/" in service
            or (split is not None and not math.isfinite(split))
        ):
            raise ValueError("Invalid incident identifier or time")
        self.service = service
        self.split = split
        self._directory = TemporaryDirectory()
        self.path = Path(self._directory.name) / "events.db"
        try:
            self.artifacts = ArtifactStore(self.path.parent)
            for artifact in artifacts:
                self.artifacts.add(artifact)
            with closing(sqlite3.connect(self.path)) as db:
                db.executescript("""
                CREATE TABLE originals(source TEXT,id INTEGER,service TEXT,ts REAL,record TEXT,PRIMARY KEY(source,id));
                CREATE TABLE fields(source TEXT,name TEXT,PRIMARY KEY(source,name));
                CREATE TABLE metrics(raw_id INTEGER,ts REAL,service TEXT,name TEXT,value REAL,unit TEXT,kind TEXT);
                CREATE TABLE logs(id INTEGER PRIMARY KEY,ts REAL,service TEXT,level TEXT,message TEXT);
                CREATE TABLE spans(id INTEGER PRIMARY KEY,ts REAL,service TEXT,trace TEXT,span TEXT,parent TEXT,operation TEXT,ms REAL);
                CREATE TABLE events(source TEXT,id INTEGER,ts REAL,service TEXT,message TEXT);
                """)
                counts = {}
                for mapping, rows in streams:
                    src = mapping.source
                    counts[src] = normalize(db, mapping, rows, counts.get(src, 0))
                for src, items in (
                    (Source.metrics, metrics),
                    (Source.logs, logs),
                    (Source.traces, spans),
                ):
                    counts[src] = normalize(
                        db,
                        Mapping(source=src),
                        (item._asdict() for item in items),
                        counts.get(src, 0),
                    )
                db.execute("CREATE TABLE bounds(lo REAL,hi REAL)")
                db.execute("INSERT INTO bounds VALUES (?,?)", (start, end))
                db.execute("""CREATE VIEW raw AS SELECT originals.* FROM originals,bounds WHERE
                    (lo IS NULL OR ts>=lo) AND (hi IS NULL OR ts<hi)""")
                if start is not None or end is not None:
                    for table in ("metrics", "logs", "spans", "events"):
                        db.execute(
                            f"DELETE FROM {table} WHERE ts IS NULL OR ts < ? OR ts >= ?",
                            (
                                start if start is not None else -math.inf,
                                end if end is not None else math.inf,
                            ),
                        )
                    # Rebuild discovery metadata from the same scoped view as previews.
                    db.execute("DELETE FROM fields")
                    db.execute("""INSERT OR IGNORE INTO fields
                        SELECT r.source, f.key FROM raw r, json_each(r.record) f""")
                    db.execute("""INSERT OR IGNORE INTO fields
                        SELECT r.source, f.key FROM raw r, json_each(r.record, '$.attributes') f
                        WHERE json_type(r.record, '$.attributes') = 'object'""")
                    counts = dict(
                        db.execute("SELECT source,count(*) FROM raw GROUP BY source")
                    )
                db.executescript("""
                CREATE INDEX metric_key ON metrics(service,name,ts);
                CREATE INDEX log_time ON logs(service,ts);
                CREATE INDEX trace_time ON spans(trace,ts);
                CREATE INDEX span_service ON spans(service,ts);
                """)
                counts[Source.artifacts] = len(self.artifacts.files)
                self.sources = tuple(src for src in Source if counts.get(src))
                if not self.sources:
                    raise ValueError("No telemetry")
                self.tools = self._capabilities(db)
        except (TypeError, OverflowError) as exc:
            self.close()
            raise ValueError("Invalid record type or number") from exc
        except Exception:
            self.close()
            raise

    def _capabilities(self, db: sqlite3.Connection) -> tuple[Tool, ...]:
        """Expose operations only when their required columns have values."""
        tools = []
        if self.artifacts.files:
            tools.extend([Tool.read_artifact, Tool.list_artifacts])
        if any(src != Source.artifacts for src in self.sources):
            tools.extend([Tool.inspect_record, Tool.filter_attributes])
        if Source.logs in self.sources:
            tools.append(Tool.search_logs)
            if db.execute("SELECT 1 FROM logs WHERE level!='' LIMIT 1").fetchone():
                tools.append(Tool.summarize_errors)
            if db.execute("SELECT 1 FROM logs WHERE ts IS NOT NULL LIMIT 1").fetchone():
                tools.append(Tool.get_surrounding_logs)
        if db.execute("SELECT 1 FROM metrics LIMIT 1").fetchone():
            tools.append(Tool.list_metrics)
            if (
                self.split is not None
                and db.execute(
                    """SELECT 1 FROM metrics WHERE kind='gauge'
                    GROUP BY service,name,unit HAVING min(ts)<? AND max(ts)>=? LIMIT 1""",
                    (self.split, self.split),
                ).fetchone()
            ):
                tools.extend([Tool.rank_anomalies, Tool.compare_metrics])
        if db.execute("SELECT 1 FROM spans WHERE ms IS NOT NULL LIMIT 1").fetchone():
            tools.append(Tool.analyze_latency)
        if db.execute("SELECT 1 FROM spans WHERE trace!='' LIMIT 1").fetchone():
            tools.append(Tool.get_trace_details)
        for tool in (Tool.get_deployments, Tool.search_historical_incidents):
            if tool.source in self.sources:
                tools.append(tool)
        return tuple(tools)

    def discover_telemetry(self, offset: int = 0) -> dict:
        """Return bounded metadata rather than example records."""
        with closing(self._connect()) as db:
            fields = db.execute(
                "SELECT source,name FROM fields ORDER BY source,name LIMIT ? OFFSET ?",
                (config.DISCOVERY_PAGE_SIZE, offset),
            )
            return {
                "services": self.list_services(offset),
                "split": self.split,
                "fields": [f"{s}/{k}" for s, k in fields],
            }

    def first_view(self) -> dict:
        """Show files and in-window mapped records without expanding entire tables."""
        view = self.discover_telemetry()
        for key in ("fields", "services"):
            while (
                view[key]
                and len(json.dumps(view[key], ensure_ascii=False).encode())
                > config.DISCOVERY_KEY_BYTES
            ):
                view[key].pop()
                view[key + "_truncated"] = True
        if self.artifacts.files:
            view["artifacts"] = self.artifacts.inventory()
            view["artifact_count"] = len(self.artifacts.files)
        summaries = {}
        with closing(self._connect()) as db:
            for src, count in db.execute(
                "SELECT source,count(*) FROM raw GROUP BY source"
            ):
                summary = {"rows": count}
                summaries[src] = summary
                for side, direction in (("first", "ASC"), ("last", "DESC")):
                    if side == "last" and count <= config.SAMPLE_ROWS:
                        break
                    records = db.execute(
                        f"SELECT id,substr(record,1,?) FROM raw WHERE source=? ORDER BY id {direction} LIMIT ?",
                        (
                            config.SAMPLE_CHARS + 1,
                            src,
                            min(
                                config.SAMPLE_ROWS,
                                count
                                if side == "first"
                                else count - config.SAMPLE_ROWS,
                            ),
                        ),
                    )
                    summary[side] = {
                        f"{src}/{i}": text[: config.SAMPLE_CHARS] + "…"
                        if len(text) > config.SAMPLE_CHARS
                        else json.loads(text)
                        for i, text in records
                    }
        if summaries:
            # Bound the combined prompt even when many mapped sources are present.
            view["record_samples"] = summaries
            for keep in config.MAPPED_PREVIEW_STEPS:
                if (
                    len(json.dumps(view, ensure_ascii=False).encode())
                    <= config.DISCOVERY_BYTES
                ):
                    break
                for summary in summaries.values():
                    for side in ("first", "last"):
                        if side in summary:
                            summary[side] = dict(list(summary[side].items())[:keep])
        return view

    def raw_record(self, source: Source, record_id: int) -> Row:
        """Return the complete original object, independent of model page limits."""
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT record FROM originals WHERE source=? AND id=?",
                (source, record_id),
            ).fetchone()
            if row is None:
                raise KeyError(record_id)
            return json.loads(row[0])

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
        """Return a page of distinct service names across the three signals."""
        with closing(self._connect()) as db:
            return [
                r[0]
                for r in db.execute(
                    """SELECT service FROM metrics WHERE service!='' UNION SELECT service FROM raw WHERE service!=''
                ORDER BY service LIMIT ? OFFSET ?""",
                    (config.DISCOVERY_PAGE_SIZE, offset),
                )
            ]

    def search(self, query: AnalysisQuery) -> list[Evidence]:
        """Return one page of observations with stable incident-local citations."""
        if (
            query.source not in self.sources
            or query.tool not in self.tools
            or (self.split is None and query.window != "all")
        ):
            return []
        if query.tool == Tool.list_artifacts:
            result = []
            for n in range(query.offset + 1, query.offset + 1 + config.PAGE_SIZE):
                item = self.artifacts.files.get(f"A{n}")
                if item is None:
                    break
                result.append(
                    Evidence(
                        ref=f"{self.service}/artifacts/catalog-{n}",
                        text=f"{item.id} {item.format} ({item.size} bytes) {item.name}",
                    )
                )
            return result
        if query.tool == Tool.read_artifact:
            file = self.artifacts.files.get(query.term)
            if file is None:
                return []
            return [
                Evidence(
                    ref=f"{self.service}/artifacts/{key}",
                    text=text,
                    artifact_sha256=file.sha256,
                )
                for key, text in file.read(query.offset)
            ]
        with closing(self._connect()) as db:
            rows = getattr(self, query.tool.value)(db, query)
            return [
                Evidence(
                    ref=f"{self.service}/{query.source}/{key}",
                    text=text
                    if len(text) <= config.PAGE_CHARS
                    else text[: config.PAGE_CHARS - 3] + "...",
                )
                for key, text in rows
            ]

    def inspect_record(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Page through an original record without losing long messages."""
        key = q.term.partition("/")[2]
        row = db.execute(
            "SELECT record FROM raw WHERE source=? AND id=?", (q.source, key)
        ).fetchone()
        if not row:
            return []
        return [
            (
                f"raw-{key}-{i}",
                row[0][config.PAGE_CHARS * i : config.PAGE_CHARS * (i + 1)],
            )
            for i in range(q.offset, q.offset + config.PAGE_SIZE)
            if config.PAGE_CHARS * i < len(row[0])
        ]

    def filter_attributes(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Match an exact top-level or attributes key and scalar value."""
        key, _, value = q.term.partition("/")[2].partition("=")
        rows = db.execute(
            """SELECT id FROM raw WHERE source=:source AND (:svc='' OR service=:svc)
            AND (EXISTS(SELECT 1 FROM json_each(record) WHERE key=:key AND CAST(value AS TEXT)=:value)
            OR EXISTS(SELECT 1 FROM json_each(record,'$.attributes') WHERE key=:key AND CAST(value AS TEXT)=:value))
            ORDER BY id LIMIT :page_size OFFSET :offset""",
            {
                "source": q.source,
                "svc": q.service,
                "key": key,
                "value": value,
                "page_size": config.PAGE_SIZE,
                "offset": q.offset,
            },
        )
        return [
            (f"attr-{i}-{quote(key, safe='')}", f"raw_id={i} {key}={value}")
            for (i,) in rows
        ]

    def list_metrics(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        rows = db.execute(
            """SELECT service,name,unit,kind,min(raw_id),count(*) FROM metrics
            WHERE (?='' OR service=?) AND (?='' OR name=?) GROUP BY service,name,unit,kind
            ORDER BY service,name,unit,kind LIMIT ? OFFSET ?""",
            (q.service, q.service, q.term, q.term, config.PAGE_SIZE, q.offset),
        )
        return [
            (
                f"metric-{i}-{quote(s, safe='')}-{quote(name, safe='')}",
                f"{s} {name} {u} {k} samples={n} raw_id={i}",
            )
            for s, name, u, k, i, n in rows
        ]

    def get_deployments(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        rows = db.execute(
            """SELECT id,ts,service,message FROM events WHERE source=? AND (?='' OR service=?)
            AND instr(lower(message),lower(?))>0 ORDER BY id LIMIT ? OFFSET ?""",
            (q.source, q.service, q.service, q.term, config.PAGE_SIZE, q.offset),
        )
        return [(str(i), f"{_time(t)} {s} {message}") for i, t, s, message in rows]

    search_historical_incidents = get_deployments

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
                SELECT service,name,unit,min(raw_id) AS id,
                avg(value) FILTER(WHERE ts<:split) AS pre,
                avg(value) FILTER(WHERE ts>=:split) AS post,
                count(*) FILTER(WHERE ts<:split) AS n, count(*) AS total
                FROM metrics WHERE kind='gauge' AND ts IS NOT NULL AND (:svc='' OR service=:svc) AND (:name='' OR name=:name)
                GROUP BY service,name,unit)
            SELECT *,coalesce(abs(post-pre)/max(abs(pre),abs(post)),0) AS shift
            FROM stats WHERE pre IS NOT NULL AND post IS NOT NULL
            ORDER BY {order} service,name LIMIT :page_size OFFSET :offset
        """,
            {
                "split": self.split,
                "svc": q.service,
                "name": q.term,
                "page_size": config.PAGE_SIZE,
                "offset": q.offset,
            },
        )
        return [
            (
                f"series-{i}-{quote(s, safe='')}-{quote(name, safe='')}",
                f"{s} {name} {unit} raw_id={i} split={self.split} mean before={pre:.6g} n={n} after={post:.6g} n={total - n} shift={shift:.4g}",
            )
            for s, name, unit, i, pre, post, n, total, shift in rows
        ]

    def _window(self, q: AnalysisQuery) -> str:
        return {"before": "ts<:split", "after": "ts>=:split", "all": "1"}[q.window]

    def _logs(self, rows: Iterable[tuple]) -> list[tuple[str, str]]:
        return [
            (str(i), f"{_time(t)} {s} {level} {msg}") for i, t, s, level, msg in rows
        ]

    def search_logs(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Match literal substrings and optional service, level and time filters."""
        return self._logs(
            db.execute(
                f"""SELECT * FROM logs WHERE {self._window(q)}
            AND (:svc='' OR service=:svc) AND (:level='' OR level=:level COLLATE NOCASE)
            AND instr(lower(message),lower(:term))>0 ORDER BY ts,rowid LIMIT :page_size OFFSET :offset""",
                {
                    "split": self.split,
                    "svc": q.service,
                    "level": q.level,
                    "term": q.term,
                    "page_size": config.PAGE_SIZE,
                    "offset": q.offset,
                },
            )
        )

    def get_surrounding_logs(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Show the anchor and nearby records per side in the same service."""
        anchor = db.execute(
            "SELECT * FROM logs WHERE rowid=? AND (?='' OR service=?)",
            (q.term, q.service, q.service),
        ).fetchone()
        if not anchor or anchor[1] is None:
            return []
        i, t, s, *_ = anchor

        def neighbors(op: str, order: str) -> list[tuple]:
            return db.execute(
                f"""SELECT * FROM logs WHERE service=? AND (ts,rowid){op}(?,?)
                ORDER BY ts {order},rowid {order} LIMIT ?""",
                (s, t, i, config.LOG_NEIGHBORS),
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
            GROUP BY service,message ORDER BY count(*) DESC,service,message LIMIT :page_size OFFSET :offset""",
            {
                "split": self.split,
                "svc": q.service,
                "page_size": config.PAGE_SIZE,
                "offset": q.offset,
            },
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
            WHERE ms IS NOT NULL AND {self._window(q)} AND (:svc='' OR service=:svc) AND (:op='' OR operation=:op)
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
            period = "all" if post is None else ("after" if post else "before")
            result.append(
                (
                    f"latency-{period}-{i}-{'op' if q.term else 'all'}",
                    f"{s} {period} operation={q.term or '*'} n={len(values)} p50_ms={_percentile(values, 0.5):.6g} p95_ms={_percentile(values, 0.95):.6g} slowest_trace={trace}",
                )
            )
            if len(result) == config.PAGE_SIZE:
                break
        return result

    def get_trace_details(
        self, db: sqlite3.Connection, q: AnalysisQuery
    ) -> list[tuple[str, str]]:
        """Page through spans for one exact trace ID, including parent links."""
        rows = db.execute(
            """SELECT * FROM spans WHERE trace=? AND trace!=''
            ORDER BY ts,rowid LIMIT ? OFFSET ?""",
            (q.term, config.PAGE_SIZE, q.offset),
        )
        return [
            (
                str(i),
                f"{_time(t)} {s} trace={trace} span={span} parent={parent} {op} ms={ms if ms is not None else 'unknown'}",
            )
            for i, t, s, trace, span, parent, op, ms in rows
        ]
