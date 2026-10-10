"""Async client pulling records from any HTTP(S) JSON API described by a `ConnectionSpec`.

It knows how to authenticate (none, bearer token, basic, API key), page through a
result (page number, offset, cursor, next link) and pick the records out of each
response. Throttling (429), server errors and network failures are retried with
exponential backoff — honouring `Retry-After` — before the run gives up and
Temporal retries the whole fetch.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import socket
from datetime import timedelta
from typing import Any, AsyncIterator, Optional
from urllib.parse import urljoin

import httpx
from pydantic import BaseModel, Field
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential

from smartai.connectors.http.models import (
    WATERMARK_PLACEHOLDER,
    ConnectionRuntime,
    format_watermark,
    parse_timestamp,
    resolve_path,
)
from smartai.core.settings import HttpConnectorSettings

logger = logging.getLogger(__name__)

__all__ = (
    "BlockedURLError",
    "HttpPullClient",
    "check_host",
    "Page",
    "describe_error",
    "extract_records",
    "is_retryable",
    "request_watermark",
)

_LINK_LOCAL = (ipaddress.ip_network("169.254.0.0/16"), ipaddress.ip_network("fe80::/10"))


class BlockedURLError(ValueError):
    """The URL resolves to an address connections may not reach."""


class Page(BaseModel):
    number: int
    url: str
    status_code: int
    records: list[dict[str, Any]] = Field(default_factory=list)


def _is_retryable(exc: BaseException) -> bool:
    """Transport failures, throttling and server errors are worth another try."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return isinstance(exc, httpx.TransportError)


def is_retryable(exc: BaseException) -> bool:
    """Whether a failed run is worth running again (Temporal retries those)."""
    if isinstance(exc, httpx.HTTPStatusError):
        return _is_retryable(exc)
    if isinstance(exc, (BlockedURLError, ValueError)):
        return False  # bad configuration or a non-JSON body: same result next time
    return True


def _retry_after(exc: Optional[BaseException]) -> Optional[float]:
    if isinstance(exc, httpx.HTTPStatusError):
        value = exc.response.headers.get("Retry-After")
        if value:
            try:
                return max(0.0, float(value))
            except ValueError:
                return None
    return None


def extract_records(body: Any, records_path: str) -> list[dict[str, Any]]:
    """The records in a response body. Scalars become `{"value": ...}`."""
    found = resolve_path(body, records_path)
    if found is None:
        return []
    items = found if isinstance(found, list) else [found]
    return [item if isinstance(item, dict) else {"value": item} for item in items]


def request_watermark(runtime: ConnectionRuntime, watermark: Optional[str]) -> Optional[str]:
    """The value sent to the API for this run's incremental filter (None: no filter)."""
    incremental = runtime.spec.incremental
    if incremental.mode == "none":
        return None
    value = watermark or incremental.initial_value
    if not value:
        return None
    if incremental.overlap_seconds and watermark:
        parsed = parse_timestamp(value)
        if parsed is not None:
            value = (parsed - timedelta(seconds=incremental.overlap_seconds)).isoformat(timespec="milliseconds")
    return format_watermark(value, incremental.format)


def _substitute(value: Any, watermark: Optional[str]) -> Any:
    """`{{watermark}}` replaced throughout strings, dicts and lists."""
    if isinstance(value, str):
        return value.replace(WATERMARK_PLACEHOLDER, watermark or "")
    if isinstance(value, dict):
        return {key: _substitute(item, watermark) for key, item in value.items()}
    if isinstance(value, list):
        return [_substitute(item, watermark) for item in value]
    return value


def check_host(host: str, block_private: bool) -> None:
    """Raise `BlockedURLError` if `host` resolves to an address connections may not reach."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return  # unresolvable: the request itself fails with a clear error
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if any(address in network for network in _LINK_LOCAL):
            raise BlockedURLError(f"{host} resolves to a link-local address")
        if block_private and (
            address.is_private or address.is_loopback or address.is_reserved or address.is_multicast
        ):
            raise BlockedURLError(f"{host} resolves to a private address")


class HttpPullClient:
    """Pull one connection's records.

    :param runtime: the connection, secret included.
    :param settings: the `http_connectors:` section.
    :param transport: test hook (an `httpx.MockTransport`); also skips the address check.
    """

    def __init__(
        self,
        runtime: ConnectionRuntime,
        settings: Optional[HttpConnectorSettings] = None,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.runtime = runtime
        self.spec = runtime.spec
        self.settings = settings or HttpConnectorSettings()
        self.transport = transport

    # ── transport ────────────────────────────────────────────────────────────

    def _auth(self) -> Optional[httpx.Auth]:
        auth = self.spec.auth
        if auth.type == "basic":
            return httpx.BasicAuth(auth.username or "", self.runtime.secret or "")
        return None

    def _auth_headers(self) -> dict[str, str]:
        auth = self.spec.auth
        if auth.type == "bearer" and self.runtime.secret:
            return {"Authorization": f"Bearer {self.runtime.secret}"}
        if auth.type == "api_key" and auth.key_location == "header" and self.runtime.secret:
            return {auth.key_name: self.runtime.secret}
        return {}

    def _auth_params(self) -> dict[str, str]:
        auth = self.spec.auth
        if auth.type == "api_key" and auth.key_location == "query" and self.runtime.secret:
            return {auth.key_name: self.runtime.secret}
        return {}

    async def _guard(self, request: httpx.Request) -> None:
        # Runs for every request, redirects included.
        host = request.url.host
        await asyncio.to_thread(check_host, host, self.settings.block_private_networks)

    def _client(self) -> httpx.AsyncClient:
        options: dict[str, Any] = {}
        hooks: list = []
        if self.transport is not None:
            options["transport"] = self.transport
        else:
            options["verify"] = self.spec.request.verify_tls
            hooks.append(self._guard)
        return httpx.AsyncClient(
            auth=self._auth(),
            headers=self._auth_headers(),
            timeout=self.spec.request.timeout or self.settings.default_timeout,
            follow_redirects=True,
            event_hooks={"request": hooks},
            **options,
        )

    async def _send(self, client: httpx.AsyncClient, request: dict[str, Any]) -> httpx.Response:
        retry = self.spec.retry
        backoff = wait_exponential(multiplier=1, min=retry.wait_min, max=retry.wait_max)

        def wait(state) -> float:
            after = _retry_after(state.outcome.exception() if state.outcome else None)
            return min(after, retry.wait_max) if after is not None else backoff(state)

        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(retry.attempts),
            wait=wait,
            retry=retry_if_exception(_is_retryable),
            reraise=True,
        ):
            with attempt:
                response = await client.request(**request)
                response.raise_for_status()
                return response
        raise AssertionError("unreachable")  # pragma: no cover

    # ── pages ────────────────────────────────────────────────────────────────

    def _base_request(self, watermark: Optional[str]) -> dict[str, Any]:
        spec = self.spec.request
        params = _substitute(dict(spec.params), watermark)
        incremental = self.spec.incremental
        if incremental.param and watermark:
            params[incremental.param] = watermark
        request: dict[str, Any] = {
            "method": spec.method,
            "url": spec.url,
            "params": {**params, **self._auth_params()},
            "headers": _substitute(dict(spec.headers), watermark),
        }
        if spec.method == "POST" and spec.body is not None:
            request["json"] = _substitute(spec.body, watermark)
        return request

    def _max_pages(self) -> int:
        return max(1, min(self.spec.pagination.max_pages, self.settings.max_pages))

    async def iter_pages(self, watermark: Optional[str] = None) -> AsyncIterator[Page]:
        """Every page of the result, in order. `watermark` is the already formatted filter value."""
        pagination = self.spec.pagination
        base = self._base_request(watermark)
        max_pages = self._max_pages()
        seen_cursors: set[str] = set()

        async with self._client() as client:
            request = base
            for number in range(max_pages):
                if pagination.type in ("page", "offset"):
                    params = dict(base["params"])
                    if pagination.type == "page":
                        params[pagination.page_param] = str(pagination.start_page + number)
                    else:
                        params[pagination.offset_param] = str(number * pagination.page_size)
                    if pagination.size_param:
                        params[pagination.size_param] = str(pagination.page_size)
                    request = {**base, "params": params}

                response = await self._send(client, request)
                body = response.json() if response.content else None
                records = extract_records(body, self.spec.response.records_path)
                yield Page(
                    number=number + 1,
                    url=str(response.request.url),
                    status_code=response.status_code,
                    records=records,
                )

                if pagination.type == "none":
                    return
                if pagination.type in ("page", "offset"):
                    if len(records) < pagination.page_size:
                        return
                    continue
                if pagination.type == "cursor":
                    cursor = resolve_path(body, pagination.cursor_path)
                    if cursor in (None, "") or not records or str(cursor) in seen_cursors:
                        return
                    seen_cursors.add(str(cursor))
                    request = {**base, "params": {**base["params"], pagination.cursor_param: str(cursor)}}
                    continue
                # next_link
                if pagination.next_link_path:
                    link = resolve_path(body, pagination.next_link_path)
                else:
                    link = response.links.get("next", {}).get("url")
                if not link or not isinstance(link, str):
                    return
                # The link carries its own query; only the auth parameter is re-added.
                url = httpx.URL(urljoin(str(response.request.url), link)).copy_merge_params(self._auth_params())
                request = {**base, "url": url, "params": None}

            logger.warning(
                "connection %s stopped after max_pages=%s; the rest is read next run",
                self.runtime.id,
                max_pages,
            )

    # ── live lookups ─────────────────────────────────────────────────────────

    def _lookup_request(self, q: str, record_id: Optional[str], limit: int) -> dict[str, Any]:
        lookup = self.spec.lookup
        if lookup is None:
            raise ValueError("this connection has no live lookup")

        def fill(value: str) -> str:
            return value.replace("{{q}}", q).replace("{{id}}", record_id or "")

        params = {key: fill(value) for key, value in lookup.params.items()}
        if record_id is not None and lookup.id_param:
            params[lookup.id_param] = record_id
        elif lookup.search_param:
            params[lookup.search_param] = record_id if record_id is not None else q
        if lookup.limit_param:
            params[lookup.limit_param] = str(limit)
        return {
            "method": "GET",
            "url": lookup.url or self.spec.request.url,
            "params": {**params, **self._auth_params()},
            "headers": {key: fill(value) for key, value in self.spec.request.headers.items()},
        }

    async def lookup(self, q: str = "", *, ids: Optional[list[str]] = None, limit: int = 20) -> list[dict[str, Any]]:
        """Records answering a search (or, with `ids`, those records) — one request
        per id when the API has no `id_param`."""
        lookup = self.spec.lookup
        if lookup is None:
            raise ValueError("this connection has no live lookup")
        records_path = lookup.records_path if lookup.records_path is not None else self.spec.response.records_path
        requests = [self._lookup_request(q, record_id, limit) for record_id in ids] if ids else [
            self._lookup_request(q, None, limit)
        ]
        found: list[dict[str, Any]] = []
        async with self._client() as client:
            for request in requests:
                response = await self._send(client, request)
                body = response.json() if response.content else None
                found.extend(extract_records(body, records_path))
        return found

    async def first_page(self, watermark: Optional[str] = None) -> Page:
        async for page in self.iter_pages(watermark):
            return page
        raise RuntimeError("no response")  # pragma: no cover


def describe_error(exc: BaseException) -> str:
    """A short, secret-free description of a failed fetch."""
    if isinstance(exc, httpx.HTTPStatusError):
        text = exc.response.text[:300]
        return f"HTTP {exc.response.status_code} from {exc.request.url.copy_with(query=None)}: {text}"
    if isinstance(exc, httpx.RequestError):
        return f"{type(exc).__name__} for {exc.request.url.copy_with(query=None)}: {exc}"
    if isinstance(exc, json.JSONDecodeError):
        return f"response is not JSON: {exc}"
    return f"{type(exc).__name__}: {exc}"
