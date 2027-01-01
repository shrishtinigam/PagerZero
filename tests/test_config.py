"""Check configuration at the boundaries shared by prompts and tools."""

import asyncio
import json
import os

import pytest
from pydantic import ValidationError

import benchmark
from pagerzero import config, planners
from pagerzero.analysis import AnalysisQuery
from pagerzero.dataset import Submission
from pagerzero.providers import PROVIDERS, completion_options


def test_page_settings_control_readers_sql_and_planner(monkeypatch):
    monkeypatch.setattr(config, "PAGE_SIZE", 2)
    monkeypatch.setattr(config, "PAGE_CHARS", 12)
    sub = Submission(
        description="Test",
        artifacts=[{"name": "a", "content": "1234567890" * 5}],
        telemetry=[{"source": "logs", "data": [{"message": str(i)} for i in range(5)]}],
    )
    with sub.open_index() as idx:
        assert len(idx.search(AnalysisQuery(tool="search_logs"))) == 2
        pages = idx.search(AnalysisQuery(tool="read_artifact", term="A1"))
        assert [len(r.text) for r in pages] == [12, 12]
        prompt, _ = planners._decision_format([], 3, idx.tools)
        assert "12-character pages, 2 per call" in prompt


def test_paired_order_and_scope(monkeypatch, capsys):
    monkeypatch.setenv("PAGERZERO_MODE", "groq")
    monkeypatch.setenv("PAGERZERO_MODEL", "")
    monkeypatch.setenv("PAGERZERO_REASONING_EFFORT", "medium")
    monkeypatch.setattr(benchmark, "cases", {"one": (), "two": ()})

    async def fake(service):
        options = completion_options(PROVIDERS["groq"])
        assert ("extra_body" in options) == (options["reasoning_effort"] == "low")
        assert "reasoning_effort" not in completion_options(PROVIDERS["openai"])
        return {
            "stop": "completed",
            "service": service,
            "sent": options["reasoning_effort"],
        }

    monkeypatch.setattr(benchmark, "score", fake)
    asyncio.run(benchmark.compare_effort(0))
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [r["sent"] for r in rows] == ["none", "low", "low", "none"]
    assert all(r["sent"] == r["effort"] for r in rows)
    assert os.getenv("PAGERZERO_REASONING_EFFORT") == "medium"


@pytest.mark.parametrize("invalid", [-1, True, 0.5, "24000", None])
def test_budget_config_rejects_invalid_token_counts(invalid):
    with pytest.raises(ValidationError):
        config.TokenLimits.model_validate_json(
            json.dumps({"token_budget": invalid, "completion_tokens": 700})
        )


def test_budget_config_allows_zero_to_disable_calls():
    limits = config.TokenLimits.model_validate_json(
        '{"token_budget":0,"completion_tokens":700}'
    )
    assert limits.token_budget == 0
