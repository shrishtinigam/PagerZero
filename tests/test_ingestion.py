"""Contract tests for source-independent ingestion and investigation."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from evaluation.fixtures import samples
from pagerzero.analysis import AnalysisQuery, Tool
from pagerzero.api import app
from pagerzero.dataset import Submission, investigate_submission
from pagerzero.telemetry import Source


def query(tool, term="", offset=0):
    return AnalysisQuery(
        tool=tool, term=term, offset=offset, level="", service="", window="all"
    )


def payload(*batches, **kwargs):
    return Submission(
        description="Unexpected outage", telemetry=list(batches), **kwargs
    )


@pytest.mark.parametrize(
    "fmt,data",
    [
        ("csv", "app,body,at\nx,failed,1000\n"),
        ("jsonl", '{"app":"x","body":"failed","at":1000}\n'),
        ("json", [{"app": "x", "body": "failed", "at": 1000}]),
    ],
)
def test_mapping_equivalence(fmt, data):
    request = payload(
        {
            "format": fmt,
            "source": "logs",
            "data": data,
            "timestamp_unit": "ms",
            "fields": {"message": "body", "timestamp": "at", "service": "app"},
        }
    )
    with request.open_index() as idx:
        assert idx.list_services() == ["x"]
        assert idx.search(query("search_logs"))[0].text.startswith("1.000000 x")
        assert idx.raw_record(Source.logs, 1)["body"] == "failed"
        assert Tool.summarize_errors not in idx.tools


@pytest.mark.parametrize(
    "bounds", [{"start_time": 1}, {"end_time": 2}, {"start_time": 1, "end_time": 2}]
)
def test_discovery_scopes_field_names_to_visible_records(bounds):
    excluded = 0 if "start_time" in bounds else 2
    rows = [
        {
            "message": "early or late",
            "timestamp": excluded,
            "outside": 1,
            "attributes": {"hidden": 2},
        },
        {
            "message": "in range",
            "timestamp": 1,
            "inside": 3,
            "attributes": {"visible": 4},
        },
        {"message": "undated", "undated_key": 5},
    ]
    batch = {"source": "logs", "data": rows}
    with payload(batch, **bounds).open_index() as idx:
        expected = {"logs/" + key for key in (*rows[1], "visible")}
        assert set(idx.discover_telemetry()["fields"]) == expected
        assert set(idx.first_view()["fields"]) == expected
        assert idx.raw_record(Source.logs, 1) == rows[0]
    with payload(batch).open_index() as idx:
        assert {"logs/outside", "logs/hidden", "logs/undated_key"} <= set(
            idx.discover_telemetry()["fields"]
        )


def test_raw_fields_isolation_and_paging():
    record = {
        "message": "hello" * 600,
        "attributes": {"pod": "pod-77", "tags": [True, 3, None]},
        "extra": 42,
    }
    a = payload({"source": "logs", "data": [record]})
    b = payload({"source": "logs", "data": [{"message": "separate"}]})
    with a.open_index() as first, b.open_index() as second:
        assert first.raw_record(Source.logs, 1) == record
        assert second.raw_record(Source.logs, 1) == {"message": "separate"}
        assert "logs/pod" in first.discover_telemetry()["fields"]
        for field in ("extra=42", "pod=pod-77"):
            q = query("filter_attributes", "logs/" + field)
            assert first.search(q) and not second.search(q)
        pages = [
            r.text
            for offset in [0, 5]
            for r in first.search(query("inspect_record", "logs/1", offset))
        ]
        assert json.loads("".join(pages)) == record
        assert Tool.get_surrounding_logs not in first.tools
        assert "hello" not in a.incident().model_dump_json()


def test_window_and_time_units():
    request = payload(
        {
            "source": "logs",
            "data": [{"timestamp": t, "message": "x"} for t in (0, 1, 2)],
        },
        start_time="1970-01-01T01:00:01+01:00",
        end_time=2,
    )
    with request.open_index() as idx:
        assert [r.ref for r in idx.search(query("search_logs"))] == ["incident/logs/2"]
        assert not idx.search(query("inspect_record", "logs/1"))
        assert idx.raw_record(Source.logs, 1)["timestamp"] == 0


def test_wide_and_long_match():
    wide = {
        "source": "metrics",
        "wide_separator": "_",
        "data": [{"timestamp": i, "xyz_load": i} for i in [1, 2]],
    }
    long = {
        "source": "metrics",
        "data": [
            {"service": "xyz", "timestamp": i, "name": "load", "value": i}
            for i in [1, 2]
        ],
    }
    with (
        payload(wide, alert_time=2).open_index() as a,
        payload(long, alert_time=2).open_index() as b,
    ):
        assert a.tools == b.tools
        assert a.search(query("rank_anomalies")) == b.search(query("rank_anomalies"))
    with payload(long).open_index() as idx:
        assert Tool.rank_anomalies not in idx.tools
        assert Tool.list_metrics in idx.tools


def test_capabilities_follow_signals(monkeypatch):
    monkeypatch.setenv("PAGERZERO_MODE", "offline")
    data = samples["auth"].model_dump()
    data["telemetry"].append(
        {"source": "traces", "data": [{"trace_id": "9", "duration_ms": 15}]}
    )
    request = Submission.model_validate(data)
    with request.open_index() as idx:
        assert Tool.get_trace_details in idx.tools
        assert Tool.analyze_latency in idx.tools
    result = asyncio.run(investigate_submission(request))
    assert Tool.analyze_latency in [c.query.tool for c in result.calls]
    assert result.finding.probable_root_cause is None


def test_api_uses_only_supplied_records_across_service_names(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGERZERO_MODE", "offline")
    monkeypatch.setenv("PAGERZERO_DB", str(tmp_path / "db"))
    client = TestClient(app)
    for identifier in ("never-seen", "auth", None):
        body = {
            "description": "Alert",
            "telemetry": [
                {
                    "source": "logs",
                    "format": "csv",
                    "data": "service,message\na,hello\nb,world",
                }
            ],
        }
        if identifier:
            body["service"] = identifier
        response = client.post("/incidents", json=body)
        assert response.status_code == 201
        report = response.json()
        assert len(report["calls"]) == 1 and len(report["evidence"]) == 2
        assert client.get("/incidents/" + report["id"]).json() == report
    for data in ("x,y\na", "x,x\na,b", "service,other\na,hello"):
        body["telemetry"][0]["data"] = data
        assert client.post("/incidents", json=body).status_code == 422


def test_followup_schema_matches_runtime_arguments():
    from pagerzero.planners import _decision_format

    with samples["auth"].open_index() as idx:
        rows = idx.search(query("search_logs")) + idx.search(query("rank_anomalies"))
        _, schema = _decision_format(rows, 3, idx.tools)
        variants = schema["properties"]["query"]["anyOf"]
        args = {}
        for variant in variants:
            if variant["type"] == "null":
                continue
            fields = variant["properties"]
            assert set(variant["required"]) == fields.keys()
            for name in fields["tool"]["enum"]:
                assert name not in args
                args[name] = fields
        assert set(args) == set(idx.tools)
        assert "term" not in args["summarize_errors"]
        assert set(args["get_surrounding_logs"]["term"]["enum"]) == {"1", "2", "3"}
        assert "level" not in args["rank_anomalies"]
        assert (
            AnalysisQuery(
                tool="summarize_errors", service="", window="all", offset=0
            ).term
            == ""
        )


def test_documented_inline_example():
    from pathlib import Path

    example = Path("docs/telemetry.md")
    body = json.loads(
        example.read_text(encoding="utf8").split("```json")[1].split("```")[0]
    )
    with Submission.model_validate(body).open_index() as idx:
        assert idx.list_services() == ["orders"]
        assert idx.search(query("rank_anomalies"))


def test_followup_requests_unused_signal():
    from pagerzero.planners import _decision_format

    with samples["worker"].open_index() as idx:
        evidence = idx.search(query("search_logs")) + idx.search(
            query("rank_anomalies")
        )
        _, schema = _decision_format(evidence, 3, idx.tools, follow_up=True)
        assert set(schema["$defs"]["Tool"]["enum"]) == {
            "get_deployments",
            "search_historical_incidents",
        }
        assert schema["properties"]["finding"] == {"type": "null"}


def test_same_tools_for_mapped_and_bundled_telemetry():
    sample = samples["checkout"]
    body = sample.model_dump()
    body["service"] = "unfamiliar"
    for batch in body["telemetry"]:
        batch["default_service"] = "unfamiliar"
        batch["data"] = "\n".join(json.dumps(row) for row in batch["data"])
        batch["format"] = "jsonl"
    with (
        sample.open_index() as original,
        Submission.model_validate(body).open_index() as mapped,
    ):
        assert original.tools == mapped.tools
        assert original.sources == mapped.sources
