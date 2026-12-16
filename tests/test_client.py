"""Fully mocked tests for the thin PATLive HTTP client."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import respx

from patlive_mcp.client import PATLiveAPIError, PATLiveClient
from patlive_mcp.config import PatliveConfig

BASE_URL = "https://api.patlive.com/v2/"


def make_client(**kwargs: Any) -> PATLiveClient:
    return PATLiveClient(
        PatliveConfig.from_env(),
        backoff_base_seconds=0,
        **kwargs,
    )


@pytest.mark.asyncio
@respx.mock
async def test_happy_path_adds_bearer_auth() -> None:
    route = respx.get(f"{BASE_URL}calls/call-1/").mock(
        return_value=httpx.Response(200, json={"id": "call-1", "ani": "+18505550100"})
    )

    async with make_client() as client:
        payload = await client.get_call("call-1")

    assert payload["id"] == "call-1"
    assert route.calls.last.request.headers["Authorization"] == "Bearer offline-test-token"


@pytest.mark.asyncio
@respx.mock
async def test_auth_failure_withholds_vendor_error() -> None:
    respx.get(f"{BASE_URL}users/").mock(
        return_value=httpx.Response(
            401,
            json={"message": "Token is invalid", "vendorField": "kept"},
        )
    )

    async with make_client() as client:
        with pytest.raises(PATLiveAPIError) as exc_info:
            await client.get_current_user()

    message = str(exc_info.value)
    assert "HTTP 401" in message
    assert "Token is invalid" not in message
    assert "vendorField" not in message
    assert "users/" not in message


@pytest.mark.asyncio
@respx.mock
async def test_429_retries_with_backoff() -> None:
    delays: list[float] = []

    async def record_sleep(delay: float) -> None:
        delays.append(delay)

    route = respx.get(f"{BASE_URL}instances/").mock(
        side_effect=[
            httpx.Response(429, json={"message": "slow down"}),
            httpx.Response(200, json=[{"instanceId": "instance-1"}]),
        ]
    )

    async with make_client(sleep=record_sleep) as client:
        payload = await client.list_instances()

    assert payload == [{"instanceId": "instance-1"}]
    assert route.call_count == 2
    assert delays == [0]


@pytest.mark.asyncio
@respx.mock
async def test_pagination_stops_before_repeated_out_of_range_last_page() -> None:
    route = respx.get(f"{BASE_URL}calls/").mock(
        side_effect=[
            httpx.Response(200, json={"aggregates": {}, "calls": [{"id": "1"}, {"id": "2"}]}),
            httpx.Response(200, json={"aggregates": {}, "calls": [{"id": "3"}, {"id": "4"}]}),
            httpx.Response(200, json={"aggregates": {}, "calls": [{"id": "3"}, {"id": "4"}]}),
        ]
    )

    async with make_client() as client:
        pages: AsyncIterator[dict[str, Any]] = client.iter_call_pages(
            "instance-1", items_per_page=2
        )
        call_ids = [call["id"] async for page in pages for call in page["calls"]]

    assert call_ids == ["1", "2", "3", "4"]
    assert route.call_count == 3
    requested_pages = [call.request.url.params["page"] for call in route.calls]
    assert requested_pages == ["1", "2", "3"]


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(500),
        httpx.Response(503),
        httpx.ReadTimeout("timeout"),
        httpx.ReadError("disconnected"),
    ],
)
@respx.mock
async def test_get_retries_transient_failures(failure) -> None:
    route = respx.get(f"{BASE_URL}users/").mock(
        side_effect=[failure, httpx.Response(200, json={"id": "user-1"})]
    )
    async with make_client() as client:
        assert await client.get_current_user() == {"id": "user-1"}
    assert route.call_count == 2
