"""Row-by-row validation against a contract.

Each incoming row ends up in exactly one of three places:
  * good rows      -> loaded
  * quarantine     -> set aside with one or more reason codes
  * exact duplicate of an earlier row in the same file -> dropped and counted
so rows_read == good + quarantined + exact_duplicates, always.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .contract import Contract
from .normalize import CoercionError, clean, coerce, hash_pii, protect

# Reason codes. The first text is for the internal log, the second is what we
# tell the customer and how they can fix it.
REASONS: dict[str, tuple[str, str]] = {
    "MISSING_COLUMN": ("required column missing from the file",
                       "The file doesn't have this column at all. Please add it (or tell us its name in your export)."),
    "MISSING_REQUIRED": ("required value is empty",
                         "A field we need is blank. Please fill it in and resend those rows."),
    "BAD_TYPE": ("value has the wrong type",
                 "A value isn't the kind we expected, for example text in a number field."),
    "BAD_DATE": ("date or time could not be read",
                 "A date doesn't exist or is in a format we didn't agree on."),
    "NOT_ALLOWED": ("value not in the allowed list",
                    "A value isn't one of the agreed options (the allowed list is in the details)."),
    "OUT_OF_RANGE": ("number outside the allowed range",
                     "A number is outside the agreed range, for example a negative amount."),
    "BAD_FORMAT": ("value does not match the expected pattern",
                   "A value doesn't look right, for example an email address without an @."),
    "DUPLICATE_KEY": ("same key as an earlier row, different values",
                      "Two rows share the same ID but disagree. We kept the first one; please tell us which is right."),
    "BAD_RECORD": ("line could not be parsed",
                   "The line itself is broken (bad JSON or the wrong number of columns), so we couldn't read it."),
}


@dataclass
class QuarantinedRow:
    row_number: int
    reason_codes: list[str]
    details: list[str]
    key: dict[str, Any]
    record: dict[str, Any]  # raw values, with PII columns redacted
    detail_codes: list[str] = field(default_factory=list)  # reason code for each entry in details


@dataclass
class ValidationResult:
    rows_read: int
    good_rows: list[dict[str, Any]] = field(default_factory=list)
    good_row_numbers: list[int] = field(default_factory=list)
    quarantined: list[QuarantinedRow] = field(default_factory=list)
    exact_duplicates: int = 0
    reason_counts: Counter = field(default_factory=Counter)

    @property
    def balanced(self) -> bool:
        return self.rows_read == len(self.good_rows) + len(self.quarantined) + self.exact_duplicates


def _show(value: Any, is_pii: bool) -> str:
    if is_pii:
        return "(value hidden: personal data)"
    text = repr(value) if not isinstance(value, str) else f"'{value}'"
    return text if len(text) <= 60 else text[:57] + "...'"


def _redact(record: dict[str, Any], contract: Contract, salt: bytes) -> dict[str, Any]:
    """Raw values for the quarantine file. PII is replaced by a short hash
    prefix so we can still match rows internally without seeing the value.
    Columns not in the contract are dropped: we don't know what they hold."""
    out: dict[str, Any] = {}
    for col in contract.columns.values():
        raw = record.get(col.name)
        if col.pii and clean(raw) is not None:
            out[col.name] = f"[redacted sha256:{hash_pii(str(raw), salt)[:12]}]"
        elif isinstance(raw, (dict, list)):
            out[col.name] = str(raw)
        else:
            out[col.name] = raw
    return out


def check_value(col, raw: Any) -> tuple[Any, list[tuple[str, str]]]:
    """Return (clean value or None, list of (code, detail))."""
    value = clean(raw)
    if value is None:
        if col.required:
            return None, [("MISSING_REQUIRED", f"{col.name}: required but empty")]
        return None, []
    try:
        value = coerce(value, col)
    except CoercionError as exc:
        return None, [(exc.code, f"{col.name}: {exc.expected}, got {_show(raw, bool(col.pii))}")]

    if isinstance(value, str):
        if col.lowercase:
            value = value.lower()
        if col.uppercase:
            value = value.upper()
    if col.allowed is not None:
        if isinstance(value, str):
            lookup = {str(a).casefold(): a for a in col.allowed}
            if value.casefold() not in lookup:
                return None, [("NOT_ALLOWED", f"{col.name}: {_show(raw, bool(col.pii))} is not one of {col.allowed}")]
            value = lookup[value.casefold()]
        elif value not in col.allowed:
            return None, [("NOT_ALLOWED", f"{col.name}: {_show(raw, bool(col.pii))} is not one of {col.allowed}")]
    numeric = isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
    if numeric and col.min is not None and value < Decimal(str(col.min)):
        return None, [("OUT_OF_RANGE", f"{col.name}: {value} is below the minimum {col.min}")]
    if numeric and col.max is not None:
        if value > Decimal(str(col.max)):
            return None, [("OUT_OF_RANGE", f"{col.name}: {value} is above the maximum {col.max}")]
    if col.pattern and isinstance(value, str) and not re.fullmatch(col.pattern, value):
        return None, [("BAD_FORMAT", f"{col.name}: {_show(raw, bool(col.pii))} doesn't match the expected format")]
    return value, []


def validate_records(
    contract: Contract,
    records: list[dict[str, Any]],
    row_numbers: list[int],
    salt: bytes,
    missing_required: list[str] | None = None,
    parse_errors: list[tuple[int, str]] | None = None,
) -> ValidationResult:
    """records use contract column names as keys (headers already mapped)."""
    missing_required = set(missing_required or [])
    parse_errors = parse_errors or []
    result = ValidationResult(rows_read=len(records) + len(parse_errors))

    for line, detail in parse_errors:
        result.quarantined.append(QuarantinedRow(line, ["BAD_RECORD"], [detail], {}, {}, ["BAD_RECORD"]))
        result.reason_counts["BAD_RECORD"] += 1

    candidates: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    for record, line in zip(records, row_numbers):
        out: dict[str, Any] = {}
        problems: list[tuple[str, str]] = []
        for col in contract.columns.values():
            if col.name in missing_required:
                problems.append(("MISSING_COLUMN", f"{col.name}: column not in file"))
                continue
            value, errs = check_value(col, record.get(col.name))
            problems.extend(errs)
            if not errs and value is not None and col.pii:
                value = protect(value, col.pii, salt)
            out[col.target_name] = value
        if problems:
            codes = list(dict.fromkeys(code for code, _ in problems))
            result.quarantined.append(QuarantinedRow(
                line, codes, [d for _, d in problems],
                {k: record.get(k) for k in contract.primary_key},
                _redact(record, contract, salt), [code for code, _ in problems],
            ))
            result.reason_counts.update(codes)
        else:
            candidates.append((line, out, record))

    # Duplicates inside the file. Exact copies are harmless and dropped;
    # same key with different values is a real conflict the customer must resolve.
    first_seen: dict[tuple, tuple[int, dict[str, Any]]] = {}
    for line, out, record in candidates:
        key = tuple(out[contract.columns[k].target_name] for k in contract.primary_key)
        if key not in first_seen:
            first_seen[key] = (line, out)
            result.good_rows.append(out)
            result.good_row_numbers.append(line)
        elif first_seen[key][1] == out:
            result.exact_duplicates += 1
        else:
            pk_text = ", ".join(f"{k}={v}" for k, v in zip(contract.primary_key, key))
            result.quarantined.append(QuarantinedRow(
                line, ["DUPLICATE_KEY"], [f"{pk_text} also used earlier in this file (row {first_seen[key][0]}) with different values"],
                {k: record.get(k) for k in contract.primary_key},
                _redact(record, contract, salt), ["DUPLICATE_KEY"],
            ))
            result.reason_counts["DUPLICATE_KEY"] += 1

    result.quarantined.sort(key=lambda q: q.row_number)
    return result
