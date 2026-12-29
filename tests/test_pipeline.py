import csv
import json
import shutil
from pathlib import Path

import duckdb
import pytest

from onboard.api_client import RetryPolicy
from onboard.demo_data import planted_reason_counts
from onboard.load import Warehouse
from onboard.normalize import hash_pii
from onboard.pipeline import SimulatedInterruption, run_onboarding

from conftest import TEST_SALT, make_config


def by_dataset(summary):
    return {ds: d for ds, d in summary["datasets"].items()}


def test_end_to_end_finds_exactly_the_planted_problems(demo):
    s = run_onboarding(make_config(demo))
    planted = demo["planted"]
    assert s["status"] == "completed"
    for ds, expected in planted_reason_counts(planted).items():
        d = s["datasets"][ds]
        assert d["reason_counts"] == dict(expected), ds
        assert d["rows_read"] == planted[ds]["rows_read"], ds
        assert d["exact_duplicates_removed"] == planted[ds]["exact_duplicates"], ds
        assert d["rows_in_table"] == planted[ds]["rows_in_table"], ds
        assert d["rows_read"] == d["rows_loaded"] + d["rows_quarantined"] + d["exact_duplicates_removed"]
    assert s["datasets"]["customers"]["rows_updated"] == planted["customers"]["updated_rows"]
    assert s["datasets"]["products"]["rows_updated"] == planted["products"]["updated_rows"]
    statuses = {f["file"]: f["status"] for f in s["files"]}
    assert statuses["customers_2026-12-01_copy.csv"] == "skipped_duplicate_content"
    assert statuses["README_from_customer.txt"] == "unrecognized"
    api = s["api"][0]
    assert api["status"] == "complete" and api["retries"] >= 3
    checks = {(c["dataset"], c["name"]): c for c in s["checks"]}
    assert checks[("orders", "fk:customer_id")]["detail"].startswith("7 rows")
    assert checks[("customers", "null_rate:loyalty_tier")]["status"] == "warn"
    assert not [c for c in s["checks"] if c["status"] == "fail"]


def test_second_run_is_idempotent(demo):
    first = run_onboarding(make_config(demo))
    second = run_onboarding(make_config(demo))
    assert second["totals"]["rows_loaded"] == 0
    assert all(f["status"] in ("skipped_already_loaded", "skipped_duplicate_content", "unrecognized")
               for f in second["files"])
    assert {d: v["rows_in_table"] for d, v in second["datasets"].items()} == \
           {d: v["rows_in_table"] for d, v in first["datasets"].items()}


def test_renamed_copy_of_a_loaded_file_is_skipped(demo):
    run_onboarding(make_config(demo))
    drop = demo["dir"] / "drop"
    shutil.copyfile(drop / "orders_2026-12.jsonl", drop / "orders_resent_final_v2.jsonl")
    s = run_onboarding(make_config(demo))
    f = next(f for f in s["files"] if f["file"] == "orders_resent_final_v2.jsonl")
    assert f["status"] == "skipped_duplicate_content" and s["totals"]["rows_loaded"] == 0


def test_corrected_file_loads_only_the_fixed_rows(demo):
    run_onboarding(make_config(demo))
    fix = demo["dir"] / "drop" / "orders_2026-12_fixes.jsonl"
    fix.write_text(json.dumps({"order_id": 990001, "customer_id": 10001, "ordered_at": "2026-12-20T10:00:00Z",
                               "amount": 10, "currency": "USD", "status": "paid", "items_count": 1}) + "\n")
    s = run_onboarding(make_config(demo))
    assert s["datasets"]["orders"]["rows_inserted"] == 1 and s["datasets"]["orders"]["files_loaded"] == 1


def test_interrupted_run_resumes_and_matches_a_clean_run(demo):
    clean = run_onboarding(make_config(demo, out_name="clean"))
    with pytest.raises(SimulatedInterruption):
        run_onboarding(make_config(demo, stop_after_files=2))
    wh = Warehouse(demo["dir"] / "output" / "warehouse.duckdb")
    assert len(wh.manifest_rows()) == 2
    wh.close()
    resumed = run_onboarding(make_config(demo))
    assert resumed["interrupted_runs_found"]
    assert sum(f["status"] == "skipped_already_loaded" for f in resumed["files"]) == 2
    assert {d: v["rows_in_table"] for d, v in resumed["datasets"].items()} == \
           {d: v["rows_in_table"] for d, v in clean["datasets"].items()}


def test_crash_inside_a_file_rolls_back_cleanly(demo, monkeypatch):
    original = Warehouse._insert_from_staging

    def boom(self, contract, present, lineage):
        original(self, contract, present, lineage)
        if contract.dataset == "orders":
            raise duckdb.IOException("disk went away")

    monkeypatch.setattr(Warehouse, "_insert_from_staging", boom)
    s = run_onboarding(make_config(demo))
    orders_file = next(f for f in s["files"] if f["dataset"] == "orders")
    assert orders_file["status"] == "failed" and s["status"] == "completed_with_issues"
    assert s["datasets"]["orders"]["rows_in_table"] == 0      # nothing half-loaded

    monkeypatch.setattr(Warehouse, "_insert_from_staging", original)
    again = run_onboarding(make_config(demo))
    assert again["datasets"]["orders"]["rows_in_table"] == demo["planted"]["orders"]["rows_in_table"]


@pytest.mark.parametrize("fault", ["drop_row", "change_value"])
def test_reconciliation_catches_a_dropped_or_changed_row(demo, monkeypatch, fault):
    original = Warehouse._insert_from_staging

    def faulty(self, contract, present, lineage):
        original(self, contract, present, lineage)
        if contract.dataset != "orders":
            return
        if fault == "drop_row":
            self.con.execute("DELETE FROM main.orders WHERE order_id = (SELECT max(order_id) FROM main.orders)")
        else:
            self.con.execute("UPDATE main.orders SET amount = amount + 0.01 "
                             "WHERE order_id = (SELECT min(order_id) FROM main.orders)")

    monkeypatch.setattr(Warehouse, "_insert_from_staging", faulty)
    s = run_onboarding(make_config(demo))
    f = next(f for f in s["files"] if f["dataset"] == "orders")
    assert f["status"] == "failed"
    assert ("expected" in f["detail"]) if fault == "drop_row" else ("checksum" in f["detail"])
    assert s["datasets"]["orders"]["rows_in_table"] == 0
    wh = Warehouse(demo["dir"] / "output" / "warehouse.duckdb")
    assert "orders" not in {r[0] for r in wh.manifest_rows()}   # will be retried next run
    wh.close()


def test_pii_is_never_stored_raw(demo):
    s = run_onboarding(make_config(demo))
    drop = demo["dir"] / "drop"
    emails, phones = set(), set()
    for name, enc, delim, email_col in [("customers_2026-12-01.csv", "latin-1", ",", "email"),
                                        ("customers_eu_export.csv", "utf-8", ";", "e_mail")]:
        with (drop / name).open(encoding=enc, newline="") as fh:
            for row in csv.DictReader(fh, delimiter=delim):
                if "@" in row[email_col]:
                    emails.add(row[email_col].strip())
                if row["phone"].strip():
                    phones.add(row["phone"].strip())
    assert len(emails) > 50 and len(phones) > 50
    needles = {e.lower() for e in emails} | emails | phones

    # 1) every text value in every table, including meta and staging
    con = duckdb.connect(str(demo["dir"] / "output" / "warehouse.duckdb"), read_only=True)
    cols = con.execute("SELECT table_schema, table_name, column_name FROM information_schema.columns "
                       "WHERE data_type = 'VARCHAR'").fetchall()
    stored = set()
    for schema, table, col in cols:
        stored.update(str(v[0]) for v in con.execute(f'SELECT "{col}" FROM {schema}.{table}').fetchall())
    blob = "\n".join(stored)
    assert not [n for n in needles if n in blob]

    # 2) the hashes are the keyed hash of the normalized email
    sample = sorted(emails)[0]
    hashes = {r[0] for r in con.execute("SELECT email_sha256 FROM main.customers").fetchall()}
    assert hash_pii(sample, TEST_SALT.encode()) in hashes
    con.close()

    # 3) every report and quarantine file
    for path in Path(s["outputs"]["run_dir"]).rglob("*"):
        if path.suffix in (".md", ".json", ".csv"):
            text = path.read_text(encoding="utf-8")
            assert not [n for n in needles if n in text], path


def test_api_outage_does_not_block_files_and_resumes_next_run(demo):
    state = demo["server"].state
    state.failure_plan = {}
    state.outage_after_pages = 0
    s = run_onboarding(make_config(demo, retry_policy=RetryPolicy(max_retries=1)))
    assert s["api"][0]["status"] == "incomplete"
    assert s["status"] == "completed_with_issues"
    assert s["datasets"]["orders"]["rows_loaded"] > 0          # files still loaded
    state.outage_after_pages = None
    s2 = run_onboarding(make_config(demo))
    assert s2["api"][0]["status"] == "complete"
    assert s2["datasets"]["returns"]["rows_in_table"] == demo["planted"]["returns"]["rows_in_table"]


def test_schema_drift_is_refused_not_guessed(demo, tmp_path):
    run_onboarding(make_config(demo))
    contracts = tmp_path / "contracts2"
    shutil.copytree(make_config(demo).contracts_dir, contracts)
    text = (contracts / "orders.yaml").read_text()
    (contracts / "orders.yaml").write_text(text.replace("  items_count:", "  channel:\n    type: string\n  items_count:"))
    (demo["dir"] / "drop" / "orders_new.jsonl").write_text('{"order_id": 1}\n')
    s = run_onboarding(make_config(demo, contracts_dir=contracts))
    f = next(f for f in s["files"] if f["file"] == "orders_new.jsonl")
    assert f["status"] == "failed" and "SchemaDriftError" in f["detail"]


def test_require_salt(demo):
    from onboard.pipeline import SaltRequiredError
    with pytest.raises(SaltRequiredError):
        run_onboarding(make_config(demo, env={}, require_salt=True))
