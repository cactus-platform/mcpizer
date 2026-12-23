"""Cactus MCPizer: Cactus functions, and Cactus itself, as MCP tools."""

from cactuskit import Request, Response, cactuize

from mcpizer.server import serve


@cactuize()
def mcp(request: Request):
    """The MCP endpoint."""
    status, headers, body = serve(request.method, request.headers, request.body)
    return Response(body, status=status, headers=headers)
