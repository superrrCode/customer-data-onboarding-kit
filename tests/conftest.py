import json
from pathlib import Path

import pytest

from onboard.demo_data import generate
from onboard.mock_api import DEMO_TOKEN, MockApiServer, MockApiState
from onboard.pipeline import RunConfig

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "contracts"
TEST_SALT = "test-salt-123"


@pytest.fixture
def salt_env(monkeypatch):
    monkeypatch.setenv("ONBOARD_PII_SALT", TEST_SALT)
    return TEST_SALT


@pytest.fixture
def demo(tmp_path):
    """Small version of the demo dataset plus a running flaky API."""
    planted = generate(tmp_path, seed=42, scale=0.1)
    records = json.loads((tmp_path / "api_returns.json").read_text(encoding="utf-8"))
    state = MockApiState({"returns": records}, failure_plan={1: 429, 2: 500, 3: "garbage"}, retry_after=0.01)
    with MockApiServer(state) as server:
        yield {"dir": tmp_path, "planted": planted, "server": server, "records": records}


def make_config(demo, out_name="output", **overrides):
    out = demo["dir"] / out_name
    cfg = dict(
        drop_dir=demo["dir"] / "drop", contracts_dir=CONTRACTS, db_path=out / "warehouse.duckdb",
        out_dir=out, api_base=demo["server"].base_url, api_token=DEMO_TOKEN, sleep=lambda s: None,
        env={"ONBOARD_PII_SALT": TEST_SALT},
    )
    cfg.update(overrides)
    return RunConfig(**cfg)
