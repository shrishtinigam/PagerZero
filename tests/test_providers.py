"""Exercise both SDK endpoints without making network calls."""

import asyncio
import json

import httpx
import pytest

from pagerzero.agent import investigate
from pagerzero.models import Incident

alert = Incident(service="checkout", description="Timeout")


@pytest.fixture(params=["openai", "groq"])
def provider(request, monkeypatch):
    mode = request.param
    monkeypatch.setenv("PAGERZERO_MODE", mode)
    monkeypatch.setenv("PAGERZERO_MODEL", "")
    monkeypatch.setenv("OPENAI_API_KEY", "mock-openai")
    monkeypatch.setenv("GROQ_API_KEY", "mock-groq")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unexpected.invalid")
    return mode


def test_missing_key(provider, monkeypatch):
    monkeypatch.setenv(provider.upper() + "_API_KEY", " ")
    report = asyncio.run(investigate(alert))
    assert report.stop == "missing_credentials"
    assert not report.calls and report.finding.probable_root_cause is None


@pytest.mark.parametrize(
    "case,stop",
    [
        ("default", "inconclusive"),
        ("repair", "inconclusive"),
        ("override", "inconclusive"),
        ("rate", "rate_limited"),
        ("rejected_json", "invalid_response"),
        ("bad_key", "authentication_error"),
        ("json", "invalid_response"),
        ("schema", "invalid_response"),
        ("empty", "invalid_response"),
        ("truncated", "invalid_response"),
    ],
)
def test_provider(provider, case, stop, monkeypatch):
    urls = {
        "groq": "https://api.groq.com/openai/v1/chat/completions",
        "openai": "https://api.openai.com/v1/chat/completions",
    }
    defaults = {"groq": "qwen/qwen3.8-27b", "openai": "gpt-4.1-mini"}
    if case == "override":
        monkeypatch.setenv("PAGERZERO_MODEL", "custom")
    sent = []

    async def send(self, request, **kwargs):
        sent.append(request)
        if case == "rejected_json":
            return httpx.Response(
                400,
                request=request,
                json={
                    "error": {
                        "code": "json_validate_failed",
                        "message": "private error",
                    }
                },
            )
        if case in ("rate", "bad_key"):
            return httpx.Response(
                429 if case == "rate" else 401,
                request=request,
                json={"error": {"message": "private error"}},
            )
        content = json.dumps(
            {
                "hypothesis": "Unclear",
                "query": None,
                "finding": {
                    "probable_root_cause": None,
                    "references": [],
                    "alternatives": ["Network delay"],
                    "remediation": "Capture traces",
                },
            }
        )
        if case == "repair" and len(sent) == 1:
            content = '{"hypothesis":"No evidence","finding":"nil","query":null}'
        choice = {
            "index": 0,
            "finish_reason": "length" if case == "truncated" else "stop",
            "message": {
                "role": "assistant",
                "content": {"json": "{", "schema": "{}"}.get(case, content),
            },
        }
        return httpx.Response(
            200,
            request=request,
            json={
                "id": "mock",
                "object": "chat.completion",
                "created": 1,
                "model": "test",
                "choices": [] if case == "empty" else [choice],
                "usage": {
                    "total_tokens": 7,
                    "prompt_tokens": 3,
                    "completion_tokens": 4,
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    report = asyncio.run(investigate(alert))
    retry = stop == "invalid_response" or case == "repair"
    assert len(sent) == (2 if retry else 1)
    if retry:
        assert "Retry" in json.loads(sent[1].content)["messages"][-1]["content"]
    request = sent[0]
    assert str(request.url) == urls[provider]
    assert request.headers["authorization"] == "Bearer mock-" + provider
    body = json.loads(request.content)
    assert body["model"] == ("custom" if case == "override" else defaults[provider])
    assert ("reasoning_effort" in body) == (provider == "groq" and case != "override")
    fmt = body["response_format"]
    if case == "override":
        assert fmt["type"] == "json_object"
    else:
        assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"]
        assert fmt["json_schema"]["schema"]["properties"]["finding"] == {"type": "null"}
    assert report.mode == provider and report.stop == stop
    assert report.finding.probable_root_cause is None
    assert "private error" not in report.model_dump_json()
    if case not in ("rate", "bad_key", "rejected_json"):
        assert report.tokens == (14 if retry else 7)


def test_final_turn_requires_finding():
    from pagerzero.planners import _decision_format

    _, fmt = _decision_format([], 0, strict=True)
    props = fmt["json_schema"]["schema"]["properties"]
    assert props["query"] == {"type": "null"}
    assert props["finding"] == {"$ref": "#/$defs/Finding"}
