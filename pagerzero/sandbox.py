"""Generate and search synthetic incident telemetry."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Source(StrEnum):
    """Identify a read-only sandbox data source."""

    logs = "logs"
    metrics = "metrics"
    deployments = "deployments"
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


# Event, time series, release note, prior incident
samples = {
    "checkout": (
        "SQL acquire timeout after 3000ms",
        "pool_waiters=0,1,48",
        "pool max 40 -> 4",
        "Pool saturation during traffic surge. Raised connection ceiling.",
    ),
    "auth": (
        "JWT rejected: unknown kid=k42",
        "invalid_tokens_pct=0,0,81",
        "signer switched k41 -> k42",
        "Key rotation broke stale validators. Refreshed JWKS.",
    ),
    "worker": (
        "write failed ENOSPC /spool",
        "disk_used_pct=76,94,100",
        "debug payload capture enabled",
        "Spool filled with trace files. Applied retention limits.",
    ),
    "catalog": (
        "GET redis: evicted key; fallback to origin",
        "cache_hit_pct=96,91,3",
        "cache memory 2GB -> 128MB",
        "Evictions overloaded origin. Increased cache capacity.",
    ),
    "gateway": (
        "upstream TLS: certificate expired",
        "handshake_errors_s=0,0,219",
        "logging format updated",
        "Expired proxy cert blocked connections. Renewed certificate.",
    ),
    "proxy": (
        "upstream TLS: certificate expired; peer cert past notAfter",
        "handshake_errors_s=0,1,190",
        "cache memory reduced for static assets",
        "Cache misses caused an earlier slowdown.",
    ),
    "export": (
        "write failed ENOSPC /spool",
        "disk_used_pct=21,20,19",
        "no runtime changes",
        "Disk full on an unrelated host last month.",
    ),
    "search": (
        "one client request cancelled",
        "cpu_pct=22,24,21",
        "version metadata unavailable",
        "No prior investigation available.",
    ),
    "unknown": (
        "health probe passed",
        "cpu_pct=25,26,24",
        "documentation updated",
        "No related outage recorded.",
    ),
}


def generate(service: str) -> dict[Source, tuple[str, ...]]:
    """Build the telemetry snapshot for a synthetic service.

    Args:
        service: Name of a registered fixture.

    Returns:
        Records grouped by source in their original order.

    Raises:
        KeyError: If the fixture does not exist.
    """
    event, metric, change, past = samples[service]
    return {
        Source.logs: ("09:54Z INFO ready", "10:01Z INFO probe ok", f"10:02Z {event}"),
        Source.metrics: (
            "09:50/10:00/10:05Z requests_s=501,510,498",
            f"09:50/10:00/10:05Z {metric}",
        ),
        Source.deployments: ("Yesterday v1.8 baseline", f"09:58Z v1.9 {change}"),
        Source.history: (f"INC-117 last month: {past}",),
    }


def search(service: str, query: Query) -> list[Evidence]:
    """Search a fixture without renumbering filtered results.

    Args:
        service: Name of a registered fixture.
        query: Source and case-insensitive substring to match.

    Returns:
        Matching observations with one-based source references.
    """
    rows = generate(service)[query.source]
    return [
        Evidence(ref=f"{service}/{query.source}/{i}", text=row)
        for i, row in enumerate(rows, 1)
        if query.contains.casefold() in row.casefold()
    ]
