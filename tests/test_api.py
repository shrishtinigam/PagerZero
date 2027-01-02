import asyncio
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from evaluate import cases
from evaluation.fixtures import samples
from pagerzero import agent
from pagerzero.analysis import AnalysisQuery
from pagerzero.api import app
from pagerzero.dataset import investigate_submission
from pagerzero.inference import Budget
from pagerzero.models import Decision, Finding, Hypothesis, Incident, Support, Verdict
from pagerzero.providers import PROVIDERS
from pagerzero.telemetry import Source


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGERZERO_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("PAGERZERO_MODE", "offline")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.mark.parametrize("service", cases)
def test_roundtrip(service):
    client = TestClient(app)
    response = client.post("/incidents", json=samples[service].model_dump(mode="json"))
    assert response.status_code == 201
    data = response.json()
    assert client.get("/incidents/" + data["id"]).json() == data
    assert data["stop"] == "inconclusive"
    assert data["finding"]["probable_root_cause"] is None
    assert data["evidence"] and {c["query"]["tool"] for c in data["calls"]} == {
        "search_logs",
        "rank_anomalies",
        "get_deployments",
        "search_historical_incidents",
    }
    assert set(data["finding"]["references"]) <= {r["ref"] for r in data["evidence"]}
    assert len(data["calls"]) == 4 and data["tokens"] == 0 and data["latency_ms"] > 0


@pytest.mark.parametrize("service", [*cases, "new-service"])
def test_no_service_can_select_data(service):
    response = TestClient(app).post(
        "/incidents", json={"service": service, "description": "Test"}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Supply telemetry or artifacts"


def test_validation():
    client = TestClient(app)
    for service, description in [("checkout", " "), ("bad", "alert")]:
        assert (
            client.post(
                "/incidents", json={"service": service, "description": description}
            ).status_code
            == 422
        )
    assert client.get(f"/incidents/{uuid4()}").status_code == 404


incident = Incident(service="worker", description="jobs failing")


def test_limits():
    report = asyncio.run(investigate_submission(samples["worker"], limit=1))
    assert (
        report.stop == "limit"
        and len(report.calls) == 1
        and report.finding.probable_root_cause is None
    )
    assert (
        asyncio.run(investigate_submission(samples["worker"], seconds=0)).stop
        == "timeout"
    )


def log_query(term):
    return AnalysisQuery(
        tool="search_logs", service="", level="", term=term, window="all", offset=0
    )


def test_search():
    with samples["worker"].open_index() as idx:
        assert idx.search(log_query("enospc"))[0].ref == "worker/logs/3"
        assert not idx.search(log_query("JWT"))


@pytest.mark.parametrize("forged", [True, False])
def test_dynamic_planner(monkeypatch, forged):
    monkeypatch.setenv("PAGERZERO_MODE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")

    async def fake(
        client,
        incident,
        rows,
        calls,
        hypotheses,
        remaining,
        *,
        provider,
        budget,
        **kwargs,
    ):
        budget.tokens += 10 if len(calls) < 2 else 20
        if len(calls) < 2:
            query = (
                log_query("ENOSPC")
                if calls
                else AnalysisQuery(
                    tool="rank_anomalies",
                    term="",
                    service="",
                    window="all",
                    offset=0,
                    level="",
                )
            )
            return Decision(hypothesis="Disk full", query=query, finding=None)
        refs = [row.ref for row in rows]
        if forged:
            refs.append("fake")
        return Decision(
            hypothesis="Disk full",
            query=None,
            finding=Finding(
                probable_root_cause="Disk full",
                references=refs,
                alternatives=["Quota"],
                remediation="Archive files",
            ),
        )

    async def assess(
        client,
        provider,
        budget,
        incident,
        rows,
        finding,
        reviews,
        remaining,
        available,
        coverage,
        proposal_id,
        hypotheses,
    ):
        assert set(available) == {
            Source.logs,
            Source.metrics,
            Source.deployments,
            Source.history,
        }
        return Verdict(
            proposal_id=proposal_id,
            symptom="Disk full",
            verdict="accept",
            feedback="Confirmed",
            recommended=[],
            primary=Support(
                status="supported",
                supporting=finding.references,
                contradicting=[],
                questions=[],
            ),
            alternatives=[
                Hypothesis(
                    id="B",
                    claim="Quota",
                    status="rejected",
                    supporting=[],
                    contradicting=[],
                    questions=[],
                ),
            ],
        )

    monkeypatch.setattr(agent, "verify", assess)
    monkeypatch.setattr(agent, "online", fake)
    report = asyncio.run(investigate_submission(samples["worker"]))
    assert report.tokens == 40
    assert report.stop == ("invalid_evidence" if forged else "completed")
    assert (report.finding.probable_root_cause is None) == forged


def test_openai_protocol(monkeypatch):
    import httpx
    from openai import AsyncOpenAI

    from pagerzero.planners import online

    def respond(request):
        import json

        assert b"ENOSPC" in request.content
        schema = json.loads(request.content)["response_format"]["json_schema"]["schema"]
        assert "rank_anomalies" in schema["$defs"]["Tool"]["enum"]
        assert "get_trace_details" not in schema["$defs"]["Tool"]["enum"]
        return httpx.Response(
            200,
            json={
                "id": "mock",
                "object": "chat.completion",
                "created": 1,
                "model": "test",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": '{"hypothesis":"Disk full","query":{"tool":"rank_anomalies","term":"","service":"","level":"","window":"all","offset":0},"finding":null}',
                        },
                    }
                ],
                "usage": {
                    "total_tokens": 35,
                    "prompt_tokens": 25,
                    "completion_tokens": 10,
                },
            },
        )

    async def run():
        async with AsyncOpenAI(
            api_key="mock",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        ) as client:
            with samples["worker"].open_index() as idx:
                rows = idx.search(log_query(""))
                discovery = idx.discover_telemetry()
            budget = Budget()
            decision = await online(
                client,
                incident,
                rows,
                [],
                [],
                4,
                provider=PROVIDERS["openai"],
                budget=budget,
                reviews=[],
                feedback="",
                tools=idx.tools,
                discovery=discovery,
            )
            assert decision.query.source == Source.metrics and budget.tokens == 35

    asyncio.run(run())
