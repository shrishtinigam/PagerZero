import os
import sqlite3
from contextlib import closing
from uuid import UUID

from fastapi import FastAPI, HTTPException
from starlette.concurrency import run_in_threadpool

from .agent import investigate
from .models import Incident, Report

app = FastAPI(title="PagerZero")


def database(report_id: str, report: Report | None = None) -> Report:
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
async def create(incident: Incident) -> Report:
    report = await investigate(incident)
    return await run_in_threadpool(database, report.id, report)


@app.get("/incidents/{report_id}")
def retrieve(report_id: UUID) -> Report:
    return database(str(report_id))
