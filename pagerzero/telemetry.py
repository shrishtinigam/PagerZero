"""Represent searchable incident telemetry."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from . import config


class Source(StrEnum):
    """Identify a read-only data source."""

    artifacts = "artifacts"
    logs = "logs"
    metrics = "metrics"
    deployments = "deployments"
    traces = "traces"
    history = "history"


class Query(BaseModel):
    """Select a source and an optional substring filter."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    source: Source
    contains: str = Field(max_length=config.LEGACY_FILTER_CHARS)


class Evidence(BaseModel):
    """Associate an observation with its stable source reference."""

    model_config = ConfigDict(frozen=True)
    ref: str
    text: str
    artifact_sha256: str | None = Field(default=None, exclude=True, repr=False)


class Preview(BaseModel):
    """Display file samples for inspection only."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    service: str = Field(pattern=r"^[^/\s]+$")
    records: dict[Source, tuple[str, ...]] = Field(min_length=1)
