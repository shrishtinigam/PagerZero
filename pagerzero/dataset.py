"""Build one isolated telemetry index from a public incident payload."""

from .analysis import TelemetryIndex
from .ingestion import Batch, seconds
from .models import Incident


class Submission(Incident):
    """Inline telemetry and incident metadata. Raw batches stay out of planner messages."""

    telemetry: list[Batch] | None = None

    def open_index(self) -> TelemetryIndex:
        if not self.telemetry:
            raise ValueError("Supply at least one telemetry batch")
        start = seconds(self.start_time) if self.start_time is not None else None
        end = seconds(self.end_time) if self.end_time is not None else None
        if start is not None and end is not None and start >= end:
            raise ValueError("Invalid investigation window")
        split = seconds(self.alert_time) if self.alert_time is not None else None
        return TelemetryIndex(
            self.service,
            split,
            ((b, b.rows()) for b in self.telemetry),
            start=start,
            end=end,
        )

    def incident(self) -> Incident:
        return Incident.model_validate(self.model_dump(exclude={"telemetry"}))


async def investigate_submission(payload: Submission, **limits):
    """Run supplied telemetry through the same graph in every environment."""
    from asyncio import to_thread

    from .agent import investigate

    with await to_thread(payload.open_index) as index:
        return await investigate(payload.incident(), telemetry=index, **limits)
