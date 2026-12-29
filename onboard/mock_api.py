"""A small, deliberately unreliable customer API for the demo and the tests.

GET /v1/<dataset>?limit=50&cursor=<opaque>
    -> {"data": [...], "next_cursor": "..." | null, "total": N}

It needs 'Authorization: Bearer <token>' and fails on purpose according to a
failure plan: {request_number: 429 | 500 | 503 | "garbage"}. "garbage" sends a
200 with a cut-off JSON body, which happens more often in real life than you'd
hope. outage_after_pages simulates a longer outage that outlasts the retries.
"""
from __future__ import annotations

import base64
import json
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

DEMO_TOKEN = "demo-token-not-a-secret"
DEMO_FAILURE_PLAN: dict[int, Any] = {2: 429, 4: 500, 5: "garbage", 7: 503, 9: 429}


def encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(json.dumps({"o": offset}).encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> int:
    padded = cursor + "=" * (-len(cursor) % 4)
    return int(json.loads(base64.urlsafe_b64decode(padded.encode()))["o"])


@dataclass
class MockApiState:
    datasets: dict[str, list[dict[str, Any]]]
    token: str = DEMO_TOKEN
    failure_plan: dict[int, Any] = field(default_factory=dict)
    retry_after: float = 0.1
    outage_after_pages: int | None = None
    max_limit: int = 200
    request_count: int = 0
    pages_served: int = 0
    log: list[tuple[int, int, str | None]] = field(default_factory=list)  # (request_no, status, cursor)
    lock: threading.Lock = field(default_factory=threading.Lock)


def _make_handler(state: MockApiState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep test output clean
            pass

        def _send(self, status: int, body: bytes, extra: dict[str, str] | None = None, cursor=None):
            state.log.append((state.request_count, status, cursor))
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            with state.lock:
                state.request_count += 1
                number = state.request_count
                url = urlparse(self.path)
                query = parse_qs(url.query)
                cursor = query.get("cursor", [None])[0]
                parts = url.path.strip("/").split("/")
                if len(parts) != 2 or parts[0] != "v1" or parts[1] not in state.datasets:
                    return self._send(404, b'{"error": "not found"}', cursor=cursor)
                if self.headers.get("Authorization") != f"Bearer {state.token}":
                    return self._send(401, b'{"error": "missing or wrong token"}', cursor=cursor)

                planned = state.failure_plan.get(number)
                if planned == 429:
                    return self._send(429, b'{"error": "rate limited"}', {"Retry-After": str(state.retry_after)}, cursor)
                if planned in (500, 502, 503, 504):
                    return self._send(int(planned), b'{"error": "upstream problem"}', cursor=cursor)
                if planned == "garbage":
                    return self._send(200, b'{"data": [{"return_id": "R-0', cursor=cursor)
                if state.outage_after_pages is not None and state.pages_served >= state.outage_after_pages:
                    return self._send(503, b'{"error": "maintenance"}', cursor=cursor)

                try:
                    limit = max(1, min(int(query.get("limit", ["50"])[0]), state.max_limit))
                    offset = decode_cursor(cursor) if cursor else 0
                except (ValueError, KeyError, json.JSONDecodeError):
                    return self._send(400, b'{"error": "bad cursor or limit"}', cursor=cursor)
                rows = state.datasets[parts[1]]
                page = rows[offset:offset + limit]
                nxt = encode_cursor(offset + limit) if offset + limit < len(rows) else None
                state.pages_served += 1
                body = json.dumps({"data": page, "next_cursor": nxt, "total": len(rows)}).encode()
                return self._send(200, body, cursor=cursor)

    return Handler


class MockApiServer:
    """Run the mock API in a background thread: `with MockApiServer(state) as srv: srv.base_url`."""

    def __init__(self, state: MockApiState, host: str = "127.0.0.1", port: int = 0):
        self.state = state
        self.httpd = ThreadingHTTPServer((host, port), _make_handler(state))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> "MockApiServer":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self) -> "MockApiServer":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()
