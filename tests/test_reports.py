import json
from pathlib import Path

from onboard.cli import main
from onboard.pipeline import run_onboarding

from conftest import make_config


def test_reports_are_written_with_real_counts(demo):
    s = run_onboarding(make_config(demo))
    out = s["outputs"]
    update = Path(out["customer_update"]).read_text(encoding="utf-8")
    assert f"**{s['totals']['rows_loaded']:,} rows are loaded**" in update
    assert "## What we need from you" in update and "quarantine/orders.csv" in update
    assert "README_from_customer.txt" in update
    log = Path(out["internal_log"]).read_text(encoding="utf-8")
    assert "demo salt" not in log                    # a real salt was set for this run
    assert "| orders | ledger_balance | PASS |" in log
    data = json.loads(Path(out["summary_json"]).read_text(encoding="utf-8"))
    assert data["totals"]["rows_read"] == s["totals"]["rows_read"]
    assert Path(out["chart"]).stat().st_size > 10_000
    assert {Path(p).name for p in out["quarantine_files"]} == {"customers.csv", "orders.csv", "products.csv", "returns.csv"}


def test_second_run_update_says_nothing_new(demo):
    run_onboarding(make_config(demo))
    s = run_onboarding(make_config(demo))
    update = Path(s["outputs"]["customer_update"]).read_text(encoding="utf-8")
    assert "nothing new since the last load" in update
    assert "What we need from you" not in update


def test_demo_salt_warning_shows_up(demo):
    s = run_onboarding(make_config(demo, env={}))
    log = Path(s["outputs"]["internal_log"]).read_text(encoding="utf-8")
    assert "built-in demo salt" in log


def test_cli_run_and_status(demo, capsys, monkeypatch):
    monkeypatch.setenv("ONBOARD_PII_SALT", "cli-salt")
    out = demo["dir"] / "cli_out"
    code = main(["run", "--drop", str(demo["dir"] / "drop"), "--db", str(out / "wh.duckdb"), "--out", str(out)])
    assert code == 0
    assert "TOTAL" in capsys.readouterr().out
    assert main(["status", "--db", str(out / "wh.duckdb")]) == 0
    assert "orders_2026-12.jsonl" in capsys.readouterr().out
