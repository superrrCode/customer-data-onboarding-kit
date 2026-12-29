from datetime import date, datetime
from decimal import Decimal

import pytest

from onboard.normalize import (
    CoercionError,
    clean,
    get_pii_salt,
    hash_pii,
    mask_pii,
    to_boolean,
    to_date,
    to_decimal,
    to_integer,
    to_timestamp,
)


def test_clean_trims_and_nulls_but_keeps_namibia():
    assert clean("  hi ") == "hi"
    assert clean(" N/A ") is None
    assert clean("null") is None
    assert clean(float("nan")) is None
    assert clean("NA") == "NA"


@pytest.mark.parametrize("raw,expected", [("42", 42), (" 1,234 ", 1234), ("12.0", 12), (7.0, 7), (5, 5)])
def test_integer_ok(raw, expected):
    assert to_integer(clean(raw)) == expected


@pytest.mark.parametrize("raw", ["12.5", "abc", True, {"a": 1}, "1,23"])
def test_integer_bad(raw):
    with pytest.raises(CoercionError) as exc:
        to_integer(raw)
    assert exc.value.code == "BAD_TYPE"


@pytest.mark.parametrize("raw,expected", [
    ("49.9", Decimal("49.90")), ("$1,299.00", Decimal("1299.00")), (19.99, Decimal("19.99")),
    ("0.005", Decimal("0.01")), ("-3", Decimal("-3.00")),
])
def test_decimal_ok(raw, expected):
    assert to_decimal(raw, 2) == expected


@pytest.mark.parametrize("raw", ["12,50", "twelve", "1.2.3", "inf"])
def test_decimal_bad(raw):
    with pytest.raises(CoercionError):
        to_decimal(raw, 2)


def test_boolean():
    assert to_boolean("Yes") is True and to_boolean("0") is False and to_boolean(True) is True
    with pytest.raises(CoercionError):
        to_boolean("maybe")


def test_dates_follow_the_contract_formats_only():
    fmts = ["%Y-%m-%d", "%d/%m/%Y"]
    assert to_date("2026-12-01", fmts) == date(2026, 12, 1)
    assert to_date("03/04/2026", fmts) == date(2026, 4, 3)       # day first, as agreed
    assert to_date(datetime(2026, 1, 2, 9, 0), fmts) == date(2026, 1, 2)
    for bad in ["31/02/2026", "12/31/2025", "2026-13-01", "yesterday", "0001-01-01"]:
        with pytest.raises(CoercionError) as exc:
            to_date(bad, fmts)
        assert exc.value.code == "BAD_DATE"


def test_timestamps_are_converted_to_utc():
    assert to_timestamp("2026-12-01T10:00:00Z", []) == datetime(2026, 12, 1, 10, 0)
    assert to_timestamp("2026-12-01T10:00:00+05:30", []) == datetime(2026, 12, 1, 4, 30)
    with pytest.raises(CoercionError):
        to_timestamp("2026-12-32T10:00:00Z", [])


def test_pii_hash_is_keyed_and_case_insensitive():
    a = hash_pii("Ana@Example.com ", b"s1")
    assert a == hash_pii("ana@example.com", b"s1")
    assert a != hash_pii("ana@example.com", b"s2")
    assert len(a) == 64 and "ana" not in a


def test_mask_keeps_last_two_digits():
    assert mask_pii("+44 7700 900123") == "**********23"


def test_salt_source():
    assert get_pii_salt({"ONBOARD_PII_SALT": "x"}) == (b"x", "env")
    assert get_pii_salt({})[1] == "demo-default"
