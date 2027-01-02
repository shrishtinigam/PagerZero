# Incident files

Send UTF-8 text directly to `POST /incidents`. Combine files with mapped [telemetry](telemetry.md#ingestion) when you have field mappings.

```json
{
  "description": "Checkout began returning 401s after 10 AM",
  "artifacts": [
    {"name": "handoff.eml", "content": "From: Ops\n\nCredential update at 09:58 UTC."},
    {"name": "requests.csv", "content": "minute,status\n09:57,200\n10:00,401\n"}
  ]
}
```

For large files, select paths explicitly in local Python. This example inspects the first planner view without making an inference request.

```python
from pathlib import Path
from pagerzero.dataset import Submission

incident = Submission(description="Checkout began returning 401s after 10 AM")
files = (Path("handoff.eml"), Path("requests.csv"))
with incident.open_index(files=files) as index:
    print(index.first_view())
```

To investigate the same files, call `await investigate_submission(incident, files=files)` from `pagerzero.dataset` using the configured provider. HTTP clients can only supply inline contents.

## PDFs

Pass a local PDF path through `files` or use base64 with the existing JSON endpoint.

```python
from base64 import b64encode
from pathlib import Path

pdf = Path("handoff.pdf")
body = {
    "description": "Checkout errors",
    "artifacts": [
        {
            "name": pdf.name,
            "encoding": "base64",
            "content": b64encode(pdf.read_bytes()).decode("ascii"),
        }
    ],
}
```

PagerZero extracts text locally into Markdown with numbered page headings. Previews and reads use that copy. The recorded size and checksum describe the original PDF. Citation offsets count 400-character chunks of extracted text, separate from PDF page numbers.

Extraction may lose layout, images and table structure. Pages without text are marked. Fully scanned, encrypted or unreadable PDFs return HTTP 422. Supply an OCR text export or an unlocked copy. Other binary formats are unsupported.

## IDs and limits

The first submitted artifact is `A1`, the second is `A2`, and so on. Inline attachments come first, followed by the supplied local paths in order. IDs are scoped to an investigation and distinguish files with identical names. They carry no assumptions about service, file type or dataset. A citation like `checkout/artifacts/A2-0` means the first text chunk of the second file. Use the saved name and checksum to match the original file.

Set [token limits](../pagerzero/config.json) and [other defaults](../pagerzero/config.py), then restart the process. The environment can override the inventory budget and Qwen effort. There is no application cap on the number of attachments or original bytes. Available memory, disk, upload infrastructure and parsing resources still matter. The tool and time budgets limit how much the investigator can actually examine. The investigation timeout starts after ingestion.

## What the investigator sees

- The first request includes incident metadata, available tools, file IDs, names, sizes and a bounded preview. Mapped previews and field names use the same time window. Unmapped files are supplied whole to the data layer and have no implicit time filter.
- The file inventory defaults to 6,000 serialized UTF-8 bytes. Set `PAGERZERO_INVENTORY_BYTES` to tune it (minimum 512). The planner also receives the total file count. Use `list_artifacts` with a zero-based offset to see five more entries. File counts are independent of the preview budget. Increasing it consumes more of the shared inference allowance. Small files fit in full when space permits. Larger CSVs show dimensions, selected headers and up to five samples at each end, subject to space. Counts exclude the header. Malformed tables fall back to text with a warning.
- JSON up to 1 MB gets top-level key or array inspection. Other UTF-8 inputs, including JSONL and raw email, are inspected as text lines. Raw email has no MIME decoding.
- Later requests retain compact file metadata and collected evidence. Fully previewed text has citable page IDs such as `incident/artifacts/A1-0`. For partial files, use `read_artifact` with `term="A1"` and a zero-based `offset` in 400-character pages. Each read returns up to five pages. Two pages from one file count as one source. A single file alone cannot satisfy the default two-source requirement. Byte-identical copies keep separate IDs but count as one source.
- Files are copied into a private temporary directory per investigation. Closing the index removes the snapshots. SQLite reports retain filenames, byte counts, SHA-256 checksums and evidence, which can include complete small files. Keep the originals for replay.
- Only submit content appropriate for the configured provider and report storage. Local file selection is explicit. Exclude credentials, evaluation labels and private answer files.
