"""Offline checks for the served app, stateless requests, and stdio compatibility."""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
import respx
from mcp import Client, StdioServerParameters
from starlette.types import Message
from test_spec_2026_07_28 import (
    CLIENT_CAPABILITIES_META_KEY,
    PROTOCOL_VERSION,
    SERVER_INFO_META_KEY,
    _modern_request,
    _result,
)

from patlive_mcp import __version__, server


@pytest.fixture(autouse=True)
def transport_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PATLIVE_MCP_TRANSPORT", raising=False)
    monkeypatch.setenv("PATLIVE_MCP_HOST", "127.0.0.1")
    monkeypatch.delenv("PATLIVE_MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("PATLIVE_MCP_ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("PORT", raising=False)


@asynccontextmanager
async def _http_client() -> AsyncIterator[httpx.AsyncClient]:
    app = server.create_serve_app()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8080"
        ) as client,
    ):
        yield client


async def test_http_tools_match_real_stdio_names_and_schemas() -> None:
    headers, body = _modern_request("tools/list")
    async with _http_client() as http_client:
        response = await http_client.post("/mcp", headers=headers, json=body)
    http_tools = _result(response)["tools"]
    assert "mcp-session-id" not in response.headers
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "patlive_mcp.server"],
        env={"PATLIVE_AUTH_TOKEN": "offline-test-token", "PATLIVE_MCP_TRANSPORT": "stdio"},
        cwd=Path(__file__).resolve().parents[1],
    )
    async with Client(params, cache=None) as stdio:
        stdio_tools = await stdio.list_tools()
    assert len(http_tools) == 11
    assert {tool["name"]: tool["inputSchema"] for tool in http_tools} == {
        tool.name: tool.input_schema for tool in stdio_tools.tools
    }


async def test_http_read_uses_existing_vendor_mock_and_environment_token() -> None:
    headers, body = _modern_request(
        "tools/call", {"name": "get_call", "arguments": {"call_id": "call-1"}}
    )
    headers["authorization"] = "Bearer test-request-token-must-be-ignored"
    expected = {"id": "call-1", "ani": "+18505550100"}
    with respx.mock(assert_all_called=True) as router:
        route = router.get("https://api.patlive.com/v2/calls/call-1/").respond(200, json=expected)
        async with _http_client() as http_client:
            response = await http_client.post("/mcp", headers=headers, json=body)
    assert _result(response)["structuredContent"] == {"call": expected}
    assert route.call_count == 1
    assert route.calls.last.request.headers["authorization"] == "Bearer offline-test-token"


async def test_two_requests_have_independent_context_and_capabilities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contexts: list[Any] = []
    capabilities: list[Any] = []
    original_client = server._client

    def observe_context(ctx: Any) -> server.PATLiveClient:
        contexts.append(ctx.request_context)
        capabilities.append(ctx.client_capabilities.extensions)
        return original_client(ctx)

    monkeypatch.setattr(server, "_client", observe_context)
    with respx.mock(assert_all_called=True) as router:
        router.get("https://api.patlive.com/v2/calls/first/").respond(200, json={"id": "first"})
        router.get("https://api.patlive.com/v2/calls/second/").respond(200, json={"id": "second"})
        async with _http_client() as http_client:
            for call_id, declared in (
                ("first", {"extensions": {"example.test/first": {}}}),
                ("second", {}),
            ):
                headers, body = _modern_request(
                    "tools/call", {"name": "get_call", "arguments": {"call_id": call_id}}
                )
                body["params"]["_meta"][CLIENT_CAPABILITIES_META_KEY] = declared
                response = await http_client.post("/mcp", headers=headers, json=body)
                assert _result(response)["structuredContent"] == {"call": {"id": call_id}}
                assert "mcp-session-id" not in response.headers
    assert contexts[0] is not contexts[1]
    assert contexts[0].session is not contexts[1].session
    assert capabilities == [{"example.test/first": {}}, None]


async def test_lifespan_runs_once_and_shares_client_safely_across_concurrent_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered: list[server.PATLiveClient] = []
    closed: list[server.PATLiveClient] = []
    both_started = asyncio.Event()
    active_requests = 0

    class TrackedClient(server.PATLiveClient):
        async def __aenter__(self) -> TrackedClient:
            entered.append(self)
            return self

        async def aclose(self) -> None:
            await super().aclose()
            closed.append(self)

    async def vendor_response(request: httpx.Request) -> httpx.Response:
        nonlocal active_requests
        active_requests += 1
        if active_requests == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=5)
        return httpx.Response(200, json={"id": request.url.path.split("/")[-2]})

    monkeypatch.setattr(server, "PATLiveClient", TrackedClient)
    app = server.create_serve_app()
    with respx.mock(assert_all_called=True) as router:
        router.get("https://api.patlive.com/v2/calls/first/").mock(side_effect=vendor_response)
        router.get("https://api.patlive.com/v2/calls/second/").mock(side_effect=vendor_response)
        async with app.router.lifespan_context(app):
            assert len(entered) == 1
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8080"
            ) as client:
                requests = []
                for call_id in ("first", "second"):
                    headers, body = _modern_request(
                        "tools/call", {"name": "get_call", "arguments": {"call_id": call_id}}
                    )
                    requests.append(client.post("/mcp", headers=headers, json=body))
                responses = await asyncio.gather(*requests)
            assert [_result(r)["structuredContent"] for r in responses] == [
                {"call": {"id": "first"}},
                {"call": {"id": "second"}},
            ]
            assert len(entered) == 1
            assert closed == []
    assert closed == entered
    assert entered[0]._http.is_closed


def test_default_main_keeps_stdio_call(monkeypatch: pytest.MonkeyPatch) -> None:
    run = Mock()
    monkeypatch.setattr(server.mcp, "run", run)
    assert server._requested_transport() == "stdio"
    server.main()
    run.assert_called_once_with(transport="stdio")


@pytest.mark.parametrize("transport", ["", " \t "])
def test_empty_transport_selects_stdio(monkeypatch: pytest.MonkeyPatch, transport: str) -> None:
    run = Mock()
    monkeypatch.setattr(server.mcp, "run", run)
    monkeypatch.setenv("PATLIVE_MCP_TRANSPORT", transport)
    assert server._requested_transport() == "stdio"
    server.main()
    run.assert_called_once_with(transport="stdio")


@pytest.mark.parametrize("transport", ["bogus", "sse"])
def test_invalid_transport_names_both_options(
    monkeypatch: pytest.MonkeyPatch, transport: str
) -> None:
    monkeypatch.setenv("PATLIVE_MCP_TRANSPORT", transport)
    monkeypatch.delenv("PATLIVE_AUTH_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="PATLIVE_MCP_TRANSPORT.*stdio.*streamable-http"):
        server.main()


def test_http_main_normalizes_transport_and_dispatches(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bool] = []

    async def serve() -> None:
        calls.append(True)

    monkeypatch.setenv("PATLIVE_MCP_TRANSPORT", " Streamable-HTTP ")
    monkeypatch.setattr(server, "_serve_streamable_http", serve)
    server.main()
    assert calls == [True]


@pytest.mark.parametrize("host", ["", " \t "])
def test_empty_host_yields_loopback(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    monkeypatch.setenv("PATLIVE_MCP_HOST", host)
    assert server._host() == "127.0.0.1"


def test_host_port_defaults_and_invalid_port(monkeypatch: pytest.MonkeyPatch) -> None:
    assert server._host() == "127.0.0.1"
    assert server._port() == 8080
    monkeypatch.setenv("PORT", " 8123 ")
    assert server._port() == 8123
    monkeypatch.setenv("PORT", "invalid")
    with pytest.raises(SystemExit, match="PORT must be an integer"):
        server._port()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_uses_sdk_security(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    monkeypatch.setenv("PATLIVE_MCP_HOST", host)
    assert server._transport_security() is None


def test_localhost_spelling_is_non_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATLIVE_MCP_HOST", "LOCALHOST")
    assert server._host() == "LOCALHOST"
    with pytest.raises(SystemExit, match="PATLIVE_MCP_ALLOWED_HOSTS"):
        server.create_serve_app()


@pytest.mark.parametrize("allowed_hosts", [None, "", " , "])
def test_non_loopback_requires_allowed_hosts(
    monkeypatch: pytest.MonkeyPatch, allowed_hosts: str | None
) -> None:
    monkeypatch.setenv("PATLIVE_MCP_HOST", "192.0.2.1")
    if allowed_hosts is not None:
        monkeypatch.setenv("PATLIVE_MCP_ALLOWED_HOSTS", allowed_hosts)
    with pytest.raises(SystemExit, match="PATLIVE_MCP_ALLOWED_HOSTS"):
        server.create_serve_app()


async def test_custom_host_and_origin_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATLIVE_MCP_HOST", "192.0.2.1")
    monkeypatch.setenv("PATLIVE_MCP_ALLOWED_HOSTS", " mcp.example.test, other.example.test:*, ")
    monkeypatch.setenv("PATLIVE_MCP_ALLOWED_ORIGINS", " https://client.example.test, ")
    settings = server._transport_security()
    assert settings is not None
    assert settings.enable_dns_rebinding_protection is True
    assert settings.allowed_hosts == ["mcp.example.test", "other.example.test:*"]
    assert settings.allowed_origins == ["https://client.example.test"]
    app = server.create_serve_app()
    headers, body = _modern_request("tools/list")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://mcp.example.test"
        ) as client,
    ):
        good = await client.post(
            "/mcp", headers=headers | {"origin": "https://client.example.test"}, json=body
        )
        wrong_host = await client.post(
            "/mcp", headers=headers | {"host": "attacker.example.test"}, json=body
        )
        wrong_origin = await client.post(
            "/mcp", headers=headers | {"origin": "https://attacker.example.test"}, json=body
        )
    assert len(_result(good)["tools"]) == 11
    assert wrong_host.status_code == 421
    assert wrong_origin.status_code == 403


async def test_loopback_refuses_bad_origin() -> None:
    headers, body = _modern_request("tools/list")
    async with _http_client() as http_client:
        response = await http_client.post(
            "/mcp", headers=headers | {"origin": "https://attacker.example.test"}, json=body
        )
    assert response.status_code == 403


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_modern_endpoint_only_accepts_post(method: str) -> None:
    async with _http_client() as http_client:
        response = await http_client.request(
            method, "/mcp", headers={"mcp-protocol-version": PROTOCOL_VERSION}
        )
    assert response.status_code == 405
    assert response.headers["allow"] == "POST"


def test_server_import_succeeds_when_distribution_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from importlib.metadata import PackageNotFoundError

    def missing(name: str) -> str:
        raise PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    original = sys.modules.pop("patlive_mcp.server")
    try:
        loaded = importlib.import_module("patlive_mcp.server")
        assert loaded.mcp.version == __version__
    finally:
        sys.modules["patlive_mcp.server"] = original


async def test_discovery_has_protocol_and_package_version() -> None:
    headers, body = _modern_request("server/discover")
    async with _http_client() as http_client:
        result = _result(await http_client.post("/mcp", headers=headers, json=body))
    assert PROTOCOL_VERSION in result["supportedVersions"]
    assert result["_meta"][SERVER_INFO_META_KEY]["version"] == version("patlive-mcp")


async def test_disconnect_cancels_inflight_vendor_read() -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()
    headers, body = _modern_request(
        "tools/call", {"name": "get_call", "arguments": {"call_id": "call-1"}}
    )
    app = server.create_serve_app()
    request_sent = False

    async def vendor_response(_: httpx.Request) -> httpx.Response:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
        return httpx.Response(200, json={"id": "call-1"})

    async def receive() -> dict[str, Any]:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}
        await started.wait()
        return {"type": "http.disconnect"}

    async def send(_: Message) -> None:
        pass

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/mcp",
        "raw_path": b"/mcp",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (k.encode(), v.encode()) for k, v in (headers | {"host": "127.0.0.1:8080"}).items()
        ],
        "client": ("127.0.0.1", 10000),
        "server": ("127.0.0.1", 8080),
    }
    # respx records completed requests; this mock is deliberately cancelled before completion.
    with respx.mock(assert_all_called=False) as router:
        router.get("https://api.patlive.com/v2/calls/call-1/").mock(side_effect=vendor_response)
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(app(scope, receive, send), timeout=5)
            assert started.is_set()
            assert cancelled.is_set()
