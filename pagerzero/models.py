"""Validate incidents, planner decisions and reports."""

import json
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator
from pydantic_core import PydanticCustomError

from . import config
from .analysis import AnalysisQuery
from .providers import Mode
from .telemetry import Evidence, Query, Source

Text = Annotated[str, Field(min_length=1, max_length=config.TEXT_CHARS, pattern=r"\S")]


class Incident(BaseModel):
    """Describe an alert for a service."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    service: str = Field(default="incident", pattern=r"^[^/\s]+$")
    description: Text
    alert_time: float | str | None = None
    suspected_services: list[str] = Field(default_factory=list)
    symptoms: list[str] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    start_time: float | str | None = None
    end_time: float | str | None = None


class Finding(BaseModel):
    """Pair a possible cause with citations, alternatives and remediation."""

    model_config = ConfigDict(extra="forbid")
    probable_root_cause: Text | None
    references: list[str]
    alternatives: list[Text] = Field(min_length=1)
    remediation: Text


class Note(BaseModel):
    """One named investigator document. JSON is encoded as text for strict SDK schemas."""

    model_config = ConfigDict(extra="forbid")
    name: Text
    format: Literal["markdown", "json"]
    content: str | None

    @model_validator(mode="after")
    def validate_content(self) -> Self:
        if self.format == "json" and self.content is not None:
            json.dumps(json.loads(self.content), allow_nan=False)
        return self


class Decision(BaseModel):
    """Request one query or conclude the investigation with a finding."""

    model_config = ConfigDict(extra="forbid")
    hypothesis: Text
    query: AnalysisQuery | None
    finding: Finding | None
    notes: list[Note] | None = None
    hypothesis_updates: list["Hypothesis"] | None = None

    @model_validator(mode="after")
    def one_action(self) -> Self:
        """Enforce a single action per planner turn.

        Returns:
            The validated decision.

        Raises:
            ValueError: If both actions or neither action are present.
        """
        if (self.query is None) == (self.finding is None):
            raise ValueError("Choose exactly one action")
        return self


class Call(BaseModel):
    """Record a query, the references it returned and its runtime."""

    query: Query | AnalysisQuery
    refs: list[str]
    latency_ms: float
    rationale: str = ""


class Support(BaseModel):
    """Assess evidence without giving the reviewer an editable primary claim."""

    model_config = ConfigDict(extra="forbid")
    supporting: list[str]
    contradicting: list[str]
    questions: list[Text]


class Hypothesis(Support):
    """One version of a candidate explanation, identified across reviews by ID."""

    status: Literal["proposed", "supported", "weakened", "rejected"]
    id: Text
    claim: Text


def _check_candidates(
    primary_id: str, primary: Support, alternatives: list[Hypothesis]
) -> None:
    ids = [primary_id, *(h.id for h in alternatives)]
    if len(set(ids)) != len(ids):
        raise PydanticCustomError("duplicate_candidate_id", "Duplicate hypothesis IDs")
    for candidate in (primary, *alternatives):
        if set(candidate.supporting).intersection(candidate.contradicting):
            raise PydanticCustomError(
                "conflicting_citation", "A reference has both polarities for one claim"
            )


class Verdict(BaseModel):
    """Provider response about a single application-issued proposal ID."""

    model_config = ConfigDict(extra="forbid")
    proposal_id: Text
    primary: Support
    alternatives: list[Hypothesis] = Field(
        min_length=config.MIN_HYPOTHESES - 1, max_length=config.MAX_HYPOTHESES - 1
    )
    symptom: Text
    verdict: Literal["accept", "investigate", "inconclusive"]
    feedback: Text
    recommended: list[Source]

    @model_validator(mode="after")
    def consistent_decision(self, info: ValidationInfo) -> Self:
        """Require the evidence assessment to explain the requested transition."""
        _check_candidates(self.proposal_id, self.primary, self.alternatives)
        allowed = (info.context or {}).get("allowed_refs")
        if allowed is not None and any(
            ref not in allowed
            for candidate in (self.primary, *self.alternatives)
            for ref in (*candidate.supporting, *candidate.contradicting)
        ):
            raise PydanticCustomError(
                "unknown_citation", "Reference outside the supplied evidence"
            )
        if self.verdict == "accept":
            if (
                not self.primary.supporting
                or self.primary.questions
                or self.primary.contradicting
                or any(h.status == "supported" for h in self.alternatives)
            ):
                raise PydanticCustomError("conflicting_accept", "Unresolved acceptance")
        elif not self.primary.questions:
            raise PydanticCustomError("missing_gap", "Specify the unresolved question")
        if bool(self.recommended) != (self.verdict == "investigate"):
            raise PydanticCustomError(
                "source_conflict", "Inconsistent follow-up sources"
            )
        return self


class Review(BaseModel):
    """The first candidate evaluates the proposed diagnosis. Others compete with it."""

    model_config = ConfigDict(extra="forbid")
    symptom: Text
    candidates: list[Hypothesis] = Field(
        min_length=config.MIN_HYPOTHESES, max_length=config.MAX_HYPOTHESES
    )
    verdict: Literal["accept", "investigate", "inconclusive"]
    feedback: Text
    recommended: list[Source]

    @model_validator(mode="after")
    def distinct_candidates(self) -> "Review":
        """Require unique candidate IDs and unambiguous evidence polarity."""
        primary, *alternatives = self.candidates
        _check_candidates(primary.id, primary, alternatives)
        return self


class Assessment(Review):
    """Bind the evaluator response to the actual proposal and tool count."""

    proposal: Finding
    after_calls: int
    proposal_id: str | None = None


class ArtifactOrigin(BaseModel):
    """Resolve a page citation against the original file after cleanup."""

    name: str
    size: int
    sha256: str


class InferenceIssue(BaseModel):
    """Safe metadata for a failed inference attempt, without prompt or output text."""

    stage: Literal["planner", "verifier"]
    call: int
    attempt: int
    code: str
    fields: list[str]
    outcome: Literal["failed", "retried", "recovered"] = "failed"


class Report(BaseModel):
    """Capture the incident, final finding, stop reason and execution trace."""

    id: str
    service: str
    summary: Text
    mode: Mode
    stop: Literal[
        "completed",
        "inconclusive",
        "limit",
        "timeout",
        "invalid_evidence",
        "planner_error",
        "missing_credentials",
        "authentication_error",
        "rate_limited",
        "invalid_response",
    ]
    finding: Finding
    evidence: list[Evidence]
    hypotheses: list[str]
    calls: list[Call]
    latency_ms: float
    tokens: int | None
    reviews: list[Assessment] = Field(default_factory=list)
    llm_calls: int = 0
    inference_issues: list[InferenceIssue] = Field(default_factory=list)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    truncated_completions: int = 0
    termination_reason: str = ""
    artifacts: dict[str, ArtifactOrigin] = Field(default_factory=dict)
    preview_status: (
        Literal["not_requested", "unconfirmed", "invalid_response", "registered"] | None
    ) = None
    preview_refs: list[str] = Field(default_factory=list)
    preview_coverage: dict[str, dict] = Field(default_factory=dict)
    workspace: dict[str, Note] = Field(default_factory=dict)
    investigator_hypotheses: dict[str, Hypothesis] = Field(default_factory=dict)
