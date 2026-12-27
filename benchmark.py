"""Run paired fixture evaluations with machine-readable, credential-free results."""

import argparse
import asyncio
import json
import re
from statistics import mean

from dotenv import load_dotenv

from evaluate import cases, matches
from pagerzero.agent import investigate
from pagerzero.models import Finding, Incident

# Separate evaluation labels from all planner and verifier inputs.
triggers = {
    "checkout": ("pool", "40", "4"),
    "auth": ("rotation", "rotat", "switched", "switch", "k41", "rollover"),
    "worker": ("capture", "debug"),
    "catalog": ("128", "reduc", "decreas", "shrink", "lower"),
}


def supported(service: str, finding: Finding) -> bool:
    """Check a trigger-specific phrase and its source on the change fixtures."""
    text = (finding.probable_root_cause or "").lower()
    if service not in triggers:
        return matches(finding.probable_root_cause, cases[service][1])
    words = triggers[service]
    relevant = (
        all(word in re.findall(r"\w+", text) for word in words)
        if service == "checkout"
        else any(word in text for word in words)
    )
    return relevant and f"{service}/deployments/2" in finding.references


async def run(pause: float) -> None:
    """Score each service once, counting execution errors as misses."""
    results = []
    for service, (description, labels) in cases.items():
        if results:
            await asyncio.sleep(pause)
        report = await investigate(Incident(service=service, description=description))
        finding = report.finding
        valid = report.stop in ("completed", "inconclusive")
        correct = valid and supported(service, finding)
        item = {
            "service": service,
            "mode": report.mode,
            "stop": report.stop,
            "match": valid and matches(finding.probable_root_cause, labels),
            "trigger_match": correct,
            "premature": report.stop == "completed" and not correct,
            "tools": [call.query.source.value for call in report.calls],
            "tokens": report.tokens,
            "latency_ms": round(report.latency_ms),
            "reviews": [v.verdict for v in getattr(report, "reviews", [])],
            "reason": getattr(report, "termination_reason", ""),
            "cause": finding.probable_root_cause,
            "refs": finding.references,
            "llm_calls": getattr(report, "llm_calls", None),
        }
        results.append(item)
        print(json.dumps(item), flush=True)
    print(
        json.dumps(
            dict(
                premature_rate=mean(r["premature"] for r in results),
                trigger_accuracy=mean(r["trigger_match"] for r in results),
                errors=sum(
                    r["stop"] not in ("completed", "inconclusive") for r in results
                ),
                n=len(results),
                **{
                    key: sum(r[key] for r in results)
                    for key in ("match", "trigger_match", "premature")
                },
                mean_tools=mean(len(r["tools"]) for r in results),
                mean_ms=mean(r["latency_ms"] for r in results),
                total_tokens=sum(r["tokens"] for r in results)
                if all(r["tokens"] is not None for r in results)
                else None,
            )
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pause", type=float, default=0)
    args = parser.parse_args()
    load_dotenv(".env")
    asyncio.run(run(args.pause))
