"""Expose incident creation and retrieval through FastAPI."""

import csv
import os
import sqlite3
from contextlib import closing
from uuid import UUID

from fastapi import FastAPI, HTTPException
from starlette.concurrency import run_in_threadpool

from .dataset import Submission, investigate_submission
from .models import Report
from .pdf import DocumentError
from .sandbox import samples

app = FastAPI(title="PagerZero")


def database(report_id: str, report: Report | None = None) -> Report:
    """Insert a report or load a previously saved investigation.

    Args:
        report_id: SQLite key for the investigation.
        report: Completed report to insert. Omit to retrieve it.

    Returns:
        The inserted or retrieved report.

    Raises:
        HTTPException: If the requested report does not exist.
    """
    with closing(sqlite3.connect(os.getenv("PAGERZERO_DB", "pagerzero.sqlite3"))) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY, body TEXT NOT NULL)"
        )
        if report:
            with db:
                db.execute(
                    "INSERT INTO reports VALUES (?,?)",
                    (report_id, report.model_dump_json()),
                )
            return report
        row = db.execute("SELECT body FROM reports WHERE id=?", (report_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Investigation not found")
        return Report.model_validate_json(row[0])


@app.post("/incidents", status_code=201)
async def create(incident: Submission) -> Report:
    """Investigate inline files or telemetry or select a bundled demo by service."""
    if incident.telemetry is None and incident.artifacts is None:
        demo = samples.get(incident.service)
        if demo is None:
            raise HTTPException(422, "Provide telemetry for this service")
        incident = incident.model_copy(
            update={
                "telemetry": demo.telemetry,
                "alert_time": demo.alert_time
                if incident.alert_time is None
                else incident.alert_time,
            }
        )
    try:
        report = await investigate_submission(incident)
    except DocumentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, csv.Error) as exc:
        raise HTTPException(
            422, "Invalid telemetry or artifact. Check mappings, values and time range."
        ) from exc
    return await run_in_threadpool(database, report.id, report)


@app.get("/incidents/{report_id}")
def retrieve(report_id: UUID) -> Report:
    """Look up an investigation without running the planner again.

    Args:
        report_id: UUID returned by the incident creation endpoint.

    Returns:
        The stored report and trace.

    Raises:
        HTTPException: If no report matches the UUID.
    """
    return database(str(report_id))
