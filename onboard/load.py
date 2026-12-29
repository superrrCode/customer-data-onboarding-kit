"""Loading into DuckDB: staging table, then target table, in one transaction per file.

Layout inside the database:
  staging.<dataset>   rows of the file being loaded right now (inspectable)
  main.<dataset>      the target table, keyed by the contract's primary key
  meta.manifest       one row per processed file, keyed by content hash
  meta.quarantine     every row we set aside, PII redacted
  meta.runs           one row per run, with its status
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from .contract import Contract
from .reconcile import ReconciliationError, check_file_balance, rows_checksum
from .validate import ValidationResult

SQL_TYPES = {"string": "VARCHAR", "integer": "BIGINT", "boolean": "BOOLEAN", "date": "DATE", "timestamp": "TIMESTAMP"}
LINEAGE = [("_source_file", "VARCHAR"), ("_source_sha256", "VARCHAR"), ("_run_id", "VARCHAR"), ("_loaded_at", "TIMESTAMP")]


class SchemaDriftError(RuntimeError):
    pass


def sql_type(col) -> str:
    kind = col.stored_type
    return f"DECIMAL(18,{col.scale})" if kind == "decimal" else SQL_TYPES[kind]


def arrow_type(col) -> pa.DataType:
    kind = col.stored_type
    return {
        "string": pa.string(), "integer": pa.int64(), "boolean": pa.bool_(), "date": pa.date32(),
        "timestamp": pa.timestamp("us"), "decimal": pa.decimal128(18, col.scale),
    }[kind]


@dataclass
class LoadOutcome:
    inserted: int
    updated: int
    checksum: str


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


class Warehouse:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect(str(self.path))
        self._init_meta()

    def close(self) -> None:
        self.con.close()

    def _init_meta(self) -> None:
        self.con.execute("CREATE SCHEMA IF NOT EXISTS meta")
        self.con.execute("CREATE SCHEMA IF NOT EXISTS staging")
        self.con.execute("""
            CREATE TABLE IF NOT EXISTS meta.manifest (
                file_sha256 VARCHAR PRIMARY KEY, file_name VARCHAR, origin VARCHAR, dataset VARCHAR,
                rows_read BIGINT, rows_loaded BIGINT, rows_inserted BIGINT, rows_updated BIGINT,
                rows_quarantined BIGINT, exact_duplicates BIGINT, checksum VARCHAR,
                run_id VARCHAR, loaded_at TIMESTAMP)""")
        self.con.execute("""
            CREATE TABLE IF NOT EXISTS meta.quarantine (
                run_id VARCHAR, dataset VARCHAR, file_name VARCHAR, file_sha256 VARCHAR,
                row_number BIGINT, reason_codes VARCHAR, details VARCHAR, record_json VARCHAR)""")
        self.con.execute("""
            CREATE TABLE IF NOT EXISTS meta.runs (
                run_id VARCHAR PRIMARY KEY, started_at TIMESTAMP, finished_at TIMESTAMP,
                status VARCHAR, summary_json VARCHAR)""")

    # ------------------------------------------------------------------ runs
    def start_run(self, run_id: str) -> list[str]:
        """Mark runs that never finished as interrupted; return their ids."""
        stale = [r[0] for r in self.con.execute(
            "SELECT run_id FROM meta.runs WHERE status = 'running' ORDER BY started_at").fetchall()]
        if stale:
            self.con.execute("UPDATE meta.runs SET status = 'interrupted' WHERE status = 'running'")
        self.con.execute("INSERT INTO meta.runs VALUES (?, ?, NULL, 'running', NULL)", [run_id, now_utc()])
        return stale

    def finish_run(self, run_id: str, status: str, summary: dict[str, Any]) -> None:
        self.con.execute("UPDATE meta.runs SET finished_at = ?, status = ?, summary_json = ? WHERE run_id = ?",
                         [now_utc(), status, json.dumps(summary, default=str), run_id])

    # -------------------------------------------------------------- manifest
    def manifest_entry(self, sha256: str) -> dict[str, Any] | None:
        row = self.con.execute(
            "SELECT file_name, run_id, loaded_at, dataset FROM meta.manifest WHERE file_sha256 = ?", [sha256]
        ).fetchone()
        if not row:
            return None
        return {"file_name": row[0], "run_id": row[1], "loaded_at": str(row[2]), "dataset": row[3]}

    def known_datasets(self) -> set[str]:
        rows = self.con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'").fetchall()
        return {r[0] for r in rows}

    # ---------------------------------------------------------------- tables
    def ensure_target(self, contract: Contract) -> None:
        cols = [(c.target_name, sql_type(c)) for c in contract.columns.values()]
        existing = self.con.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position", [contract.dataset]
        ).fetchall()
        if existing:
            expected = [n for n, _ in cols] + [n for n, _ in LINEAGE]
            actual = [r[0] for r in existing]
            if actual != expected:
                raise SchemaDriftError(
                    f"main.{contract.dataset} has columns {actual} but the contract expects {expected}. "
                    "The contract changed since the table was created; migrate the table on purpose "
                    "(see RUNBOOK 'Schema drift') instead of letting the loader guess.")
            return
        ddl = ",\n  ".join(f"{n} {t}" for n, t in cols + LINEAGE)
        pk = ", ".join(contract.primary_key)
        self.con.execute(f"CREATE TABLE main.{contract.dataset} (\n  {ddl},\n  PRIMARY KEY ({pk}))")

    def _insert_from_staging(self, contract: Contract, present: list[str], lineage: list[Any]) -> None:
        """Upsert staging -> target. On conflict, only columns that were present in
        the file are updated, so a file that lacks a column never blanks it out."""
        ds = contract.dataset
        names = [c.target_name for c in contract.columns.values()]
        pk = contract.primary_key
        updatable = [n for n in present if n not in pk] + [n for n, _ in LINEAGE]
        set_clause = ", ".join(f"{n} = EXCLUDED.{n}" for n in updatable)
        self.con.execute(
            f"INSERT INTO main.{ds} ({', '.join(names + [n for n, _ in LINEAGE])}) "
            f"SELECT {', '.join(names)}, ?, ?, ?, ? FROM staging.{ds} "
            f"ON CONFLICT ({', '.join(pk)}) DO UPDATE SET {set_clause}",
            lineage,
        )

    def load_file(self, contract: Contract, file_name: str, sha256: str, origin: str, run_id: str,
                  result: ValidationResult, present_columns: list[str]) -> LoadOutcome:
        """Everything for one file happens in one transaction: staging, upsert,
        verification, quarantine rows and the manifest entry. Any failure rolls
        all of it back, so a file is either fully loaded or not loaded at all."""
        ds = contract.dataset
        cols = list(contract.columns.values())
        schema = pa.schema([pa.field(c.target_name, arrow_type(c)) for c in cols])
        batch = pa.Table.from_pylist(result.good_rows, schema=schema)
        check_cols = list(dict.fromkeys([contract.columns[k].target_name for k in contract.primary_key] + present_columns))
        expected_checksum = rows_checksum([r[n] for n in check_cols] for r in result.good_rows)
        n_good = len(result.good_rows)
        check_file_balance(result.rows_read, n_good, len(result.quarantined), result.exact_duplicates)

        self.con.begin()
        try:
            self.con.register("incoming_batch", batch)
            self.con.execute(f"CREATE OR REPLACE TABLE staging.{ds} AS SELECT * FROM incoming_batch")
            self.con.unregister("incoming_batch")
            staged = self.con.execute(f"SELECT count(*) FROM staging.{ds}").fetchone()[0]
            if staged != n_good:
                raise ReconciliationError(f"staging has {staged} rows, expected {n_good}")

            join = " AND ".join(f"t.{k} = s.{k}" for k in contract.primary_key)
            updated = self.con.execute(
                f"SELECT count(*) FROM staging.{ds} s JOIN main.{ds} t ON {join}").fetchone()[0]

            self._insert_from_staging(contract, present_columns, [file_name, sha256, run_id, now_utc()])

            loaded = self.con.execute(
                f"SELECT count(*) FROM main.{ds} WHERE _source_sha256 = ?", [sha256]).fetchone()[0]
            if loaded != n_good:
                raise ReconciliationError(f"target has {loaded} rows from this file, expected {n_good}")
            readback = self.con.execute(
                f"SELECT {', '.join(check_cols)} FROM main.{ds} WHERE _source_sha256 = ?", [sha256]).fetchall()
            actual_checksum = rows_checksum(readback)
            if actual_checksum != expected_checksum:
                raise ReconciliationError(
                    f"checksum of loaded rows {actual_checksum} != checksum of validated rows {expected_checksum}")

            if result.quarantined:
                self.con.executemany(
                    "INSERT INTO meta.quarantine VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [[run_id, ds, file_name, sha256, q.row_number, ";".join(q.reason_codes),
                      " | ".join(q.details), json.dumps(q.record, default=str, ensure_ascii=False)]
                     for q in result.quarantined])
            self.con.execute(
                "INSERT INTO meta.manifest VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [sha256, file_name, origin, ds, result.rows_read, n_good, n_good - updated, updated,
                 len(result.quarantined), result.exact_duplicates, expected_checksum, run_id, now_utc()])
            self.con.commit()
        except Exception:
            self.con.rollback()
            raise
        return LoadOutcome(inserted=n_good - updated, updated=updated, checksum=expected_checksum)

    # ----------------------------------------------------------------- reads
    def manifest_rows(self) -> list[tuple]:
        return self.con.execute(
            "SELECT dataset, file_name, rows_read, rows_inserted, rows_updated, rows_quarantined, "
            "exact_duplicates, run_id FROM meta.manifest ORDER BY loaded_at, file_name").fetchall()

    def table_counts(self) -> dict[str, int]:
        return {t: self.con.execute(f"SELECT count(*) FROM main.{t}").fetchone()[0]
                for t in sorted(self.known_datasets())}
