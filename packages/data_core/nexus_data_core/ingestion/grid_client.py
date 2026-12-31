import asyncio
import random
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from email.utils import parsedate_to_datetime
from math import isfinite
from typing import Any

import httpx
import structlog

from nexus_data_core.config import Settings, get_settings
from nexus_data_core.ingestion.rate_limit import GridRateLimits

logger = structlog.get_logger()


class GridClientError(RuntimeError):
    pass


class GridGraphQLError(GridClientError):
    def __init__(self, errors: list[dict[str, Any]], data: dict[str, Any] | None = None) -> None:
        self.errors = errors
        self.data = data
        super().__init__("GRID GraphQL returned errors")


class GridAttemptLimit(GridClientError):
    pass


class GridClient:
    """Transport-only GRID client. Mapping to internal entities belongs in an adapter."""

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        attempt_limit: int | None = None,
        retry_wait_limit: float | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        if self.settings.grid_api_key is None:
            raise GridClientError("NEXUS_GRID_API_KEY is required for real GRID requests")
        self._client = httpx.AsyncClient(
            headers={
                "x-api-key": self.settings.grid_api_key.get_secret_value(),
                "content-type": "application/json",
                "user-agent": "nexus-intelligence/0.1.0",
            },
            timeout=self.settings.http_timeout_seconds,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
        )
        self.attempt_limit = attempt_limit
        self.retry_wait_limit = retry_wait_limit
        self.attempts = 0
        self.response_bytes = 0
        self.limits = GridRateLimits(
            self.settings.grid_central_rpm,
            self.settings.grid_series_global_rpm,
            self.settings.grid_series_per_id_rpm,
        )

    async def __aenter__(self) -> "GridClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._client.aclose()

    @staticmethod
    def _retry_after_seconds(value: str | None) -> float | None:
        if not value:
            return None
        try:
            seconds = float(value)
            return max(0.0, seconds) if isfinite(seconds) else None
        except ValueError:
            try:
                parsed = parsedate_to_datetime(value)
                return max(0.0, (parsed - datetime.now(tz=parsed.tzinfo)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return None

    async def _request(
        self,
        url: str,
        query: str,
        variables: Mapping[str, Any] | None,
        *,
        series_id: str | None = None,
        series_endpoint: bool = False,
    ) -> dict[str, Any]:
        for attempt in range(self.settings.http_max_retries + 1):
            if series_id is not None:
                await self.limits.acquire_series(series_id)
            elif series_endpoint:
                await self.limits.series_global.acquire()
            else:
                await self.limits.acquire_central()
            if self.attempt_limit is not None and self.attempts >= self.attempt_limit:
                raise GridAttemptLimit("GRID HTTP attempt limit reached")
            self.attempts += 1
            try:
                response = await self._client.post(url, json={"query": query, "variables": variables or {}})
                self.response_bytes += len(response.content)
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt >= self.settings.http_max_retries:
                        response.raise_for_status()
                    retry_after = self._retry_after_seconds(response.headers.get("Retry-After"))
                    delay = retry_after if retry_after is not None else (2**attempt) + random.random()
                    if self.retry_wait_limit is not None and delay > self.retry_wait_limit:
                        response.raise_for_status()
                    await asyncio.sleep(delay)
                    continue
                response.raise_for_status()
            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt >= self.settings.http_max_retries:
                    raise
                await asyncio.sleep((2**attempt) + random.random())
                continue
            return self._response_data(response)
        raise GridClientError("GRID request retry loop exhausted")

    @staticmethod
    def _response_data(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError:
            raise GridClientError("GRID response was not JSON") from None
        if not isinstance(payload, dict):
            raise GridClientError("GRID response was not an object")
        errors = payload.get("errors")
        data = payload.get("data")
        if isinstance(errors, list) and errors:
            raise GridGraphQLError(
                [item for item in errors if isinstance(item, dict)], data if isinstance(data, dict) else None
            )
        if not isinstance(data, dict):
            raise GridClientError("GRID response did not contain a data object")
        return data

    async def central(self, query: str, variables: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return await self._request(self.settings.grid_central_url, query, variables)

    async def series_state(
        self, series_id: str, query: str, *, use_series_id_variable: bool = True
    ) -> dict[str, Any]:
        return await self._request(
            self.settings.grid_series_state_url,
            query,
            {"seriesId": series_id} if use_series_id_variable else None,
            series_id=series_id,
        )

    async def series_schema(self, query: str) -> dict[str, Any]:
        return await self._request(self.settings.grid_series_state_url, query, None, series_endpoint=True)

    async def paginate_central(
        self,
        query: str,
        connection_key: str,
        variables: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        cursor: str | None = None
        while True:
            request_variables = dict(variables or {})
            request_variables["after"] = cursor
            data = await self.central(query, request_variables)
            connection = data[connection_key]
            for edge in connection.get("edges", []):
                yield edge["node"]
            page_info = connection.get("pageInfo", {})
            if not page_info.get("hasNextPage"):
                return
            next_cursor = page_info.get("endCursor")
            if not next_cursor or next_cursor == cursor:
                raise GridClientError("pagination cursor did not advance")
            cursor = next_cursor
