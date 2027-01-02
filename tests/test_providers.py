"""Exercise both SDK endpoints without making network calls."""

import asyncio
import json

import httpx
import pytest

from evaluation.fixtures import samples
from pagerzero import config
from pagerzero.analysis import Tool
from pagerzero.dataset import investigate_submission as investigate
from pagerzero.inference import _provider_fields
from pagerzero.models import Decision
from pagerzero.planners import _decision_format

alert = samples["checkout"]


def test_strict_rejection_explains_compact_tool_arguments():
    _, schema = _decision_format([], 1, (Tool.read_artifact, Tool.get_deployments))
    rejected = {
        "hypothesis": "Check changes",
        "query": {"tool": "get_deployments", "service": "", "term": "", "level": ""},
        "finding": None,
        "notes": None,
        "hypothesis_updates": None,
    }
    # Local defaults make this parseable, but the provider rejects its shape.
    Decision.model_validate(rejected)
    assert _provider_fields(
        {"failed_generation": json.dumps(rejected)}, Decision, schema
    ) == ["query.offset (missing)", "query.level (unused)"]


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
                        "failed_generation": json.dumps(
                            {
                                "hypothesis": "private incident",
                                "query": None,
                                "finding": "invalid",
                                "private_key": "secret",
                            }
                        ),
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
    if case in ("rejected_json", "repair"):
        issue = report.inference_issues[0]
        assert issue.stage == "planner" and issue.call == issue.attempt == 1
        assert any(field.startswith("finding") for field in issue.fields)
        retry_prompt = json.loads(sent[1].content)["messages"][-1]["content"]
        assert "finding (" in retry_prompt and "notes" in retry_prompt
        assert "private" not in retry_prompt + report.model_dump_json()
        if case == "repair":
            assert issue.outcome == "recovered"
        else:
            assert issue.code == "json_validate_failed"
            assert [i.outcome for i in report.inference_issues] == ["retried", "failed"]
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
        schema = fmt["json_schema"]["schema"]
        assert "anyOf" in schema["properties"]["finding"]
        assert set(schema["required"]) == set(schema["properties"])
    if case in ("rate", "bad_key", "rejected_json"):
        assert report.preview_status == "unconfirmed"
    elif stop == "invalid_response":
        assert report.preview_status == "invalid_response"
    else:
        assert report.preview_status == "registered"
    if report.preview_status != "registered":
        assert (
            not report.evidence
            and not report.preview_refs
            and not report.preview_coverage
        )
    else:
        assert report.preview_refs
    assert report.mode == provider and report.stop == stop
    assert report.finding.probable_root_cause is None
    assert "private error" not in report.model_dump_json()
    if case not in ("rate", "bad_key", "rejected_json"):
        assert report.tokens == (14 if retry else 7)


def test_final_turn_requires_finding():
    from pagerzero.planners import _decision_format

    _, fmt = _decision_format([], 0, ())
    props = fmt["properties"]
    assert props["query"] == {"type": "null"}
    assert props["finding"] == {"$ref": "#/$defs/Finding"}


@pytest.mark.parametrize("limit, expected_requests", [(6, 1), (7, 1), (8, 2)])
def test_usage_blocks_only_subsequent_repairs(
    provider, monkeypatch, limit, expected_requests
):
    """A large prompt is allowed even when only one token remains."""
    requests = []

    async def send(self, request, **kwargs):
        payload = json.loads(request.content)
        requests.append(payload)
        assert payload["max_completion_tokens"] == config.COMPLETION_TOKENS
        assert len(request.content) > limit
        return httpx.Response(
            200,
            request=request,
            json={
                "id": "test",
                "model": "mock",
                "object": "chat.completion",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "{"},
                    }
                ],
                "usage": {
                    "total_tokens": 7,
                    "prompt_tokens": 4,
                    "completion_tokens": 3,
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    report = asyncio.run(investigate(alert, token_limit=limit))
    assert len(requests) == report.llm_calls == expected_requests
    assert report.tokens == 7 * expected_requests
    assert report.stop == ("limit" if expected_requests == 1 else "invalid_response")
    if expected_requests == 1:
        assert report.termination_reason == "tokens"
