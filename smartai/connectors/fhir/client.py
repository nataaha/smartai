"""The FHIR REST client of FHIR connections: searches paged through Bundles, live
lookups and ValueSet expansion.

It authenticates with nothing, HTTP basic, a bearer token, or OAuth2 client
credentials (SMART Backend Services with a client secret — the token is fetched
once per client). Requests ask for `application/fhir+json`; throttling (429),
server errors and network failures are retried with exponential backoff
(honouring `Retry-After`), and every request — redirects and `next` links
included — goes through the same address guard as HTTP connections.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, AsyncIterator, Optional

import httpx
from pydantic import BaseModel, Field
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential

from smartai.connectors.fhir.models import FhirResourceSpec, FhirRuntime
from smartai.connectors.http.client import _is_retryable, _retry_after, check_host
from smartai.core.settings import HttpConnectorSettings

logger = logging.getLogger(__name__)

FHIR_JSON = "application/fhir+json"


class FhirPage(BaseModel):
    number: int
    url: str
    status_code: int
    #: The page's resources of the searched type (included resources and
    #: OperationOutcomes are left out).
    resources: list[dict[str, Any]] = Field(default_factory=list)
    #: The server's clock when it answered (`Date` header), UTC ISO.
    server_time: Optional[str] = None


def server_time(response: httpx.Response) -> Optional[str]:
    value = response.headers.get("Date")
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def bundle_resources(bundle: Any, resource_type: Optional[str] = None) -> list[dict[str, Any]]:
    """The resources of a searchset Bundle (`entry[].resource`), optionally of one type."""
    if not isinstance(bundle, dict) or bundle.get("resourceType") != "Bundle":
        return []
    found: list[dict[str, Any]] = []
    for entry in bundle.get("entry") or []:
        resource = entry.get("resource") if isinstance(entry, dict) else None
        if not isinstance(resource, dict):
            continue
        if (entry.get("search") or {}).get("mode") == "include":
            continue
        if resource_type is None or resource.get("resourceType") == resource_type:
            found.append(resource)
    return found


def next_link(bundle: Any) -> Optional[str]:
    for link in (bundle or {}).get("link") or []:
        if isinstance(link, dict) and link.get("relation") == "next" and link.get("url"):
            return str(link["url"])
    return None


class FhirClient:
    """Talk to one FHIR server.

    :param runtime: the connection, secret included.
    :param settings: the `http_connectors:` section (address guard, page cap).
    :param transport: test hook (an `httpx.MockTransport`); also skips the address check.
    """

    def __init__(
        self,
        runtime: FhirRuntime,
        settings: Optional[HttpConnectorSettings] = None,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.runtime = runtime
        self.spec = runtime.spec
        self.settings = settings or HttpConnectorSettings()
        self.transport = transport
        self._token: Optional[str] = None

    # ── transport ────────────────────────────────────────────────────────────

    async def _guard(self, request: httpx.Request) -> None:
        await asyncio.to_thread(check_host, request.url.host, self.settings.block_private_networks)

    def _client(self) -> httpx.AsyncClient:
        options: dict[str, Any] = {}
        hooks: list = []
        if self.transport is not None:
            options["transport"] = self.transport
        else:
            options["verify"] = self.spec.verify_tls
            hooks.append(self._guard)
        auth = self.spec.auth
        return httpx.AsyncClient(
            auth=httpx.BasicAuth(auth.username or "", self.runtime.secret or "") if auth.type == "basic" else None,
            headers={"Accept": FHIR_JSON, **self.spec.headers},
            timeout=self.spec.timeout,
            follow_redirects=True,
            event_hooks={"request": hooks},
            **options,
        )

    async def _authorization(self, client: httpx.AsyncClient) -> dict[str, str]:
        auth = self.spec.auth
        if auth.type == "bearer" and self.runtime.secret:
            return {"Authorization": f"Bearer {self.runtime.secret}"}
        if auth.type != "client_credentials":
            return {}
        if self._token is None:
            data = {"grant_type": "client_credentials", "client_id": auth.client_id or ""}
            if auth.scope:
                data["scope"] = auth.scope
            response = await client.post(
                auth.token_url or "",
                data=data,
                auth=httpx.BasicAuth(auth.client_id or "", self.runtime.secret or ""),
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            token = response.json().get("access_token")
            if not token:
                raise ValueError("the token endpoint returned no access_token")
            self._token = str(token)
        return {"Authorization": f"Bearer {self._token}"}

    async def _get(self, client: httpx.AsyncClient, url: str, params: Any = None) -> httpx.Response:
        backoff = wait_exponential(multiplier=1, min=1, max=30)

        def wait(state) -> float:
            after = _retry_after(state.outcome.exception() if state.outcome else None)
            return min(after, 60.0) if after is not None else backoff(state)

        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self.spec.retry.attempts),
            wait=wait,
            retry=retry_if_exception(_is_retryable),
            reraise=True,
        ):
            with attempt:
                headers = await self._authorization(client)
                response = await client.get(url, params=params, headers=headers)
                response.raise_for_status()
                return response
        raise AssertionError("unreachable")  # pragma: no cover

    def _url(self, path: str) -> str:
        return f"{self.spec.url}/{path.lstrip('/')}"

    # ── reads ────────────────────────────────────────────────────────────────

    async def capability(self) -> tuple[dict[str, Any], Optional[str]]:
        """The server's CapabilityStatement (`/metadata`) and its clock."""
        async with self._client() as client:
            response = await self._get(client, self._url("metadata"))
            return response.json(), server_time(response)

    async def iter_pages(self, resource: FhirResourceSpec, since: Optional[str] = None) -> AsyncIterator[FhirPage]:
        """Every page of a resource type's search, from `since` (exclusive) on."""
        params: list[tuple[str, str]] = [*resource.params.items(), ("_count", str(self.spec.page_size))]
        if since:
            params.append(("_lastUpdated", f"gt{since}"))
        max_pages = max(1, min(self.spec.max_pages, self.settings.max_pages))
        seen: set[str] = set()
        async with self._client() as client:
            url: Optional[str] = self._url(resource.type)
            query: Any = params
            for number in range(max_pages):
                response = await self._get(client, url, query)
                bundle = response.json()
                if isinstance(bundle, dict) and bundle.get("resourceType") == "OperationOutcome":
                    raise ValueError(f"{resource.type} search failed: {operation_outcome(bundle)}")
                yield FhirPage(
                    number=number + 1,
                    url=str(response.request.url),
                    status_code=response.status_code,
                    resources=bundle_resources(bundle, resource.type),
                    server_time=server_time(response),
                )
                link = next_link(bundle)
                if not link or link in seen:
                    return
                seen.add(link)
                # The link carries its own query (often an opaque paging token).
                url, query = link, None
            logger.warning(
                "connection %s: %s stopped after max_pages=%s; the rest is read next run",
                self.runtime.id,
                resource.type,
                max_pages,
            )

    async def search(self, resource_type: str, params: list[tuple[str, str]]) -> list[dict[str, Any]]:
        """One page of a search (live lookups)."""
        async with self._client() as client:
            response = await self._get(client, self._url(resource_type), params)
            return bundle_resources(response.json(), resource_type)

    async def expand(self, value_set: str, text: str = "", count: int = 20) -> list[dict[str, Any]]:
        """`ValueSet/$expand`: the codes of a ValueSet, filtered by `text`."""
        params: list[tuple[str, str]] = [("url", value_set), ("count", str(count))]
        if text:
            params.append(("filter", text))
        async with self._client() as client:
            response = await self._get(client, self._url("ValueSet/$expand"), params)
            return flatten_expansion(response.json())


def flatten_expansion(value_set: Any) -> list[dict[str, Any]]:
    """`expansion.contains`, nested groups flattened."""
    found: list[dict[str, Any]] = []

    def walk(items: Any) -> None:
        for item in items or []:
            if not isinstance(item, dict):
                continue
            if item.get("code") and not item.get("abstract"):
                found.append({k: item[k] for k in ("system", "code", "display") if k in item})
            walk(item.get("contains"))

    walk(((value_set or {}).get("expansion") or {}).get("contains"))
    return found


def operation_outcome(outcome: dict[str, Any]) -> str:
    issues = outcome.get("issue") or []
    texts = [
        str(issue.get("diagnostics") or (issue.get("details") or {}).get("text") or issue.get("code") or "")
        for issue in issues
        if isinstance(issue, dict)
    ]
    return "; ".join(t for t in texts if t) or "OperationOutcome"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
