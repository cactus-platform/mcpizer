import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from mcpizer.cactus import Cactus, Failed

ANSWERS = {
    "/api/v1/me": (200, {"data": {"user": "ada"}}),
    "/api/v1/repositories/x": (403, {"error": {"code": "forbidden", "message": "This token cannot do that"}}),
    "/api/v1/env/x/prod/A": (400, {"error": {"code": "reserved_name", "message": "Names are reserved"}}),
    "/call/p/prod/hidden": (404, {"error": {"code": "route_not_found", "message": "no such route"}}),
    "/call/p/prod/busy": (429, {"error": {"code": "too_many_requests", "message": "x"}}),
    "/call/p/prod/slow": (504, {"error": {"code": "timeout", "message": "x"}}),
    "/call/p/prod/broken": (500, {"error": {"code": "internal", "message": "secret detail"}}),
    "/call/p/prod/refuses": (400, {"error": "send a text"}),
    "/call/p/prod/a%2Fb": (200, [1]),
}


@pytest.fixture
def cactus(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.path, self.headers.get("X-Cactus-Token")))
            status, body = ANSWERS.get(self.path, (200, "text"))
            self.send_response(status)
            self.send_header("X-Cactus-Invocation-Id", "i-1")
            self.end_headers()
            self.wfile.write(b"not json" if body == "text" else json.dumps(body).encode())

        do_POST = do_DELETE = do_GET

        def log_message(self, *_):
            pass

    seen = []
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("CACTUS_API", f"http://127.0.0.1:{server.server_port}")
    c = Cactus("cact_test")
    c.seen = seen
    yield c
    server.shutdown()


def test_requests(cactus):
    assert cactus.api("GET", "/me") == {"user": "ada"}
    assert cactus.call("p", "prod", "a/b", {}) == [1]
    assert {token for _, token in cactus.seen} == {"cact_test"}


@pytest.mark.parametrize("function, message", [
    ("hidden", "no such function, or not allowed"), ("busy", "busy, try again"), ("slow", "may still have run"),
    ("broken", r"^failed \(invocation i-1\)$"), ("refuses", "send a text"), ("text", "not JSON"),
])
def test_failed_calls(cactus, function, message):
    with pytest.raises(Failed, match=message):
        cactus.call("p", "prod", function, {})


def test_failed_requests(cactus, monkeypatch):
    with pytest.raises(Failed, match="^not allowed$"):
        cactus.api("DELETE", "/repositories/x")
    with pytest.raises(Failed, match="Names are reserved"):
        cactus.api("DELETE", "/env/x/prod/A")
    monkeypatch.setenv("CACTUS_API", "http://127.0.0.1:1")
    with pytest.raises(Failed, match="cannot be reached"):
        cactus.api("GET", "/me")
