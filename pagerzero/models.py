from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .sandbox import Evidence, Query, samples

Text = Annotated[str, Field(min_length=1, max_length=1000, pattern=r"\S")]


class Incident(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    service: str
    description: Text

    @field_validator("service")
    @classmethod
    def known_service(cls, value: str) -> str:
        if value not in samples:
            raise ValueError(f"Choose one of {list(samples)}")
        return value


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    probable_root_cause: Text | None
    references: list[str]
    alternatives: list[Text] = Field(min_length=1)
    remediation: Text


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hypothesis: Text
    query: Query | None
    finding: Finding | None

    @model_validator(mode="after")
    def one_action(self) -> "Decision":
        if (self.query is None) == (self.finding is None):
            raise ValueError("Choose exactly one action")
        return self


class Call(BaseModel):
    query: Query
    refs: list[str]
    latency_ms: float


class Report(BaseModel):
    id: str
    service: str
    summary: Text
    mode: Literal["offline", "openai"]
    stop: Literal[
        "completed",
        "inconclusive",
        "limit",
        "timeout",
        "invalid_evidence",
        "planner_error",
    ]
    finding: Finding
    evidence: list[Evidence]
    hypotheses: list[str]
    calls: list[Call]
    latency_ms: float
    tokens: int | None
