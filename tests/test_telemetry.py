"""Check the sandbox boundary and offline dataset adapter."""

import asyncio
import json

import pytest
from pydantic import ValidationError

from evaluate import ground_truth
from evaluation.fixtures import load_fixtures, samples
from evaluation.rcaeval import Prediction, inspect_case
from pagerzero.agent import investigate
from pagerzero.analysis import AnalysisQuery, Log, TelemetryIndex, Tool
from pagerzero.models import Incident
from pagerzero.planners import _decision_format
from pagerzero.telemetry import Source


def test_fixture_coverage():
    assert samples.keys() == ground_truth.keys()
    assert samples
    for name, label in ground_truth.items():
        if "reference" in label:
            query = AnalysisQuery(
                tool="get_deployments",
                service="",
                level="",
                term="",
                window="all",
                offset=0,
            )
            with samples[name].open_index() as index:
                assert label["reference"] in {row.ref for row in index.search(query)}


def test_reject_labels_inside_fixture(tmp_path):
    data = samples["auth"].model_dump(mode="json")
    data["expected"] = "secret"
    (tmp_path / "auth.json").write_text(json.dumps(data))
    with pytest.raises(ValidationError):
        load_fixtures(tmp_path)


def test_external_service_and_missing_sources(monkeypatch):
    monkeypatch.setenv("PAGERZERO_MODE", "offline")
    incident = Incident(service="outside", description="Errors")
    with TelemetryIndex("outside", logs=[Log(1, "svc", "", "unexpected")]) as index:
        report = asyncio.run(investigate(incident, telemetry=index))
        assert report.stop == "inconclusive"
        assert [call.query.source for call in report.calls] == [Source.logs]
        _, schema = _decision_format([], 3, index.tools)
        assert schema["$defs"]["Tool"]["enum"] == ["search_logs"]
        assert schema["$defs"]["AnalysisQuery"]["properties"]["term"]["enum"] == [""]
        _, schema = _decision_format(report.evidence, 2, index.tools)
        assert schema["properties"]["query"] != {"type": "null"}
    with (
        samples["worker"].open_index() as index,
        pytest.raises(ValueError, match="does not match"),
    ):
        asyncio.run(investigate(incident, telemetry=index))


def test_preview_and_mock_prediction(tmp_path):
    (tmp_path / "metrics.csv").write_text("time,api_cpu\n1,4\n2,7\n")
    (tmp_path / "traces.csv").write_text(
        "traceID,spanID,serviceName,duration\na,b,api,10\n"
    )
    (tmp_path / "answer.txt").write_text("secret")
    preview, counts = inspect_case(tmp_path, "case-001")
    assert counts == {"metrics": 2, "traces": 1}
    assert len(preview.records[Source.metrics]) == 1
    assert "secret" not in preview.model_dump_json()
    prediction = Prediction(case_id=preview.service, ranks=["api_cpu", "worker"])
    assert json.loads(prediction.model_dump_json()) == {
        "case_id": "case-001",
        "ranks": ["api_cpu", "worker"],
    }


@pytest.mark.parametrize("body", ["time\n1\n", "time,cpu\n1\n", "time,cpu\n"])
def test_invalid_csv(tmp_path, body):
    (tmp_path / "metrics.csv").write_text(body)
    with pytest.raises(ValueError):
        inspect_case(tmp_path, "case-001")


def test_planner_lists_only_supplied_tools_inline():
    with samples["auth"].open_index() as idx:
        prompt, schema = _decision_format([], 3, idx.tools)
        assert "Choose a relevant tool (rank_anomalies, search_logs)." in prompt
        assert "get_trace_details" not in schema["$defs"]["Tool"]["enum"]
        assert Tool.get_deployments in idx.tools
        prompt, _ = _decision_format([], 0, idx.tools)
        assert "Choose a relevant tool" not in prompt
