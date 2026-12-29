import pytest

from onboard.contract import ContractError, load_contracts, normalize_header, parse_contract

from conftest import CONTRACTS


def base(**over):
    data = {
        "dataset": "people",
        "primary_key": ["id"],
        "columns": {"id": {"type": "integer"}, "email": {"type": "string", "pii": "hash", "aliases": ["E-Mail"]}},
    }
    data.update(over)
    return data


def test_repo_contracts_load_in_order():
    names = [c.dataset for c in load_contracts(CONTRACTS)]
    assert names == ["products", "customers", "orders", "returns"]


def test_primary_key_is_forced_required_and_pii_gets_target_name():
    c = parse_contract(base())
    assert c.columns["id"].required is True
    assert c.columns["email"].target_name == "email_sha256"


@pytest.mark.parametrize("bad", [
    {"dataset": "Bad Name"},
    {"primary_key": ["nope"]},
    {"columns": {"id": {"type": "money"}}},
    {"columns": {"id": {"type": "integer", "colour": "red"}}},
    {"columns": {"id": {"type": "integer"}, "x": {"type": "integer", "pii": "hash"}}},
    {"columns": {"id; DROP TABLE x": {"type": "integer"}}},
])
def test_invalid_contracts_are_rejected(bad):
    with pytest.raises(ContractError):
        parse_contract(base(**bad))


def test_header_mapping_handles_aliases_unknown_and_missing():
    c = parse_contract(base(columns={
        "id": {"type": "integer"},
        "email": {"type": "string", "aliases": ["e_mail"]},
        "city": {"type": "string", "required": True},
        "note": {"type": "string"},
    }))
    m = c.map_headers(["ID ", "E-Mail", "favourite_colour"])
    assert m.mapping == {"ID ": "id", "E-Mail": "email"}
    assert ("E-Mail", "email") in m.aliased
    assert m.unknown == ["favourite_colour"]
    assert m.missing_required == ["city"]
    assert m.missing_optional == ["note"]


def test_normalize_header():
    assert normalize_header(" Customer ID ") == "customer_id"
    assert normalize_header("E-Mail") == "e_mail"
