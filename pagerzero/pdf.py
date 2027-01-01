"""Extract searchable PDF text locally, keeping page boundaries visible."""

from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError


class DocumentError(ValueError):
    """A safe, actionable input error for the API."""


def extract_pdf(original: Path, markdown: Path) -> dict:
    """Write a page-labelled Markdown derivative without modifying the PDF."""
    missing = 0
    try:
        with (
            original.open("rb") as stream,
            markdown.open("w", encoding="utf-8", newline="\n") as output,
        ):
            reader = PdfReader(stream)
            if reader.is_encrypted:
                raise DocumentError("Encrypted PDFs need an unlocked copy")
            pages = len(reader.pages)
            for number, page in enumerate(reader.pages, 1):
                body = (page.extract_text() or "").strip()
                if not body:
                    missing += 1
                    body = "[No extractable text on this page]"
                output.write(f"## Page {number}\n\n{body}\n\n")
    except DocumentError:
        raise
    except (
        PyPdfError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        OverflowError,
        RecursionError,
    ) as exc:
        raise DocumentError("Cannot read this PDF") from exc
    if missing == pages:
        raise DocumentError("PDF has no extractable text. Supply an OCR text export.")
    details = {"pages": pages}
    if missing:
        details["warning"] = f"{missing} page(s) had no extractable text"
    return details
