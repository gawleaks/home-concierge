import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from home_concierge.json_http import HttpError, request_json


class _Handler(BaseHTTPRequestHandler):
    """`/echo` returns the request; `/fail` returns HTTP 500; `/text` returns no JSON."""

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self._send(
            200, json.dumps({"got": json.loads(body), "auth": self.headers["Authorization"]})
        )

    def do_GET(self) -> None:
        if self.path == "/fail":
            self._send(500, "boom")
        else:
            self._send(200, "not json" if self.path == "/text" else '{"data": []}')

    def _send(self, status: int, text: str) -> None:
        self.send_response(status)
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, format: str, *args: object) -> None:
        """Keep the test output clean."""


@pytest.fixture
def url() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_get_and_post(url: str) -> None:
    assert request_json(f"{url}/models", {}, timeout=5) == {"data": []}
    assert request_json(f"{url}/echo", {"Authorization": "Bearer k"}, {"a": 1}, timeout=5) == {
        "got": {"a": 1},
        "auth": "Bearer k",
    }


@pytest.mark.parametrize(("path", "message"), [("/fail", "HTTP 500: boom"), ("/text", "not JSON")])
def test_errors(url: str, path: str, message: str) -> None:
    with pytest.raises(HttpError, match=message):
        request_json(f"{url}{path}", {}, timeout=5)


def test_connection_refused() -> None:
    with pytest.raises(HttpError, match="127.0.0.1:9"):
        request_json("http://127.0.0.1:9/models", {}, timeout=5)
