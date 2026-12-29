from onboard.contract import parse_contract
from onboard.validate import validate_records

SALT = b"unit-test"
CONTRACT = parse_contract({
    "dataset": "orders",
    "primary_key": ["order_id"],
    "columns": {
        "order_id": {"type": "integer", "min": 1},
        "email": {"type": "string", "required": True, "lowercase": True, "pii": "hash",
                  "pattern": r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$"},
        "amount": {"type": "decimal", "required": True, "min": 0},
        "status": {"type": "string", "lowercase": True, "allowed": ["paid", "shipped"]},
        "ordered_on": {"type": "date"},
    },
})


def run(rows, **kw):
    return validate_records(CONTRACT, rows, list(range(2, len(rows) + 2)), SALT, **kw)


def good(i, **over):
    row = {"order_id": str(i), "email": f"user{i}@example.com", "amount": "10.00", "status": "PAID",
           "ordered_on": "2026-12-01"}
    row.update(over)
    return row


def test_each_problem_gets_its_reason_code():
    rows = [
        good(1),
        good(2, email=""),                      # MISSING_REQUIRED
        good(3, amount="abc"),                  # BAD_TYPE
        good(4, ordered_on="2026-02-30"),       # BAD_DATE
        good(5, status="lost"),                 # NOT_ALLOWED
        good(6, amount="-1"),                   # OUT_OF_RANGE
        good(7, email="no-at-sign.example.com"),  # BAD_FORMAT
        good(1, amount="99.00"),                # DUPLICATE_KEY (conflict)
        good(1),                                # exact duplicate, dropped
    ]
    res = run(rows, parse_errors=[(20, "invalid JSON")])
    assert len(res.good_rows) == 1
    assert res.exact_duplicates == 1
    assert dict(res.reason_counts) == {
        "MISSING_REQUIRED": 1, "BAD_TYPE": 1, "BAD_DATE": 1, "NOT_ALLOWED": 1, "OUT_OF_RANGE": 1,
        "BAD_FORMAT": 1, "DUPLICATE_KEY": 1, "BAD_RECORD": 1,
    }
    assert res.balanced and res.rows_read == 10
    assert res.good_rows[0]["status"] == "paid"          # case normalized to the allowed value


def test_row_with_several_problems_lists_all_of_them():
    res = run([good(1, amount="x", status="lost")])
    assert res.quarantined[0].reason_codes == ["BAD_TYPE", "NOT_ALLOWED"]
    assert len(res.quarantined[0].details) == 2


def test_missing_required_column_quarantines_every_row():
    res = run([{"order_id": "1", "amount": "1"}], missing_required=["email"])
    assert res.quarantined[0].reason_codes == ["MISSING_COLUMN"]


def test_pii_is_hashed_in_good_rows_and_hidden_in_quarantine():
    res = run([good(1, email="Ana@Example.com"), good(2, email="bad.example.com")])
    stored = res.good_rows[0]["email_sha256"]
    assert len(stored) == 64 and "ana" not in stored
    q = res.quarantined[0]
    assert "bad.example.com" not in str(q.record) and "bad.example.com" not in " ".join(q.details)
    assert q.record["email"].startswith("[redacted sha256:")
