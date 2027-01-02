"""Labels are only imported by evaluation and tests."""

import asyncio
import json
from pathlib import Path

from evaluation.fixtures import samples
from pagerzero.dataset import investigate_submission

labels_path = Path(__file__).parent / "evaluation/synthetic/ground_truth.json"
ground_truth = json.loads(labels_path.read_text(encoding="utf8"))
cases = {
    name: (samples[name].description, tuple(label["keywords"]))
    for name, label in ground_truth.items()
}


async def run_case(service: str):
    """Use the same public payload and graph as the HTTP endpoint."""
    payload = samples[service]
    return await investigate_submission(payload)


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
        report = await run_case(service)
        if report.mode == "offline":
            print(service, report.stop, len(report.evidence), "observations")
            continue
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
    if report.mode != "offline":
        print(f"{hits}/{len(cases)} label matches")


if __name__ == "__main__":
    asyncio.run(evaluate())
