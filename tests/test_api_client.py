import json

import pytest

from onboard.api_client import ApiError, PagedClient, RetryPolicy, extract_to_landing
from onboard.mock_api import DEMO_TOKEN, MockApiServer, MockApiState, decode_cursor

RECORDS = [{"return_id": f"R-{i:06d}", "n": i} for i in range(1, 121)]
API = {"path": "/v1/returns", "page_size": 25}


def client(server, sleeps, **kw):
    return PagedClient(server.base_url, DEMO_TOKEN, RetryPolicy(**kw), sleep=sleeps.append, seed=1)


def read_landing(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_retries_429_500_and_bad_body_then_gets_everything(tmp_path):
    state = MockApiState({"returns": RECORDS}, failure_plan={1: 429, 2: 500, 3: "garbage", 6: 503}, retry_after=1.5)
    sleeps = []
    with MockApiServer(state) as srv:
        c = client(srv, sleeps)
        res = extract_to_landing(c, "returns", API, tmp_path / "landing", tmp_path / "state")
    assert res.status == "complete" and res.pages == 5
    assert read_landing(res.landing_file) == [dict(sorted(r.items())) for r in RECORDS]
    assert c.stats.retries == 4
    assert sleeps[0] == 1.5                       # Retry-After header honoured
    assert all(0 < s <= 8 for s in sleeps)
    assert not (tmp_path / "state" / "returns").exists()   # checkpoint cleaned up


def test_401_is_not_retried(tmp_path):
    state = MockApiState({"returns": RECORDS}, token="something-else")
    with MockApiServer(state) as srv:
        c = client(srv, [])
        with pytest.raises(ApiError) as exc:
            c.get_json("/v1/returns", {"limit": 10})
    assert exc.value.status == 401 and c.stats.requests == 1


def test_gives_up_after_max_retries():
    state = MockApiState({"returns": RECORDS}, failure_plan={i: 503 for i in range(1, 20)})
    with MockApiServer(state) as srv:
        c = client(srv, [], max_retries=3)
        with pytest.raises(ApiError) as exc:
            c.get_json("/v1/returns", {"limit": 10})
    assert exc.value.retryable and c.stats.requests == 4


def test_backoff_grows_and_stays_capped():
    c = PagedClient("http://x", policy=RetryPolicy(base_delay=0.5, max_delay=4), seed=3)
    for attempt in range(8):
        ceiling = min(4, 0.5 * 2 ** attempt)
        assert ceiling / 2 <= c.backoff_delay(attempt, None) <= ceiling
    assert c.backoff_delay(0, 100) == 4          # a huge Retry-After is capped too


def test_outage_mid_extraction_resumes_from_checkpoint(tmp_path):
    state = MockApiState({"returns": RECORDS}, outage_after_pages=2)
    with MockApiServer(state) as srv:
        first = extract_to_landing(client(srv, [], max_retries=2), "returns", API,
                                   tmp_path / "landing", tmp_path / "state")
        assert first.status == "incomplete" and first.pages == 2 and first.landing_file is None
        assert (tmp_path / "state" / "returns" / "checkpoint.json").exists()

        state.outage_after_pages = None              # the customer's API is back
        log_start = len(state.log)
        second = extract_to_landing(client(srv, []), "returns", API, tmp_path / "landing", tmp_path / "state")

    assert second.status == "complete" and second.resumed_from_page == 3
    first_cursor = state.log[log_start][2]
    assert decode_cursor(first_cursor) == 50        # page 3, not page 1
    rows = read_landing(second.landing_file)
    assert len(rows) == 120 and len({r["return_id"] for r in rows}) == 120
