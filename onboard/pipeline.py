"""One onboarding run: extract API data, find files, validate, load, check, report."""
from __future__ import annotations

import platform
import secrets
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import duckdb

from . import __version__
from .api_client import PagedClient, RetryPolicy, extract_to_landing
from .contract import Contract, load_contracts, load_project
from .intake import DiscoveredFile, FileReadError, discover, read_file
from .load import SchemaDriftError, Warehouse
from .normalize import get_pii_salt
from .reconcile import ReconciliationError, dataset_checks
from .validate import validate_records


class SimulatedInterruption(RuntimeError):
    """Raised by --stop-after-files to show that a re-run picks up where it stopped."""


class SaltRequiredError(RuntimeError):
    pass


@dataclass
class RunConfig:
    drop_dir: Path
    contracts_dir: Path
    db_path: Path
    out_dir: Path
    api_base: str | None = None
    api_token: str | None = None
    run_id: str | None = None
    stop_after_files: int | None = None
    require_salt: bool = False
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    sleep: Callable[[float], None] = time.sleep
    env: dict[str, str] | None = None
    write_reports: bool = True


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%SZ-") + secrets.token_hex(2)


def _extract_api(cfg: RunConfig, contracts: list[Contract], log: list[str]) -> list[dict[str, Any]]:
    results = []
    for c in contracts:
        if not c.api:
            continue
        if not cfg.api_base:
            results.append({"dataset": c.dataset, "status": "skipped",
                            "error": "no --api-base given, API source not pulled this run"})
            continue
        client = PagedClient(cfg.api_base, cfg.api_token, cfg.retry_policy, sleep=cfg.sleep, seed=7)
        res = extract_to_landing(client, c.dataset, c.api, cfg.out_dir / "landing" / "api", cfg.out_dir / "state" / "api")
        log.append(f"API {c.dataset}: {res.status}, {res.pages} pages, {res.records} records, "
                   f"{res.stats['retries']} retries" + (f"; error: {res.error}" if res.error else ""))
        results.append({
            "dataset": c.dataset, "status": res.status, "pages": res.pages, "records": res.records,
            "resumed_from_page": res.resumed_from_page, "error": res.error,
            "landing_file": res.landing_file.name if res.landing_file else None, **res.stats,
        })
    return results


def _process_file(wh: Warehouse, contract: Contract, item: DiscoveredFile, run_id: str, salt: bytes) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "file": item.name, "origin": item.origin, "dataset": contract.dataset, "format": item.fmt,
        "size_bytes": item.size, "sha256": item.sha256,
    }
    table = read_file(item)
    mapping = contract.map_headers(table.headers)
    records = [{mapping.mapping[k]: v for k, v in row.items() if k in mapping.mapping} for row in table.rows]
    result = validate_records(contract, records, table.row_numbers, salt,
                              mapping.missing_required, table.parse_errors)
    present = [contract.columns[c].target_name for c in contract.columns if c not in mapping.missing_optional]
    outcome = wh.load_file(contract, item.name, item.sha256, item.origin, run_id, result, present)
    entry.update({
        "status": "loaded",
        "encoding": table.encoding, "delimiter": table.delimiter, "row_label": table.row_label,
        "rows_read": result.rows_read,
        "rows_loaded": len(result.good_rows),
        "rows_inserted": outcome.inserted,
        "rows_updated": outcome.updated,
        "rows_quarantined": len(result.quarantined),
        "exact_duplicates_removed": result.exact_duplicates,
        "reason_counts": dict(sorted(result.reason_counts.items())),
        "columns_renamed": [list(a) for a in mapping.aliased],
        "unknown_columns": mapping.unknown,
        "header_conflicts": mapping.conflicts,
        "missing_optional_columns": mapping.missing_optional,
        "missing_required_columns": mapping.missing_required,
        "checksum": outcome.checksum,
        "quarantine_samples": [
            {"row": q.row_number, "reasons": q.reason_codes, "details": q.details,
             "detail_codes": q.detail_codes, "key": q.key}
            for q in result.quarantined[:50]
        ],
        "_quarantine_rows": result.quarantined,
    })
    return entry


def run_onboarding(cfg: RunConfig) -> dict[str, Any]:
    started = time.perf_counter()
    started_at = datetime.now(timezone.utc).replace(microsecond=0)
    run_id = cfg.run_id or new_run_id()
    salt, salt_source = get_pii_salt(cfg.env)
    if cfg.require_salt and salt_source != "env":
        raise SaltRequiredError("ONBOARD_PII_SALT is not set and --require-salt was given")

    contracts = load_contracts(cfg.contracts_dir)
    by_name = {c.dataset: c for c in contracts}
    project = load_project(cfg.contracts_dir)
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    log: list[str] = []

    wh = Warehouse(cfg.db_path)
    try:
        interrupted = wh.start_run(run_id)
        for r in interrupted:
            log.append(f"previous run {r} did not finish; files it committed are kept, the rest are retried now")

        api_results = _extract_api(cfg, contracts, log)
        matched, unmatched = discover(
            [(cfg.drop_dir, "drop"), (cfg.out_dir / "landing" / "api", "api")], contracts)
        order = {c.dataset: i for i, c in enumerate(contracts)}
        matched.sort(key=lambda f: (order[f.dataset], f.name))

        files: list[dict[str, Any]] = []
        seen_this_run: dict[str, str] = {}
        loaded_count = 0
        for item in matched:
            contract = by_name[item.dataset]
            base = {"file": item.name, "origin": item.origin, "dataset": item.dataset, "format": item.fmt,
                    "size_bytes": item.size, "sha256": item.sha256}
            previous = wh.manifest_entry(item.sha256)
            if previous:
                same_name = previous["file_name"] == item.name
                files.append({**base, "status": "skipped_already_loaded" if same_name else "skipped_duplicate_content",
                              "detail": (f"already loaded in {previous['run_id']}" if same_name else
                                         f"same content as '{previous['file_name']}' loaded in {previous['run_id']}")})
                continue
            if item.sha256 in seen_this_run:
                files.append({**base, "status": "skipped_duplicate_content",
                              "detail": f"same content as '{seen_this_run[item.sha256]}' in this run"})
                continue
            try:
                wh.ensure_target(contract)
                entry = _process_file(wh, contract, item, run_id, salt)
            except FileReadError as exc:
                files.append({**base, "status": "unreadable", "detail": str(exc)})
                log.append(f"{item.name}: could not be read: {exc}")
                continue
            except (ReconciliationError, SchemaDriftError, duckdb.Error) as exc:
                files.append({**base, "status": "failed", "detail": f"{exc.__class__.__name__}: {exc}"})
                log.append(f"{item.name}: load rolled back: {exc}")
                continue
            seen_this_run[item.sha256] = item.name
            files.append(entry)
            loaded_count += 1
            if cfg.stop_after_files is not None and loaded_count >= cfg.stop_after_files:
                raise SimulatedInterruption(f"stopped on purpose after {loaded_count} file(s)")

        for item in unmatched:
            files.append({"file": item.name, "origin": item.origin, "dataset": None, "format": item.fmt,
                          "size_bytes": item.size, "sha256": item.sha256, "status": "unrecognized",
                          "detail": item.note})

        checks = [c.as_dict() for c in dataset_checks(wh.con, contracts, wh.known_datasets())]
        for f in files:
            if f.get("status") == "loaded" and f["rows_read"] != f["rows_loaded"] + f["rows_quarantined"] + f["exact_duplicates_removed"]:
                checks.append({"dataset": f["dataset"], "name": "file_balance", "status": "fail", "detail": f["file"]})
        summary = build_summary(run_id, started_at, time.perf_counter() - started, cfg, project, contracts,
                                files, api_results, checks, wh.table_counts(), salt_source, log, interrupted)
        quarantine_rows = {f["file"]: f.pop("_quarantine_rows") for f in files if "_quarantine_rows" in f}
        wh.finish_run(run_id, summary["status"], summary)
    except BaseException:
        # Leave the run marked 'running'; the next run reports it as interrupted.
        wh.close()
        raise
    wh.close()

    if cfg.write_reports:
        from .report import write_reports
        summary["outputs"] = write_reports(summary, contracts, quarantine_rows, cfg.out_dir, project)
    return summary


def build_summary(run_id, started_at, seconds, cfg, project, contracts, files, api_results, checks,
                  table_counts, salt_source, log, interrupted) -> dict[str, Any]:
    datasets: dict[str, dict[str, Any]] = {}
    counters = ("files_received", "files_loaded", "files_skipped", "files_failed", "rows_read", "rows_loaded",
                "rows_inserted", "rows_updated", "rows_quarantined", "exact_duplicates_removed")
    for c in contracts:
        datasets[c.dataset] = defaultdict(int, {k: 0 for k in counters})
        datasets[c.dataset]["reason_counts"] = Counter()
    for f in files:
        ds = f.get("dataset")
        if not ds:
            continue
        d = datasets[ds]
        d["files_received"] += 1
        if f["status"] == "loaded":
            d["files_loaded"] += 1
            for k in ("rows_read", "rows_loaded", "rows_inserted", "rows_updated", "rows_quarantined",
                      "exact_duplicates_removed"):
                d[k] += f[k]
            d["reason_counts"].update(f["reason_counts"])
        elif f["status"].startswith("skipped"):
            d["files_skipped"] += 1
        else:
            d["files_failed"] += 1
    for ds, d in datasets.items():
        d["rows_in_table"] = table_counts.get(ds, 0)
        d["reason_counts"] = dict(sorted(d["reason_counts"].items()))
    datasets = {k: dict(v) for k, v in datasets.items()}

    totals = Counter()
    for d in datasets.values():
        for k, v in d.items():
            if isinstance(v, int):
                totals[k] += v

    failed_checks = [c for c in checks if c["status"] == "fail"]
    problems = (failed_checks or any(f["status"] in ("failed", "unreadable") for f in files)
                or any(a["status"] == "incomplete" for a in api_results))
    status = "completed_with_issues" if problems else "completed"
    pii = {
        "salt_source": salt_source,
        "hashed_columns": [f"{c.dataset}.{col.name} -> {col.target_name}" for c in contracts for col in c.pii_columns if col.pii == "hash"],
        "masked_columns": [f"{c.dataset}.{col.name} -> {col.target_name}" for c in contracts for col in c.pii_columns if col.pii == "mask"],
    }
    return {
        "run_id": run_id,
        "status": status,
        "started_at": started_at.isoformat().replace("+00:00", "Z"),
        "duration_seconds": round(seconds, 2),
        "customer": project.get("customer_name"),
        "tool_version": __version__,
        "environment": {"python": platform.python_version(), "duckdb": duckdb.__version__},
        "inputs": {"drop_dir": str(cfg.drop_dir), "database": str(cfg.db_path), "api_base": cfg.api_base},
        "totals": dict(totals),
        "datasets": datasets,
        "files": files,
        "api": api_results,
        "checks": checks,
        "pii": pii,
        "interrupted_runs_found": interrupted,
        "log": log,
    }
