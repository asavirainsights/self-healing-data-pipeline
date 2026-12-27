"""File ingestion: preserve the raw bytes, then parse defensively.

One file is one batch: the unit of lineage, quarantine and rollback. Rows are
parsed line by line so that one damaged line cannot swallow its neighbours.
Records must therefore not contain embedded newlines.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

from .config import Contract
from .models import Batch, CorruptRow, utc_now

_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd]")
SUPPORTED = {".csv": "csv", ".json": "json", ".jsonl": "json"}


class IngestionError(ValueError):
    """The file cannot be accepted at all (wrong extension, too large, missing)."""


def content_id(data: bytes) -> tuple[str, str]:
    """Derive the batch id from content, so a repeated delivery is recognised."""
    digest = hashlib.sha256(data).hexdigest()
    return f"B-{digest[:12]}", digest


def parse_csv(text: str) -> tuple[list[str], list[int], list[list[str]], list[CorruptRow], str | None]:
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return [], [], [], [], "file is empty"
    if _CONTROL.search(lines[0]):
        return [], [], [], [], "header contains undecodable bytes"
    header = [h.strip() for h in next(csv.reader([lines[0].rstrip("\r")]))]
    if len(header) < 2 or any(not h for h in header) or len(set(header)) != len(header):
        return [], [], [], [], "header is malformed"
    width, numbers, rows, corrupt = len(header), [], [], []
    for number, line in enumerate(lines[1:], start=1):
        line = line.rstrip("\r")
        reason = None
        if not line.strip():
            reason = "blank line"
            fields: list[str] = []
        elif _CONTROL.search(line):
            reason = "undecodable or control characters"
            fields = []
        elif '"' in line:
            try:
                fields = next(csv.reader([line], strict=True))
            except (csv.Error, StopIteration):
                reason, fields = "unbalanced quotes", []
        else:
            fields = line.split(",")
        if reason is None and len(fields) != width:
            reason = f"expected {width} fields, found {len(fields)}"
        if reason:
            corrupt.append(CorruptRow(number, line, reason))
        else:
            numbers.append(number)
            rows.append(fields)
    return header, numbers, rows, corrupt, None


def _json_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value)


def parse_json(text: str) -> tuple[list[str], list[int], list[dict[str, Any]], list[CorruptRow], str | None]:
    """Parse a JSON array or JSON Lines document."""
    stripped = text.strip()
    if not stripped:
        return [], [], [], [], "file is empty"
    items: list[tuple[int, Any, str, str | None]] = []
    if stripped.startswith("["):
        try:
            items = [(i, obj, "", None) for i, obj in enumerate(json.loads(stripped), start=1)]
        except json.JSONDecodeError as exc:
            return [], [], [], [], f"JSON array cannot be parsed: {exc.msg}"
    else:
        for number, line in enumerate(stripped.split("\n"), start=1):
            try:
                items.append((number, json.loads(line), line, None))
            except json.JSONDecodeError as exc:
                items.append((number, None, line, f"invalid JSON: {exc.msg}"))
    header: dict[str, None] = {}
    numbers, rows, corrupt = [], [], []
    for number, obj, line, reason in items:
        if reason is None and not isinstance(obj, dict):
            reason = "record is not an object"
        elif reason is None and _CONTROL.search(line):
            reason = "undecodable or control characters"
        if reason:
            corrupt.append(CorruptRow(number, line or json.dumps(obj), reason))
            continue
        header.update(dict.fromkeys(obj))
        numbers.append(number)
        rows.append({k: _json_text(v) for k, v in obj.items()})
    if not rows:
        return [], [], [], corrupt, "no readable records"
    return list(header), numbers, rows, corrupt, None


def read_batch(path: Path, contract: Contract, raw_dir: Path, max_file_mb: float) -> Batch:
    """Copy the file to raw storage and parse it into a text frame."""
    path = Path(path)
    if not path.is_file():
        raise IngestionError(f"file not found: {path}")
    if path.suffix.lower() not in SUPPORTED:
        raise IngestionError(f"unsupported file type: {path.suffix or path.name}")
    if path.stat().st_size > max_file_mb * 1024 * 1024:
        raise IngestionError(f"file exceeds the {max_file_mb} MB limit: {path.name}")
    data = path.read_bytes()
    batch_id, digest = content_id(data)
    raw_path = raw_dir / batch_id / path.name
    if not raw_path.exists():
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(data)

    file_format = SUPPORTED[path.suffix.lower()]
    text = data.decode("utf-8-sig", errors="replace")
    parser = parse_csv if file_format == "csv" else parse_json
    header, numbers, rows, corrupt, unreadable = parser(text)
    frame = pd.DataFrame(rows, columns=header, index=pd.Index(numbers, dtype="int64"), dtype=object)
    frame = frame.where(frame.notna() & ~frame.isin(contract.null_tokens), None)
    return Batch(
        batch_id=batch_id,
        source_name=path.name,
        raw_path=str(raw_path),
        sha256=digest,
        file_format=file_format,
        ingested_at=utc_now(),
        received_records=len(frame) + len(corrupt),
        frame=frame,
        corrupt_rows=corrupt,
        unreadable_reason=unreadable,
    )
