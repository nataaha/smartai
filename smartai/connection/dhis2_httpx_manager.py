"""Async DHIS2 Web API client.

DHIS2 is treated as a *polling* source: every call here is a finite request (or a
finite series of pages) for one extraction window. The ingestion workflow
(`smartai.orchestration`) decides the window; `smartai.connectors.dhis2.source`
drives the iterators below and publishes what they yield to Kafka.

Timestamps DHIS2 filters on (`lastUpdated`, `updatedAfter`) are in the *server's*
local time, so windows are expressed in that clock too — see :meth:`get_server_time`.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Any, AsyncGenerator, AsyncIterator, Iterable, Optional, Sequence, Tuple, Union

import httpx
from dateutil.relativedelta import relativedelta
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from smartai.core.settings import get_base_settings

load_dotenv()

logger = logging.getLogger(__name__)

DateLike = Union[str, date, datetime]

#: Response keys the tracker endpoints have used for the page of records
#: (`instances` on 2.38–2.40, the resource name from 2.41).
_TRACKER_KEYS = {"events": ("events", "instances"), "enrollments": ("enrollments", "instances")}


def _is_retryable(exc: BaseException) -> bool:
    """Transport failures, throttling and server errors are worth another try."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return isinstance(exc, httpx.TransportError)


def _timestamp(value: DateLike) -> str:
    """DHIS2 timestamp filter format: `yyyy-MM-ddTHH:mm:ss.SSS`, no zone."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None).isoformat(timespec="milliseconds")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _as_date(value: DateLike) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.fromisoformat(value).date()


def month_windows(start: DateLike, end: DateLike) -> list[tuple[date, date]]:
    """Split `[start, end]` into calendar-month chunks (both ends inclusive)."""
    first, last = _as_date(start), _as_date(end)
    windows: list[tuple[date, date]] = []
    cursor = first
    while cursor <= last:
        month_end = cursor.replace(day=1) + relativedelta(months=1) - timedelta(days=1)
        windows.append((cursor, min(month_end, last)))
        cursor = month_end + timedelta(days=1)
    return windows


class DHIS2ClientManager(BaseModel):
    """
    # Usage Example
    async def main():
        dhis2 = DHIS2ClientManager(
            base_url="https://dhis2-instance.org/api",
            username="api_user",
            password="secure_password",
            max_connections=5,
        )

        # Aggregate data values changed since the last sync
        async for values in dhis2.iter_data_values(
            data_sets=["abc123"], org_units=["xyz789"], last_updated="2026-09-29T10:00:00"
        ):
            process_data(values)

        # Paged metadata
        async for page in dhis2.iter_metadata("organisationUnits", fields="id,name,code"):
            process_data(page)

    Connection details left unset are filled from the `dhis2:` section of the YAML
    config, then from `DHIS2_BASE_URL` / `DHIS2_USERNAME` / `DHIS2_PASSWORD`; values
    passed explicitly always win, which is what lets several instances be polled.
    """

    base_url: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    timeout: float = 120.0
    max_connections: int = 20
    rate_limit: Optional[int] = None
    page_size: int = 1000
    retry_attempts: int = 3
    retry_wait_min: float = 4.0
    retry_wait_max: float = 30.0
    #: DHIS2 < 2.41 tracker API: `orgUnit`/`ouMode` instead of `orgUnits`/`orgUnitMode`.
    tracker_legacy_params: bool = False
    auth: Optional[Tuple] = None
    #: Custom httpx transport (tests).
    transport: Optional[Any] = None

    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.httpx_config = None
        if self.base_url is None:
            self.httpx_config = self._load_config()
        self.base_url = (self.base_url or os.getenv("DHIS2_BASE_URL") or "http://localhost").rstrip("/")
        self.username = self.username or os.getenv("DHIS2_USERNAME")
        self.password = self.password or os.getenv("DHIS2_PASSWORD")
        if self.auth is None and self.username is not None:
            self.auth = (self.username, self.password or "")
        self._semaphore = asyncio.Semaphore(self.max_connections)
        self._rate_limiter = asyncio.Semaphore(self.rate_limit) if self.rate_limit else None

    @classmethod
    def from_source(cls, source: Any, **kwargs) -> "DHIS2ClientManager":
        """Build a client for one `dhis2.sources` entry (`DHIS2SourceSettings`)."""
        return cls(
            base_url=source.api_url,
            username=source.username,
            password=source.password,
            timeout=source.timeout,
            max_connections=source.max_connections,
            page_size=source.page_size,
            tracker_legacy_params=source.tracker_legacy_params,
            **kwargs,
        )

    def _load_config(self) -> Optional[dict]:
        """Fill unset connection details from the `dhis2:` YAML section."""
        try:
            dhis2 = get_base_settings().dhis2
        except RuntimeError as exc:
            logger.warning("DHIS2 config not loaded: %s", exc)
            return None
        if not dhis2.sources:
            logger.warning("DHIS2 profile not found in config file")
            return None
        # Multi-instance layout: an unqualified client talks to the first one
        # (the legacy flat keys are read as that source).
        source = dhis2.sources[0]
        if "url" in source.model_fields_set:
            self.base_url = source.api_url
        self.username = self.username or source.username
        self.password = self.password or source.password
        return source.model_dump()

    # ── transport ────────────────────────────────────────────────────────────

    @asynccontextmanager
    async def client_session(self) -> AsyncGenerator[httpx.AsyncClient]:
        """Managed async client with connection pooling and cleanup"""
        options: dict[str, Any] = {}
        if self.transport is not None:
            options["transport"] = self.transport
        else:
            options["http2"] = True
            options["limits"] = httpx.Limits(
                max_connections=self.max_connections,
                max_keepalive_connections=min(20, self.max_connections),
                keepalive_expiry=5,
            )
        async with httpx.AsyncClient(
            base_url=self.base_url,
            auth=self.auth,
            timeout=self.timeout,
            follow_redirects=True,
            event_hooks={"request": [self._log_request], "response": [self._log_response]},
            **options,
        ) as client:
            yield client

    async def _log_request(self, request: httpx.Request):
        """Log outgoing requests"""
        logger.debug("Request: %s %s", request.method, request.url)

    async def _log_response(self, response: httpx.Response):
        """Log responses"""
        logger.debug(
            "Response: %s %s %s", response.status_code, response.request.method, response.request.url
        )

    async def _make_request(
        self,
        client: httpx.AsyncClient,
        endpoint: str,
        params: Optional[Any] = None,
        method: str = "GET",
    ) -> httpx.Response:
        """Execute request with retry logic and rate limiting"""
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self.retry_attempts),
            wait=wait_exponential(multiplier=1, min=self.retry_wait_min, max=self.retry_wait_max),
            retry=retry_if_exception(_is_retryable),
            reraise=True,
        ):
            with attempt:
                if self._rate_limiter:
                    async with self._rate_limiter:
                        return await self._execute_request(client, endpoint, params, method)
                return await self._execute_request(client, endpoint, params, method)

    async def _execute_request(
        self,
        client: httpx.AsyncClient,
        endpoint: str,
        params: Optional[Any],
        method: str,
    ) -> httpx.Response:
        """Execute the actual HTTP request with connection pooling"""
        async with self._semaphore:
            response = await client.request(method, endpoint, params=params)
            response.raise_for_status()
            return response

    # ── extraction windows ───────────────────────────────────────────────────

    async def get_system_info(self) -> dict:
        """`/system/info`: version, revision, `serverDate`, ..."""
        async with self.client_session() as client:
            response = await self._make_request(client, "/system/info")
            return response.json()

    async def get_server_time(self) -> datetime:
        """The DHIS2 server's current local time (naive).

        `lastUpdated` filters compare against this clock, so it — not ours — is
        what a sync watermark has to be taken from.
        """
        async with self.client_session() as client:
            response = await self._make_request(client, "/system/info")
            server_date = response.json().get("serverDate")
        if not server_date:
            raise ValueError("DHIS2 /system/info returned no serverDate")
        return datetime.fromisoformat(server_date).replace(tzinfo=None)

    async def iter_data_values(
        self,
        data_sets: Sequence[str],
        org_units: Sequence[str],
        last_updated: Optional[DateLike] = None,
        start_date: Optional[DateLike] = None,
        end_date: Optional[DateLike] = None,
        children: bool = True,
        include_deleted: bool = True,
    ) -> AsyncIterator[list[dict]]:
        """Aggregate data values, one list per request.

        Incremental: pass `last_updated` — one request per data set for everything
        changed since then. Backfill: pass `start_date`/`end_date` (period dates) —
        one request per data set per calendar month, so no response is unbounded.
        `/dataValueSets` itself is not paged.
        """
        if last_updated is None and (start_date is None or end_date is None):
            raise ValueError("pass last_updated, or both start_date and end_date")
        if not data_sets or not org_units:
            return

        base: list[tuple[str, Any]] = [("orgUnit", ou) for ou in org_units]
        base += [("children", str(children).lower()), ("includeDeleted", str(include_deleted).lower())]
        if last_updated is not None:
            windows: list[list[tuple[str, Any]]] = [[("lastUpdated", _timestamp(last_updated))]]
        else:
            windows = [
                [("startDate", first.isoformat()), ("endDate", last.isoformat())]
                for first, last in month_windows(start_date, end_date)
            ]

        async with self.client_session() as client:
            for data_set in data_sets:
                for window in windows:
                    response = await self._make_request(
                        client, "/dataValueSets", params=[("dataSet", data_set), *base, *window]
                    )
                    values = response.json().get("dataValues") or []
                    if values:
                        yield values

    async def iter_tracker(
        self,
        kind: str,
        programs: Sequence[str],
        org_units: Sequence[str] = (),
        updated_after: Optional[DateLike] = None,
        occurred_after: Optional[DateLike] = None,
        occurred_before: Optional[DateLike] = None,
        include_deleted: bool = True,
        page_size: Optional[int] = None,
    ) -> AsyncIterator[list[dict]]:
        """Tracker `events` or `enrollments`, one list per page.

        Incremental runs filter on `updated_after`; backfills on the
        occurred/enrolled date range. Without `org_units` every unit the user can
        reach is read.
        """
        if kind not in _TRACKER_KEYS:
            raise ValueError(f"unknown tracker resource: {kind}")
        page_size = page_size or self.page_size
        after_key, before_key = (
            ("occurredAfter", "occurredBefore") if kind == "events" else ("enrolledAfter", "enrolledBefore")
        )

        base: dict[str, Any] = {"pageSize": page_size, "includeDeleted": str(include_deleted).lower()}
        if kind == "events":
            base["fields"] = "*"
        else:
            base["fields"] = "*,!events,!relationships"
        mode_key = "ouMode" if self.tracker_legacy_params else "orgUnitMode"
        if org_units:
            base[mode_key] = "DESCENDANTS"
            if self.tracker_legacy_params:
                base["orgUnit"] = ";".join(org_units)
            else:
                base["orgUnits"] = ",".join(org_units)
        else:
            base[mode_key] = "ACCESSIBLE"
        if updated_after is not None:
            base["updatedAfter"] = _timestamp(updated_after)
        if occurred_after is not None:
            base[after_key] = _timestamp(occurred_after)
        if occurred_before is not None:
            base[before_key] = _timestamp(occurred_before)

        async with self.client_session() as client:
            for program in programs:
                page = 1
                while True:
                    response = await self._make_request(
                        client, f"/tracker/{kind}", params={**base, "program": program, "page": page}
                    )
                    data = response.json()
                    records = next((data[k] for k in _TRACKER_KEYS[kind] if k in data), [])
                    if records:
                        yield records
                    if len(records) < page_size:
                        break
                    page += 1

    async def iter_metadata(
        self,
        resource: str,
        fields: str = "id,name,code,shortName,created,lastUpdated",
        last_updated: Optional[DateLike] = None,
        page_size: Optional[int] = None,
    ) -> AsyncIterator[list[dict]]:
        """A metadata collection (`dataElements`, `organisationUnits`, ...), page by page."""
        params: dict[str, Any] = {"fields": fields}
        if last_updated is not None:
            params["filter"] = f"lastUpdated:gt:{_timestamp(last_updated)}"
        async for page in self.get_paginated_data(
            f"/{resource}", params=params, page_size=page_size or self.page_size
        ):
            records = page.get(resource) or []
            if records:
                yield records

    async def search_metadata(
        self,
        resource: str,
        q: str = "",
        *,
        ids: Optional[list[str]] = None,
        parent_id: Optional[str] = None,
        limit: int = 20,
    ) -> list[dict]:
        """One page of a metadata collection matching `q` (name, code or id) or with these ids.

        Live lookups from form fields; `resource` must already be checked against
        what the connection allows.
        """
        params: list[tuple[str, Any]] = [
            ("fields", "id,name,displayName,code,level,path,parent[id],program[id]"),
            ("pageSize", str(limit)),
            ("page", "1"),
            ("order", "name:asc"),
        ]
        if ids:
            params.append(("filter", f"id:in:[{','.join(ids)}]"))
        elif q:
            params.append(("filter", f"identifiable:token:{q}"))
        if parent_id:
            params.append(("filter", f"parent.id:eq:{parent_id}"))
        async with self.client_session() as client:
            response = await self._make_request(client, f"/{resource}", params=params)
            return response.json().get(resource) or []

    async def get_paginated_data(
        self,
        endpoint: str,
        params: Optional[dict] = None,
        page_size: int = 250,
    ) -> AsyncIterator[dict]:
        """Generator over a pager-driven DHIS2 collection (metadata endpoints).

        `/dataValueSets` has no pager — use :meth:`iter_data_values` for it.
        """
        current_params = {**(params or {}), "pageSize": page_size, "page": 1}
        current_params.pop("paging", None)

        async with self.client_session() as client:
            while True:
                response = await self._make_request(client, endpoint, params=current_params)
                data = response.json()
                yield data
                if not data.get("pager", {}).get("nextPage"):
                    break
                current_params["page"] += 1

    # ── lookups ──────────────────────────────────────────────────────────────

    async def get_datasets(self, params: Optional[dict] = None):
        async with self.client_session() as client:
            response = await self._make_request(
                client,
                "/dataSets",
                params=params or {"fields": "id,name,code", "paging": "false"},
            )
            return response.json().get("dataSets")

    async def get_programs(self, params: Optional[dict] = None):
        async with self.client_session() as client:
            response = await self._make_request(
                client,
                "/programs",
                params=params or {"fields": "id,name,programType", "paging": "false"},
            )
            return response.json().get("programs")

    async def get_user_info(self, params: Optional[dict] = None):
        async with self.client_session() as client:
            response = await self._make_request(
                client,
                "/me",
                params=params
                or {"fields": "id,username,displayName,organisationUnits,dataSets,programs", "paging": "false"},
            )
            return response.json()

    async def get_root_organisation_units(self, params: Optional[dict] = None):
        async with self.client_session() as client:
            response = await self._make_request(
                client,
                "/organisationUnits",
                params=params or {"fields": "id,name,code", "paging": "false", "filter": "level:eq:1"},
            )
            return response.json().get("organisationUnits")

    async def get_data(self, resource: str, params: Optional[dict] = None):
        async with self.client_session() as client:
            response = await self._make_request(
                client,
                f"/{resource}",
                params=params or {"fields": "id,name,code,shortName", "paging": "false"},
            )
            return response.json().get(f"{resource}")


def ids(items: Optional[Iterable[Any]]) -> list[str]:
    """Ids out of a DHIS2 reference list (`[{"id": ...}]` or plain id strings)."""
    return [item["id"] if isinstance(item, dict) else item for item in items or []]
