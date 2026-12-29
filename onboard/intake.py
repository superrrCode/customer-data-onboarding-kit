"""Find files in a customer drop folder and read them into plain Python rows.

The drop folder stands in for a cloud bucket prefix (s3://customer-x/incoming/).
Reading is deliberately strict about bytes but forgiving about layout: we keep
the line number of every row so the customer can find it in their own file.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .contract import Contract

FORMATS = {
    ".csv": "csv", ".tsv": "csv",
    ".json": "json",
    ".jsonl": "jsonl", ".ndjson": "jsonl",
    ".parquet": "parquet",
}
DELIMITERS = [",", ";", "|", "\t"]
JSON_LIST_KEYS = ("data", "records", "items", "results")


class FileReadError(Exception):
    """The whole file can't be read (as opposed to one bad row)."""


@dataclass
class DiscoveredFile:
    path: Path
    origin: str            # "drop" or "api"
    fmt: str | None
    dataset: str | None
    size: int
    sha256: str
    note: str = ""

    @property
    def name(self) -> str:
        return self.path.name


@dataclass
class RawTable:
    headers: list[str]
    rows: list[dict[str, Any]]
    row_numbers: list[int]
    parse_errors: list[tuple[int, str]] = field(default_factory=list)
    encoding: str | None = None
    delimiter: str | None = None
    row_label: str = "line"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def discover(roots: list[tuple[Path, str]], contracts: list[Contract]) -> tuple[list[DiscoveredFile], list[DiscoveredFile]]:
    """Return (matched, unmatched). Hidden files are ignored entirely."""
    matched: list[DiscoveredFile] = []
    unmatched: list[DiscoveredFile] = []
    for root, origin in roots:
        root = Path(root)
        if not root.exists():
            continue
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            if any(part.startswith(".") for part in path.relative_to(root).parts):
                continue
            fmt = FORMATS.get(path.suffix.lower())
            hits = [c.dataset for c in contracts if c.matches(path.name)]
            item = DiscoveredFile(path, origin, fmt, None, path.stat().st_size, sha256_file(path))
            if fmt is None:
                item.note = f"unsupported file type '{path.suffix or '(none)'}'"
                unmatched.append(item)
            elif not hits:
                item.note = "file name doesn't match any dataset in the contracts"
                unmatched.append(item)
            elif len(hits) > 1:
                item.note = f"file name matches more than one dataset: {hits}"
                unmatched.append(item)
            else:
                item.dataset = hits[0]
                matched.append(item)
    return matched, unmatched


def decode_bytes(data: bytes) -> tuple[str, str]:
    """UTF-8 first (with or without BOM). If that fails, the file is almost
    certainly a Windows/Excel export, so fall back to cp1252, then latin-1
    (which can decode any byte sequence)."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            return text, ("utf-8" if encoding == "utf-8-sig" else encoding)
        except UnicodeDecodeError:
            continue
    raise FileReadError("could not decode file")  # pragma: no cover - latin-1 never fails


def detect_delimiter(text: str) -> str:
    """Pick the delimiter that appears most often in the header line.
    Simpler and more predictable than csv.Sniffer on messy exports."""
    first = next((line for line in text.splitlines() if line.strip()), "")
    counts = {d: first.count(d) for d in DELIMITERS}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else ","


def _dedupe_headers(headers: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for h in headers:
        h = str(h)
        if h in seen:
            seen[h] += 1
            out.append(f"{h}__{seen[h]}")
        else:
            seen[h] = 1
            out.append(h)
    return out


def read_csv(path: Path) -> RawTable:
    text, encoding = decode_bytes(Path(path).read_bytes())
    if not text.strip():
        raise FileReadError("file is empty")
    delimiter = detect_delimiter(text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        headers = _dedupe_headers(next(reader))
    except csv.Error as exc:
        raise FileReadError(f"could not read header: {exc}") from exc
    table = RawTable(headers, [], [], encoding=encoding, delimiter=delimiter, row_label="line")
    while True:
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            table.parse_errors.append((reader.line_num, f"CSV error: {exc}"))
            continue
        if not any(cell.strip() for cell in row):
            continue
        if len(row) != len(headers):
            table.parse_errors.append((reader.line_num, f"expected {len(headers)} columns, found {len(row)}"))
            continue
        table.rows.append(dict(zip(headers, row)))
        table.row_numbers.append(reader.line_num)
    return table


def _headers_from(records: list[dict[str, Any]]) -> list[str]:
    headers: dict[str, None] = {}
    for r in records:
        for k in r:
            headers.setdefault(str(k), None)
    return list(headers)


def read_jsonl(path: Path) -> RawTable:
    text, encoding = decode_bytes(Path(path).read_bytes())
    rows, numbers, errors = [], [], []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append((number, f"invalid JSON: {exc.msg} at column {exc.colno}"))
            continue
        if not isinstance(obj, dict):
            errors.append((number, "expected a JSON object on this line"))
            continue
        rows.append(obj)
        numbers.append(number)
    return RawTable(_headers_from(rows), rows, numbers, errors, encoding=encoding, row_label="line")


def read_json(path: Path) -> RawTable:
    text, encoding = decode_bytes(Path(path).read_bytes())
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FileReadError(f"invalid JSON: {exc.msg} at line {exc.lineno}") from exc
    if isinstance(data, dict):
        for key in JSON_LIST_KEYS:
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            raise FileReadError(f"expected a list of records (or an object with one of {JSON_LIST_KEYS})")
    if not isinstance(data, list):
        raise FileReadError("expected a list of records")
    rows, numbers, errors = [], [], []
    for number, obj in enumerate(data, start=1):
        if isinstance(obj, dict):
            rows.append(obj)
            numbers.append(number)
        else:
            errors.append((number, "record is not a JSON object"))
    return RawTable(_headers_from(rows), rows, numbers, errors, encoding=encoding, row_label="record")


def read_parquet(path: Path) -> RawTable:
    import pyarrow.parquet as pq

    try:
        table = pq.read_table(path)
    except Exception as exc:  # pyarrow raises several types for corrupt files
        raise FileReadError(f"could not read Parquet: {exc}") from exc
    rows = table.to_pylist()
    return RawTable(list(table.schema.names), rows, list(range(1, len(rows) + 1)), row_label="record")


READERS = {"csv": read_csv, "jsonl": read_jsonl, "json": read_json, "parquet": read_parquet}


def read_file(item: DiscoveredFile) -> RawTable:
    if item.fmt not in READERS:
        raise FileReadError(f"no reader for format {item.fmt}")
    return READERS[item.fmt](item.path)
