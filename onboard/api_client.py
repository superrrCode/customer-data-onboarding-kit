"""Client for a customer's paginated REST API.

Real customer APIs rate-limit (429), fall over (5xx) and occasionally send
half a response. The client retries those with exponential backoff and
jitter, honours Retry-After, and never retries errors that won't fix
themselves (401, 403, 404, 400).

Extraction writes each page to disk and a checkpoint after it, so if the run
dies on page 7 the next run starts at page 7 instead of page 1. When every
page is in, the pages are joined into one JSONL file in the landing area and
from there it is processed exactly like a file the customer dropped.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class ApiError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


@dataclass
class RetryPolicy:
    max_retries: int = 5
    base_delay: float = 0.25
    max_delay: float = 8.0
    timeout: float = 10.0


@dataclass
class ApiStats:
    requests: int = 0
    retries: int = 0
    pages: int = 0
    records: int = 0
    waited_seconds: float = 0.0
    status_counts: Counter = field(default_factory=Counter)
    events: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "requests": self.requests, "retries": self.retries, "pages": self.pages,
            "records": self.records, "waited_seconds": round(self.waited_seconds, 2),
            "status_counts": {str(k): v for k, v in sorted(self.status_counts.items(), key=lambda kv: str(kv[0]))},
            "events": self.events,
        }


class PagedClient:
    def __init__(self, base_url: str, token: str | None = None, policy: RetryPolicy | None = None,
                 sleep: Callable[[float], None] = time.sleep, seed: int | None = None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.policy = policy or RetryPolicy()
        self.sleep = sleep
        self.rng = random.Random(seed)
        self.stats = ApiStats()

    def backoff_delay(self, attempt: int, retry_after: float | None) -> float:
        """attempt starts at 0. 'Equal jitter': half fixed, half random, so many
        clients retrying at once don't all hit the server at the same moment."""
        if retry_after is not None:
            return min(max(retry_after, 0.0), self.policy.max_delay)
        ceiling = min(self.policy.max_delay, self.policy.base_delay * (2 ** attempt))
        return ceiling / 2 + self.rng.uniform(0, ceiling / 2)

    def get_json(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}{path}?{urllib.parse.urlencode(params)}"
        headers = {"Accept": "application/json", "User-Agent": "customer-data-onboarding-kit"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        attempt = 0
        while True:
            self.stats.requests += 1
            retry_after = None
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                            timeout=self.policy.timeout) as resp:
                    body = resp.read()
                    self.stats.status_counts[resp.status] += 1
                try:
                    payload = json.loads(body)
                    if not isinstance(payload, dict):
                        raise ValueError("response is not a JSON object")
                    return payload
                except ValueError as exc:
                    problem = f"unreadable response body ({exc.__class__.__name__})"
                    self.stats.status_counts["bad_body"] += 1
            except urllib.error.HTTPError as exc:
                self.stats.status_counts[exc.code] += 1
                if exc.code not in RETRYABLE_STATUS:
                    hint = {401: "check the API token", 403: "token lacks permission for this endpoint",
                            404: "check the endpoint path in the contract"}.get(exc.code, "not retryable")
                    raise ApiError(f"HTTP {exc.code} for {path} ({hint})", exc.code, False) from exc
                problem = f"HTTP {exc.code}"
                header = exc.headers.get("Retry-After") if exc.headers else None
                if header:
                    try:
                        retry_after = float(header)
                    except ValueError:
                        retry_after = None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                self.stats.status_counts["network_error"] += 1
                problem = f"network error: {getattr(exc, 'reason', exc)}"

            if attempt >= self.policy.max_retries:
                raise ApiError(f"gave up on {path} after {attempt + 1} attempts (last: {problem})", None, True)
            delay = self.backoff_delay(attempt, retry_after)
            self.stats.retries += 1
            self.stats.waited_seconds += delay
            self.stats.events.append(f"{problem} on {path} cursor={params.get('cursor', '-')}; retry {attempt + 1} in {delay:.2f}s")
            self.sleep(delay)
            attempt += 1


@dataclass
class ExtractResult:
    dataset: str
    status: str                 # "complete" or "incomplete"
    landing_file: Path | None
    pages: int
    records: int
    resumed_from_page: int | None
    error: str | None
    stats: dict[str, Any]


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def extract_to_landing(client: PagedClient, dataset: str, api: dict[str, Any],
                       landing_dir: Path, state_dir: Path, max_pages: int = 10_000) -> ExtractResult:
    state_dir = Path(state_dir) / dataset
    pages_dir = state_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = state_dir / "checkpoint.json"
    if checkpoint_path.exists():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        resumed = checkpoint["pages_done"] + 1 if checkpoint["pages_done"] else None
    else:
        checkpoint = {"dataset": dataset, "path": api["path"], "next_cursor": None, "pages_done": 0, "records": 0}
        resumed = None
    if resumed:
        client.stats.events.append(f"resuming {dataset} from page {resumed} (checkpoint found)")

    seen_cursors: set[str] = set()
    cursor = checkpoint["next_cursor"]
    error = None
    try:
        while True:
            if checkpoint["pages_done"] >= max_pages:
                raise ApiError(f"stopped after {max_pages} pages; is the API looping?")
            params: dict[str, Any] = {"limit": api.get("page_size", 100)}
            if cursor:
                if cursor in seen_cursors:
                    raise ApiError(f"API returned cursor {cursor!r} twice; stopping to avoid a loop")
                seen_cursors.add(cursor)
                params["cursor"] = cursor
            body = client.get_json(api["path"], params)
            data = body.get("data")
            if not isinstance(data, list):
                raise ApiError("response has no 'data' list")
            page_no = checkpoint["pages_done"] + 1
            _write_atomic(pages_dir / f"page_{page_no:05d}.jsonl",
                          "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in data))
            cursor = body.get("next_cursor")
            checkpoint.update(pages_done=page_no, records=checkpoint["records"] + len(data), next_cursor=cursor)
            _write_atomic(checkpoint_path, json.dumps(checkpoint, indent=2))
            client.stats.pages += 1
            client.stats.records += len(data)
            if not cursor:
                break
    except ApiError as exc:
        error = str(exc)

    if error:
        return ExtractResult(dataset, "incomplete", None, checkpoint["pages_done"], checkpoint["records"],
                             resumed, error, client.stats.as_dict())

    landing_dir = Path(landing_dir)
    landing_dir.mkdir(parents=True, exist_ok=True)
    landing = landing_dir / f"{dataset}_api.jsonl"
    parts = [(pages_dir / f"page_{i:05d}.jsonl").read_text(encoding="utf-8")
             for i in range(1, checkpoint["pages_done"] + 1)]
    _write_atomic(landing, "".join(parts))
    shutil.rmtree(state_dir)  # extraction finished; next run starts a fresh snapshot
    return ExtractResult(dataset, "complete", landing, checkpoint["pages_done"], checkpoint["records"],
                         resumed, None, client.stats.as_dict())
