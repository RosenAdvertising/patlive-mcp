"""MCP protocol, schema, and mocked tool round-trip tests."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

import httpx
import pytest
import respx
from mcp import Client
from mcp.types import TextContent
from mcp_types import LATEST_PROTOCOL_VERSION

from patlive_mcp.server import PROTOCOL_VERSION, mcp

BASE_URL = "https://api.patlive.com/v2"
WRITE_TOOLS = {"set_call_status", "batch_set_call_status", "set_current_user_status"}


@dataclass(frozen=True)
class ToolCase:
    name: str
    arguments: dict[str, Any]
    method: str
    path: str
    response_json: Any = None
    response_content: bytes | None = None
    response_headers: dict[str, str] | None = None


TOOL_CASES = [
    ToolCase(
        "list_calls",
        {"instance_id": "instance-1", "limit": 10},
        "GET",
        "/calls/",
        {"aggregates": {"New": 1}, "calls": [{"id": "call-1"}]},
    ),
    ToolCase("get_call", {"call_id": "call-1"}, "GET", "/calls/call-1/", {"id": "call-1"}),
    ToolCase(
        "get_voicemail_audio",
        {"voicemail_id": "vm-1"},
        "GET",
        "/voicemails/vm-1/audio/",
        response_content=b"mock-mp3",
        response_headers={"Content-Type": "audio/mpeg"},
    ),
    ToolCase(
        "list_instances",
        {"limit": 10},
        "GET",
        "/instances/",
        [{"instanceId": "instance-1", "name": "Intake"}],
    ),
    ToolCase(
        "count_calls",
        {"instance_id": "instance-1"},
        "GET",
        "/calls/count/",
        {"New": 2, "Reviewed": 5},
    ),
    ToolCase(
        "get_current_user",
        {},
        "GET",
        "/users/",
        {"username": "reception@example.test", "userStatus": None},
    ),
    ToolCase(
        "list_user_statuses",
        {"limit": 10},
        "GET",
        "/userstatuses/",
        [{"userStatusId": "free", "label": "Available", "type": "Free"}],
    ),
    ToolCase(
        "verify_token",
        {},
        "GET",
        "/tokens/",
        {"authToken": "test-must-not-leak", "user": {"username": "user@example.test"}},
    ),
    ToolCase(
        "set_call_status",
        {"call_id": "call-1", "call_status": "Reviewed", "confirm": True},
        "PATCH",
        "/calls/call-1/",
        {"id": "call-1", "callStatus": "Reviewed"},
    ),
    ToolCase(
        "batch_set_call_status",
        {
            "changes": [
                {"call_id": "call-1", "call_status": "Reviewed"},
                {"call_id": "call-2", "call_status": "New"},
            ],
            "confirm": True,
        },
        "PATCH",
        "/calls/batch/",
        [{"id": "call-1", "callStatus": "Reviewed"}, {"id": "call-2", "callStatus": "New"}],
    ),
    ToolCase(
        "set_current_user_status",
        {"user_status_id": "busy", "confirm": True},
        "PATCH",
        "/users/",
        {"username": "user@example.test", "userStatus": {"userStatusId": "busy"}},
    ),
]


@pytest.mark.asyncio
async def test_server_initialization_declares_2026_07_28_protocol() -> None:
    # The 2026-07-28 lifecycle replaces `initialize` with `server/discover`.
    async with Client(mcp) as client:
        discovery = client.session.discover_result
        assert discovery is not None
        assert discovery.supported_versions == ["2026-07-28"]
        assert client.protocol_version == "2026-07-28"

    assert PROTOCOL_VERSION == "2026-07-28"
    assert LATEST_PROTOCOL_VERSION == "2026-07-28"


@pytest.mark.asyncio
async def test_tool_contracts_are_structured_and_described() -> None:
    tools = await mcp.list_tools()

    assert len(tools) == 11
    for tool in tools:
        assert tool.name == tool.name.lower()
        assert " " not in tool.name
        assert tool.description and "\n" not in tool.description
        assert tool.output_schema is not None
        for parameter in tool.input_schema.get("properties", {}).values():
            assert parameter.get("description") or "$ref" in parameter or "anyOf" in parameter
        if tool.name.startswith("list_"):
            assert "limit" in tool.input_schema["properties"]
        if tool.name in WRITE_TOOLS:
            assert "confirm" in tool.input_schema["properties"]
            assert "confirm" in tool.input_schema.get("required", [])


@pytest.mark.asyncio
@pytest.mark.parametrize("case", TOOL_CASES, ids=lambda case: case.name)
async def test_tool_makes_one_mocked_round_trip(case: ToolCase) -> None:
    url = f"{BASE_URL}{case.path}"
    if case.response_content is not None:
        response = httpx.Response(
            200,
            content=case.response_content,
            headers=case.response_headers,
        )
    else:
        response = httpx.Response(200, json=case.response_json)

    with respx.mock(assert_all_called=True) as router:
        route = router.request(case.method, url).mock(return_value=response)
        async with Client(mcp) as client:
            result = await client.call_tool(case.name, case.arguments)

    assert result.is_error is False
    assert result.structured_content is not None
    assert route.call_count == 1
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer offline-test-token"

    if case.name == "list_calls":
        assert dict(request.url.params) == {
            "instanceId": "instance-1",
            "page": "1",
            "itemsPerPage": "10",
        }
        assert result.structured_content["calls"] == [{"id": "call-1"}]
    elif case.name == "count_calls":
        assert request.url.params["instanceId"] == "instance-1"
    elif case.name == "get_voicemail_audio":
        assert result.structured_content["audio_base64"] == "bW9jay1tcDM="
        assert request.headers["Accept"] == "audio/mpeg"
    elif case.name == "verify_token":
        serialized = json.dumps(result.structured_content)
        assert "test-must-not-leak" not in serialized
        assert "[REDACTED]" in serialized
    elif case.name == "set_call_status":
        assert request.url.params["callStatus"] == "Reviewed"
    elif case.name == "batch_set_call_status":
        assert json.loads(request.content) == [
            {"id": "call-1", "callStatus": "Reviewed"},
            {"id": "call-2", "callStatus": "New"},
        ]
    elif case.name == "set_current_user_status":
        assert request.url.params["userStatusId"] == "busy"


@pytest.mark.asyncio
async def test_write_without_confirmation_does_not_call_patlive() -> None:
    with respx.mock(assert_all_mocked=True) as router:
        async with Client(mcp) as client:
            result = await client.call_tool(
                "set_call_status",
                {"call_id": "call-1", "call_status": "Reviewed", "confirm": False},
            )

    assert result.is_error is True
    assert isinstance(result.content[0], TextContent)
    assert "Confirmation required" in result.content[0].text
    assert len(router.calls) == 0


@pytest.mark.parametrize("identifier", ["..", "a/b", "a?query", "a%2Fb", "a#fragment"])
async def test_reject_unsafe_call_ids_without_request(identifier):
    with respx.mock(assert_all_mocked=True) as router:
        async with Client(mcp) as client:
            result = await client.call_tool("get_call", {"call_id": identifier})
        assert not router.calls
    assert result.is_error
    assert isinstance(result.content[0], TextContent)
    assert "VALIDATION_ERROR" in result.content[0].text
    assert "call_id" in result.content[0].text


async def test_error_does_not_echo_response_or_url(caplog):
    import logging

    marker = "synthetic-privacy-check"
    caplog.set_level(logging.INFO)
    with respx.mock(assert_all_called=True) as router:
        router.get(f"{BASE_URL}/calls/{marker}/").respond(403, text=marker)
        async with Client(mcp) as client:
            failed = await client.call_tool("get_call", {"call_id": marker})
    assert failed.is_error
    assert isinstance(failed.content[0], TextContent)
    assert "PERMISSION_DENIED" in failed.content[0].text
    assert marker not in failed.model_dump_json() + caplog.text
    assert "offline-test-token" not in caplog.text


@pytest.mark.parametrize(
    "case", [c for c in TOOL_CASES if c.method == "PATCH"], ids=lambda c: c.name
)
@pytest.mark.parametrize("failure", [429, 500, 503, "timeout", "disconnect"])
async def test_confirmed_patch_is_sent_once(
    case: ToolCase, failure: int | Literal["timeout", "disconnect"]
) -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.patch(f"{BASE_URL}{case.path}")
        if failure == "timeout":
            route.mock(side_effect=httpx.ReadTimeout("timeout"))
        elif failure == "disconnect":
            route.mock(side_effect=httpx.ReadError("disconnected"))
        else:
            route.respond(failure, headers={"Retry-After": "0"})
        async with Client(mcp) as client:
            result = await client.call_tool(case.name, case.arguments)

        assert route.call_count == len(router.calls) == 1
    assert result.is_error
    assert isinstance(result.content[0], TextContent)
