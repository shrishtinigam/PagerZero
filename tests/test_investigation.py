"""Regression tests for investigation control flow without external requests."""

import asyncio

import pytest

from pagerzero import agent
from pagerzero.analysis import AnalysisQuery
from pagerzero.dataset import investigate_submission
from pagerzero.inference import Budget, Exhausted
from pagerzero.models import Decision, Finding, Hypothesis, Report, Review
from pagerzero.sandbox import samples
from pagerzero.telemetry import Source

alert = samples["auth"]
logs = "auth/logs/3"
metric = "auth/metrics/series-4-auth-invalid_tokens_pct"
change = "auth/deployments/2"


def query(source, contains=""):
    return Decision(
        hypothesis="Check " + source,
        query=AnalysisQuery(
            tool={
                "logs": "search_logs",
                "metrics": "rank_anomalies",
                "deployments": "get_deployments",
                "history": "search_historical_incidents",
            }[source],
            term=contains,
            service="",
            level="",
            offset=0,
            window="all",
        ),
        finding=None,
    )


def propose(*refs):
    return Decision(
        hypothesis="Verify trigger",
        query=None,
        finding=Finding(
            probable_root_cause="Key rotation" if change in refs else "JWT rejection",
            references=list(refs),
            alternatives=["Client issue"],
            remediation="Check the signing keys",
        ),
    )


def assessment(*refs, verdict="accept", contradiction=None):
    return Review(
        symptom="JWT rejection",
        verdict=verdict,
        feedback="Verify release change",
        recommended=[Source.deployments],
        candidates=[
            Hypothesis(
                id="A",
                claim="Key change",
                status="supported" if verdict == "accept" else "weakened",
                supporting=list(refs),
                contradicting=[contradiction] if contradiction else [],
                questions=[],
            ),
            Hypothesis(
                id="B",
                claim="Client issue",
                status="rejected" if change in refs else "proposed",
                supporting=[],
                contradicting=[change] if change in refs else [],
                questions=[],
            ),
        ],
    )


def scripted(monkeypatch, decisions, verdicts, **limits):
    monkeypatch.setenv("PAGERZERO_MODE", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "mock")
    plans = iter(decisions)
    reviews = iter(verdicts)

    async def plan(*args, **kwargs):
        if kwargs["reviews"] and not any(
            c.query.source == Source.deployments for c in args[3]
        ):
            assert "release" in kwargs["feedback"]
        return next(plans)

    async def verify(*args):
        return next(reviews)

    monkeypatch.setattr(agent, "online", plan)
    monkeypatch.setattr(agent, "verify", verify)
    return asyncio.run(investigate_submission(alert, **limits))


first = [query("logs"), query("metrics"), propose(logs, metric)]


def test_preview_proposal_still_requires_review(monkeypatch):
    refs = ["auth/logs/raw-3-0", "auth/metrics/raw-6-0"]
    report = scripted(
        monkeypatch,
        [propose(*refs), query("deployments"), propose(*refs, change)],
        [assessment(*refs, verdict="investigate"), assessment(*refs, change)],
    )
    assert report.stop == "completed"
    assert [r.after_calls for r in report.reviews] == [0, 1]
    assert report.finding.probable_root_cause == "Key rotation"


def test_premature_proposal_replanned(monkeypatch):
    report = scripted(
        monkeypatch,
        first + [query("deployments"), propose(logs, metric, change)],
        [
            assessment(logs, metric, verdict="investigate"),
            assessment(logs, metric, change),
        ],
    )
    assert report.stop == "completed"
    assert report.finding.probable_root_cause == "Key rotation"
    assert [r.candidates[0].status for r in report.reviews] == ["weakened", "supported"]
    assert report.reviews[1].candidates[1].status == "rejected"
    assert report.calls[-1].rationale == "Check deployments"
    assert len(report.calls) == 3


def test_conflict_blocks_acceptance(monkeypatch):
    report = scripted(
        monkeypatch,
        first + [query("deployments"), propose(logs, metric)],
        [
            assessment(logs, metric, verdict="investigate"),
            assessment(logs, metric, contradiction=change),
        ],
        limit=3,
    )
    assert report.stop == "limit" and report.termination_reason == "tool_calls"
    assert report.reviews[-1].verdict == "investigate"
    assert report.finding.probable_root_cause is None


def test_fabricated_review_reference(monkeypatch):
    report = scripted(monkeypatch, first, [assessment(logs, metric, "fake")])
    assert report.stop == "invalid_evidence"
    assert not report.finding.probable_root_cause


def test_insufficient_evidence(monkeypatch):
    report = scripted(
        monkeypatch, first, [assessment(logs, metric, verdict="inconclusive")]
    )
    assert report.stop == "inconclusive" and not report.finding.probable_root_cause


def test_duplicate_and_subset_queries_stall(monkeypatch):
    report = scripted(
        monkeypatch,
        [query("logs", "jwt"), query("logs", "JWT"), query("logs", "JWT rejected")],
        [],
    )
    assert report.termination_reason == "stalled"
    assert len(report.calls) == 1


def test_empty_queries_stall(monkeypatch):
    report = scripted(
        monkeypatch, [query("logs", "missing"), query("history", "absent")], []
    )
    assert report.stop == "inconclusive" and report.termination_reason == "stalled"


@pytest.mark.parametrize(
    "limits,reason", [({"llm_limit": 0}, "llm_calls"), ({"token_limit": 0}, "tokens")]
)
def test_no_request_without_budget(monkeypatch, limits, reason):
    monkeypatch.setenv("PAGERZERO_MODE", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    report = asyncio.run(investigate_submission(alert, **limits))
    assert report.stop == "limit" and report.termination_reason == reason
    assert report.llm_calls == 0


def test_repair_cannot_exceed_budget():
    budget = Budget(1, 600)
    budget.start_call()
    with pytest.raises(Exhausted, match="llm_calls"):
        budget.start_call()


def test_missing_usage_prevents_unmetered_followup():
    budget = Budget()
    budget.start_call()
    budget.record(None)
    assert not budget.usage_complete
    with pytest.raises(Exhausted, match="usage_missing"):
        budget.start_call()
    assert budget.calls == 1


def test_split_usage_fallback():
    from openai.types.completion_usage import CompletionUsage

    budget = Budget(max_tokens=24000)
    budget.start_call()
    budget.record(
        CompletionUsage.model_construct(prompt_tokens=23000, completion_tokens=500)
    )
    budget.start_call()
    budget.record(
        CompletionUsage(prompt_tokens=5000, completion_tokens=300, total_tokens=5300)
    )
    assert budget.tokens == 28800
    with pytest.raises(Exhausted, match="tokens"):
        budget.start_call()


def test_pre_review_report_still_loads(monkeypatch):
    monkeypatch.setenv("PAGERZERO_MODE", "offline")
    data = asyncio.run(investigate_submission(alert)).model_dump(
        exclude={
            "reviews",
            "termination_reason",
            "llm_calls",
            "workspace",
            "investigator_hypotheses",
            "preview_refs",
            "preview_coverage",
        }
    )
    for call in data["calls"]:
        del call["rationale"]
        call["query"] = {"source": "logs", "contains": ""}
    restored = Report.model_validate(data)
    assert not restored.reviews and restored.calls[0].rationale == ""
    assert not restored.workspace and not restored.investigator_hypotheses
    assert not restored.preview_refs and not restored.preview_coverage


@pytest.mark.parametrize("mode", ["openai", "groq"])
@pytest.mark.parametrize(
    "limits,expected_calls,reason",
    [
        ({"llm_limit": 3}, 3, "llm_calls"),
        ({"token_limit": 150}, 3, "tokens"),
        ({"token_limit": 149}, 3, "tokens"),
        ({"token_limit": 151}, 4, None),
        ({"token_limit": 200}, 4, None),
    ],
)
def test_real_sdk_review_budget(monkeypatch, mode, limits, expected_calls, reason):
    import json

    import httpx

    monkeypatch.setenv("PAGERZERO_MODE", mode)
    monkeypatch.setenv(mode.upper() + "_API_KEY", "mock")
    monkeypatch.delenv("PAGERZERO_MODEL", raising=False)
    responses = iter([*first, assessment(logs, metric)])
    requests = []

    async def send(self, request, **kwargs):
        schema = json.loads(request.content)["response_format"]["json_schema"]
        requests.append(schema["name"])
        if schema["name"] == "review":
            fields = schema["schema"]["$defs"]["Hypothesis"]["properties"]
            assert set(fields["supporting"]["items"]["enum"]) == {
                *(
                    f"auth/{source}/raw-{i}-0"
                    for source, count in (
                        ("logs", 3),
                        ("metrics", 6),
                        ("deployments", 2),
                        ("history", 1),
                    )
                    for i in range(1, count + 1)
                ),
                "auth/logs/1",
                "auth/logs/2",
                logs,
                metric,
                "auth/metrics/series-1-auth-requests_s",
            }
            assert fields["supporting"]["items"] == fields["contradicting"]["items"]
        return httpx.Response(
            200,
            request=request,
            json={
                "id": "test",
                "model": "mock",
                "created": 0,
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": next(responses).model_dump_json(),
                        },
                    }
                ],
                "usage": {
                    "total_tokens": 50,
                    "prompt_tokens": 30,
                    "completion_tokens": 20,
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    result = asyncio.run(investigate_submission(alert, **limits))
    assert requests == ["decision", "decision", "decision", "review"][:expected_calls]
    assert result.llm_calls == expected_calls and result.tokens == 50 * expected_calls
    if reason:
        assert result.stop == "limit" and result.termination_reason == reason
        assert result.finding.probable_root_cause is None
    else:
        assert result.stop == "completed"
        assert result.reviews[0].proposal == result.finding
        assert result.reviews[0].after_calls == 2


def test_no_confirmation_without_new_support(monkeypatch):
    report = scripted(
        monkeypatch,
        first + [propose(logs, metric)],
        [assessment(logs, metric, verdict="investigate")],
    )
    assert report.termination_reason == "stalled"
    assert report.finding.probable_root_cause is None


@pytest.mark.parametrize("problem", ["alternative", "question", "duplicate_id"])
def test_competing_evidence_cannot_be_ignored(monkeypatch, problem):
    review = assessment(logs, metric)
    if problem == "alternative":
        review.candidates[1].status = "supported"
    elif problem == "duplicate_id":
        review.candidates[1].id = review.candidates[0].id
    else:
        review.candidates[0].questions = ["What changed?"]
    report = scripted(monkeypatch, first, [review], limit=2)
    assert report.stop == ("invalid_evidence" if problem == "duplicate_id" else "limit")
    assert report.finding.probable_root_cause is None


def test_two_non_live_sources_cannot_establish_current_failure(monkeypatch):
    past = "auth/history/1"
    report = scripted(
        monkeypatch,
        [query("deployments"), query("history"), propose(change, past)],
        [assessment(change, past)],
        limit=2,
    )
    assert report.stop == "limit" and report.finding.probable_root_cause is None


def test_wrong_or_overlapping_references_fail_validation():
    review = assessment(logs, metric)
    obj = review.model_dump()
    obj["candidates"][0]["contradicting"] = [metric]
    with pytest.raises(ValueError):
        Review.model_validate(obj)


def test_trigger_score_requires_correct_citation_and_numbers():
    from benchmark import supported

    finding = propose(logs, metric).finding
    finding.probable_root_cause = "pool reduced from 40 to 4"
    assert not supported("checkout", finding)
    finding.references = ["checkout/deployments/2"]
    assert supported("checkout", finding)
    finding.probable_root_cause = "pool size 40"
    assert not supported("checkout", finding)
