"""Labels are only imported by evaluation and tests."""

import asyncio

from pagerzero.agent import investigate
from pagerzero.models import Incident

cases = {
    "checkout": ("Checkout requests timing out", ("pool", "connection")),
    "worker": ("Background jobs failing", ("disk", "space", "spool")),
    "auth": ("Users cannot sign in", ("signing key", "jwks", "key rotation")),
    "gateway": ("Upstream connections failing", ("expired", "expiration")),
    "catalog": ("Product page latency spiking", ("eviction", "cache memory")),
    "proxy": ("Upstream requests failing", ("expired", "expiration")),
    "export": ("Exports fail to save", ()),
    "search": ("Intermittent search slowness", ()),
    "unknown": ("Brief alert without user impact", ()),
}


def matches(cause: str | None, labels: tuple[str, ...]) -> bool:
    """Score a diagnosis against the fixture keywords.

    Args:
        cause: Proposed cause, or None for abstention.
        labels: Accepted substrings. An empty tuple requires abstention.

    Returns:
        Whether the cause matches the expected outcome.
    """
    return (
        any(label in (cause or "").lower() for label in labels)
        if labels
        else cause is None
    )


async def evaluate() -> None:
    """Run all fixtures and print per-case outcomes and the total match count."""
    from dotenv import load_dotenv

    load_dotenv(".env")
    hits = 0
    for service, (description, labels) in cases.items():
        report = await investigate(Incident(service=service, description=description))
        cause = report.finding.probable_root_cause
        ok = report.stop in ("completed", "inconclusive") and matches(cause, labels)
        hits += ok
        print(
            report.mode,
            service,
            ok,
            report.stop,
            cause,
            len(report.calls),
            report.tokens,
        )
    print(f"{hits}/{len(cases)} label matches")


if __name__ == "__main__":
    asyncio.run(evaluate())
