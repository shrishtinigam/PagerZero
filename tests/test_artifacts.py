"""Exercise file ingestion without a live provider or private benchmark data."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from pagerzero import planners
from pagerzero.analysis import AnalysisQuery
from pagerzero.api import app
from pagerzero.artifacts import Attachment
from pagerzero.config import INVENTORY_BYTES
from pagerzero.dataset import Submission, investigate_submission
from pagerzero.models import Decision, Finding
from pagerzero.verification import valid_refs


def request(*items):
    return Submission(
        description="Customer reports timeouts",
        artifacts=[Attachment(name=name, content=body) for name, body in items],
    )


def read(key, offset=0):
    return AnalysisQuery(tool="read_artifact", term=key, offset=offset)


def test_local_snapshot_isolation_and_unicode_paging(tmp_path):
    body = "first\r\n" + "\u03bb\U0001f680" * 1900 + "\nlast"
    path = tmp_path / "discussion.eml"
    path.write_bytes(body.encode())
    with Submission(description="Outage").open_index(files=(path,)) as index:
        path.write_text("overwritten")
        snapshot = index.artifacts.files["A1"].path
        assert snapshot.read_bytes() == body.encode()
        results = index.search(read("A1")) + index.search(read("A1", 5))
        assert "".join(row.text for row in results) == body
        assert not valid_refs([r.ref for r in results], results, True)
        assert not index.search(read("A2"))
        assert not index.search(read("A1", 99999))
        assert str(tmp_path) not in json.dumps(index.first_view())
    assert not snapshot.exists()
    assert path.read_text() == "overwritten"


def test_duplicate_files_cannot_corroborate_across_pages(tmp_path):
    body = "x" * 450 + "failure"
    copy = tmp_path / "renamed.txt"
    copy.write_bytes(body.encode())
    with request(("one.txt", body), ("two.txt", body + "!")).open_index(
        files=(copy,)
    ) as idx:
        rows = [
            idx.search(read(key))[page]
            for key, page in (("A1", 0), ("A2", 0), ("A3", 1))
        ]
        original, distinct, duplicate = [r.ref for r in rows]
        assert valid_refs([original, duplicate], rows, False)
        assert not valid_refs([original, duplicate], rows, True)
        assert valid_refs([original, distinct], rows, True)
        assert set(rows[0].model_dump()) == {"ref", "text"}


def test_inventory_full_and_bounded():
    csv = 'id,label\n1,"line\nbreak"\n' + "".join(
        f"{n},event\n" for n in range(2, 3001)
    )
    note = '{"team":{"owner":"someone"}}'
    sub = request(
        ("export.csv", csv), ("thread.json", note), ("raw.xyz", "  From: user  \n")
    )
    with sub.open_index() as idx:
        items = idx.first_view()["artifacts"]
        assert len(json.dumps(items, ensure_ascii=False).encode()) <= INVENTORY_BYTES
        large, small, text = items
        assert large["fields"] == ["id", "label"] and large["rows"] == 3000
        assert "line" in large["first"][0] and "3000" in large["last"][-1]
        assert large["truncated"] and "content" not in large
        assert small["content"] == note and not small["truncated"]
        assert text["content"] == "  From: user  \n"
        assert note not in sub.incident().model_dump_json()


def test_malformed_table_keeps_original_and_duplicate_names():
    with request(("a.csv", "a,b\n1\n"), ("a.csv", "other")).open_index() as idx:
        a, b = idx.first_view()["artifacts"]
        assert "warning" in a and a["content"] == "a,b\n1\n"
        assert a["id"] != b["id"]
        rows = idx.search(read("A1")) + idx.search(read("A2"))
        assert valid_refs([r.ref for r in rows], rows, True)


def test_mixed_payload_filters_mapped_rows():
    sub = Submission(
        description="Incident",
        start_time=5,
        telemetry=[
            {
                "source": "logs",
                "data": [
                    {"message": "excluded", "timestamp": 1},
                    {"message": "included", "timestamp": 6},
                ],
            }
        ],
        artifacts=[{"name": "update.txt", "content": "External note"}],
    )
    with sub.open_index() as idx:
        view = json.dumps(idx.first_view())
        assert "excluded" not in view and "included" in view and "External note" in view


def test_api_uses_only_supplied_files_and_cannot_open_server_paths(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("PAGERZERO_MODE", "offline")
    monkeypatch.setenv("PAGERZERO_DB", str(tmp_path / "test.db"))
    client = TestClient(app)
    payload = {
        "service": "auth",
        "description": "Incident",
        "artifacts": [{"name": "email.eml", "content": "new note"}],
    }
    resp = client.post("/incidents", json=payload)
    assert resp.status_code == 201
    report = resp.json()
    assert report["artifacts"]["A1"]["name"] == "email.eml"
    assert len(report["artifacts"]["A1"]["sha256"]) == 64
    assert report["evidence"] == [{"ref": "auth/artifacts/A1-0", "text": "new note"}]
    assert client.get("/incidents/" + report["id"]).json() == report
    for item in [
        {"name": "../secret", "content": "x"},
        {"path": "secret"},
        {"name": "s", "content": "x", "path": "secret"},
    ]:
        assert (
            client.post("/incidents", json={**payload, "artifacts": [item]}).status_code
            == 422
        )


def test_first_planner_request_and_followup(monkeypatch):
    monkeypatch.setenv("PAGERZERO_MODE", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "fake")
    seen = []

    async def fake(client, provider, budget, model, prompt, context, schema):
        seen.append(context)
        assert model is Decision
        assert "read_artifact" in prompt
        variant = schema["properties"]["query"]["anyOf"][0]["properties"]
        assert variant["term"]["enum"] == ["A1", "A2"]
        if len(seen) == 1:
            return Decision(
                hypothesis="Inspect the file", query=read("A2"), finding=None
            )
        return Decision(
            hypothesis="Missing corroboration",
            query=None,
            finding=Finding(
                probable_root_cause=None,
                references=[],
                alternatives=["Unknown"],
                remediation="Check changes",
            ),
        )

    monkeypatch.setattr(planners, "complete", fake)
    sub = request(("conversation.txt", "hello"), ("log.csv", "x,y\n" + "1,2\n" * 5000))
    result = asyncio.run(investigate_submission(sub))
    assert result.stop == "inconclusive"
    first, second = seen
    assert first["observations"] == [
        {"ref": "incident/artifacts/A1-0", "text": "hello"}
    ]
    assert "content" not in first["artifacts"][0]
    assert first["artifacts"][1]["rows"] == 5000
    assert second["observations"][1]["ref"] == "incident/artifacts/A2-0"
    assert len(second["artifacts"]) == 2 and json.dumps(second).count("hello") == 1


def test_invalid_files(tmp_path):
    p = tmp_path / "bad"
    p.write_bytes(b"\xff")
    with pytest.raises(ValueError):
        Submission(description="incident").open_index(files=(p,))


def test_many_files_and_long_lines_are_bounded(monkeypatch):
    monkeypatch.setenv("PAGERZERO_INVENTORY_BYTES", "1000")
    with request(*[("a" * 120 + ".txt", "z" * 170000)] * 30).open_index() as idx:
        items = idx.first_view()["artifacts"]
        assert 0 < len(items) < 30 and items[0]["rows"] == 1
        assert idx.first_view()["artifact_count"] == 30
        listing = idx.search(AnalysisQuery(tool="list_artifacts", offset=25))
        assert listing[-1].text.startswith("A30 ")
        assert not valid_refs([listing[0].ref], listing, False)
        assert len(json.dumps(items, ensure_ascii=False).encode()) <= 1000
        assert idx.search(read("A30", 424))[0].text == "z" * 400
