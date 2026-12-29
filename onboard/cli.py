"""Command line: python -m onboard <command>

  run            process a drop folder (and optionally a customer API) into the warehouse
  status         show what has been loaded so far
  generate-demo  write the fictional messy demo dataset
  mock-api       serve the flaky demo API in the foreground
  demo           generate data, start the mock API, run twice, print the results

Exit codes: 0 run completed (set-aside rows are normal), 1 error,
3 run completed but a check failed, a file couldn't be loaded, or the API pull is incomplete.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

from .api_client import RetryPolicy
from .contract import ContractError
from .pipeline import RunConfig, SaltRequiredError, SimulatedInterruption, run_onboarding

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONTRACTS = ROOT / "contracts"


def _print_table(headers: list[str], rows: list[list]) -> None:
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h)) for i, h in enumerate(headers)]
    fmt = "  ".join(f"{{:<{w}}}" if i == 0 else f"{{:>{w}}}" for i, w in enumerate(widths))
    print(fmt.format(*headers))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print(fmt.format(*[str(x) for x in r]))


def print_summary(summary: dict) -> None:
    print(f"\nRun {summary['run_id']}: {summary['status']} in {summary['duration_seconds']}s")
    rows = []
    for ds, d in summary["datasets"].items():
        if not d.get("files_received"):
            continue
        rows.append([ds, d.get("files_received", 0), d.get("files_loaded", 0), d.get("rows_read", 0),
                     d.get("rows_inserted", 0), d.get("rows_updated", 0), d.get("rows_quarantined", 0),
                     d.get("exact_duplicates_removed", 0), d.get("rows_in_table", 0)])
    t = summary["totals"]
    rows.append(["TOTAL", t.get("files_received", 0), t.get("files_loaded", 0), t.get("rows_read", 0),
                 t.get("rows_inserted", 0), t.get("rows_updated", 0), t.get("rows_quarantined", 0),
                 t.get("exact_duplicates_removed", 0), t.get("rows_in_table", 0)])
    _print_table(["dataset", "files", "loaded", "rows_read", "inserted", "updated", "quarantined",
                  "dupes_removed", "in_table"], rows)
    other = [f for f in summary["files"] if f["status"] != "loaded"]
    if other:
        print()
        for f in other:
            print(f"  {f['status']:<26} {f['file']}: {f.get('detail', '')}")
    for a in summary["api"]:
        if a["status"] != "skipped":
            print(f"  API {a['dataset']}: {a['status']}, {a['pages']} pages, {a['records']} records, "
                  f"{a.get('requests', 0)} requests, {a.get('retries', 0)} retries {a.get('status_counts', {})}")
    flagged = [c for c in summary["checks"] if c["status"] != "pass"]
    print(f"  checks: {sum(c['status'] == 'pass' for c in summary['checks'])} passed, "
          f"{sum(c['status'] == 'warn' for c in summary['checks'])} warnings, "
          f"{sum(c['status'] == 'fail' for c in summary['checks'])} failed")
    for c in flagged:
        print(f"    {c['status'].upper():<4} {c['dataset']}.{c['name']}: {c['detail']}")
    if summary["pii"]["salt_source"] != "env":
        print("  NOTE: PII hashed with the built-in demo salt. Set ONBOARD_PII_SALT for real data.")
    if "outputs" in summary:
        print(f"  reports: {summary['outputs']['run_dir']}")


def _exit_code(summary: dict) -> int:
    return 0 if summary["status"] == "completed" else 3


def cmd_run(args) -> int:
    cfg = RunConfig(
        drop_dir=Path(args.drop), contracts_dir=Path(args.contracts), db_path=Path(args.db),
        out_dir=Path(args.out), api_base=args.api_base, api_token=args.api_token or os.environ.get("ONBOARD_API_TOKEN"),
        run_id=args.run_id, stop_after_files=args.stop_after_files, require_salt=args.require_salt,
        retry_policy=RetryPolicy(max_retries=args.max_retries),
    )
    try:
        summary = run_onboarding(cfg)
    except SimulatedInterruption as exc:
        print(f"Interrupted: {exc}. Run the same command again to resume.")
        return 1
    if args.json:
        print(json.dumps({k: v for k, v in summary.items() if k != "files"}, indent=2, default=str))
    else:
        print_summary(summary)
    return _exit_code(summary)


def cmd_status(args) -> int:
    from .load import Warehouse
    if not Path(args.db).exists():
        print(f"No database at {args.db} yet.")
        return 1
    wh = Warehouse(args.db)
    try:
        rows = wh.manifest_rows()
        _print_table(["dataset", "file", "read", "inserted", "updated", "quarantined", "dupes", "run"],
                     [list(r) for r in rows])
        print()
        _print_table(["table", "rows"], [[k, v] for k, v in wh.table_counts().items()])
        runs = wh.con.execute("SELECT run_id, status, started_at, finished_at FROM meta.runs ORDER BY started_at").fetchall()
        print()
        _print_table(["run", "status", "started", "finished"], [list(r) for r in runs])
    finally:
        wh.close()
    return 0


def cmd_generate(args) -> int:
    from .demo_data import generate
    planted = generate(Path(args.out), seed=args.seed, scale=args.scale)
    print(f"Wrote demo drop folder to {Path(args.out) / 'drop'}")
    print(json.dumps(planted, indent=2))
    return 0


def _demo_api_state(workdir: Path):
    from .mock_api import DEMO_FAILURE_PLAN, MockApiState
    records = json.loads((workdir / "api_returns.json").read_text(encoding="utf-8"))
    return MockApiState({"returns": records}, failure_plan=dict(DEMO_FAILURE_PLAN), retry_after=0.2)


def cmd_mock_api(args) -> int:
    from .demo_data import generate
    from .mock_api import DEMO_TOKEN, MockApiServer
    workdir = Path(args.workdir)
    if not (workdir / "api_returns.json").exists():
        generate(workdir)
    server = MockApiServer(_demo_api_state(workdir), port=args.port)
    print(f"Mock API on {server.base_url}/v1/returns (token: {DEMO_TOKEN}). Ctrl+C to stop.")
    try:
        server.httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.httpd.server_close()
    return 0


def cmd_demo(args) -> int:
    from .demo_data import generate
    from .mock_api import DEMO_TOKEN, MockApiServer

    t0 = time.perf_counter()
    workdir = Path(args.workdir)
    out = workdir / "output"
    if out.exists():
        shutil.rmtree(out)
    planted = generate(workdir, seed=args.seed, scale=args.scale)
    print(f"1) Generated fictional messy data in {workdir / 'drop'}")
    with MockApiServer(_demo_api_state(workdir)) as server:
        print(f"2) Mock customer API running at {server.base_url} (fails on purpose: 429, 500, 503, cut-off body)")
        base = dict(drop_dir=workdir / "drop", contracts_dir=Path(args.contracts), db_path=out / "warehouse.duckdb",
                    out_dir=out, api_base=server.base_url, api_token=DEMO_TOKEN)
        print("3) First run")
        first = run_onboarding(RunConfig(**base, run_id="demo-run-1"))
        print_summary(first)
        print("\n4) Second run on the same inputs (should load nothing new)")
        second = run_onboarding(RunConfig(**base, run_id="demo-run-2"))
        print_summary(second)
    if args.update_docs:
        docs = Path(args.contracts).resolve().parent / "docs"
        shutil.copyfile(first["outputs"]["chart"], docs / "run_summary.png")
        print(f"\nCopied chart to {docs / 'run_summary.png'}")
    print(f"\nPlanted problems: {workdir / 'planted_problems.json'}")
    print(f"Customer update:  {first['outputs']['customer_update']}")
    print(f"Internal log:     {first['outputs']['internal_log']}")
    print(f"Demo finished in {time.perf_counter() - t0:.1f}s")
    ok = first["totals"]["rows_quarantined"] == sum(
        v for d in planted.values() if isinstance(d, dict) for k, v in d.items() if k.isupper())
    return 0 if ok and second["totals"].get("rows_loaded", 0) == 0 else 3


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="onboard", description="Customer Data Onboarding Kit")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="process a drop folder into the warehouse")
    r.add_argument("--drop", required=True, help="customer drop folder (stands in for a bucket prefix)")
    r.add_argument("--contracts", default=str(DEFAULT_CONTRACTS))
    r.add_argument("--db", default="output/warehouse.duckdb")
    r.add_argument("--out", default="output")
    r.add_argument("--api-base", help="base URL of the customer API, e.g. http://127.0.0.1:8765")
    r.add_argument("--api-token", help="API token (or set ONBOARD_API_TOKEN)")
    r.add_argument("--run-id")
    r.add_argument("--max-retries", type=int, default=5)
    r.add_argument("--require-salt", action="store_true", help="refuse to run without ONBOARD_PII_SALT")
    r.add_argument("--stop-after-files", type=int, help="testing aid: stop after N files to show resuming")
    r.add_argument("--json", action="store_true", help="print the summary as JSON")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("status", help="show loaded files, table counts and runs")
    s.add_argument("--db", default="output/warehouse.duckdb")
    s.set_defaults(func=cmd_status)

    g = sub.add_parser("generate-demo", help="write the fictional demo dataset")
    g.add_argument("--out", default="demo")
    g.add_argument("--seed", type=int, default=42)
    g.add_argument("--scale", type=float, default=1.0)
    g.set_defaults(func=cmd_generate)

    m = sub.add_parser("mock-api", help="serve the flaky demo API")
    m.add_argument("--port", type=int, default=8765)
    m.add_argument("--workdir", default="demo")
    m.set_defaults(func=cmd_mock_api)

    d = sub.add_parser("demo", help="end-to-end demo: generate, serve API, run twice")
    d.add_argument("--workdir", default="demo")
    d.add_argument("--contracts", default=str(DEFAULT_CONTRACTS))
    d.add_argument("--seed", type=int, default=42)
    d.add_argument("--scale", type=float, default=1.0)
    d.add_argument("--update-docs", action="store_true", help="copy the run chart into docs/")
    d.set_defaults(func=cmd_demo)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ContractError, SaltRequiredError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
