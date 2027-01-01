"""Keep incident files intact and build a bounded, reproducible first view."""

import base64
import csv
import hashlib
import json
import os
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfile
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import config
from .pdf import extract_pdf


class Attachment(BaseModel):
    """Inline UTF-8 or base64 content. Names are labels, never paths to open."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(
        min_length=1, max_length=config.FILENAME_CHARS, pattern=r"^[^/\\\x00-\x1f]+$"
    )
    content: str
    encoding: Literal["utf-8", "base64"] = "utf-8"


@dataclass(frozen=True)
class Artifact:
    """An immutable snapshot identified within one investigation."""

    id: str
    name: str
    path: Path
    size: int
    format: str
    details: dict
    sha256: str
    readable: Path

    def read(self, offset: int = 0) -> list[tuple[str, str]]:
        """Read up to a bounded set of text chunks, preserving UTF-8 and newlines."""
        if offset < 0 or offset * config.PAGE_CHARS >= self.readable.stat().st_size:
            return []
        with self.readable.open(encoding="utf-8", newline="") as stream:
            remaining = offset * config.PAGE_CHARS
            while remaining:
                block = stream.read(min(config.READ_BUFFER, remaining))
                if not block:
                    return []
                remaining -= len(block)
            return [
                (f"{self.id}-{i}", chunk)
                for i in range(offset, offset + config.PAGE_SIZE)
                if (chunk := stream.read(config.PAGE_CHARS))
            ]


def _sample(rows, width: int = config.SAMPLE_CHARS) -> dict:
    """Count records while keeping only bounded examples from both ends."""
    head, tail = [], deque(maxlen=config.SAMPLE_ROWS)
    count = 0
    for count, row in enumerate(rows, 1):
        if count <= config.SAMPLE_ROWS:
            head.append(row)
        else:
            tail.append(row)

    def render(row):
        if isinstance(row, list):
            row = json.dumps(row[: config.CSV_SAMPLE_COLUMNS], ensure_ascii=False)
        return row if len(row) <= width else row[: width - 1] + "…"

    return {
        "rows": count,
        "first": list(map(render, head)),
        "last": list(map(render, tail)),
    }


def _text_lines(stream):
    """Read even a single huge line without retaining its full contents."""
    while line := stream.readline(config.READ_BUFFER):
        yield line[: config.SAMPLE_CHARS + 1]
        while line and not line.endswith(("\n", "\r")):
            line = stream.readline(config.READ_BUFFER)


def _inspect(path: Path, fmt: str) -> dict:
    """Inspect representation only. A broken tabular export remains readable."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if fmt == "csv":
            try:
                reader = csv.reader(stream, strict=True)
                header = next(reader, [])
                if not header or len(set(header)) != len(header) or "" in header:
                    raise ValueError

                def records():
                    for row in reader:
                        if len(row) != len(header):
                            raise ValueError
                        yield row

                return {
                    "columns": len(header),
                    "fields": [
                        s[: config.FIELD_PREVIEW]
                        for s in header[: config.SAMPLE_FIELDS]
                    ],
                    **_sample(records()),
                }
            except (csv.Error, ValueError):
                stream.seek(0)
                return {
                    "warning": "Invalid CSV; showing text lines",
                    **_sample(_text_lines(stream)),
                }
        if fmt == "json" and path.stat().st_size <= config.JSON_INSPECTION_BYTES:
            try:
                value = json.load(stream)
                if isinstance(value, dict):
                    return {
                        "keys": [
                            k[: config.FIELD_PREVIEW]
                            for k in list(value)[: config.SAMPLE_FIELDS]
                        ],
                        "key_count": len(value),
                    }
                if isinstance(value, list):
                    return _sample(
                        json.dumps(item, ensure_ascii=False) for item in value
                    )
            except (ValueError, RecursionError):
                stream.seek(0)
                return {
                    "warning": "Invalid JSON; showing text lines",
                    **_sample(_text_lines(stream)),
                }
            stream.seek(0)
        return _sample(_text_lines(stream))


class ArtifactStore:
    """Snapshot only explicitly submitted files into a request-owned directory."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.view_bytes = int(
            os.getenv("PAGERZERO_INVENTORY_BYTES", str(config.INVENTORY_BYTES))
        )
        if self.view_bytes < config.MIN_INVENTORY_BYTES:
            raise ValueError(
                f"Inventory needs at least {config.MIN_INVENTORY_BYTES} bytes"
            )
        self.files: dict[str, Artifact] = {}

    def add(self, source: Attachment | Path) -> Artifact:
        """Preserve the exact bytes under a generated ID, even for duplicate labels."""
        key = f"A{len(self.files) + 1}"
        path = self.directory / key
        if isinstance(source, Path):
            if source.is_symlink() or not source.is_file():
                raise ValueError("Expected a regular file")
            copyfile(source, path)
        else:
            data = (
                base64.b64decode(source.content, validate=True)
                if source.encoding == "base64"
                else source.content.encode()
            )
            path.write_bytes(data)
        fmt = Path(source.name).suffix.lower().lstrip(".")
        readable = path
        with path.open("rb") as stream:
            is_pdf = stream.read(5) == b"%PDF-"
        if fmt == "pdf" or is_pdf:
            fmt = "pdf"
            readable = path.with_suffix(".md")
            details = extract_pdf(path, readable)
            details.update(_inspect(readable, "text"))
        else:
            if fmt not in {"csv", "json", "jsonl", "eml"}:
                fmt = "text"
            details = _inspect(path, fmt)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        item = Artifact(
            key, source.name, path, path.stat().st_size, fmt, details, digest, readable
        )
        self.files[key] = item
        return item

    def inventory(self, preview: bool = True) -> list[dict]:
        """Fit metadata first, then spend any space left on examples."""

        def size(value):
            return len(json.dumps(value, ensure_ascii=False).encode())

        items = []
        remaining = self.view_bytes - 2
        for file in self.files.values():
            item = {
                "id": file.id,
                "name": file.name[: config.FILENAME_PREVIEW],
                "bytes": file.size,
                "format": file.format,
                "truncated": True,
            }
            if file.format == "pdf":
                item["markdown_bytes"] = file.readable.stat().st_size
            for key in ("rows", "columns", "key_count", "warning", "pages"):
                if key in file.details:
                    item[key] = file.details[key]
            cost = size(item) + (2 if items else 0)
            if cost > remaining:
                break
            items.append(item)
            remaining -= cost
        if not preview:
            return items

        for item in sorted(items, key=lambda i: i.get("markdown_bytes", i["bytes"])):
            file = self.files[item["id"]]
            if item.get("markdown_bytes", file.size) <= remaining:
                full = {
                    **item,
                    "content": file.readable.read_bytes().decode(),
                    "truncated": False,
                }
                extra = size(full) - size(item)
                if extra <= remaining:
                    item.update(full)
                    remaining -= extra
        pending = [i for i in items if i["truncated"]]
        for n, item in enumerate(pending):
            details = self.files[item["id"]].details
            share = remaining // (len(pending) - n)
            for count, width, fields in config.PREVIEW_STEPS:
                samples = {
                    k: v[:fields] for k, v in details.items() if k in ("fields", "keys")
                }
                if count and "first" in details:

                    def clip(s, width=width):
                        return s if len(s) <= width else s[: width - 1] + "…"

                    samples.update(
                        first=list(map(clip, details["first"][:count])),
                        last=list(map(clip, details["last"][-count:])),
                    )
                extra = size({**item, **samples}) - size(item)
                if extra <= share:
                    item.update(samples)
                    remaining -= extra
                    break
        return items
