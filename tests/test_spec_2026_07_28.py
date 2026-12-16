"""Offline raw-wire regressions adapted from the actionstep MCP reference."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx
from mcp import Client
from mcp.types import LATEST_PROTOCOL_VERSION
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

from patlive_mcp import server

PROTOCOL_VERSION = "2026-07-28"
LEGACY_PROTOCOL_VERSION = "2025-11-25"
PROTOCOL_VERSION_META_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_CAPABILITIES_META_KEY = "io.modelcontextprotocol/clientCapabilities"
CLIENT_INFO_META_KEY = "io.modelcontextprotocol/clientInfo"
SERVER_INFO_META_KEY = "io.modelcontextprotocol/serverInfo"


@pytest.fixture(autouse=True)
def loopback_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATLIVE_MCP_HOST", "127.0.0.1")
    monkeypatch.delenv("PATLIVE_MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("PATLIVE_MCP_ALLOWED_ORIGINS", raising=False)


def _modern_request(
    method: str,
    params: dict[str, Any] | None = None,
    *,
    protocol_version: str = PROTOCOL_VERSION,
    request_id: int = 1,
) -> tuple[dict[str, str], dict[str, Any]]:
    request_params = dict(params or {})
    request_params["_meta"] = {
        PROTOCOL_VERSION_META_KEY: protocol_version,
        CLIENT_CAPABILITIES_META_KEY: {},
        CLIENT_INFO_META_KEY: {"name": "patlive-spec-test", "version": "0"},
    }
    headers = {
        "accept": "application/json, text/event-stream",
        "content-type": "application/json",
        "mcp-protocol-version": protocol_version,
        "mcp-method": method,
    }
    if method == "tools/call":
        headers["mcp-name"] = str(request_params["name"])
    return headers, {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": request_params,
    }


async def _post_modern(
    method: str,
    params: dict[str, Any] | None = None,
    *,
    protocol_version: str = PROTOCOL_VERSION,
    header_overrides: dict[str, str] | None = None,
) -> httpx.Response:
    app = server.create_serve_app()
    headers, body = _modern_request(method, params, protocol_version=protocol_version)
    if header_overrides:
        headers.update(header_overrides)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8080"
        ) as client,
    ):
        return await client.post("/mcp", headers=headers, json=body)


def _payload(response: httpx.Response) -> dict[str, Any]:
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        messages = [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        return next(message for message in messages if "id" in message)
    return response.json()


def _result(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    payload = _payload(response)
    assert payload["jsonrpc"] == "2.0"
    return payload["result"]


def test_spec_revision_is_2026_07_28() -> None:
    assert server.PROTOCOL_VERSION == PROTOCOL_VERSION
    assert LATEST_PROTOCOL_VERSION == PROTOCOL_VERSION
    assert MODERN_PROTOCOL_VERSIONS == (PROTOCOL_VERSION,)


async def test_modern_discovery_is_sessionless_and_has_identity() -> None:
    response = await _post_modern("server/discover")
    result = _result(response)
    assert "mcp-session-id" not in response.headers
    assert result["supportedVersions"] == [PROTOCOL_VERSION]
    assert result["resultType"] == "complete"
    assert result["ttlMs"] == 0
    assert result["cacheScope"] == "private"
    identity = result["_meta"][SERVER_INFO_META_KEY]
    assert identity["name"] == "patlive-mcp"
    assert identity["title"] == "PATLive MCP"
    assert identity["version"] == server.mcp.version


async def test_client_negotiates_modern_and_legacy() -> None:
    async with Client(server.mcp, cache=None) as modern:
        assert modern.protocol_version == PROTOCOL_VERSION
    async with Client(server.mcp, mode="legacy", cache=None) as legacy:
        assert legacy.protocol_version == LEGACY_PROTOCOL_VERSION


async def test_cacheable_results_are_complete_private_and_deterministic() -> None:
    methods = (
        "tools/list",
        "tools/list",
        "prompts/list",
        "resources/list",
        "resources/templates/list",
    )
    results = [_result(await _post_modern(method)) for method in methods]
    for result in results:
        assert result["resultType"] == "complete"
        assert result["ttlMs"] == 0
        assert result["cacheScope"] == "private"
    first_tools, second_tools, prompts, resources, templates = results
    assert first_tools["tools"] == second_tools["tools"]
    assert len(first_tools["tools"]) == 11
    assert all(tool["inputSchema"]["type"] == "object" for tool in first_tools["tools"])
    hints = {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
    for tool in first_tools["tools"]:
        assert hints <= tool["annotations"].keys()
        assert all(isinstance(tool["annotations"][key], bool) for key in hints)
    assert len(prompts["prompts"]) == 3
    assert len(resources["resources"]) == 4
    assert templates["resourceTemplates"] == []


async def test_modern_tool_results_are_structured_and_complete() -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get("https://api.patlive.com/v2/calls/call-1/").respond(200, json={"id": "call-1"})
        result = _result(
            await _post_modern(
                "tools/call", {"name": "get_call", "arguments": {"call_id": "call-1"}}
            )
        )
    assert result["isError"] is False
    assert result["resultType"] == "complete"
    assert result["structuredContent"] == {"call": {"id": "call-1"}}
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]


async def test_unknown_tool_stays_an_is_error_result() -> None:
    result = _result(await _post_modern("tools/call", {"name": "missing", "arguments": {}}))
    assert result["isError"] is True
    assert "Unknown tool" in result["content"][0]["text"]


async def test_modern_http_enforces_routing_headers_versions_and_method_errors() -> None:
    mismatch = await _post_modern("tools/list", header_overrides={"mcp-method": "resources/list"})
    assert mismatch.status_code == 400
    assert _payload(mismatch)["error"]["code"] == -32020

    named_mismatch = await _post_modern(
        "tools/call",
        {"name": "get_call", "arguments": {"call_id": "call-1"}},
        header_overrides={"mcp-name": "list_calls"},
    )
    assert named_mismatch.status_code == 400
    assert _payload(named_mismatch)["error"]["code"] == -32020

    unsupported = await _post_modern("tools/list", protocol_version="2099-01-01")
    assert unsupported.status_code == 400
    assert _payload(unsupported)["error"] == {
        "code": -32022,
        "message": "Unsupported protocol version",
        "data": {"supported": [PROTOCOL_VERSION], "requested": "2099-01-01"},
    }

    unknown = await _post_modern("example/unknown")
    assert unknown.status_code == 404
    assert _payload(unknown)["error"] == {
        "code": -32601,
        "message": "Method not found",
        "data": "example/unknown",
    }
