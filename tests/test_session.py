"""Exercise investigation state with local files and scripted model decisions."""

import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from benchmark import supported
from evaluation.fixtures import samples
from pagerzero import config, planners, verification
from pagerzero.analysis import AnalysisQuery
from pagerzero.dataset import Submission, investigate_submission
from pagerzero.models import (
    Decision,
    Finding,
    Hypothesis,
    Note,
    Report,
    Support,
    Verdict,
)
from pagerzero.session import preview, revise


def finding(refs):
    return Decision(
        hypothesis="Check key rotation",
        query=None,
        finding=Finding(
            probable_root_cause="Key rotation" if refs else None,
            references=refs,
            alternatives=["Vendor failure"],
            remediation="Refresh keys",
        ),
    )


def candidate(refs, status="proposed"):
    return Hypothesis(
        id="key",
        claim="Key rotation",
        status=status,
        supporting=refs,
        contradicting=[],
        questions=[],
    )


@pytest.fixture
def online(monkeypatch):
    monkeypatch.setenv("PAGERZERO_MODE", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")

    async def unexpected(*args, **kwargs):
        pytest.fail("Unexpected inference")

    monkeypatch.setattr(planners, "complete", unexpected)
    monkeypatch.setattr(verification, "complete", unexpected)


@pytest.mark.parametrize("kind", ["auth", "files", "mixed"])
def test_verified_preview_only(online, monkeypatch, kind):
    sub = samples["auth"]
    refs = ["auth/logs/raw-3-0", "auth/deployments/raw-2-0"]
    if kind != "auth":
        sub = Submission(
            description="Failure",
            artifacts=[
                {"name": "incident.txt", "content": "key rejected"},
                {"name": "change.txt", "content": "signer rotated"},
            ],
            telemetry=sub.telemetry if kind == "mixed" else None,
        )
        refs = [
            "incident/artifacts/A1-0",
            "incident/artifacts/A2-0"
            if kind == "files"
            else "incident/deployments/raw-2-0",
        ]
    calls = []

    async def complete(
        client,
        provider,
        budget,
        model,
        prompt,
        context,
        schema,
        *,
        validation_context=None,
    ):
        calls.append(model)
        observed = {r["ref"] for r in context["observations"]}
        assert set(refs) <= observed
        assert context["initial_coverage"]
        if model is Decision:
            assert "anyOf" in schema["properties"]["finding"]
            assert set(refs) <= set(
                schema["$defs"]["Finding"]["properties"]["references"]["items"]["enum"]
            )
            return finding(refs)
        assert "workspace" not in context
        assert context["proposal_id"] == "P1"
        assert schema["properties"]["proposal_id"]["enum"] == ["P1"]
        assert "claim" not in schema["$defs"]["Support"]["properties"]
        return Verdict(
            proposal_id=context["proposal_id"],
            symptom="rejections",
            verdict="accept",
            feedback="confirmed",
            recommended=[],
            primary=Support(supporting=refs, contradicting=[], questions=[]),
            alternatives=[
                candidate([], "rejected").model_copy(
                    update={"id": "alt", "claim": "Vendor failure"}
                ),
            ],
        )

    monkeypatch.setattr(planners, "complete", complete)
    monkeypatch.setattr(verification, "complete", complete)
    report = asyncio.run(investigate_submission(sub))
    assert report.stop == "completed" and not report.calls
    assert calls == [Decision, Verdict]
    assert report.reviews[0].candidates[0].claim == report.finding.probable_root_cause
    assert set(refs) <= set(report.preview_refs)
    if kind == "auth":
        assert supported("auth", report.finding)
        assert not supported(
            "auth", finding([refs[0], "auth/deployments/raw-1-0"]).finding
        )


def test_review_receives_concerns_without_notes_or_investigator_verdict(
    online, monkeypatch
):
    refs = ["auth/logs/raw-3-0", "auth/deployments/raw-2-0"]
    conflict = "auth/metrics/raw-1-0"

    async def complete(
        client,
        provider,
        budget,
        model,
        prompt,
        context,
        schema,
        *,
        validation_context=None,
    ):
        if model is Decision:
            decision = finding(refs)
            decision.notes = [
                Note(name="draft", format="markdown", content="private scratch note")
            ]
            decision.hypothesis_updates = [
                candidate(refs, "supported").model_copy(
                    update={
                        "questions": ["Is the cache stale?"],
                        "contradicting": [conflict],
                    }
                ),
                candidate([]).model_copy(
                    update={"id": "H2", "claim": "Client clock drift"}
                ),
            ]
            return decision
        assert "private scratch note" not in str(context)
        primary, competing = context["investigator_concerns"]
        assert primary["questions"] == ["Is the cache stale?"]
        assert primary["contradicting"] == [conflict]
        assert "status" not in primary
        assert competing["claim"] == "Client clock drift"
        return Verdict(
            proposal_id=context["proposal_id"],
            primary=Support(
                supporting=refs,
                contradicting=[conflict],
                questions=primary["questions"],
            ),
            alternatives=[candidate([])],
            symptom="JWT error",
            verdict="inconclusive",
            feedback="Check clock",
            recommended=[],
        )

    monkeypatch.setattr(planners, "complete", complete)
    monkeypatch.setattr(verification, "complete", complete)
    report = asyncio.run(investigate_submission(samples["auth"]))
    assert report.stop == "inconclusive"
    assert report.reviews[0].candidates[0].questions == ["Is the cache stale?"]


def test_preview_coverage_and_exact_pages(monkeypatch):
    monkeypatch.setattr(config, "PAGE_CHARS", 16)
    records = [
        {"message": "outside", "timestamp": 0},
        {"message": "x" * 500, "timestamp": 1},
    ]
    records.extend({"message": f"item {n}", "timestamp": n} for n in range(2, 20))
    sub = Submission(
        description="incident",
        start_time=1,
        telemetry=[{"source": "logs", "data": records}],
        artifacts=[
            {"name": "a", "content": "é\r\n" * 20},
            {"name": "b", "content": "x" * 10000},
        ],
    )
    with sub.open_index() as idx:
        view, rows, coverage = preview(idx)
        assert coverage["logs"] == {
            "visible_rows": 9,
            "total_rows": 19,
            "complete": False,
        }
        assert coverage["A1"]["complete"] and not coverage["A2"]["complete"]
        assert "logs/2" in view["uncitable_fragments"]
        refs = {r.ref: r.text for r in rows}
        for prefix in ("logs/raw-1-", "logs/raw-2-", "logs/raw-11-", "artifacts/A2-"):
            assert not any(ref.startswith("incident/" + prefix) for ref in refs)
        for tool, term in (("inspect_record", "logs/3"), ("read_artifact", "A1")):
            for item in idx.search(AnalysisQuery(tool=tool, term=term)):
                assert refs[item.ref] == item.text


def test_trimmed_preview_cannot_be_cited(monkeypatch):
    monkeypatch.setattr(config, "DISCOVERY_BYTES", 1)
    with samples["auth"].open_index() as idx:
        _, rows, coverage = preview(idx)
        assert not rows
        assert all(item["visible_rows"] == 0 for item in coverage.values())


@pytest.mark.parametrize("duplicate", [True, False])
def test_no_corroboration_from_copies_or_invented_refs(online, monkeypatch, duplicate):
    sub = Submission(
        description="incident",
        artifacts=[{"name": name, "content": "same"} for name in ("a", "b")],
    )

    async def propose(*args):
        return finding(
            [
                "incident/artifacts/A1-0",
                "incident/artifacts/A2-0" if duplicate else "incident/artifacts/A3-0",
            ]
        )

    monkeypatch.setattr(planners, "complete", propose)
    assert asyncio.run(investigate_submission(sub)).stop == "invalid_evidence"


def test_notes_revisions_history_and_isolation(online, monkeypatch):
    saver = InMemorySaver()
    ref = "auth/logs/raw-3-0"

    async def complete(client, provider, budget, model, prompt, context, schema):
        budget.start_call()
        if not context["previous"]:
            assert not context["workspace"]
            return Decision(
                hypothesis="Inspect record",
                query=AnalysisQuery(tool="inspect_record", term="logs/3"),
                finding=None,
                notes=[Note(name="my timeline", format="json", content='{"t":[1,2]}')],
                hypothesis_updates=[candidate([ref])],
            )
        assert context["workspace"][0]["content"] == '{"t":[1,2]}'
        assert context["investigator_hypotheses"][0]["supporting"] == [ref]
        assert [r["ref"] for r in context["observations"]].count(ref) == 1
        decision = finding([])
        decision.notes = [
            Note(name="my timeline", format="markdown", content="Uncertain")
        ]
        decision.hypothesis_updates = [candidate([ref], "weakened")]
        return decision

    monkeypatch.setattr(planners, "complete", complete)

    async def run():
        return await investigate_submission(samples["auth"], checkpointer=saver)

    async def both():
        return await asyncio.gather(run(), run())

    a, b = asyncio.run(both())
    assert a.id != b.id
    assert a.workspace["my timeline"].content == "Uncertain"
    assert a.investigator_hypotheses["key"].status == "weakened"
    assert Report.model_validate_json(a.model_dump_json()) == a
    history = [
        c.checkpoint["channel_values"]
        for c in saver.list({"configurable": {"thread_id": a.id}})
    ]
    assert history[0]["investigation_id"] == a.id
    assert history[0]["usage"]["calls"] == 2
    assert any(
        s.get("investigator_hypotheses", {}).get("key") == candidate([ref])
        for s in history
    )
    assert "test-only" not in str(history)


def test_workspace_only_modifies_notes_and_claims(monkeypatch):
    d = finding([])
    d.notes = [Note(name="tokens", format="markdown", content="unverified")]
    edits = revise(d, [], {}, {})
    assert set(edits) == {"workspace", "investigator_hypotheses"}
    d.notes[0].content = None
    assert not revise(d, [], edits["workspace"], {})["workspace"]
    d.hypothesis_updates = [candidate(["invented"])]
    with pytest.raises(ValueError, match="evidence"):
        revise(d, [], {}, {})
    with pytest.raises(ValidationError):
        Note(name="test", format="json", content="not JSON")
    d.hypothesis_updates = None
    monkeypatch.setattr(config, "WORKSPACE_BYTES", 20)
    d.notes[0].content = "a" * 30
    with pytest.raises(ValueError, match="Workspace full"):
        revise(d, [], {}, {})
