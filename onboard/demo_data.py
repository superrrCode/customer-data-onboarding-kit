"""Deterministic messy demo data for a fictional retailer, Larkspur & Pine Home Goods.

Every person, email and phone number here is made up. Emails use the reserved
example.com domain and phone numbers use ranges set aside for fiction.

Each planted problem goes into a row that has no other problem, so the counts
in planted_problems.json are exactly what a correct run should report.
"""
from __future__ import annotations

import json
import random
import shutil
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

FIRST = ["José", "Zoë", "Siân", "Renée", "Søren", "François", "Chloé", "Ananya", "Arjun", "Meera", "Liam",
         "Olivia", "Noah", "Emma", "Fatima", "Omar", "Kenji", "Aiko", "Mateo", "Lucía", "Björn", "Ingrid",
         "Priya", "Rahul", "Grace", "Ethan", "Nuala", "Thabo"]
LAST = ["García", "Müller", "O'Brien", "Nair", "Menon", "Smith", "Dubois", "Rossi", "Kowalski", "Tanaka",
        "Haddad", "Johansson", "Pillai", "Silva", "Novak", "Byrne", "Okafor", "Lindqvist"]
# Only in the UTF-8 export: characters that latin-1 can't hold.
EU_FIRST = ["Łukasz", "Zofia", "Ondřej", "Agnieszka", "Dvořák", "Małgorzata", "Jiří", "Kateřina"]
COUNTRIES = ["IN", "US", "GB", "DE", "FR", "ES", "IE", "AE", "AU", "CA"]
TIERS = ["bronze", "silver", "gold", "platinum"]
CATEGORIES = ["furniture", "lighting", "textiles", "kitchen", "decor", "outdoor"]
NOUNS = ["Oak Side Table", "Linen Throw", "Brass Lamp", "Stoneware Mug", "Wool Rug", "Cedar Planter",
         "Glass Carafe", "Rattan Chair", "Cotton Cushion", "Copper Pan", "Ceramic Vase", "Pine Shelf"]
STATUSES = ["placed", "paid", "shipped", "delivered", "cancelled", "refunded"]
REASONS = ["damaged", "wrong_item", "changed_mind", "late_delivery", "other"]


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower().replace("'", "")


def _phone(rng: random.Random) -> str:
    if rng.random() < 0.5:
        return f"+1-555-01{rng.randint(0, 99):02d}"          # US numbers reserved for fiction
    return f"+44 7700 900{rng.randint(0, 999):03d}"          # UK range reserved for drama


def _rand_date(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, (end - start).days))


def _take(rng: random.Random, pool: list[int], counts: dict[str, int]) -> dict[str, list[int]]:
    """Pick disjoint row indices for each planted problem."""
    picked = rng.sample(pool, sum(counts.values()))
    out, i = {}, 0
    for name, n in counts.items():
        out[name] = picked[i:i + n]
        i += n
    return out


def _write_csv(path: Path, header: list[str], rows: list[list[Any]], delimiter: str, encoding: str) -> None:
    import csv
    with path.open("w", newline="", encoding=encoding) as fh:
        w = csv.writer(fh, delimiter=delimiter)
        w.writerow(header)
        w.writerows(rows)


def generate(workdir: Path, seed: int = 42, scale: float = 1.0) -> dict[str, Any]:
    """Write the drop folder under workdir/drop and return the planted-problem counts."""
    rng = random.Random(seed)
    workdir = Path(workdir)
    drop = workdir / "drop"
    if drop.exists():
        shutil.rmtree(drop)
    drop.mkdir(parents=True)
    planted: dict[str, Any] = {}

    # ------------------------------------------------------------ customers (main, latin-1, comma)
    n_main = max(60, int(800 * scale))
    header = ["customer_id", "full_name", "email", "phone", "signup_date", "country", "loyalty_tier"]
    rows: list[list[Any]] = []
    for i in range(n_main):
        cid = 10001 + i
        first, last = rng.choice(FIRST), rng.choice(LAST)
        name = f"{first} {last}"
        if rng.random() < 0.05:
            name = f"  {name} "
        signup = _rand_date(rng, date(2022, 1, 1), date(2026, 11, 30))
        signup_text = signup.strftime("%d/%m/%Y") if rng.random() < 0.1 else signup.isoformat()
        country = rng.choice(COUNTRIES)
        if rng.random() < 0.05:
            country = country.lower()
        tier = rng.choice(TIERS)
        if rng.random() < 0.05:
            tier = tier.upper()
        phone = _phone(rng) if rng.random() > 0.1 else ""
        email = f"{_ascii(first)}.{_ascii(last)}{cid}@example.com"
        if rng.random() < 0.05:
            email = email.capitalize()
        rows.append([cid, name, email, phone, signup_text, country, tier])

    p = _take(rng, list(range(n_main)), {"no_email": 6, "bad_email": 3, "bad_date": 5, "bad_country": 3,
                                         "no_name": 2, "dup_conflict_src": 4, "dup_exact_src": 3})
    for i in p["no_email"]:
        rows[i][2] = ""
    for i, bad in zip(p["bad_email"], ["maria.at.example.com", "noemail@", "two@@example.com"]):
        rows[i][2] = bad
    for i, bad in zip(p["bad_date"], ["31/02/2026", "2026-13-01", "yesterday", "12/31/2025", "0000-00-00"]):
        rows[i][4] = bad
    for i, bad in zip(p["bad_country"], ["XX", "Atlantis", "U.S."]):
        rows[i][5] = bad
    for i in p["no_name"]:
        rows[i][1] = "   "
    extra = []
    for i in p["dup_conflict_src"]:
        copy = list(rows[i])
        copy[3] = _phone(rng)
        copy[1] = copy[1].strip() + " Jr"
        extra.append(copy)
    for i in p["dup_exact_src"]:
        extra.append(list(rows[i]))
    rows += extra
    bad_main = set(sum((p[k] for k in ("no_email", "bad_email", "bad_date", "bad_country", "no_name")), []))
    good_main_ids = [10001 + i for i in range(n_main) if i not in bad_main]
    main_path = drop / "customers_2026-12-01.csv"
    _write_csv(main_path, header, rows, ",", "latin-1")
    # The customer re-uploaded the same export under another name.
    shutil.copyfile(main_path, drop / "customers_2026-12-01_copy.csv")

    # ------------------------------------------------- customers (EU export, UTF-8, semicolons, renamed cols)
    n_eu = max(25, int(250 * scale))
    eu_header = ["Customer ID", "customer_name", "e_mail", "phone", "signup_date", "country", "marketing_opt_in"]
    eu_rows = []
    for i in range(n_eu):
        cid = 20001 + i
        first, last = rng.choice(EU_FIRST + FIRST), rng.choice(LAST)
        eu_rows.append([cid, f"{first} {last}", f"{_ascii(first)}.{_ascii(last)}{cid}@example.org",
                        _phone(rng), _rand_date(rng, date(2023, 1, 1), date(2026, 11, 30)).isoformat(),
                        rng.choice(["DE", "FR", "ES", "IE"]), rng.choice(["yes", "no"])])
    pe = _take(rng, list(range(n_eu)), {"bad_date": 2, "no_email": 1})
    for i, bad in zip(pe["bad_date"], ["2026-02-30", "15.03.2025"]):
        eu_rows[i][4] = bad
    for i in pe["no_email"]:
        eu_rows[i][2] = "NULL"
    # Five customers who also appear in the main file, with a newer phone number.
    overlap_ids = rng.sample(good_main_ids, 5)
    by_id = {r[0]: r for r in rows[:n_main]}
    for cid in overlap_ids:
        r = by_id[cid]
        eu_rows.append([cid, r[1].strip(), r[2], _phone(rng), r[4], r[5].upper(), "no"])
    _write_csv(drop / "customers_eu_export.csv", eu_header, eu_rows, ";", "utf-8")
    bad_eu = set(pe["bad_date"] + pe["no_email"])
    good_customer_ids = good_main_ids + [20001 + i for i in range(n_eu) if i not in bad_eu]
    planted["customers"] = {
        "rows_read": len(rows) + len(eu_rows),
        "MISSING_REQUIRED": 6 + 2 + 1, "BAD_FORMAT": 3, "BAD_DATE": 5 + 2, "NOT_ALLOWED": 3, "DUPLICATE_KEY": 4,
        "exact_duplicates": 3, "updated_rows": 5, "rows_in_table": len(good_customer_ids),
    }

    # ---------------------------------------------------------------------- orders (JSON Lines)
    n_orders = max(200, int(3000 * scale))
    orders = []
    for i in range(n_orders):
        ts = datetime(2026, 12, 1) + timedelta(minutes=rng.randint(0, 27 * 24 * 60))
        amount: Any = round(rng.uniform(8, 900), 2)
        roll = rng.random()
        if roll < 0.10:
            amount = f"{amount:.2f}"
        elif roll < 0.12:
            amount = f"${amount + 1000:,.2f}"
        orders.append({
            "order_id": 500001 + i,
            "customer_id": rng.choice(good_customer_ids),
            "ordered_at": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "amount": amount,
            "currency": rng.choice(["USD", "GBP", "EUR", "INR", "usd"]),
            "status": rng.choice(STATUSES + ["Shipped"]),
            "items_count": rng.randint(1, 6),
        })
    po = _take(rng, list(range(n_orders)), {
        "bad_amount": 4, "bad_items": 1, "negative": 3, "bad_status": 3, "no_ts": 3, "bad_ts": 2,
        "orphan": 7, "dup_conflict_src": 3, "dup_exact_src": 5})
    for i, bad in zip(po["bad_amount"], ["abc", "twelve", {"value": 3}, "12,50"]):
        orders[i]["amount"] = bad
    for i in po["bad_items"]:
        orders[i]["items_count"] = "2.5"
    for i in po["negative"]:
        orders[i]["amount"] = -abs(float(orders[i]["amount"]) if not isinstance(orders[i]["amount"], str) else 10.0)
    for i, bad in zip(po["bad_status"], ["shipped?", "lost", "pending_review"]):
        orders[i]["status"] = bad
    for i in po["no_ts"]:
        orders[i]["ordered_at"] = None if i % 2 else ""
    for i, bad in zip(po["bad_ts"], ["2026-12-32T10:00:00Z", "last tuesday"]):
        orders[i]["ordered_at"] = bad
    for k, i in enumerate(po["orphan"]):
        orders[i]["customer_id"] = 99001 + k
    extra = []
    for i in po["dup_conflict_src"]:
        c = dict(orders[i])
        c["status"] = "cancelled" if c["status"].lower() != "cancelled" else "paid"
        extra.append(c)
    extra += [dict(orders[i]) for i in po["dup_exact_src"]]
    lines = [json.dumps(o, ensure_ascii=False) for o in orders + extra]
    broken_at = min(len(lines) - 1, 1233)
    lines.insert(broken_at, '{"order_id": 999999, "customer_id": 10001, "ordered_at": "2026-12-05T10:00:00Z", "amount": 12.5, ')
    (drop / "orders_2026-12.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    bad_orders = set(sum((po[k] for k in ("bad_amount", "bad_items", "negative", "bad_status", "no_ts", "bad_ts")), []))
    good_order_ids = [500001 + i for i in range(n_orders) if i not in bad_orders]
    planted["orders"] = {
        "rows_read": len(lines),
        "BAD_RECORD": 1, "BAD_TYPE": 5, "OUT_OF_RANGE": 3, "NOT_ALLOWED": 3, "MISSING_REQUIRED": 3, "BAD_DATE": 2,
        "DUPLICATE_KEY": 3, "exact_duplicates": 5, "orphan_customer_refs": 7, "rows_in_table": len(good_order_ids),
    }

    # -------------------------------------------------------------- products (Parquet + JSON top-up)
    import pyarrow as pa
    import pyarrow.parquet as pq

    n_prod = max(30, int(300 * scale))
    prods = []
    for i in range(n_prod):
        prods.append({
            "sku": f"LP-{10001 + i:05d}",
            "name": f"{rng.choice(['Nordic', 'Harbour', 'Meadow', 'Ember', 'Slate'])} {rng.choice(NOUNS)}",
            "category": rng.choice(CATEGORIES + ["Lighting"]),
            "unit_price": round(rng.uniform(5, 1200), 2),
            "active": rng.random() > 0.1,
            "launched_on": _rand_date(rng, date(2019, 1, 1), date(2026, 11, 1)),
        })
    pp = _take(rng, list(range(n_prod)), {"no_sku": 2, "negative": 1, "bad_cat": 2, "dup_src": 2})
    for i in pp["no_sku"]:
        prods[i]["sku"] = None
    for i in pp["negative"]:
        prods[i]["unit_price"] = -19.99
    for i, bad in zip(pp["bad_cat"], ["lamps", "misc"]):
        prods[i]["category"] = bad
    extra = []
    for i in pp["dup_src"]:
        c = dict(prods[i])
        c["unit_price"] = round(c["unit_price"] * 1.1, 2)
        extra.append(c)
    schema = pa.schema([("sku", pa.string()), ("name", pa.string()), ("category", pa.string()),
                        ("unit_price", pa.float64()), ("active", pa.bool_()), ("launched_on", pa.date32())])
    pq.write_table(pa.Table.from_pylist(prods + extra, schema=schema), drop / "products.parquet")
    bad_prod = set(pp["no_sku"] + pp["negative"] + pp["bad_cat"])
    good_skus = [prods[i]["sku"] for i in range(n_prod) if i not in bad_prod]

    addendum = []
    for i in range(18):
        addendum.append({"sku": f"LP-{20001 + i:05d}" if i != 4 else f"lp-{20001 + i:05d}",
                         "product_name": f"Winter {rng.choice(NOUNS)}", "category": rng.choice(CATEGORIES),
                         "price": f"{rng.uniform(5, 300):.2f}", "is_active": rng.choice(["yes", "no"]),
                         "launched_on": "2026-12-15"})
    addendum[7]["is_active"] = "maybe"
    for sku in rng.sample(good_skus, 2):
        addendum.append({"sku": sku, "product_name": "Repriced item", "category": "decor",
                         "price": "9.99", "is_active": "yes", "launched_on": "2026-01-01"})
    (drop / "products_addendum.json").write_text(json.dumps(addendum, indent=2), encoding="utf-8")
    planted["products"] = {
        "rows_read": len(prods) + len(extra) + len(addendum),
        "MISSING_REQUIRED": 2, "OUT_OF_RANGE": 1, "NOT_ALLOWED": 2, "DUPLICATE_KEY": 2, "BAD_TYPE": 1,
        "exact_duplicates": 0, "updated_rows": 2, "rows_in_table": len(good_skus) + 17,
    }

    # ------------------------------------------------------------- returns (served by the mock API)
    api = api_records(seed, scale, good_order_ids)
    planted["returns"] = {
        "rows_read": len(api), "NOT_ALLOWED": 2, "MISSING_REQUIRED": 2, "BAD_DATE": 1,
        "exact_duplicates": 0, "rows_in_table": len(api) - 5,
    }

    (drop / "README_from_customer.txt").write_text(
        "Hi! Here are this month's exports. The EU file comes from our other CRM, sorry about the format.\n",
        encoding="utf-8")
    planted["files"] = {"duplicate_content": 1, "unrecognized": 1}
    (workdir / "planted_problems.json").write_text(json.dumps(planted, indent=2), encoding="utf-8")
    (workdir / "api_returns.json").write_text(json.dumps(api, indent=1), encoding="utf-8")
    return planted


def api_records(seed: int, scale: float, good_order_ids: list[int]) -> list[dict[str, Any]]:
    rng = random.Random(seed + 1)
    n = max(40, int(420 * scale))
    out = []
    for i in range(n):
        out.append({
            "return_id": f"R-{100001 + i:06d}",
            "order_id": rng.choice(good_order_ids),
            "returned_on": _rand_date(rng, date(2026, 12, 2), date(2026, 12, 28)).isoformat(),
            "reason": rng.choice(REASONS),
            "refund_amount": round(rng.uniform(5, 400), 2) if rng.random() > 0.3 else f"{rng.uniform(5, 400):.2f}",
        })
    picks = rng.sample(range(n), 5)
    out[picks[0]]["reason"] = "too_expensive"
    out[picks[1]]["reason"] = "unknown"
    out[picks[2]]["refund_amount"] = None
    out[picks[3]].pop("refund_amount")
    out[picks[4]]["returned_on"] = "2026/14/02"
    return out


def planted_reason_counts(planted: dict[str, Any]) -> dict[str, Counter]:
    codes = {"MISSING_COLUMN", "MISSING_REQUIRED", "BAD_TYPE", "BAD_DATE", "NOT_ALLOWED", "OUT_OF_RANGE",
             "BAD_FORMAT", "DUPLICATE_KEY", "BAD_RECORD"}
    return {ds: Counter({k: v for k, v in d.items() if k in codes}) for ds, d in planted.items() if ds != "files"}
