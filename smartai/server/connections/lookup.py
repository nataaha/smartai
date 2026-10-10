"""Form fields looking values up in a connection.

A connection whose `usage` is `forms` or `both` can back a search field (a
picker) or a text field's validator. Three modes:

* `live`  — ask the source now: DHIS2's metadata API, a FHIR server's search
            (or `ValueSet/$expand` for a ValueSet), or an HTTP connection's
            `lookup` request. Answers are cached in Valkey for
            `connections.lookup_cache_seconds`. Needs nothing pulled first.
* `cache` — the connection's rows in ClickHouse `connection_metadata`
            (what the scheduled pulls brought in).
* `index` — the same rows in Typesense, for typo-tolerant search
            (connections with `search_index` on).

`cache` and `index` need the connection to pull (`usage` `pull`/`both`); a
forms-only connection is live only. Anyone signed in to the connection's
organisation (or any organisation, for a global connection) may look values up;
the options say nothing the form does not show anyway.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from typing import Any, Literal, Optional
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.connection.dhis2_httpx_manager import DHIS2ClientManager
from smartai.connectors import search_index
from smartai.connectors.dhis2.models import Dhis2ConnectionSpec
from smartai.connectors.fhir.client import FhirClient
from smartai.connectors.fhir.models import (
    NAME_SEARCHABLE,
    PARENT_SEARCH,
    VALUE_SET_PREFIX,
    FhirConnectionSpec,
    FhirRuntime,
)
from smartai.connectors.fhir.schema import display_name, identifier, ref_id
from smartai.connectors.http.client import BlockedURLError, HttpPullClient, check_host, describe_error
from smartai.connectors.http.models import ConnectionRuntime, ConnectionSpec, resolve_path
from smartai.core.security.secrets import SecretBox
from smartai.core.settings import Settings
from smartai.server.connections.exceptions import (
    ConnectionInvalidError,
    ConnectionNotFoundError,
    LookupUnavailableError,
)
from smartai.server.connections.models import DataConnection
from smartai.server.connections.warehouse import (
    ConnectionWarehouse,
    capabilities_of,
    pulls,
    resources_of,
    serves_forms,
    spec_of,
)
from smartai.server.forms.schemas import UserContext
from smartai.server.forms.utils import manages_all_organizations

logger = logging.getLogger(__name__)

LookupMode = Literal["live", "cache", "index"]
MODES: tuple[str, ...] = ("live", "cache", "index")


class LookupQuery(BaseModel):
    #: DHIS2: a metadata resource (`organisationUnits`); HTTP: the connection's resource.
    resource: str = ""
    q: str = Field(default="", max_length=200)
    mode: LookupMode = "cache"
    limit: int = Field(default=20, ge=1)
    #: Look these values up instead of searching (to show or check a stored value).
    ids: list[str] = Field(default_factory=list, max_length=200)
    #: Only children of this parent (org units under a district, ...).
    parent: Optional[str] = None


class LookupOption(BaseModel):
    value: str
    label: str
    code: Optional[str] = None
    parent: Optional[str] = None


class LookupResult(BaseModel):
    connection_id: str
    resource: str
    mode: LookupMode
    options: list[LookupOption]
    cached: bool = False


class FormConnection(BaseModel):
    """A connection form fields can use, as the form builder lists it."""

    id: str
    name: str
    type: str
    organization: Optional[str] = None
    capabilities: list[str]
    #: What can be looked up (DHIS2 metadata resources; an HTTP connection's resource).
    resources: list[str]
    modes: list[LookupMode]


def modes_of(connection: DataConnection) -> list[str]:
    capabilities = capabilities_of(connection)
    modes: list[str] = []
    if "live_query" in capabilities:
        modes.append("live")
    if pulls(connection.usage) and "metadata" in capabilities:
        modes.append("cache")
        if connection.search_index:
            modes.append("index")
    return modes


def _visible(connection: DataConnection, user: Optional[UserContext]) -> bool:
    if user is None or connection.organization is None or manages_all_organizations(user):
        return True
    return connection.organization == user.organization


def _option(row: dict[str, Any], value_field: str = "id", label_field: str = "name") -> Optional[LookupOption]:
    value = resolve_path(row, value_field)
    if value in (None, ""):
        return None
    label = resolve_path(row, label_field) or row.get("displayName") or value
    parent = row.get("parent_id") or resolve_path(row, "parent.id") or resolve_path(row, "program.id")
    code = row.get("code")
    return LookupOption(
        value=str(value), label=str(label), code=str(code) if code else None, parent=str(parent) if parent else None
    )


class LookupService:
    """One per request (it uses the request's Postgres session)."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        box: SecretBox,
        warehouse: ConnectionWarehouse,
        cache: Any = None,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._box = box
        self._warehouse = warehouse
        self._cache = cache
        self._transport = transport

    # ── listing ──────────────────────────────────────────────────────────────

    async def available(self, user: UserContext) -> list[FormConnection]:
        rows = (await self._session.exec(select(DataConnection).order_by(DataConnection.name))).all()
        return [
            FormConnection(
                id=str(row.id),
                name=row.name,
                type=row.type,
                organization=row.organization,
                capabilities=capabilities_of(row),
                resources=resources_of(row),
                modes=modes_of(row),
            )
            for row in rows
            if serves_forms(row.usage) and _visible(row, user)
        ]

    async def _connection(self, connection_id: str, user: Optional[UserContext]) -> DataConnection:
        try:
            key = uuid.UUID(str(connection_id))
        except ValueError:
            raise ConnectionNotFoundError(f"Connection {connection_id} not found.") from None
        connection = await self._session.get(DataConnection, key)
        if connection is None or not _visible(connection, user):
            raise ConnectionNotFoundError(f"Connection {connection_id} not found.")
        if not serves_forms(connection.usage):
            raise ConnectionInvalidError(f"Connection {connection.name} is not enabled for forms.")
        return connection

    # ── lookups ──────────────────────────────────────────────────────────────

    async def lookup(self, connection_id: str, query: LookupQuery, user: Optional[UserContext]) -> LookupResult:
        connection = await self._connection(connection_id, user)
        resources = resources_of(connection)
        resource = query.resource or resources[0]
        if resource not in resources:
            raise ConnectionInvalidError(f"{connection.name} has no resource {resource}.")
        if query.mode not in modes_of(connection):
            raise ConnectionInvalidError(f"{connection.name} does not support {query.mode} lookups.")
        spec = spec_of(connection)
        if isinstance(spec, FhirConnectionSpec) and query.mode != "live":
            stored = spec.resource(resource)
            if stored is None or stored.target != "metadata":
                raise ConnectionInvalidError(f"{resource} is only looked up live; it is not stored as metadata.")
        limit = min(query.limit, self._settings.connections.lookup_max_limit)
        query = query.model_copy(update={"resource": resource, "limit": limit})

        if query.mode == "live":
            options, cached = await self._live_cached(connection, query)
        else:
            options, cached = await self._stored(connection, query), False
        return LookupResult(
            connection_id=str(connection.id), resource=resource, mode=query.mode, options=options, cached=cached
        )

    async def existing(
        self, connection_id: str, resource: str, mode: LookupMode, values: list[str], user: Optional[UserContext]
    ) -> set[str]:
        """Which of `values` the connection knows (to check submitted form data)."""
        wanted = sorted({str(v) for v in values if v not in (None, "")})
        if not wanted:
            return set()
        result = await self.lookup(
            connection_id, LookupQuery(resource=resource, mode=mode, ids=wanted, limit=len(wanted)), user
        )
        return {option.value for option in result.options} & set(wanted)

    async def _stored(self, connection: DataConnection, query: LookupQuery) -> list[LookupOption]:
        limit = len(query.ids) if query.ids else query.limit
        try:
            if query.mode == "index":
                search = self._settings.search
                if search is None:
                    raise LookupUnavailableError("No search index (Typesense) is configured.")
                client = search_index.typesense_client(search)
                docs = await asyncio.to_thread(
                    search_index.search,
                    client,
                    self._settings.connections.search_collection,
                    str(connection.id),
                    query.resource,
                    query.q,
                    limit,
                    ids=query.ids or None,
                    parent_id=query.parent,
                )
                rows = [{**doc, "id": doc["record_id"]} for doc in docs]
            else:
                rows = await asyncio.to_thread(
                    self._warehouse.search_metadata,
                    str(connection.id),
                    query.resource,
                    "" if query.ids else query.q,
                    limit,
                    ids=query.ids or None,
                    parent_id=query.parent,
                )
        except LookupUnavailableError:
            raise
        except Exception as exc:
            raise LookupUnavailableError(f"The {query.mode} lookup failed: {describe_error(exc)}") from exc
        return [option for row in rows if (option := _option(row))]

    # ── live ─────────────────────────────────────────────────────────────────

    def _cache_key(self, connection: DataConnection, query: LookupQuery) -> str:
        what = json.dumps(
            [str(connection.updated_at), query.resource, query.q, sorted(query.ids), query.limit, query.parent]
        )
        return f"connections:lookup:{connection.id}:{hashlib.sha256(what.encode()).hexdigest()[:32]}"

    async def _live_cached(self, connection: DataConnection, query: LookupQuery) -> tuple[list[LookupOption], bool]:
        ttl = self._settings.connections.lookup_cache_seconds
        key = self._cache_key(connection, query)
        if self._cache is not None and ttl > 0:
            try:
                async with self._cache.connect() as valkey:
                    hit = await valkey.get(key)
                if hit:
                    return [LookupOption.model_validate(o) for o in json.loads(hit)], True
            except Exception as exc:
                logger.warning("lookup cache not available: %s", exc)
        options = await self._live(connection, query)
        if self._cache is not None and ttl > 0:
            try:
                async with self._cache.connect() as valkey:
                    await valkey.set(key, json.dumps([o.model_dump() for o in options]), ex=ttl)
            except Exception as exc:
                logger.warning("lookup not cached: %s", exc)
        return options, False

    async def _live(self, connection: DataConnection, query: LookupQuery) -> list[LookupOption]:
        spec = spec_of(connection)
        secret = self._box.decrypt(connection.secret_encrypted) if connection.secret_encrypted else None
        if isinstance(spec, ConnectionSpec):
            url = (spec.lookup.url if spec.lookup else None) or spec.request.url
        else:
            url = spec.url
        if self._transport is None:
            try:
                host = urlsplit(url).hostname or ""
                await asyncio.to_thread(check_host, host, self._settings.http_connectors.block_private_networks)
            except BlockedURLError as exc:
                raise LookupUnavailableError(str(exc)) from exc
        timeout = self._settings.connections.lookup_timeout
        try:
            async with asyncio.timeout(timeout):
                if isinstance(spec, Dhis2ConnectionSpec):
                    return await self._live_dhis2(spec, secret, query, timeout)
                if isinstance(spec, FhirConnectionSpec):
                    return await self._live_fhir(connection, spec, secret, query)
                return await self._live_http(connection, spec, secret, query)
        except (ConnectionInvalidError, LookupUnavailableError):
            raise
        except Exception as exc:
            raise LookupUnavailableError(f"{connection.name} did not answer: {describe_error(exc)}") from exc

    async def _live_dhis2(
        self, spec: Dhis2ConnectionSpec, password: Optional[str], query: LookupQuery, timeout: float
    ) -> list[LookupOption]:
        client = DHIS2ClientManager(
            base_url=f"{spec.url}/api",
            username=spec.username,
            password=password or "",
            timeout=timeout,
            retry_attempts=1,
            transport=self._transport,
        )
        rows = await client.search_metadata(
            query.resource, query.q, ids=query.ids or None, parent_id=query.parent, limit=query.limit
        )
        return [option for row in rows if (option := _option(row))]

    async def _live_fhir(
        self, connection: DataConnection, spec: FhirConnectionSpec, secret: Optional[str], query: LookupQuery
    ) -> list[LookupOption]:
        runtime = FhirRuntime(
            id=str(connection.id),
            organization=connection.organization,
            spec=spec.model_copy(update={"retry": spec.retry.model_copy(update={"attempts": 1})}),
            secret=secret if spec.auth.type != "none" else None,
        )
        client = FhirClient(runtime, self._settings.http_connectors, transport=self._transport)
        if query.resource.startswith(VALUE_SET_PREFIX):
            value_set = query.resource[len(VALUE_SET_PREFIX) :]
            if query.ids:
                # Codes are checked against the whole (bounded) expansion.
                codes = await client.expand(value_set, "", self._settings.connections.lookup_max_limit * 10)
                codes = [code for code in codes if code.get("code") in set(query.ids)]
            else:
                codes = await client.expand(value_set, query.q, query.limit)
            return [
                LookupOption(value=str(c["code"]), label=str(c.get("display") or c["code"]), code=c.get("system"))
                for c in codes
            ]

        params: list[tuple[str, str]] = [("_count", str(len(query.ids) if query.ids else query.limit))]
        if query.ids:
            params.append(("_id", ",".join(query.ids)))
        elif query.q:
            params.append(("name:contains" if query.resource in NAME_SEARCHABLE else "_content", query.q))
        if query.parent and query.resource in PARENT_SEARCH:
            params.append((PARENT_SEARCH[query.resource], query.parent))
        resources = await client.search(query.resource, params)
        options = []
        for resource in resources:
            if not resource.get("id"):
                continue
            parent = ref_id(resource.get("partOf") or resource.get("organization") or resource.get("managingOrganization"))
            options.append(
                LookupOption(
                    value=str(resource["id"]),
                    label=display_name(resource) or str(resource["id"]),
                    code=identifier(resource) or None,
                    parent=parent or None,
                )
            )
        return options

    async def _live_http(
        self, connection: DataConnection, spec: ConnectionSpec, secret: Optional[str], query: LookupQuery
    ) -> list[LookupOption]:
        lookup = spec.lookup
        runtime = ConnectionRuntime(
            id=str(connection.id),
            organization=connection.organization,
            spec=spec.model_copy(update={"retry": spec.retry.model_copy(update={"attempts": 1})}),
            secret=secret if spec.auth.type != "none" else None,
        )
        client = HttpPullClient(runtime, self._settings.http_connectors, transport=self._transport)
        rows = await client.lookup(query.q, ids=query.ids or None, limit=query.limit)
        options = [option for row in rows if (option := _option(row, lookup.value_field, lookup.label_field))]
        if query.ids:
            # An API without an id parameter answers a search; keep the exact matches.
            wanted = set(query.ids)
            options = [option for option in options if option.value in wanted]
        if query.parent:
            options = [option for option in options if option.parent == query.parent]
        return options[: query.limit] if not query.ids else options
