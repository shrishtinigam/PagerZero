"""Represent searchable incident telemetry."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Source(StrEnum):
    """Identify a read-only data source."""

    logs = "logs"
    metrics = "metrics"
    deployments = "deployments"
    traces = "traces"
    history = "history"


class Query(BaseModel):
    """Select a source and an optional substring filter."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    source: Source
    contains: str = Field(max_length=80)


class Evidence(BaseModel):
    """Associate an observation with its stable source reference."""

    model_config = ConfigDict(frozen=True)
    ref: str
    text: str


class Snapshot(BaseModel):
    """Represent a bounded set of observations with stable source-local row IDs."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    service: str = Field(pattern=r"^[^/\s]+$")
    records: dict[Source, tuple[str, ...]] = Field(min_length=1)

    @property
    def sources(self) -> tuple[Source, ...]:
        """Expose only sources containing observations."""
        return tuple(source for source, rows in self.records.items() if rows)

    def search(self, query: Query) -> list[Evidence]:
        """Filter without renumbering the original records."""
        return [
            Evidence(ref=f"{self.service}/{query.source}/{i}", text=row)
            for i, row in enumerate(self.records.get(query.source, ()), 1)
            if query.contains.casefold() in row.casefold()
        ]
