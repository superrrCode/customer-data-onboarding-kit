"""Turning raw customer values into clean, typed values.

Every function here either returns a clean value or raises CoercionError with
a reason code. None of them guess silently: if a value can't be read with the
rules in the contract, the row is set aside and the customer is told why.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import os
import re
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

# Strings that customers use to mean "no value". Compared case-insensitively.
# "NA" is deliberately NOT here: it is the country code for Namibia.
NULL_TOKENS = {"", "null", "none", "n/a", "nan", "nil"}
TRUE_TOKENS = {"true", "t", "yes", "y", "1"}
FALSE_TOKENS = {"false", "f", "no", "n", "0"}
CURRENCY_PREFIX = re.compile(r"^[\$€£₹]\s*")
THOUSANDS = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")

PII_SALT_ENV = "ONBOARD_PII_SALT"
# Used only so the demo runs out of the box. Every report says loudly when this
# default was used. Real onboardings set ONBOARD_PII_SALT from a secret store.
DEMO_PII_SALT = "DEMO-ONLY-SALT-do-not-use-for-real-customers"


class CoercionError(ValueError):
    def __init__(self, code: str, expected: str):
        super().__init__(f"{code}: {expected}")
        self.code = code
        self.expected = expected


def clean(value: Any) -> Any:
    """Trim text, and turn empty-ish values into None."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.lower() in NULL_TOKENS:
            return None
        return text
    return value


def _reject_nested(value: Any, expected: str) -> None:
    if isinstance(value, (dict, list, tuple, set)):
        raise CoercionError("BAD_TYPE", f"{expected}, got a nested object")


def to_string(value: Any) -> str:
    _reject_nested(value, "expected text")
    return str(value)


def _numeric_text(text: str) -> str:
    text = CURRENCY_PREFIX.sub("", text.replace(" ", ""))
    if THOUSANDS.match(text):
        text = text.replace(",", "")
    return text


def to_integer(value: Any) -> int:
    _reject_nested(value, "expected a whole number")
    if isinstance(value, bool):
        raise CoercionError("BAD_TYPE", "expected a whole number, got true/false")
    if isinstance(value, int):
        return value
    if isinstance(value, (float, Decimal)):
        if value == int(value):
            return int(value)
        raise CoercionError("BAD_TYPE", "expected a whole number")
    text = _numeric_text(str(value))
    if re.fullmatch(r"[+-]?\d+", text):
        return int(text)
    if re.fullmatch(r"[+-]?\d+\.0+", text):
        return int(text.split(".")[0])
    raise CoercionError("BAD_TYPE", "expected a whole number")


def to_decimal(value: Any, scale: int = 2) -> Decimal:
    _reject_nested(value, "expected a number")
    if isinstance(value, bool):
        raise CoercionError("BAD_TYPE", "expected a number, got true/false")
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
    else:
        text = _numeric_text(str(value))
        if not re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)", text):
            raise CoercionError("BAD_TYPE", "expected a number like 49.90")
        try:
            number = Decimal(text)
        except InvalidOperation as exc:  # pragma: no cover - regex above guards this
            raise CoercionError("BAD_TYPE", "expected a number") from exc
    if not number.is_finite():
        raise CoercionError("BAD_TYPE", "expected a finite number")
    return number.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP)


def to_boolean(value: Any) -> bool:
    _reject_nested(value, "expected yes/no")
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in TRUE_TOKENS:
        return True
    if text in FALSE_TOKENS:
        return False
    raise CoercionError("BAD_TYPE", "expected yes/no or true/false")


def _plausible(d: date) -> date:
    if not 1900 <= d.year <= 2100:
        raise CoercionError("BAD_DATE", "date is outside 1900-2100")
    return d


def to_date(value: Any, formats: list[str]) -> date:
    _reject_nested(value, "expected a date")
    if isinstance(value, datetime):
        return _plausible(value.date())
    if isinstance(value, date):
        return _plausible(value)
    text = str(value).strip()
    for fmt in formats:
        try:
            return _plausible(datetime.strptime(text, fmt).date())
        except ValueError:
            continue
    accepted = ", ".join(_example(f) for f in formats)
    raise CoercionError("BAD_DATE", f"expected a date written as {accepted}")


def to_timestamp(value: Any, formats: list[str]) -> datetime:
    """Timestamps are stored in UTC without a zone (the column name says so in docs)."""
    _reject_nested(value, "expected a date and time")
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day)
    else:
        text = str(value).strip()
        parsed = None
        iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text  # Python 3.10 can't read "Z"
        try:
            parsed = datetime.fromisoformat(iso)
        except ValueError:
            for fmt in formats:
                try:
                    parsed = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
        if parsed is None:
            raise CoercionError("BAD_DATE", "expected a date and time like 2026-12-01T14:30:00Z")
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    _plausible(parsed.date())
    return parsed


def _example(fmt: str) -> str:
    return datetime(2026, 12, 31).strftime(fmt)


def coerce(value: Any, col) -> Any:
    """Coerce one already-cleaned, non-null value according to a contract Column."""
    if col.type == "string":
        return to_string(value)
    if col.type == "integer":
        return to_integer(value)
    if col.type == "decimal":
        return to_decimal(value, col.scale)
    if col.type == "boolean":
        return to_boolean(value)
    if col.type == "date":
        return to_date(value, col.formats)
    if col.type == "timestamp":
        return to_timestamp(value, col.formats)
    raise ValueError(f"unsupported type {col.type}")  # contract loading prevents this


# ---------------------------------------------------------------- PII handling

def get_pii_salt(env: dict | None = None) -> tuple[bytes, str]:
    """Return (salt, source). source is 'env' or 'demo-default'."""
    env = os.environ if env is None else env
    salt = env.get(PII_SALT_ENV)
    if salt:
        return salt.encode("utf-8"), "env"
    return DEMO_PII_SALT.encode("utf-8"), "demo-default"


def hash_pii(value: str, salt: bytes) -> str:
    """Keyed SHA-256 (HMAC-SHA256) of the trimmed, lower-cased value.

    Lower-casing first means 'Ana@Example.com' and 'ana@example.com' get the
    same hash, so joins on the hash still work. Without the salt, nobody can
    rebuild the hash from a list of known emails.
    """
    normalized = str(value).strip().lower().encode("utf-8")
    return hmac.new(salt, normalized, hashlib.sha256).hexdigest()


def mask_pii(value: str) -> str:
    """Keep only the last two digits, e.g. '+44 7700 900123' -> '*********23'."""
    digits = re.sub(r"\D", "", str(value))
    if len(digits) <= 2:
        return "*" * len(digits)
    return "*" * (len(digits) - 2) + digits[-2:]


def protect(value: str, mode: str, salt: bytes) -> str:
    return hash_pii(value, salt) if mode == "hash" else mask_pii(value)
