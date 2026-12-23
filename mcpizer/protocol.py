"""
MCP over HTTP: messages, versions and errors. Knows nothing about Cactus.

Two versions are spoken. In 2026-07-28 every request says its version and stands
alone. In 2025-11-25 a client starts with ``initialize``; MCPizer keeps no session
for it, which that version allows.
"""

import base64
import binascii
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

MODERN = "2026-07-28"
LEGACY = "2025-11-25"
VERSIONS = [MODERN, LEGACY]

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL = -32700, -32600, -32601, -32602, -32603
HEADER_MISMATCH, UNSUPPORTED_VERSION = -32020, -32022
_STATUS = {METHOD_NOT_FOUND: 404, INTERNAL: 500}  # the others are 400

_META = "io.modelcontextprotocol/"
TTL_MS = 10_000  # how long clients may keep the list of tools

Answer = Tuple[int, Dict[str, str], Optional[Dict[str, Any]]]


class ProtocolError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input: Dict[str, Any]
    run: Callable[[Dict[str, Any]], "Result"]
    read_only: bool = False
    destructive: bool = False

    def describe(self) -> Dict[str, Any]:
        return {"name": self.name, "description": self.description, "inputSchema": self.input,
                "annotations": {"readOnlyHint": self.read_only, "destructiveHint": self.destructive}}


@dataclass(frozen=True)
class Result:
    """What a tool answers. A failed tool is an answer too: the assistant can react."""
    value: Any = None
    error: str = ""

    def encode(self) -> Dict[str, Any]:
        if self.error:
            return {"content": [{"type": "text", "text": self.error}], "isError": True}
        text = self.value if isinstance(self.value, str) else json.dumps(self.value, ensure_ascii=False)
        size = len(text.encode("utf-8"))
        if size > MAX_TEXT:
            cut = text.encode("utf-8")[:MAX_TEXT].decode("utf-8", "ignore")
            return {"content": [{"type": "text", "text": f"{cut}\n[cut: {size} bytes, {MAX_TEXT} shown]"}], "isError": False}
        out: Dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": False}
        if isinstance(self.value, dict):  # 2025-11-25 accepts nothing else here
            out["structuredContent"] = self.value
        return out


MAX_TEXT = 256 * 1024


@dataclass
class Call:
    """One request, and what the audit log says about it."""
    method: str = ""
    tool: str = ""
    failed: bool = False


@dataclass(frozen=True)
class Server:
    name: str
    version: str
    instructions: str
    tools: Callable[[], List[Tool]] = field(repr=False)


def handle(message: Any, headers: Mapping[str, str], server: Server, call: Call) -> Answer:
    """Answers one parsed message. Header names are lower case."""
    ident = message.get("id") if isinstance(message, dict) else None
    if isinstance(ident, bool) or not isinstance(ident, (str, int)):
        ident = None
    try:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            raise ProtocolError(INVALID_REQUEST, "the body must be one JSON-RPC 2.0 request")
        call.method = message["method"]
        if "id" not in message:
            return 202, {}, None  # a notification: nothing to do for any of them
        if ident is None:
            raise ProtocolError(INVALID_REQUEST, "id must be a string or a whole number")
        params = message.get("params", {})
        if not isinstance(params, dict):
            raise ProtocolError(INVALID_PARAMS, "params must be an object")
        modern = _version(call.method, params, headers) == MODERN
        result = _run(call, params, server, modern)
    except ProtocolError as e:
        call.failed = True
        return refusal(ident, e)
    if modern:
        result = {"resultType": "complete", **result}
    return 200, {}, {"jsonrpc": "2.0", "id": ident, "result": result}


def refusal(ident: Any, e: ProtocolError) -> Answer:
    """The answer to a request that cannot be served."""
    error: Dict[str, Any] = {"code": e.code, "message": e.message}
    if e.data is not None:
        error["data"] = e.data
    body: Dict[str, Any] = {"jsonrpc": "2.0", "error": error}
    if ident is not None:
        body["id"] = ident
    return _STATUS.get(e.code, 400), {}, body


def parse(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        raise ProtocolError(PARSE_ERROR, "the body is not JSON") from None


def _version(method: str, params: Dict[str, Any], headers: Mapping[str, str]) -> str:
    meta = params.get("_meta")
    said = meta.get(_META + "protocolVersion") if isinstance(meta, dict) else None
    header = headers.get("mcp-protocol-version")
    if said is None:
        if method == "initialize" or header == LEGACY:
            return LEGACY
        if header is not None and header not in VERSIONS:
            raise _unsupported(header)
        raise ProtocolError(HEADER_MISMATCH, f"MCP-Protocol-Version and _meta must name the version. Supported: {', '.join(VERSIONS)}")
    if header != said:
        raise ProtocolError(HEADER_MISMATCH, "MCP-Protocol-Version does not match the version in _meta")
    if said != MODERN:
        raise _unsupported(said)
    if headers.get("mcp-method") != method:
        raise ProtocolError(HEADER_MISMATCH, "Mcp-Method does not match the method in the body")
    if method == "tools/call" and _decoded(headers.get("mcp-name")) != params.get("name"):
        raise ProtocolError(HEADER_MISMATCH, "Mcp-Name does not match the name in the body")
    return MODERN


def _unsupported(version: Any) -> ProtocolError:
    return ProtocolError(UNSUPPORTED_VERSION, "Unsupported protocol version", {"supported": VERSIONS, "requested": version})


def _decoded(value: Optional[str]) -> Optional[str]:
    if value is None or not (value.startswith("=?base64?") and value.endswith("?=")):
        return value
    try:
        return base64.b64decode(value[len("=?base64?"):-len("?=")], validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        raise ProtocolError(HEADER_MISMATCH, "Mcp-Name is not valid Base64") from None


def _run(call: Call, params: Dict[str, Any], server: Server, modern: bool) -> Dict[str, Any]:
    info = {"name": server.name, "version": server.version}
    fresh = {"ttlMs": TTL_MS, "cacheScope": "private"} if modern else {}  # lists depend on the person
    method = call.method
    if method == "server/discover" and modern:
        return {"supportedVersions": VERSIONS, "capabilities": {"tools": {}}, "instructions": server.instructions,
                "_meta": {_META + "serverInfo": info}, **fresh}
    if method == "initialize" and not modern:
        return {"protocolVersion": LEGACY, "capabilities": {"tools": {}}, "serverInfo": info, "instructions": server.instructions}
    if method == "ping" and not modern:
        return {}
    if method == "tools/list":
        return {"tools": [t.describe() for t in server.tools()], **fresh}
    if method == "tools/call":
        name, arguments = params.get("name"), params.get("arguments")
        if not isinstance(name, str) or not isinstance(arguments, (dict, type(None))):
            raise ProtocolError(INVALID_PARAMS, "name must be a string and arguments an object")
        tool = next((t for t in server.tools() if t.name == name), None)
        if tool is None:  # also when it exists for others
            raise ProtocolError(INVALID_PARAMS, "Unknown tool, or one you may not use")
        call.tool = name
        result = tool.run(arguments or {})
        call.failed = bool(result.error)
        return result.encode()
    raise ProtocolError(METHOD_NOT_FOUND, "Method not found")
