"""Regression tests for investigation control flow without external requests."""

import asyncio

import pytest

from evaluation.fixtures import samples
from pagerzero import agent
from pagerzero.analysis import AnalysisQuery
from pagerzero.dataset import investigate_submission
from pagerzero.inference import Budget, Exhausted
from pagerzero.models import Decision, Finding, Hypothesis, Report, Support, Verdict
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


def assessment(*refs, verdict="accept", contradiction=None, proposal_id="P1"):
    return Verdict(
        proposal_id=proposal_id,
        symptom="JWT rejection",
        verdict=verdict,
        feedback="Verify release change",
        recommended=[Source.deployments] if verdict == "investigate" else [],
        primary=Support(
            supporting=list(refs),
            contradicting=[contradiction] if contradiction else [],
            questions=[] if verdict == "accept" else ["What triggered the failure?"],
        ),
        alternatives=[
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
        if kwargs["reviews"] and kwargs["reviews"][-1].after_calls == len(args[3]):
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
        [
            assessment(*refs, verdict="investigate"),
            assessment(*refs, change, proposal_id="P2"),
        ],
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
            assessment(logs, metric, change, proposal_id="P2"),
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
        [
            query("logs"),
            query("deployments"),
            propose(logs, change),
            query("metrics"),
            propose(logs, change),
        ],
        [
            assessment(logs, change, verdict="investigate"),
            assessment(
                logs,
                change,
                verdict="investigate",
                contradiction=metric,
                proposal_id="P2",
            ),
        ],
        limit=3,
    )
    assert report.stop == "limit" and report.termination_reason == "tool_calls"
    assert report.reviews[-1].verdict == "investigate"
    assert report.finding.probable_root_cause is None


def test_verified_extra_citations_are_published_only_after_review(monkeypatch):
    extra = "auth/metrics/raw-4-0"
    report = scripted(monkeypatch, first, [assessment(logs, metric, extra, extra)])
    assert report.stop == "completed"
    assert report.reviews[0].proposal.references == [logs, metric]
    assert report.finding.references == [logs, metric, extra]
    assert (
        report.finding.probable_root_cause
        == report.reviews[0].proposal.probable_root_cause
    )


def test_extra_citation_cannot_override_contradiction(monkeypatch):
    review = assessment(
        logs,
        metric,
        "auth/metrics/raw-4-0",
        verdict="investigate",
        contradiction="auth/logs/raw-2-0",
    )
    report = scripted(monkeypatch, first, [review], limit=2)
    assert report.reviews[0].verdict == "investigate"
    assert not report.finding.references and not report.finding.probable_root_cause


def test_wrong_proposal_id_cannot_approve_finding(monkeypatch):
    report = scripted(monkeypatch, first, [assessment(logs, metric, proposal_id="P9")])
    assert report.stop == "invalid_evidence"
    assert report.inference_issues[-1].fields == ["proposal_id"]
    assert not report.finding.probable_root_cause


def test_primary_claim_cannot_be_replaced():
    payload = assessment(logs, metric).model_dump()
    payload["primary"]["claim"] = "The database ran out of disk space"
    with pytest.raises(ValueError, match="Extra inputs"):
        Verdict.model_validate(payload)


@pytest.mark.parametrize(
    "read",
    [
        AnalysisQuery(tool="inspect_record", term="logs/3"),
        AnalysisQuery(tool="search_logs", term="JWT"),
        AnalysisQuery(tool="search_logs", term="missing"),
    ],
)
def test_reread_does_not_unlock_another_review(monkeypatch, read):
    refs = ["auth/logs/raw-3-0", "auth/deployments/raw-2-0"]
    again = propose(*reversed(refs))
    again.finding.probable_root_cause = "  JWT   REJECTION. "
    report = scripted(
        monkeypatch,
        [
            propose(*refs),
            Decision(hypothesis="Check evidence", query=read, finding=None),
            again,
        ],
        [assessment(*refs, verdict="investigate")],
    )
    assert report.termination_reason == "stalled"
    assert len(report.reviews) == len(report.calls) == 1
    assert not report.finding.probable_root_cause


def test_revised_cause_can_use_existing_evidence(monkeypatch):
    refs = ["auth/logs/raw-3-0", "auth/deployments/raw-2-0"]
    second = propose(*refs)
    second.finding.probable_root_cause = "Signer rotation changed key to k42"
    report = scripted(
        monkeypatch,
        [propose(*refs), second],
        [assessment(*refs, verdict="investigate"), assessment(*refs, proposal_id="P2")],
    )
    assert report.stop == "completed"
    assert report.reviews[1].proposal_id == "P2"
    assert report.reviews[1].candidates[0].claim == second.finding.probable_root_cause


def test_fabricated_review_reference(monkeypatch):
    report = scripted(monkeypatch, first, [assessment(logs, metric, "fake")])
    assert report.stop == "invalid_evidence"
    assert not report.finding.probable_root_cause


def test_insufficient_evidence(monkeypatch):
    report = scripted(
        monkeypatch, first, [assessment(logs, metric, verdict="inconclusive")]
    )
    assert report.stop == "inconclusive" and not report.finding.probable_root_cause

    assert report.reviews[-1].feedback == "Verify release change"
    assert report.finding.remediation != report.reviews[-1].feedback
    assert "collect additional evidence" in report.finding.remediation


@pytest.mark.parametrize(
    "problem",
    ["contradiction", "alternative", "question", "empty_support", "source_conflict"],
)
def test_inconsistent_acceptance_is_rejected(problem):
    payload = assessment(logs, metric).model_dump()
    if problem == "contradiction":
        payload["primary"]["contradicting"] = [change]
    elif problem == "alternative":
        payload["alternatives"][0]["status"] = "supported"
    elif problem == "question":
        payload["primary"]["questions"] = ["What changed?"]
    elif problem == "empty_support":
        payload["primary"]["supporting"] = []
    else:
        payload["recommended"] = ["logs"]
    with pytest.raises(ValueError, match="conflicting_accept|source_conflict"):
        Verdict.model_validate(payload)


@pytest.mark.parametrize("outcome", ["corrected", "repeated", "limit"])
@pytest.mark.parametrize(
    "problem,code,hint",
    [
        ("abstain", "missing_gap", "primary.questions"),
        ("collision", "duplicate_candidate_id", "unique ID"),
        ("duplicates", "duplicate_candidate_id", "unique ID"),
        ("overlap", "conflicting_citation", "both supporting and contradicting"),
        ("unknown", "unknown_citation", "exact citable references"),
    ],
)
def test_verifier_clarification(monkeypatch, outcome, problem, code, hint):
    import json

    import httpx

    monkeypatch.setenv("PAGERZERO_MODE", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "mock")
    refs = ["auth/logs/raw-3-0", "auth/deployments/raw-2-0"]
    accepted = assessment(*refs).model_dump(mode="json")
    inconsistent = assessment(*refs).model_dump(mode="json")
    alternative = inconsistent["alternatives"][0]
    if problem == "abstain":
        inconsistent.update(
            verdict="inconclusive", feedback="Supported without objections"
        )
    elif problem == "collision":
        alternative["id"] = inconsistent["proposal_id"]
    elif problem == "duplicates":
        inconsistent["alternatives"].append(
            dict(alternative, claim="Other explanation")
        )
    elif problem == "overlap":
        alternative.update(supporting=[refs[0]], contradicting=[refs[0]])
    else:
        alternative["contradicting"] = ["private-unknown-ref"]
    replies = iter(
        [
            propose(*refs).model_dump(mode="json"),
            inconsistent,
            accepted if outcome == "corrected" else inconsistent,
        ]
    )
    requests = []

    async def send(self, request, **kwargs):
        requests.append(json.loads(request.content)["messages"])
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(next(replies)),
                        },
                    }
                ],
                "usage": {
                    "prompt_tokens": 30,
                    "completion_tokens": 20,
                    "total_tokens": 50,
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    result = asyncio.run(
        investigate_submission(alert, llm_limit=2 if outcome == "limit" else 3)
    )
    issue = result.inference_issues[0]
    assert issue.code == code and issue.stage == "verifier"
    assert result.tokens == 50 * len(requests)
    if outcome == "limit":
        assert len(requests) == 2 and result.stop == "limit"
    else:
        assert len(requests) == 3
        assert hint in requests[-1][-1]["content"]
        assert (
            "private-unknown-ref"
            not in requests[-1][-1]["content"] + result.model_dump_json()
        )
        assert requests[-1][1] == requests[1][1]
    if outcome == "corrected":
        assert issue.outcome == "recovered" and result.stop == "completed"
        assert result.reviews[0].candidates[0].status == "supported"
    else:
        assert not result.finding.probable_root_cause and not result.reviews
        if outcome == "repeated":
            assert result.stop == "invalid_response"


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
    assert report.preview_status == "not_requested"
    assert (
        not report.evidence and not report.preview_refs and not report.preview_coverage
    )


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
        if schema["name"] == "verdict":
            fields = schema["schema"]["$defs"]["Support"]["properties"]
            assert "claim" not in fields and "status" not in fields
            assert schema["schema"]["properties"]["proposal_id"]["enum"] == ["P1"]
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
    assert requests == ["decision", "decision", "decision", "verdict"][:expected_calls]
    assert result.llm_calls == expected_calls and result.tokens == 50 * expected_calls
    if reason:
        assert result.stop == "limit" and result.termination_reason == reason
        assert result.finding.probable_root_cause is None
    else:
        assert result.stop == "completed"
        assert result.reviews[0].proposal == result.finding
        assert (
            result.reviews[0].candidates[0].claim == result.finding.probable_root_cause
        )
        assert result.reviews[0].proposal_id == "P1"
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
        review.alternatives[0].status = "supported"
    elif problem == "duplicate_id":
        review.alternatives[0].id = review.proposal_id
    else:
        review.primary.questions = ["What changed?"]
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


def test_same_reference_can_support_one_claim_and_contradict_another():
    obj = assessment(logs, metric).model_dump()
    obj["alternatives"][0]["contradicting"] = [metric]
    Verdict.model_validate(obj, context={"allowed_refs": {logs, metric}})


def test_wrong_or_overlapping_references_fail_validation():
    review = assessment(logs, metric)
    obj = review.model_dump()
    obj["primary"]["contradicting"] = [metric]
    with pytest.raises(ValueError):
        agent.check_review(
            Verdict.model_validate(obj), propose(logs, metric).finding, [], "P1"
        )


def test_trigger_score_requires_correct_citation_and_numbers():
    from benchmark import supported

    finding = propose(logs, metric).finding
    finding.probable_root_cause = "pool reduced from 40 to 4"
    assert not supported("checkout", finding)
    finding.references = ["checkout/deployments/2"]
    assert supported("checkout", finding)
    finding.probable_root_cause = "pool size 40"
    assert not supported("checkout", finding)
