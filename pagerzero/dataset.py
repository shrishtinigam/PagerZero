"""Build one isolated telemetry index from a public incident payload."""

from pathlib import Path

from pydantic import Field

from .analysis import TelemetryIndex
from .artifacts import Attachment
from .ingestion import Batch, seconds
from .models import Incident


class Submission(Incident):
    """Incident metadata with optional mapped records and unstructured files."""

    telemetry: list[Batch] | None = None

    artifacts: list[Attachment] | None = Field(None, min_length=1)

    def open_index(self, *, files: tuple[Path, ...] = ()) -> TelemetryIndex:
        """Open request-scoped snapshots. Only local callers may pass filesystem paths."""
        if not (self.telemetry or self.artifacts or files):
            raise ValueError("Supply telemetry or artifacts")
        start = seconds(self.start_time) if self.start_time is not None else None
        end = seconds(self.end_time) if self.end_time is not None else None
        if start is not None and end is not None and start >= end:
            raise ValueError("Invalid investigation window")
        split = seconds(self.alert_time) if self.alert_time is not None else None
        return TelemetryIndex(
            self.service,
            split,
            ((b, b.rows()) for b in self.telemetry or ()),
            start=start,
            end=end,
            artifacts=(*(self.artifacts or ()), *files),
        )

    def incident(self) -> Incident:
        return Incident.model_validate(
            self.model_dump(exclude={"telemetry", "artifacts"})
        )


async def investigate_submission(
    payload: Submission, *, files: tuple[Path, ...] = (), **limits
):
    """Run supplied telemetry through the same graph in every environment."""
    from asyncio import to_thread

    from .agent import investigate

    with await to_thread(payload.open_index, files=files) as index:
        return await investigate(payload.incident(), telemetry=index, **limits)
