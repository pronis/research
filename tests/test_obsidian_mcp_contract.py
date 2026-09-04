"""Blueprint slot 5 Gap: does the Obsidian Local REST API plugin's ``/mcp/``
transport match OpenJarvis's MCP client transport?

**Answer (verified 2026-09-04, WebSearch against the plugin's own docs and
community listings — see PROGRESS.md for the line and sources): yes.** The
plugin's `/mcp/` endpoint speaks MCP **Streamable HTTP** (the transport the
2025-03-26 spec revision replaced bare SSE with): JSON-RPC over HTTP POST,
`Authorization: Bearer <api-key>`, an `Accept: application/json,
text/event-stream` request header, and a response body that may be plain
JSON or an SSE-framed `data:` line carrying the same JSON-RPC payload.
`openjarvis.mcp.transport.StreamableHTTPTransport` (this repo's only path to
OpenJarvis's MCP client) already implements exactly this contract — Bearer
auth, the dual-media `Accept` header, `Mcp-Session-Id` tracking, and an
SSE-body fallback (`_extract_json_from_sse`) — with no bridge process and no
new code. The blueprint's "verify" is closed: point `StreamableHTTPTransport`
at `http://127.0.0.1:27123/mcp/` (or the HTTPS port) with the plugin's own
API key as the bearer token.

This test does not open a live plugin (no such server runs in this sandbox,
and the real vault is never indexed by a task — hai-os RULES.md). It is a
contract test against a FAKE server this file authors, built to the plugin's
documented request/response shape, in both response encodings the plugin may
use. It fails the moment either side of the contract drifts: bump the
protocol version this fake speaks, or change what the transport sends, and
the mismatch shows here first.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler

import pytest
from openjarvis.mcp.client import MCPClient
from openjarvis.mcp.transport import StreamableHTTPTransport

API_KEY = "test-vault-api-key"
MCP_PATH = "/mcp/"

TOOLS = [
    {
        "name": "obsidian_search_notes",
        "description": "Search notes in the local Obsidian vault by keyword.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    }
]


def _result_for(method: str, req_id) -> dict:
    if method == "initialize":
        return {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "obsidian-local-rest-api", "version": "3.x"},
        }
    if method == "tools/list":
        return {"tools": TOOLS}
    raise AssertionError(f"fake plugin server: unexpected method {method!r} (id={req_id})")


def _make_handler(*, as_sse: bool, require_auth: bool) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence — pytest captures stdout otherwise
            pass

        def do_POST(self):  # noqa: N802 — stdlib method name
            if self.path != MCP_PATH:
                self.send_response(404)
                self.end_headers()
                return

            accept = self.headers.get("Accept", "")
            if "application/json" not in accept or "text/event-stream" not in accept:
                self.send_response(400)
                self.end_headers()
                return

            if require_auth and self.headers.get("Authorization") != f"Bearer {API_KEY}":
                self.send_response(401)
                self.end_headers()
                return

            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length))
            method = body["method"]
            req_id = body.get("id")

            if req_id is None:
                # A JSON-RPC notification (e.g. notifications/initialized): the
                # plugin acks with no body, same as any Streamable HTTP server.
                self.send_response(202)
                self.send_header("Mcp-Session-Id", "fake-session-1")
                self.end_headers()
                return

            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": _result_for(method, req_id),
            }
            self.send_response(200)
            self.send_header("Mcp-Session-Id", "fake-session-1")
            if as_sse:
                self.send_header("Content-Type", "text/event-stream")
                encoded = f"event: message\ndata: {json.dumps(payload)}\n\n".encode()
            else:
                self.send_header("Content-Type", "application/json")
                encoded = json.dumps(payload).encode()
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    return Handler


@pytest.mark.parametrize("as_sse", [False, True], ids=["json-body", "sse-body"])
def test_streamable_http_transport_matches_the_plugin_contract(make_server, as_sse):
    """Both response encodings the plugin may use complete the full handshake."""
    handler = _make_handler(as_sse=as_sse, require_auth=True)
    with make_server(handler) as base_url:
        transport = StreamableHTTPTransport(base_url + MCP_PATH, token=API_KEY)
        client = MCPClient(transport)
        try:
            result = client.initialize()
            assert result["protocolVersion"] == "2025-03-26"
            assert result["serverInfo"]["name"] == "obsidian-local-rest-api"

            tools = client.list_tools()
            assert [t.name for t in tools] == ["obsidian_search_notes"]
        finally:
            client.close()


def test_missing_bearer_token_is_rejected(make_server):
    """The plugin's auth gate is real — an unauthenticated client must not silently pass."""
    handler = _make_handler(as_sse=False, require_auth=True)
    with make_server(handler) as base_url:
        transport = StreamableHTTPTransport(base_url + MCP_PATH)  # no token
        client = MCPClient(transport)
        with pytest.raises(RuntimeError, match="401"):
            client.initialize()
        client.close()
