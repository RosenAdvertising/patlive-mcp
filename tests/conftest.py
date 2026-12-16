"""Shared offline test fixtures."""

import pytest


@pytest.fixture(autouse=True)
def patlive_test_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide a conspicuously fake token to every offline test."""
    monkeypatch.setenv("PATLIVE_AUTH_TOKEN", "offline-test-token")


@pytest.fixture
def gold_adapter(monkeypatch):
    """Run the registered server with a recording HTTP transport in its real lifespan."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    import httpx
    from mcp import Client
    from mcp.types import TextContent

    from patlive_mcp import server
    from patlive_mcp.catalog import PAGING, TOOL_GROUP
    from patlive_mcp.client import PATLiveClient

    @asynccontextmanager
    async def factory(contract):
        mutations = []
        reads = []
        responses = {
            "/v2/calls/": {"calls": [{"id": "call-1"}]},
            "/v2/calls/call-1/": {"id": "call-1"},
            "/v2/calls/count/": {"New": 2, "Reviewed": 5},
            "/v2/instances/": [{"instanceId": "box-1"}],
            "/v2/users/": {"userStatus": None},
            "/v2/userstatuses/": [{"userStatusId": "free"}],
            "/v2/tokens/": {"authToken": "synthetic-private"},
            "/v2/voicemails/vm-1/audio/": b"sample audio",
        }
        failure = None

        def handle(request):
            if request.method != "GET":
                mutations.append(request.method)
                raise AssertionError("unexpected write")
            path = request.url.path
            reads.append(path)
            assert request.url.host == "api.patlive.com"
            data = responses[path]
            if failure:
                status, marker = failure
                if status == 408:
                    raise httpx.ReadTimeout(marker, request=request)
                return httpx.Response(status, text=f"Authorization: Bearer {marker}")
            if isinstance(data, bytes):
                return httpx.Response(200, content=data, headers={"Content-Type": "audio/mpeg"})
            return httpx.Response(200, json=data)

        samples = {
            "list_calls": {"instance_id": "box-1"},
            "get_call": {"call_id": "call-1"},
            "get_voicemail_audio": {"voicemail_id": "vm-1"},
            "list_instances": {},
            "count_calls": {"instance_id": "box-1"},
            "get_current_user": {},
            "list_user_statuses": {},
            "verify_token": {},
        }
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handle), base_url="https://api.patlive.com/v2/"
        ) as http:

            def make_client(config):
                return PATLiveClient(config, http_client=http, max_retries=0)

            monkeypatch.setattr(server, "PATLiveClient", make_client)
            async with Client(server.mcp) as client:

                async def error_probe(code, marker):
                    nonlocal failure
                    statuses = {
                        "AUTH_FAILED": 401,
                        "PERMISSION_DENIED": 403,
                        "NOT_FOUND": 404,
                        "VALIDATION_ERROR": 422,
                        "RATE_LIMITED": 429,
                        "UPSTREAM_ERROR": 502,
                        "TIMEOUT": 408,
                        "UNSUPPORTED": 405,
                    }
                    failure = statuses[code], marker
                    before = len(reads)
                    result = await client.call_tool("get_current_user", {})
                    assert result.is_error and len(reads) == before + 1
                    assert isinstance(result.content[0], TextContent)
                    return result.content[0].text

                yield SimpleNamespace(
                    server=server.mcp,
                    client=client,
                    mutations=mutations,
                    error_probe=error_probe,
                    prompt_samples={
                        "triage_calls": {"instance_id": "box-1"},
                        "review_voicemail": {"instance_id": "box-1"},
                        "check_availability": {},
                    },
                    tool_samples=samples,
                    metadata={
                        name: {"group": group, "pagination": PAGING.get(name)}
                        for name, group in TOOL_GROUP.items()
                    },
                    stdio="patlive_mcp.server:main",
                    stdio_env={"PATLIVE_AUTH_TOKEN": "offline-test-token"},
                )
                assert not mutations
                assert set(reads) == responses.keys()

    return factory
