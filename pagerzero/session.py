"""Prepare session evidence and apply optional investigator edits."""

import json

from . import config
from .analysis import TelemetryIndex
from .models import Decision, Hypothesis, Note
from .telemetry import Evidence
from .verification import valid_refs


def preview(index: TelemetryIndex) -> tuple[dict, list[Evidence], dict]:
    """Move complete observations out of the final trimmed preview into citable rows."""
    view = index.first_view()
    rows = []
    coverage = {}

    def pages(prefix: str, text: str, digest: str | None = None) -> None:
        for page, start in enumerate(range(0, len(text), config.PAGE_CHARS)):
            rows.append(
                Evidence(
                    ref=f"{index.service}/{prefix}-{page}",
                    text=text[start : start + config.PAGE_CHARS],
                    artifact_sha256=digest,
                )
            )

    fragments = {}
    for source, summary in view.pop("record_samples", {}).items():
        visible = 0
        for side in ("first", "last"):
            for key, record in summary.get(side, {}).items():
                if isinstance(record, str):
                    fragments[key] = record
                    continue
                _, number = key.split("/")
                text = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
                pages(f"{source}/raw-{number}", text)
                visible += 1
        coverage[source] = {
            "total_rows": summary["rows"],
            "visible_rows": visible,
            "complete": visible == summary["rows"],
        }
    if fragments:
        view["uncitable_fragments"] = fragments
    for item in view.get("artifacts", []):
        key = item["id"]
        coverage[key] = {"complete": not item["truncated"]}
        if not item["truncated"]:
            pages(
                f"artifacts/{key}",
                item.pop("content"),
                index.artifacts.files[key].sha256,
            )
    return view, rows, coverage


def revise(
    decision: Decision,
    rows: list[Evidence],
    workspace: dict[str, Note],
    hypotheses: dict[str, Hypothesis],
) -> dict:
    """Apply a turn atomically. Notes and conjectures never become observations."""
    if not decision.notes and not decision.hypothesis_updates:
        return {}
    notes = workspace.copy()
    candidates = hypotheses.copy()
    for note in decision.notes or ():
        if note.content is None:
            notes.pop(note.name, None)
        else:
            notes[note.name] = note
    for item in decision.hypothesis_updates or ():
        if set(item.supporting).intersection(item.contradicting) or not valid_refs(
            item.supporting + item.contradicting, rows, False
        ):
            raise ValueError("Invalid hypothesis evidence")
        candidates[item.id] = item
    contents = [doc.model_dump() for doc in (*notes.values(), *candidates.values())]
    if len(json.dumps(contents, ensure_ascii=False).encode()) > config.WORKSPACE_BYTES:
        raise ValueError("Workspace full. Shorten or remove notes before adding more.")
    return {"workspace": notes, "investigator_hypotheses": candidates}
