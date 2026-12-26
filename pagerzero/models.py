"""Validate incidents, planner decisions and reports."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .providers import Mode
from .sandbox import Evidence, Query, samples

Text = Annotated[str, Field(min_length=1, max_length=1000, pattern=r"\S")]


class Incident(BaseModel):
    """Describe an alert for one synthetic service."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    service: str
    description: Text

    @field_validator("service")
    @classmethod
    def known_service(cls, value: str) -> str:
        """Validate the sandbox service name.

        Args:
            value: Requested service identifier.

        Returns:
            The identifier of a known fixture.

        Raises:
            ValueError: If the service has no fixture.
        """
        if value not in samples:
            raise ValueError(f"Choose one of {list(samples)}")
        return value


class Finding(BaseModel):
    """Pair a possible cause with citations, alternatives and remediation."""

    model_config = ConfigDict(extra="forbid")
    probable_root_cause: Text | None
    references: list[str]
    alternatives: list[Text] = Field(min_length=1)
    remediation: Text


class Decision(BaseModel):
    """Request one query or conclude the investigation with a finding."""

    model_config = ConfigDict(extra="forbid")
    hypothesis: Text
    query: Query | None
    finding: Finding | None

    @model_validator(mode="after")
    def one_action(self) -> "Decision":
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

    query: Query
    refs: list[str]
    latency_ms: float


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
