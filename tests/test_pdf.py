"""Validate page extraction and source preservation with in-memory PDFs."""

import base64
import hashlib
import io

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from pagerzero.api import app
from pagerzero.dataset import Submission


def pdf(*texts, password=None):
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for text in texts:
        page = writer.add_blank_page(width=612, height=792)
        if text:
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
            )
            content = DecodedStreamObject()
            content.set_data(f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode())
            page.replace_contents(content)
    if password:
        writer.encrypt(password)
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


def test_local_pdf_preserves_original_and_labels_pages(tmp_path):
    source = tmp_path / "handoff.pdf"
    raw = pdf("Payment errors", "", "Rotation at 10 AM")
    source.write_bytes(raw)
    with Submission(description="Incident").open_index(files=(source,)) as idx:
        file = idx.artifacts.files["A1"]
        assert file.path.read_bytes() == raw
        assert file.sha256 == hashlib.sha256(raw).hexdigest()
        info = idx.first_view()["artifacts"][0]
        assert info["format"] == "pdf" and info["pages"] == 3
        assert "no extractable text" in info["warning"]
        assert "## Page 3\n\nRotation at 10 AM" in info["content"]
        assert file.read()[0][1] == info["content"]
    assert not file.readable.exists()
    assert source.read_bytes() == raw


def test_pdf_api(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGERZERO_MODE", "offline")
    monkeypatch.setenv("PAGERZERO_DB", str(tmp_path / "db"))
    client = TestClient(app)

    def submit(content):
        return client.post(
            "/incidents",
            json={
                "description": "Investigation",
                "artifacts": [
                    {"name": "runbook.pdf", "content": content, "encoding": "base64"}
                ],
            },
        )

    raw = pdf("Check upstream timeouts")
    result = submit(base64.b64encode(raw).decode())
    assert result.status_code == 201
    assert "Check upstream timeouts" in result.json()["evidence"][0]["text"]
    assert result.json()["artifacts"]["A1"]["size"] == len(raw)
    for data in (pdf(""), pdf("Hidden", password="locked"), b"broken"):
        assert submit(base64.b64encode(data).decode()).status_code == 422
    assert submit("invalid-base64!!").status_code == 422
    assert "OCR" in submit(base64.b64encode(pdf("")).decode()).json()["detail"]


def test_no_text_is_an_explicit_error(tmp_path):
    file = tmp_path / "empty.pdf"
    file.write_bytes(pdf(""))
    with pytest.raises(ValueError, match="OCR"):
        Submission(description="Investigation").open_index(files=(file,))
