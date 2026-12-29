import json

import pyarrow as pa
import pyarrow.parquet as pq

from onboard.contract import load_contracts
from onboard.intake import detect_delimiter, discover, read_csv, read_json, read_jsonl, read_parquet

from conftest import CONTRACTS


def test_latin1_csv_is_decoded(tmp_path):
    p = tmp_path / "customers.csv"
    p.write_bytes("customer_id,full_name\n1,José Müller\n".encode("latin-1"))
    t = read_csv(p)
    assert t.encoding in ("cp1252", "latin-1")
    assert t.rows[0]["full_name"] == "José Müller"


def test_semicolon_and_ragged_rows(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("a;b;c\n1;2;3\n4;5\n\n6;7;8\n", encoding="utf-8")
    t = read_csv(p)
    assert t.delimiter == ";"
    assert [r["a"] for r in t.rows] == ["1", "6"]
    assert t.row_numbers == [2, 5]
    assert t.parse_errors == [(3, "expected 3 columns, found 2")]
    assert detect_delimiter("x,y\n") == ","


def test_jsonl_keeps_good_lines_and_reports_bad_ones(tmp_path):
    p = tmp_path / "o.jsonl"
    p.write_text('{"a": 1}\n{"a": \n[1, 2]\n{"a": 3, "b": 4}\n', encoding="utf-8")
    t = read_jsonl(p)
    assert [r["a"] for r in t.rows] == [1, 3]
    assert t.headers == ["a", "b"]
    assert [e[0] for e in t.parse_errors] == [2, 3]


def test_json_object_with_data_list(tmp_path):
    p = tmp_path / "p.json"
    p.write_text(json.dumps({"data": [{"sku": "LP-00001"}, "oops"]}), encoding="utf-8")
    t = read_json(p)
    assert len(t.rows) == 1 and t.parse_errors[0][0] == 2


def test_parquet_keeps_native_types(tmp_path):
    p = tmp_path / "p.parquet"
    pq.write_table(pa.table({"sku": ["LP-00001", None], "price": [1.5, 2.0]}), p)
    t = read_parquet(p)
    assert t.rows[1]["sku"] is None and t.rows[0]["price"] == 1.5


def test_discover_matches_contracts_and_reports_the_rest(tmp_path):
    for name in ["orders_1.jsonl", "notes.txt", "mystery.csv", ".DS_Store"]:
        (tmp_path / name).write_text("x", encoding="utf-8")
    matched, unmatched = discover([(tmp_path, "drop")], load_contracts(CONTRACTS))
    assert [(m.name, m.dataset) for m in matched] == [("orders_1.jsonl", "orders")]
    assert sorted(u.name for u in unmatched) == ["mystery.csv", "notes.txt"]
