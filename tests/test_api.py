import asyncio
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from evaluate import cases, matches
from pagerzero import agent
from pagerzero.api import app
from pagerzero.models import Decision, Finding, Incident
from pagerzero.providers import PROVIDERS
from pagerzero.sandbox import Query, Source, search


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PAGERZERO_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("PAGERZERO_MODE", "offline")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.mark.parametrize("service", cases)
def test_roundtrip(service):
    client = TestClient(app)
    description, labels = cases[service]
    response = client.post(
        "/incidents", json={"service": service, "description": description}
    )
    assert response.status_code == 201
    data = response.json()
    assert client.get("/incidents/" + data["id"]).json() == data
    assert data["stop"] == ("completed" if labels else "inconclusive")
    assert matches(data["finding"]["probable_root_cause"], labels)
    assert set(data["finding"]["references"]) <= {r["ref"] for r in data["evidence"]}
    assert len(data["calls"]) == 4 and data["tokens"] == 0 and data["latency_ms"] > 0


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
    report = asyncio.run(agent.investigate(incident, limit=1))
    assert (
        report.stop == "limit"
        and len(report.calls) == 1
        and report.finding.probable_root_cause is None
    )
    assert asyncio.run(agent.investigate(incident, seconds=0)).stop == "timeout"


def test_search():
    assert (
        search("worker", Query(source=Source.logs, contains="enospc"))[0].ref
        == "worker/logs/3"
    )
    assert not search("worker", Query(source=Source.logs, contains="JWT"))


@pytest.mark.parametrize("forged", [True, False])
def test_dynamic_planner(monkeypatch, forged):
    monkeypatch.setenv("PAGERZERO_MODE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")

    async def fake(client, incident, rows, calls, hypotheses, remaining, *, provider):
        if len(calls) < 2:
            query = Query(
                source=[Source.metrics, Source.logs][len(calls)],
                contains=["disk", "ENOSPC"][len(calls)],
            )
            return Decision(hypothesis="Disk full", query=query, finding=None), 10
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
        ), 20

    monkeypatch.setattr(agent, "online", fake)
    report = asyncio.run(agent.investigate(incident))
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
        assert "logs" not in schema["$defs"]["Source"]["enum"]
        assert schema["$defs"]["Query"]["properties"]["contains"]["enum"] == [""]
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
                            "content": '{"hypothesis":"Disk full","query":{"source":"metrics","contains":""},"finding":null}',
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
            rows = search("worker", Query(source=Source.logs, contains=""))
            decision, tokens = await online(
                client, incident, rows, [], [], 4, provider=PROVIDERS["openai"]
            )
            assert decision.query.source == Source.metrics and tokens == 35

    asyncio.run(run())
