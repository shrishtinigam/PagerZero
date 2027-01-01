"""Exercise read-only analysis and the incident graph without external inference."""

import asyncio

import pytest
from pydantic import ValidationError

from evaluation.rcaeval import index_case
from pagerzero import planners
from pagerzero.agent import investigate
from pagerzero.analysis import AnalysisQuery, Log, Metric, Span, TelemetryIndex, Tool
from pagerzero.models import Decision, Finding, Incident, Report


def query(tool, **filters):
    defaults = {"service": "", "term": "", "level": "", "window": "all", "offset": 0}
    return AnalysisQuery(tool=tool, **(defaults | filters))


@pytest.fixture
def index():
    with TelemetryIndex(
        "case",
        10,
        metrics=[
            Metric(1, "api", "cpu", 0),
            Metric(10, "api", "cpu", 10),
            Metric(9, "web", "cpu", 9),
            Metric(11, "web", "cpu", 8),
            Metric(8, "web", "missing", 7),
            Metric(1, "web", "idle", 0),
            Metric(11, "web", "idle", 0),
        ],
        logs=[
            Log(9, "api", "info", "start"),
            Log(9, "web", "error", "failed"),
            Log(10, "api", "error", "Retry 50%"),
            Log(10, "api", "ERROR", "Retry 50%"),
            Log(11, "api", "info", "done"),
        ]
        + [Log(12, "web", "info", "x" * 1000)] * 3,
        spans=[
            Span(11, "api", "t", "b", "a", "read", 4),
            Span(9, "web", "t", "a", "", "get", 50),
            Span(10, "api", "u", "c", "", "read", 2),
            Span(10, "api", "v", "d", "", "send", 12),
        ],
    ) as data:
        yield data


def test_metric_boundaries_and_ranking(index):
    assert index.list_services() == ["api", "web"]
    rows = index.search(query("rank_anomalies"))
    assert len(rows) == 3
    assert "before=0 n=1 after=10 n=1 shift=1" in rows[0].text
    assert rows[-1].text.endswith("shift=0")
    assert index.search(query("compare_metrics", term="cpu", service="api")) == rows[:1]


def test_search_and_neighborhood(index):
    hits = index.search(
        query(
            "search_logs",
            term="RETRY 50%",
            level="Error",
            service="api",
            window="after",
        )
    )
    assert [h.ref for h in hits] == ["case/logs/3", "case/logs/4"]
    assert not index.search(query("search_logs", term="' OR 1=1 --"))
    assert not index.search(query("search_logs", term="retry", window="before"))
    context = index.search(query("get_surrounding_logs", term="3"))
    assert [r.ref for r in context] == [f"case/logs/{i}" for i in [1, 3, 4, 5]]
    assert context[1] == hits[0]
    assert not index.search(query("get_surrounding_logs", term="999"))
    summary = index.search(query("summarize_errors", window="after"))
    assert len(summary) == 1 and "count=2 log_id=3" in summary[0].text


def test_bounded_pages(index):
    first = index.search(query("search_logs"))
    rest = index.search(query("search_logs", offset=5))
    assert len(first) == 5 and len(rest) == 3
    assert len({r.ref for r in first + rest}) == 8
    assert max(len(r.text) for r in rest) == 400
    with pytest.raises(ValidationError):
        query("search_logs", offset=-1)


def test_trace_order_and_latency(index):
    spans = index.search(query("get_trace_details", term="t"))
    assert [s.ref for s in spans] == ["case/traces/2", "case/traces/1"]
    assert "span=b parent=a" in spans[1].text
    latency = index.search(
        query("analyze_latency", service="api", window="after", term="read")
    )
    assert len(latency) == 1
    assert "n=2 p50_ms=2 p95_ms=4 slowest_trace=t" in latency[0].text


def test_adapter_units_and_cleanup(tmp_path):
    (tmp_path / "inject_time.txt").write_text("10")
    (tmp_path / "simple_metrics.csv").write_text("time,api_cpu\n9,1\n10,2\n11,NaN\n")
    (tmp_path / "logs.csv").write_text(
        "timestamp,container_name,message,level\n9000000000,api,start,info\n"
    )
    (tmp_path / "traces.csv").write_text(
        "traceID,spanID,serviceName,startTime,duration\nt,s,api,10000000,1500\n"
    )
    (tmp_path / "answer.txt").write_text("hidden")
    with index_case(tmp_path, "case") as data:
        assert "after=2 n=1" in data.search(query("rank_anomalies"))[0].text
        assert "9.000000" in data.search(query("search_logs", window="before"))[0].text
        assert (
            "p95_ms=1.5"
            in data.search(query("analyze_latency", window="after"))[0].text
        )
    assert not data.path.exists()


def test_offline_summaries_are_not_diagnoses(index, monkeypatch):
    monkeypatch.setenv("PAGERZERO_MODE", "offline")
    incident = Incident(service="case", description="Slow requests")
    report = asyncio.run(investigate(incident, telemetry=index))
    assert report.stop == "inconclusive" and report.llm_calls == 0
    assert len(report.calls) == 3
    assert Report.model_validate_json(report.model_dump_json()) == report
    assert asyncio.run(investigate(incident, telemetry=index, limit=1)).stop == "limit"


def test_planner_can_drill_down_without_repeating(monkeypatch):
    monkeypatch.setenv("PAGERZERO_MODE", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "mock")
    actions = iter(
        [
            query("search_logs"),
            query("search_logs"),
            query("get_surrounding_logs", term="5"),
            None,
        ]
    )

    async def fake(client, provider, budget, model, prompt, context, schema):
        assert model == Decision
        assert context["services"] == ["api"]
        allowed = set(schema["$defs"]["Tool"]["enum"])
        if not context["observations"]:
            assert allowed == {"search_logs"}
        else:
            assert allowed == {
                "search_logs",
                "summarize_errors",
                "get_surrounding_logs",
                "inspect_record",
                "filter_attributes",
            }
        q = next(actions)
        return model(
            hypothesis="Check logs",
            query=q,
            finding=None
            if q
            else Finding(
                probable_root_cause=None,
                references=[],
                alternatives=["unknown"],
                remediation="Collect metrics",
            ),
        )

    monkeypatch.setattr(planners, "complete", fake)
    with TelemetryIndex(
        "case", 3, logs=[Log(i, "api", "info", str(i)) for i in range(8)]
    ) as data:
        report = asyncio.run(
            investigate(Incident(service="case", description="Slow"), telemetry=data)
        )
    assert [c.query.tool for c in report.calls] == [
        Tool.search_logs,
        Tool.get_surrounding_logs,
    ]
    assert len(report.evidence) == 7 and report.stop == "inconclusive"


def test_cannot_count_two_metric_operations_as_independent_sources(index):
    from pagerzero.verification import valid_refs

    rows = index.search(query("rank_anomalies"))
    rows += index.search(query("compare_metrics", service="web"))
    assert not valid_refs([r.ref for r in rows], rows, True)
    rows += index.search(query("analyze_latency"))
    assert valid_refs([rows[0].ref, rows[-1].ref], rows, True)


def test_unsupported_filters_and_signals():
    with pytest.raises(ValidationError):
        query("compare_metrics", window="before")
    with pytest.raises(ValidationError):
        query("get_trace_details", term="")
    with pytest.raises(ValidationError):
        query("get_surrounding_logs", term="not-a-row")
    with TelemetryIndex("case", 0, logs=[Log(0, "svc", "info", "started")]) as logs:
        assert not logs.search(query("rank_anomalies"))
    with pytest.raises(ValueError, match="No telemetry"):
        TelemetryIndex("case", 0)
