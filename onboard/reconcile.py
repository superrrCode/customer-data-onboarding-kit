"""Checks that prove the data arrived complete and correct.

Two levels:
  * per file, inside the load transaction: counts must balance and the rows
    read back from the target must have the same checksum as the rows we
    meant to load. If not, the transaction is rolled back.
  * per dataset, after the run: ledger balance against the manifest, key
    uniqueness, null rates, and orphaned foreign keys.
"""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable


class ReconciliationError(RuntimeError):
    """Raised inside a load transaction; causes a rollback."""


@dataclass
class Check:
    dataset: str
    name: str
    status: str   # pass | warn | fail
    detail: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def _canon(value: Any) -> str:
    if value is None:
        return "\x00"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def row_fingerprint(values: Iterable[Any]) -> int:
    text = "\x1f".join(_canon(v) for v in values)
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")


def rows_checksum(rows: Iterable[Iterable[Any]]) -> str:
    """Order-independent checksum: '<count>:<sum of row hashes mod 2^64>'.
    A missing, extra or changed row changes it."""
    count, total = 0, 0
    for row in rows:
        count += 1
        total = (total + row_fingerprint(row)) % (1 << 64)
    return f"{count}:{total:016x}"


def check_file_balance(rows_read: int, loaded: int, quarantined: int, exact_dupes: int) -> None:
    if rows_read != loaded + quarantined + exact_dupes:
        raise ReconciliationError(
            f"row counts don't add up: read {rows_read} != loaded {loaded} + set aside {quarantined} "
            f"+ duplicates {exact_dupes}")


def dataset_checks(con, contracts, known_datasets: set[str]) -> list[Check]:
    checks: list[Check] = []
    for c in contracts:
        table = f"main.{c.dataset}"
        if c.dataset not in known_datasets:
            continue
        total = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        inserted = con.execute(
            "SELECT coalesce(sum(rows_inserted), 0) FROM meta.manifest WHERE dataset = ?", [c.dataset]
        ).fetchone()[0]
        checks.append(Check(c.dataset, "ledger_balance", "pass" if total == inserted else "fail",
                            f"{total} rows in table, manifest says {inserted} inserted"))

        pk = ", ".join(c.primary_key)
        dupes = con.execute(
            f"SELECT count(*) FROM (SELECT {pk} FROM {table} GROUP BY {pk} HAVING count(*) > 1)"
        ).fetchone()[0]
        checks.append(Check(c.dataset, "key_unique", "pass" if dupes == 0 else "fail",
                            f"{dupes} duplicated values of ({pk})"))

        for col in c.columns.values():
            if col.max_null_rate is None or total == 0:
                continue
            nulls = con.execute(f"SELECT count(*) FROM {table} WHERE {col.target_name} IS NULL").fetchone()[0]
            rate = nulls / total
            status = "pass" if rate <= col.max_null_rate else "warn"
            checks.append(Check(c.dataset, f"null_rate:{col.target_name}", status,
                                f"{rate:.1%} empty (limit {col.max_null_rate:.0%}, {nulls} of {total})"))

        for fk in c.foreign_keys:
            ref_ds, ref_col = fk["references"].split(".")
            if ref_ds not in known_datasets:
                checks.append(Check(c.dataset, f"fk:{fk['column']}", "warn",
                                    f"can't check: {ref_ds} has not been loaded yet"))
                continue
            orphans = con.execute(
                f"SELECT DISTINCT o.{fk['column']} FROM {table} o "
                f"LEFT JOIN main.{ref_ds} r ON o.{fk['column']} = r.{ref_col} "
                f"WHERE o.{fk['column']} IS NOT NULL AND r.{ref_col} IS NULL ORDER BY 1"
            ).fetchall()
            n_rows = con.execute(
                f"SELECT count(*) FROM {table} o LEFT JOIN main.{ref_ds} r ON o.{fk['column']} = r.{ref_col} "
                f"WHERE o.{fk['column']} IS NOT NULL AND r.{ref_col} IS NULL"
            ).fetchone()[0]
            sample = ", ".join(str(r[0]) for r in orphans[:5])
            checks.append(Check(
                c.dataset, f"fk:{fk['column']}", "pass" if n_rows == 0 else "warn",
                f"{n_rows} rows have a {fk['column']} with no matching row in {ref_ds}"
                + (f" (e.g. {sample})" if sample else "")))
    return checks
