import json

import pytest
from conftest import FakeCactus, function, marked

from mcpizer import protocol, server

META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}


def modern(method, name=None, headers=None, meta=META, **params):
    sent = {"mcp-protocol-version": "2026-07-28", "mcp-method": method, **({"mcp-name": name} if name else {}), **(headers or {})}
    if name:
        params = {"name": name, **params}
    return post({"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}}, sent)


def legacy(method, headers=None, **params):
    return post({"jsonrpc": "2.0", "id": "a", "method": method, "params": params}, {"mcp-protocol-version": "2025-11-25"} if headers is None else headers)


def post(message, headers, cactus=None, method="POST"):
    body = message if isinstance(message, bytes) else json.dumps(message).encode()
    cactus = cactus or FakeCactus(functions=[function("count", attributes=marked(), args=[("text", "string", True)])])
    return server.serve(method, headers, body, cactus)


@pytest.fixture(autouse=True)
def tools(settings):
    settings("discover: [text-tools]\ncactus_api: [ListProjects]")


def test_current_version():
    status, _, answer = modern("server/discover")
    assert status == 200 and answer["result"]["supportedVersions"] == ["2026-07-28", "2025-11-25"]
    status, _, answer = modern("tools/list")
    result = answer["result"]
    assert [t["name"] for t in result["tools"]] == ["ListProjects", "text-tools_count"]
    assert (result["resultType"], result["cacheScope"]) == ("complete", "private") and result["ttlMs"] > 0
    status, _, answer = modern("tools/call", "text-tools_count", arguments={"text": "a"})
    assert (status, answer["id"], answer["result"]["structuredContent"]) == (200, 1, {"ok": True})
    assert modern("tools/call", "text-tools_count", {"mcp-name": "=?base64?dGV4dC10b29sc19jb3VudA==?="}, arguments={"text": "a"})[0] == 200


def test_previous_version():
    _, headers, answer = legacy("initialize", {}, protocolVersion="2025-06-18", capabilities={}, clientInfo={})
    assert answer["result"]["protocolVersion"] == "2025-11-25" and "mcp-session-id" not in map(str.lower, headers)
    assert "resultType" not in legacy("tools/list")[2]["result"]
    assert legacy("ping")[2]["result"] == {}
    assert post({"jsonrpc": "2.0", "method": "notifications/initialized"}, {"mcp-protocol-version": "2025-11-25"})[::2] == (202, None)


@pytest.mark.parametrize("answer, status, code", [
    (lambda: modern("tools/list", headers={"mcp-method": "tools/call"}), 400, -32020),
    (lambda: modern("tools/list", headers={"mcp-protocol-version": "2025-11-25"}), 400, -32020),
    (lambda: modern("tools/call", "text-tools_count", {"mcp-name": "other"}), 400, -32020),
    (lambda: modern("tools/call", "text-tools_count", {"mcp-name": "=?base64?!?="}), 400, -32020),
    (lambda: legacy("tools/list", {}), 400, -32020),
    (lambda: legacy("tools/list", {"mcp-protocol-version": "2026-07-28"}), 400, -32020),
    (lambda: legacy("tools/list", {"mcp-protocol-version": "1900-01-01"}), 400, -32022),
    (lambda: modern("tools/list", headers={"mcp-protocol-version": "2027-01-01"}, meta={**META, "io.modelcontextprotocol/protocolVersion": "2027-01-01"}), 400, -32022),
    (lambda: modern("resources/list"), 404, -32601),
    (lambda: modern("initialize"), 404, -32601),
    (lambda: modern("tools/call", "nothing"), 400, -32602),
    (lambda: modern("tools/call", "text-tools_count", arguments=[1]), 400, -32602),
    (lambda: post(b"{", {}), 400, -32700),
    (lambda: post(b"\xff", {}), 400, -32700),
    (lambda: post(b"[" * 100_000, {}), 400, -32700),
    (lambda: post([], {}), 400, -32600),
    (lambda: post({"jsonrpc": "2.0", "id": None, "method": "ping"}, {}), 400, -32600),
    (lambda: post({"jsonrpc": "2.0", "id": True, "method": "ping"}, {}), 400, -32600),
    (lambda: post({"id": 1, "method": "ping"}, {}), 400, -32600),
])
def test_wrong_requests(answer, status, code):
    got, _, body = answer()
    assert (got, body["error"]["code"]) == (status, code)
    if code == -32022:
        assert body["error"]["data"]["supported"] == protocol.VERSIONS


def test_who_may_ask(settings, capsys):
    request = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    status, headers, _ = post(request, {}, FakeCactus(user=""))
    assert status == 401 and "Bearer" in headers["WWW-Authenticate"]
    assert post(request, {}, method="GET")[0] == 405
    assert post(request, {"origin": "https://evil.example"})[0] == 403
    assert post(request, {"origin": "null"})[0] == 403
    settings("origins: ['https://chat.example.com']")
    assert post(request, {"origin": "https://chat.example.com", "mcp-protocol-version": "2025-11-25"})[0] == 200


def test_audit_holds_no_arguments(capsys):
    modern("tools/call", "text-tools_count", arguments={"text": "private words"})
    modern("tools/call", "text-tools_count", arguments={"txt": "private words"})
    logged = capsys.readouterr().out
    assert "private" not in logged
    first, second = [json.loads(line) for line in logged.splitlines() if line.startswith('{"audit"')]
    assert (first["user"], first["tool"], first["ok"], second["ok"]) == ("ada", "text-tools_count", True, False)


def test_results():
    encode = lambda v: protocol.Result(v).encode()  # noqa: E731
    assert encode({"é": 1})["content"][0]["text"] == '{"é": 1}'
    assert encode("text")["content"][0]["text"] == "text" and "structuredContent" not in encode([1])
    long = encode("é" * protocol.MAX_TEXT)["content"][0]["text"]
    assert long.endswith(f"[cut: {2 * protocol.MAX_TEXT} bytes, {protocol.MAX_TEXT} shown]")
    assert protocol.Result(error="no").encode()["isError"]
