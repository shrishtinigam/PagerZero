from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Source(StrEnum):
    logs = "logs"
    metrics = "metrics"
    deployments = "deployments"
    history = "history"


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source: Source
    contains: str = Field(max_length=80)


class Evidence(BaseModel):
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
    "unknown": (
        "health probe passed",
        "cpu_pct=25,26,24",
        "documentation updated",
        "No related outage recorded.",
    ),
}


def generate(service: str) -> dict[Source, tuple[str, ...]]:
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
    rows = generate(service)[query.source]
    return [
        Evidence(ref=f"{service}/{query.source}/{i}", text=row)
        for i, row in enumerate(rows, 1)
        if query.contains.casefold() in row.casefold()
    ]
