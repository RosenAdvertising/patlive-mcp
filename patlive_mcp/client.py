"""Thin asynchronous client for the documented PATLive API v2 endpoints."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal
from urllib.parse import quote

import anyio
import httpx

from patlive_mcp import __version__
from patlive_mcp.config import PatliveConfig

CallStatus = Literal["New", "Reviewed"]
Sleep = Callable[[float], Awaitable[None]]


DEFAULT_LIMIT = 20
MAX_LIMIT = 100
FIRST_PAGE = 1
MAX_RETRIES = 3
MAX_BACKOFF = 8.0
ID_PATTERN = r"^[a-zA-Z0-9_-]+$"


def _path_id(value: str) -> str:
    if not re.fullmatch(ID_PATTERN, value):
        raise ValueError("Invalid PATLive identifier.")
    return quote(value, safe="")


class PATLiveAPIError(RuntimeError):
    """Expose the HTTP status without storing response text or the request URL."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(f"PATLive returned HTTP {status_code}")


class PATLiveResponseError(RuntimeError):
    """A successful PATLive response had an unexpected documented shape."""


@dataclass(frozen=True, slots=True)
class BinaryResponse:
    """Binary response content and its declared media type."""

    content: bytes
    content_type: str


class PATLiveClient:
    """Authenticated asynchronous client for PATLive API v2."""

    def __init__(
        self,
        config: PatliveConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
        max_retries: int = MAX_RETRIES,
        backoff_base_seconds: float = 0.5,
        max_backoff_seconds: float = MAX_BACKOFF,
        sleep: Sleep = anyio.sleep,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        if backoff_base_seconds < 0 or max_backoff_seconds < 0:
            raise ValueError("backoff values must be non-negative")

        self._config = config
        self._max_retries = max_retries
        self._backoff_base_seconds = backoff_base_seconds
        self._max_backoff_seconds = max_backoff_seconds
        self._sleep = sleep
        self._owns_http_client = http_client is None
        self._default_headers = {
            "Authorization": f"Bearer {config.auth_token}",
            "Accept": "application/json",
            "User-Agent": f"patlive-mcp/{__version__}",
        }
        self._http = http_client or httpx.AsyncClient(
            base_url=config.base_url,
            timeout=httpx.Timeout(30.0),
        )

    async def __aenter__(self) -> PATLiveClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the internally created HTTP connection pool."""
        if self._owns_http_client:
            await self._http.aclose()

    async def _request(
        self, method: str, path: str, *, retryable: bool = True, **kwargs: Any
    ) -> httpx.Response:
        request_headers = self._default_headers | dict(kwargs.pop("headers", {}))
        retries = self._max_retries if method == "GET" and retryable else 0
        for attempt in range(retries + 1):
            try:
                response = await self._http.request(method, path, headers=request_headers, **kwargs)
            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt == retries:
                    raise
                retry_after = None
            else:
                if response.is_success:
                    return response
                status = response.status_code
                if attempt == retries or not (status == 429 or 500 <= status < 600):
                    raise PATLiveAPIError(status)
                retry_after = response.headers.get("Retry-After")
            await self._sleep(self._retry_delay(retry_after, attempt))

        raise AssertionError("request retry loop ended unexpectedly")

    def _retry_delay(self, retry_after: str | None, attempt: int) -> float:
        if retry_after:
            try:
                seconds = float(retry_after)
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    seconds = (retry_at - datetime.now(UTC)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    seconds = -1
            if seconds >= 0:
                return min(seconds, self._max_backoff_seconds)
        return min(self._backoff_base_seconds * (2**attempt), self._max_backoff_seconds)

    async def _request_json(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self._request(method, path, **kwargs)
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError:
            raise PATLiveResponseError("PATLive returned invalid JSON") from None

    async def list_calls(
        self,
        instance_id: str,
        *,
        call_status: CallStatus | None = None,
        has_voicemail: bool | None = None,
        has_form_submission: bool | None = None,
        has_transfer: bool | None = None,
        call_start_min: date | None = None,
        call_start_max: date | None = None,
        include_junk: bool | None = None,
        page: int = FIRST_PAGE,
        items_per_page: int = DEFAULT_LIMIT,
    ) -> dict[str, Any] | None:
        """Return one documented page of calls."""
        if page < FIRST_PAGE:
            raise ValueError("page must be at least 1")
        if not 1 <= items_per_page <= MAX_LIMIT:
            raise ValueError("items_per_page must be between 1 and 100")

        params: dict[str, str | int] = {
            "instanceId": instance_id,
            "page": page,
            "itemsPerPage": items_per_page,
        }
        optional_params: tuple[tuple[str, object | None], ...] = (
            ("callStatus", call_status),
            ("hasVoicemail", has_voicemail),
            ("hasFormSubmission", has_form_submission),
            ("hasTransfer", has_transfer),
            ("callStart_min", call_start_min),
            ("callStart_max", call_start_max),
            ("includeJunk", include_junk),
        )
        for name, value in optional_params:
            if value is not None:
                if isinstance(value, bool):
                    params[name] = str(value).lower()
                elif isinstance(value, date):
                    params[name] = value.isoformat()
                else:
                    params[name] = str(value)

        payload = await self._request_json("GET", "calls/", params=params)
        if payload is not None and not isinstance(payload, dict):
            raise PATLiveResponseError("PATLive list-calls response was not a JSON object")
        return payload

    async def iter_call_pages(
        self,
        instance_id: str,
        *,
        items_per_page: int = MAX_LIMIT,
        start_page: int = FIRST_PAGE,
        max_pages: int = 100,
        **filters: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        """Iterate call pages without yielding PATLive's repeated out-of-range last page."""
        if max_pages < 1:
            raise ValueError("max_pages must be at least 1")
        seen_page_fingerprints: set[str] = set()
        page = start_page
        for _ in range(max_pages):
            payload = await self.list_calls(
                instance_id,
                page=page,
                items_per_page=items_per_page,
                **filters,
            )
            if payload is None:
                return
            calls = payload.get("calls")
            if not isinstance(calls, list):
                raise PATLiveResponseError(
                    "PATLive list-calls response did not contain a calls array"
                )
            fingerprint = json.dumps(calls, sort_keys=True, separators=(",", ":"), default=str)
            if fingerprint in seen_page_fingerprints:
                return
            seen_page_fingerprints.add(fingerprint)
            yield payload
            if len(calls) < items_per_page:
                return
            page += 1

    async def get_call(self, call_id: str) -> dict[str, Any]:
        """Return the complete record for one call."""
        payload = await self._request_json("GET", f"calls/{_path_id(call_id)}/")
        if not isinstance(payload, dict):
            raise PATLiveResponseError("PATLive call response was not a JSON object")
        return payload

    async def get_voicemail_audio(self, voicemail_id: str) -> BinaryResponse:
        """Return one voicemail's binary audio and media type."""
        response = await self._request(
            "GET",
            f"voicemails/{_path_id(voicemail_id)}/audio/",
            headers={"Accept": "audio/mpeg"},
        )
        return BinaryResponse(
            content=response.content,
            content_type=response.headers.get("Content-Type", "application/octet-stream"),
        )

    async def list_instances(self) -> Any:
        """Return instances accessible to the current user."""
        return await self._request_json("GET", "instances/")

    async def count_calls(self, instance_id: str) -> dict[str, Any]:
        """Return new and reviewed call counts for an instance."""
        payload = await self._request_json(
            "GET", "calls/count/", params={"instanceId": instance_id}
        )
        if not isinstance(payload, dict):
            raise PATLiveResponseError("PATLive call-count response was not a JSON object")
        return payload

    async def get_current_user(self) -> dict[str, Any]:
        """Return the authenticated user and availability status."""
        payload = await self._request_json("GET", "users/")
        if not isinstance(payload, dict):
            raise PATLiveResponseError("PATLive user response was not a JSON object")
        return payload

    async def list_user_statuses(self) -> Any:
        """Return the documented availability statuses."""
        return await self._request_json("GET", "userstatuses/")

    async def verify_token(self) -> dict[str, Any]:
        """Verify the bearer token and return its documented account details."""
        payload = await self._request_json("GET", "tokens/")
        if not isinstance(payload, dict):
            raise PATLiveResponseError("PATLive token response was not a JSON object")
        return payload

    async def set_call_status(self, call_id: str, call_status: CallStatus) -> dict[str, Any]:
        """Change one call's workflow status."""
        payload = await self._request_json(
            "PATCH",
            f"calls/{_path_id(call_id)}/",
            retryable=False,
            params={"callStatus": call_status},
        )
        if not isinstance(payload, dict):
            raise PATLiveResponseError("PATLive call-update response was not a JSON object")
        return payload

    async def batch_set_call_status(
        self, updates: Sequence[dict[str, str]]
    ) -> list[dict[str, Any]]:
        """Change the workflow status of several calls."""
        payload = await self._request_json(
            "PATCH", "calls/batch/", retryable=False, json=list(updates)
        )
        if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
            raise PATLiveResponseError(
                "PATLive batch-update response was not a JSON array of calls"
            )
        return payload

    async def set_current_user_status(self, user_status_id: str) -> dict[str, Any]:
        """Change the authenticated user's availability status."""
        payload = await self._request_json(
            "PATCH", "users/", retryable=False, params={"userStatusId": user_status_id}
        )
        if not isinstance(payload, dict):
            raise PATLiveResponseError("PATLive user-update response was not a JSON object")
        return payload
