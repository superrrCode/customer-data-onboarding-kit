"""Data contracts: one YAML file per dataset describing what a good row looks like.

The contract is the single place where we write down what we agreed with the
customer: column names (and the aliases they actually send), types, which
fields are required, the unique key, allowed values, and which columns are
personal data that must never be stored as-is.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SUPPORTED_TYPES = {"string", "integer", "decimal", "boolean", "date", "timestamp"}
PII_MODES = {"hash", "mask"}
# Table and column names end up inside SQL statements, so they are restricted
# to plain identifiers. Anything else is rejected when the contract is loaded.
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]{0,62}$")

COLUMN_KEYS = {
    "type", "required", "aliases", "allowed", "min", "max", "pattern", "formats",
    "pii", "scale", "lowercase", "uppercase", "max_null_rate", "description",
}
CONTRACT_KEYS = {
    "dataset", "description", "load_order", "file_patterns", "primary_key",
    "columns", "foreign_keys", "api",
}
DEFAULT_DATE_FORMATS = ["%Y-%m-%d"]


class ContractError(ValueError):
    """The contract file itself is wrong (not the customer's data)."""


def normalize_header(name: Any) -> str:
    """'Customer ID ' -> 'customer_id', 'E-Mail' -> 'e_mail'."""
    text = str(name).strip().lower()
    text = re.sub(r"[^0-9a-z]+", "_", text)
    return text.strip("_")


@dataclass
class Column:
    name: str
    type: str = "string"
    required: bool = False
    aliases: list[str] = field(default_factory=list)
    allowed: list[Any] | None = None
    min: float | None = None
    max: float | None = None
    pattern: str | None = None
    formats: list[str] = field(default_factory=list)
    pii: str | None = None
    scale: int = 2
    lowercase: bool = False
    uppercase: bool = False
    max_null_rate: float | None = None
    description: str = ""

    @property
    def target_name(self) -> str:
        """Column name in the warehouse. Hashed/masked columns say so in their name."""
        if self.pii == "hash":
            return f"{self.name}_sha256"
        if self.pii == "mask":
            return f"{self.name}_masked"
        return self.name

    @property
    def stored_type(self) -> str:
        """Type as stored: hashed and masked values are always text."""
        return "string" if self.pii else self.type


@dataclass
class Contract:
    dataset: str
    columns: dict[str, Column]
    primary_key: list[str]
    file_patterns: list[str]
    description: str = ""
    load_order: int = 100
    foreign_keys: list[dict[str, str]] = field(default_factory=list)
    api: dict[str, Any] | None = None
    path: Path | None = None

    @property
    def pii_columns(self) -> list[Column]:
        return [c for c in self.columns.values() if c.pii]

    def matches(self, filename: str) -> bool:
        name = filename.lower()
        return any(fnmatch.fnmatch(name, p.lower()) for p in self.file_patterns)

    def map_headers(self, headers: list[str]) -> "HeaderMapping":
        """Work out which incoming header feeds which contract column."""
        alias_index: dict[str, str] = {}
        for col in self.columns.values():
            for alias in col.aliases:
                alias_index[normalize_header(alias)] = col.name

        mapping: dict[str, str] = {}
        aliased: list[tuple[str, str]] = []
        unknown: list[str] = []
        conflicts: list[str] = []
        taken: dict[str, str] = {}
        for raw in headers:
            norm = normalize_header(raw)
            if norm in self.columns:
                target = norm
            elif norm in alias_index:
                target = alias_index[norm]
            else:
                unknown.append(raw)
                continue
            if target in taken:
                conflicts.append(f"'{raw}' and '{taken[target]}' both map to {target}; using '{taken[target]}'")
                continue
            taken[target] = raw
            mapping[raw] = target
            if raw != target:
                # Either a real alias (e_mail -> email) or just case/spacing
                # ("Customer ID" -> customer_id). Both are reported, neither is an error.
                aliased.append((raw, target))

        present = set(mapping.values())
        missing_required = [c.name for c in self.columns.values() if c.required and c.name not in present]
        missing_optional = [c.name for c in self.columns.values() if not c.required and c.name not in present]
        return HeaderMapping(mapping, aliased, unknown, conflicts, missing_required, missing_optional)


@dataclass
class HeaderMapping:
    mapping: dict[str, str]
    aliased: list[tuple[str, str]]
    unknown: list[str]
    conflicts: list[str]
    missing_required: list[str]
    missing_optional: list[str]


def _parse_column(name: str, spec: Any, where: str) -> Column:
    if not IDENTIFIER.match(name):
        raise ContractError(f"{where}: column name '{name}' must be lower_snake_case")
    spec = spec or {}
    if not isinstance(spec, dict):
        raise ContractError(f"{where}: column '{name}' must be a mapping")
    extra = set(spec) - COLUMN_KEYS
    if extra:
        raise ContractError(f"{where}: column '{name}' has unknown keys {sorted(extra)}")
    col = Column(name=name, **{k: v for k, v in spec.items()})
    if col.type not in SUPPORTED_TYPES:
        raise ContractError(f"{where}: column '{name}' has unsupported type '{col.type}'")
    if col.pii is not None and col.pii not in PII_MODES:
        raise ContractError(f"{where}: column '{name}' pii must be one of {sorted(PII_MODES)}")
    if col.pii and col.type != "string":
        raise ContractError(f"{where}: PII column '{name}' must be type string")
    if col.pattern:
        try:
            re.compile(col.pattern)
        except re.error as exc:
            raise ContractError(f"{where}: column '{name}' pattern is invalid: {exc}") from exc
    if col.type == "date" and not col.formats:
        col.formats = list(DEFAULT_DATE_FORMATS)
    if col.max_null_rate is not None and not 0 <= col.max_null_rate <= 1:
        raise ContractError(f"{where}: column '{name}' max_null_rate must be between 0 and 1")
    col.aliases = [str(a) for a in (col.aliases or [])]
    return col


def parse_contract(data: Any, path: Path | None = None) -> Contract:
    where = str(path) if path else "contract"
    if not isinstance(data, dict):
        raise ContractError(f"{where}: top level must be a mapping")
    extra = set(data) - CONTRACT_KEYS
    if extra:
        raise ContractError(f"{where}: unknown keys {sorted(extra)}")
    dataset = data.get("dataset")
    if not isinstance(dataset, str) or not IDENTIFIER.match(dataset):
        raise ContractError(f"{where}: 'dataset' must be a lower_snake_case name")
    raw_cols = data.get("columns")
    if not isinstance(raw_cols, dict) or not raw_cols:
        raise ContractError(f"{where}: 'columns' must be a non-empty mapping")
    columns = {name: _parse_column(name, spec, where) for name, spec in raw_cols.items()}

    pk = data.get("primary_key")
    if isinstance(pk, str):
        pk = [pk]
    if not pk or not all(k in columns for k in pk):
        raise ContractError(f"{where}: 'primary_key' must list existing columns")
    for k in pk:
        if columns[k].pii:
            raise ContractError(f"{where}: primary key column '{k}' cannot be PII")
        columns[k].required = True

    fks = data.get("foreign_keys") or []
    for fk in fks:
        if not isinstance(fk, dict) or fk.get("column") not in columns:
            raise ContractError(f"{where}: foreign key needs an existing 'column'")
        ref = str(fk.get("references", ""))
        if not re.match(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$", ref):
            raise ContractError(f"{where}: foreign key 'references' must look like dataset.column")

    patterns = data.get("file_patterns") or [f"{dataset}*"]
    api = data.get("api")
    if api is not None:
        if not isinstance(api, dict) or not str(api.get("path", "")).startswith("/"):
            raise ContractError(f"{where}: 'api.path' must start with '/'")
        api.setdefault("page_size", 100)

    return Contract(
        dataset=dataset,
        columns=columns,
        primary_key=list(pk),
        file_patterns=[str(p) for p in patterns],
        description=str(data.get("description", "")),
        load_order=int(data.get("load_order", 100)),
        foreign_keys=list(fks),
        api=api,
        path=path,
    )


def load_contracts(directory: Path) -> list[Contract]:
    """Load every *.yaml in the folder except files starting with '_'."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ContractError(f"contracts folder not found: {directory}")
    contracts = []
    for path in sorted(directory.glob("*.y*ml")):
        if path.name.startswith("_"):
            continue
        with path.open("r", encoding="utf-8") as fh:
            contracts.append(parse_contract(yaml.safe_load(fh), path))
    if not contracts:
        raise ContractError(f"no contracts found in {directory}")
    names = [c.dataset for c in contracts]
    if len(names) != len(set(names)):
        raise ContractError(f"duplicate dataset names in {directory}: {names}")
    return sorted(contracts, key=lambda c: (c.load_order, c.dataset))


def load_project(directory: Path) -> dict[str, Any]:
    """Optional _project.yaml with the customer's display name and contact info."""
    path = Path(directory) / "_project.yaml"
    project = {"customer_name": "Customer", "platform_name": "the platform", "contact_name": "the onboarding team"}
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            project.update(yaml.safe_load(fh) or {})
    return project
