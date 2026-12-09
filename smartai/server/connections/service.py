"""Connections (HTTP and DHIS2): storage, permissions, and keeping Temporal and
ClickHouse in step.

A connection row is the source of truth. Every change is committed first, then
mirrored onto its Temporal schedule and into ClickHouse (the `connections`
mirror, an HTTP connection's mapped view); if either is unreachable the change
still stands (the response carries `schedule_warning` / `warehouse_warning`) and
the worker reconciles both when it next starts. Running now needs Temporal and
fails with 503 without it.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import aclosing
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlsplit

import httpx
from sqlalchemy import delete
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from smartai.connection.dhis2_httpx_manager import DHIS2ClientManager, ids
from smartai.connectors.dhis2.models import Dhis2BackfillRequest, Dhis2ConnectionSpec
from smartai.connectors.fhir.client import FhirClient
from smartai.connectors.fhir.models import FhirConnectionSpec, FhirRuntime
from smartai.connectors.hl7.models import Hl7ConnectionSpec
from smartai.connectors.hl7.parser import Hl7Error, message_summary
from smartai.connectors.hl7.parser import parse as parse_hl7
from smartai.connectors.hl7.schema import envelope as hl7_envelope
from smartai.connectors.hl7.schema import normalise as normalise_hl7
from smartai.connectors.http.client import (
    BlockedURLError,
    HttpPullClient,
    check_host,
    describe_error,
    request_watermark,
)
from smartai.connectors.http.models import ConnectionRuntime, ConnectionSpec
from smartai.connectors import search_index
from smartai.connectors.views import VIEW_NAMES as CONNECTION_VIEWS
from smartai.connectors.http.schema import envelope, mapped_row
from smartai.core.security.secrets import SecretBox
from smartai.core.settings import Settings
from smartai.orchestration.schedules import ConnectionScheduler, ScheduledConnection
from smartai.server.connections.constants import (
    PERMISSION_ALL,
    PERMISSION_CREATE,
    PERMISSION_DELETE,
    PERMISSION_RUN,
    PERMISSION_UPDATE,
    PERMISSION_VIEW,
    RUN_HISTORY_LIMIT,
    WORKFLOW_ADMIN_ROLES,
)
from smartai.server.connections.hl7_endpoint import hl7_endpoint
from smartai.server.connections.exceptions import (
    ConnectionConflictError,
    ConnectionInvalidError,
    ConnectionNotFoundError,
    ConnectionPermissionError,
    OrchestratorUnavailableError,
    WarehouseUnavailableError,
)
from smartai.server.connections.models import (
    RUN_RUNNING,
    STATUS_ACTIVE,
    STATUS_STOPPED,
    TYPE_DHIS2,
    TYPE_FHIR,
    TYPE_HL7,
    TYPE_HTTP,
    DataConnection,
    DataConnectionRun,
)
from smartai.server.connections.warehouse import (
    ConnectionWarehouse,
    capabilities_of,
    mirror_values,
    pulls,
    resources_of,
    source_id_of,
    source_of,
    spec_of,
)
from smartai.server.connections.schemas import (
    AnySpec,
    BackfillRange,
    ConnectionCapabilities,
    ConnectionCreate,
    ConnectionOut,
    ConnectionsMe,
    ConnectionTest,
    ConnectionTestResult,
    ConnectionUpdate,
    MappedPreview,
    ReindexResult,
    RunOut,
    RunStarted,
)
from smartai.server.forms.models import utcnow
from smartai.server.forms.schemas import UserContext
from smartai.server.forms.utils import has_grant, manages_all_organizations

logger = logging.getLogger(__name__)

SchedulerFactory = Callable[[], Awaitable[ConnectionScheduler]]

#: Auth types that are useless without a secret.
_NEEDS_SECRET = ("bearer", "api_key", "basic", "client_credentials")


# ── permissions ───────────────────────────────────────────────────────────────


#: `workflow:` permission -> action on the `integrations` resource (`<org>:<app>:integrations:<action>`).
_GRANT_ACTIONS = {
    PERMISSION_VIEW: "read",
    PERMISSION_CREATE: "write",
    PERMISSION_UPDATE: "update",
    PERMISSION_DELETE: "delete",
    PERMISSION_RUN: "run",
}


def has_permission(user: UserContext, permission: str) -> bool:
    if user.is_admin:
        return True
    if {role.lower() for role in user.roles} & WORKFLOW_ADMIN_ROLES:
        return True
    if permission in _GRANT_ACTIONS and has_grant(user, "integrations", _GRANT_ACTIONS[permission]):
        return True
    return permission in user.permissions or PERMISSION_ALL in user.permissions


def capabilities(user: UserContext) -> ConnectionCapabilities:
    return ConnectionCapabilities(
        view=has_permission(user, PERMISSION_VIEW),
        create=has_permission(user, PERMISSION_CREATE),
        update=has_permission(user, PERMISSION_UPDATE),
        delete=has_permission(user, PERMISSION_DELETE),
        run=has_permission(user, PERMISSION_RUN),
        manage_all_organizations=manages_all_organizations(user),
    )


def _require(user: UserContext, *permissions: str) -> None:
    """At least one of `permissions`."""
    if not any(has_permission(user, permission) for permission in permissions):
        raise ConnectionPermissionError(f"This needs the {' or '.join(permissions)} permission.")


def _visible(connection: DataConnection, user: UserContext) -> bool:
    return manages_all_organizations(user) or connection.organization == user.organization


_spec = spec_of


def _dhis2_interval(spec: Dhis2ConnectionSpec) -> int:
    """What a DHIS2 connection keeps in `interval_minutes`: its shortest enabled stream interval."""
    enabled = spec.streams.enabled()
    return min(enabled.values()) if enabled else 0


def _out(
    connection: DataConnection, warning: Optional[str] = None, warehouse_warning: Optional[str] = None
) -> ConnectionOut:
    return ConnectionOut(
        id=str(connection.id),
        type=connection.type,
        name=connection.name,
        description=connection.description,
        organization=connection.organization,
        usage=connection.usage,
        source=connection.source,
        source_id=source_id_of(connection),
        search_index=connection.search_index,
        capabilities=capabilities_of(connection),
        resources=resources_of(connection),
        spec=_spec(connection),
        has_secret=bool(connection.secret_encrypted),
        interval_minutes=connection.interval_minutes,
        status=connection.status,
        watermark=connection.watermark,
        watermarks=connection.watermarks or {},
        last_run_at=connection.last_run_at,
        last_status=connection.last_status,
        last_error=connection.last_error,
        last_records=connection.last_records,
        created_by=connection.created_by,
        updated_by=connection.updated_by,
        created_at=connection.created_at,
        updated_at=connection.updated_at,
        schedule_warning=warning,
        warehouse_warning=warehouse_warning,
    )


def _scheduled(connection: DataConnection) -> ScheduledConnection:
    return ScheduledConnection(
        id=str(connection.id),
        type=connection.type,
        interval_minutes=connection.interval_minutes,
        # A forms-only connection is never pulled on a schedule.
        active=connection.status == STATUS_ACTIVE and pulls(connection.usage),
        streams=_spec(connection).streams.intervals() if connection.type == TYPE_DHIS2 else {},
    )


class ConnectionService:
    """One per request.

    :param scheduler: returns the Temporal-backed scheduler; connects lazily so the
        API works (minus scheduling) while Temporal is down.
    :param transport: test hook for the "test connection" requests.
    """

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        box: SecretBox,
        scheduler: SchedulerFactory,
        *,
        warehouse: Optional[ConnectionWarehouse] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._box = box
        self._scheduler_factory = scheduler
        self._warehouse = warehouse
        self._transport = transport

    # ── helpers ──────────────────────────────────────────────────────────────

    async def _scheduler(self) -> ConnectionScheduler:
        try:
            return await self._scheduler_factory()
        except Exception as exc:
            raise OrchestratorUnavailableError(f"Temporal is not available: {exc}") from exc

    async def _sync_schedule(self, connection: DataConnection) -> Optional[str]:
        """Mirror the row onto its schedule; a warning instead of an error on failure."""
        try:
            await (await self._scheduler()).upsert(_scheduled(connection))
            return None
        except Exception as exc:
            logger.warning("schedule of connection %s not updated: %s", connection.id, exc)
            return f"Saved, but the schedule could not be updated ({exc}). It is applied when the worker restarts."

    async def _sync_warehouse(
        self, connection: DataConnection, *, previous_table: Optional[str] = None, deleted: bool = False
    ) -> Optional[str]:
        """Mirror the row into ClickHouse and (re)create or drop its mapped view;
        a warning instead of an error on failure."""
        if self._warehouse is None:
            return None
        spec = _spec(connection)
        http = isinstance(spec, ConnectionSpec)
        try:
            await asyncio.to_thread(self._warehouse.mirror, [mirror_values(connection, deleted=deleted)])
            if http and (deleted or previous_table or spec.mapping):
                await asyncio.to_thread(
                    self._warehouse.apply_view,
                    str(connection.id),
                    None if deleted else spec,
                    previous_table or (spec.mapping.table if deleted and spec.mapping else None),
                )
            return None
        except Exception as exc:
            logger.warning("ClickHouse not updated for connection %s: %s", connection.id, exc)
            return f"Saved, but ClickHouse could not be updated ({describe_error(exc)}). It catches up when the worker restarts."

    async def _load(self, connection_id: str, user: UserContext) -> DataConnection:
        try:
            key = uuid.UUID(connection_id)
        except ValueError:
            raise ConnectionNotFoundError(f"Connection {connection_id} not found.") from None
        connection = await self._session.get(DataConnection, key)
        if connection is None or not _visible(connection, user):
            raise ConnectionNotFoundError(f"Connection {connection_id} not found.")
        return connection

    async def _validate(
        self,
        spec: AnySpec,
        interval: int,
        has_secret: bool,
        organization: Optional[str],
        own_id: Optional[uuid.UUID] = None,
        *,
        usage: str = "pull",
        indexed: bool = False,
    ) -> None:
        minimum = self._settings.http_connectors.min_interval_minutes
        http = isinstance(spec, ConnectionSpec)
        if http and not pulls(usage) and spec.lookup is None:
            raise ConnectionInvalidError("A connection used by forms only needs a live lookup request.")
        if indexed and not pulls(usage):
            raise ConnectionInvalidError("Only a connection that pulls data can be indexed for search.")
        if indexed and http and spec.target.table != "metadata":
            raise ConnectionInvalidError("Only metadata (target table metadata) can be indexed for search.")
        if isinstance(spec, Dhis2ConnectionSpec):
            for stream, minutes in spec.streams.enabled().items():
                if minutes < minimum:
                    raise ConnectionInvalidError(f"The {stream} interval must be 0 (off) or at least {minimum} minutes.")
            if not has_secret:
                raise ConnectionInvalidError("A DHIS2 connection needs the password of its user.")
            await self._check_url(spec.url)
            await self._check_source_id(spec.source_id, own_id)
            return
        if isinstance(spec, Hl7ConnectionSpec):
            if not pulls(usage):
                raise ConnectionInvalidError("An HL7 v2 connection receives data; it cannot be for forms only.")
            await self._check_sender(spec, own_id)
            return
        if isinstance(spec, FhirConnectionSpec):
            if indexed and not any(resource.target == "metadata" for resource in spec.resources):
                raise ConnectionInvalidError("Only metadata resources can be indexed; this connection reads none.")
            if pulls(usage) and interval < minimum:
                raise ConnectionInvalidError(f"The interval must be at least {minimum} minutes.")
            if spec.auth.type in _NEEDS_SECRET and not has_secret:
                raise ConnectionInvalidError(f"{spec.auth.type} authentication needs a secret.")
            await self._check_url(spec.url)
            if spec.auth.token_url:
                await self._check_url(spec.auth.token_url)
            return
        if interval < minimum:
            raise ConnectionInvalidError(f"The interval must be at least {minimum} minutes.")
        if spec.auth.type in _NEEDS_SECRET and not has_secret:
            raise ConnectionInvalidError(f"{spec.auth.type} authentication needs a secret.")
        await self._check_url(spec.request.url)
        if spec.mapping:
            await self._check_table(spec.mapping.table, organization, own_id)

    async def _check_sender(self, spec: Hl7ConnectionSpec, own_id: Optional[uuid.UUID]) -> None:
        """Two connections may not claim the same sender from the same addresses: the listener
        could not tell them apart."""
        mine = spec.identity()
        others = await self._session.exec(select(DataConnection).where(DataConnection.type == TYPE_HL7))
        for other in others.all():
            if other.id == own_id:
                continue
            theirs = Hl7ConnectionSpec.model_validate(other.spec)
            if theirs.identity() == mine:
                where = f" ({', '.join(spec.allowed_peers)})" if spec.allowed_peers else ""
                raise ConnectionConflictError(f"Connection {other.name} already receives from {spec.source()}{where}.")

    async def _check_source_id(self, source_id: str, own_id: Optional[uuid.UUID]) -> None:
        """The source id tags every row in the shared DHIS2 tables, so it is unique across organisations."""
        others = await self._session.exec(select(DataConnection).where(DataConnection.type == TYPE_DHIS2))
        for other in others.all():
            if other.id != own_id and (other.spec or {}).get("source_id", "").lower() == source_id.lower():
                raise ConnectionConflictError(f"Another DHIS2 connection already uses the source id {source_id}.")

    async def _check_url(self, url: str) -> None:
        host = urlsplit(url).hostname or ""
        try:
            await asyncio.to_thread(check_host, host, self._settings.http_connectors.block_private_networks)
        except BlockedURLError as exc:
            raise ConnectionInvalidError(str(exc)) from exc

    async def _check_table(self, table: str, organization: Optional[str], own_id: Optional[uuid.UUID]) -> None:
        s = self._settings
        reserved = {
            s.connections.connections_table,
            s.connections.data_table,
            s.connections.metadata_table,
            s.forms.events_table,
            s.clickhouse.stream_table,
            s.clickhouse.capture_table,
            *CONNECTION_VIEWS,
        }
        if table.lower() in {name.lower() for name in reserved}:
            raise ConnectionConflictError(f"Table {table} is reserved.")
        # The mapped table is a view over one connection's rows.
        for other in (await self._session.exec(select(DataConnection))).all():
            if other.id == own_id or not (other.spec or {}).get("mapping"):
                continue
            if other.spec["mapping"].get("table", "").lower() == table.lower():
                raise ConnectionConflictError(f"Table {table} is used by connection {other.name}.")

    # ── queries ──────────────────────────────────────────────────────────────

    async def me(self, user: UserContext) -> ConnectionsMe:
        caps = capabilities(user)
        return ConnectionsMe(
            organization=user.organization,
            capabilities=caps,
            hl7_listener=self._settings.hl7.public_address,
            hl7_endpoint=await hl7_endpoint(self._settings.hl7) if caps.view else None,
        )

    async def list(self, user: UserContext) -> list[ConnectionOut]:
        _require(user, PERMISSION_VIEW)
        query = select(DataConnection).order_by(DataConnection.name)
        if not manages_all_organizations(user):
            query = query.where(DataConnection.organization == user.organization)
        return [_out(row) for row in (await self._session.exec(query)).all()]

    async def get(self, connection_id: str, user: UserContext) -> ConnectionOut:
        _require(user, PERMISSION_VIEW)
        return _out(await self._load(connection_id, user))

    async def runs(self, connection_id: str, user: UserContext, limit: int = RUN_HISTORY_LIMIT) -> list[RunOut]:
        _require(user, PERMISSION_VIEW)
        connection = await self._load(connection_id, user)
        rows = await self._session.exec(
            select(DataConnectionRun)
            .where(DataConnectionRun.connection_id == connection.id)
            .order_by(DataConnectionRun.started_at.desc())
            .limit(limit)
        )
        return [
            RunOut(
                id=str(run.id),
                workflow_id=run.workflow_id,
                trigger=run.trigger,
                stream=run.stream,
                status=run.status,
                started_at=run.started_at,
                finished_at=run.finished_at,
                records=run.records,
                pages=run.pages,
                watermark=run.watermark,
                error=run.error,
            )
            for run in rows.all()
        ]

    # ── changes ──────────────────────────────────────────────────────────────

    async def create(self, body: ConnectionCreate, user: UserContext) -> ConnectionOut:
        _require(user, PERMISSION_CREATE)
        organization = None if manages_all_organizations(user) else user.organization
        if organization is None and not manages_all_organizations(user):
            raise ConnectionPermissionError("Your account belongs to no organisation, so it cannot own connections.")
        dhis2 = isinstance(body.spec, Dhis2ConnectionSpec)
        if isinstance(body.spec, Hl7ConnectionSpec):
            secret = None  # senders are recognised, not authenticated (see allowed_peers / TLS)
        else:
            secret = body.secret if dhis2 or body.spec.auth.type != "none" else None
        interval = _dhis2_interval(body.spec) if dhis2 else body.interval_minutes
        await self._validate(
            body.spec, interval, bool(secret), organization, usage=body.usage, indexed=body.search_index
        )

        connection = DataConnection(
            name=body.name,
            type=body.type,
            description=body.description,
            organization=organization,
            usage=body.usage,
            source=source_of(body.spec),
            search_index=body.search_index,
            spec=body.spec.model_dump(mode="json"),
            secret_encrypted=self._box.encrypt(secret) if secret else None,
            interval_minutes=interval,
            status=STATUS_ACTIVE if body.active else STATUS_STOPPED,
            created_by=user.id,
            updated_by=user.id,
        )
        self._session.add(connection)
        await self._session.commit()
        return _out(connection, await self._sync_schedule(connection), await self._sync_warehouse(connection))

    async def update(self, connection_id: str, body: ConnectionUpdate, user: UserContext) -> ConnectionOut:
        _require(user, PERMISSION_UPDATE)
        connection = await self._load(connection_id, user)
        stored = _spec(connection)
        if body.spec is not None and type(body.spec) is not type(stored):
            raise ConnectionInvalidError(f"The spec is not that of a {connection.type} connection.")
        spec = body.spec or stored
        dhis2 = isinstance(spec, Dhis2ConnectionSpec)
        interval = _dhis2_interval(spec) if dhis2 else (body.interval_minutes or connection.interval_minutes)

        no_auth = isinstance(spec, Hl7ConnectionSpec) or (not dhis2 and spec.auth.type == "none")
        secret_encrypted = connection.secret_encrypted
        if body.clear_secret or no_auth:
            secret_encrypted = None
        if body.secret and not no_auth:
            secret_encrypted = self._box.encrypt(body.secret)
        usage = body.usage or connection.usage
        indexed = connection.search_index if body.search_index is None else body.search_index
        await self._validate(
            spec,
            interval,
            bool(secret_encrypted),
            connection.organization,
            connection.id,
            usage=usage,
            indexed=indexed,
        )

        schedule_changed = (
            interval != connection.interval_minutes
            or (dhis2 and spec.streams != stored.streams)
            or pulls(usage) != pulls(connection.usage)
        )
        previous_table = None if dhis2 or stored.mapping is None else stored.mapping.table
        if body.name is not None:
            connection.name = body.name
        if body.description is not None:
            connection.description = body.description
        if dhis2:
            # Another server or user sees other data: start each stream over.
            if body.reset_watermark or (spec.url, spec.username) != (stored.url, stored.username):
                connection.watermarks = None
        elif isinstance(spec, FhirConnectionSpec):
            # Another server, or resources read differently: read everything again.
            if body.reset_watermark or (spec.url, spec.resources) != (stored.url, stored.resources):
                connection.watermark = None
        elif body.reset_watermark or (body.spec is not None and spec.incremental != stored.incremental):
            connection.watermark = None
        connection.spec = spec.model_dump(mode="json")
        connection.usage = usage
        connection.search_index = indexed
        connection.source = source_of(spec)
        connection.secret_encrypted = secret_encrypted
        connection.interval_minutes = interval
        connection.updated_by = user.id
        connection.updated_at = utcnow()
        self._session.add(connection)
        await self._session.commit()
        return _out(
            connection,
            await self._sync_schedule(connection) if schedule_changed else None,
            await self._sync_warehouse(connection, previous_table=previous_table),
        )

    async def delete(self, connection_id: str, user: UserContext) -> None:
        _require(user, PERMISSION_DELETE)
        connection = await self._load(connection_id, user)
        running = await self._running_workflows(connection.id)
        await self._session.exec(delete(DataConnectionRun).where(DataConnectionRun.connection_id == connection.id))
        await self._session.delete(connection)
        await self._session.commit()
        # Its rows stay in the shared tables (the mirror marks it deleted); its view goes.
        await self._sync_warehouse(connection, deleted=True)
        if connection.search_index and self._settings.search is not None:
            try:
                await asyncio.to_thread(
                    search_index.delete_connection,
                    search_index.typesense_client(self._settings.search),
                    self._settings.connections.search_collection,
                    connection_id,
                )
            except Exception as exc:
                logger.warning("search documents of deleted connection %s not removed: %s", connection_id, exc)
        try:
            scheduler = await self._scheduler()
            await scheduler.delete(connection_id)
            await scheduler.cancel(running)
        except Exception as exc:
            # The worker deletes schedules of connections that are gone when it starts.
            logger.warning("schedule of deleted connection %s not removed: %s", connection_id, exc)

    async def _running_workflows(self, key: uuid.UUID) -> list[str]:
        rows = await self._session.exec(
            select(DataConnectionRun.workflow_id).where(
                DataConnectionRun.connection_id == key, DataConnectionRun.status == RUN_RUNNING
            )
        )
        return list(rows.all())

    # ── running ──────────────────────────────────────────────────────────────

    async def start(self, connection_id: str, user: UserContext) -> ConnectionOut:
        """Resume the schedule."""
        _require(user, PERMISSION_RUN)
        connection = await self._load(connection_id, user)
        connection.status = STATUS_ACTIVE
        connection.updated_by = user.id
        connection.updated_at = utcnow()
        self._session.add(connection)
        await self._session.commit()
        return _out(connection, await self._sync_schedule(connection), await self._sync_warehouse(connection))

    async def stop(self, connection_id: str, user: UserContext) -> ConnectionOut:
        """Pause the schedule and cancel any run in progress."""
        _require(user, PERMISSION_RUN)
        connection = await self._load(connection_id, user)
        connection.status = STATUS_STOPPED
        connection.updated_by = user.id
        connection.updated_at = utcnow()
        self._session.add(connection)
        await self._session.commit()
        warning = await self._sync_schedule(connection)
        warehouse_warning = await self._sync_warehouse(connection)
        running = await self._running_workflows(connection.id)
        if running:
            try:
                await (await self._scheduler()).cancel(running)
            except Exception as exc:
                logger.warning("runs of connection %s not cancelled: %s", connection_id, exc)
                warning = warning or f"Stopped, but the running pull could not be cancelled ({exc})."
        return _out(connection, warning, warehouse_warning)

    async def run_now(self, connection_id: str, user: UserContext, stream: Optional[str] = None) -> RunStarted:
        """Pull now; a DHIS2 connection syncs one stream (default `data`)."""
        _require(user, PERMISSION_RUN)
        connection = await self._load(connection_id, user)
        if not pulls(connection.usage):
            raise ConnectionInvalidError("This connection is used by forms only; it does not pull data.")
        if connection.type == TYPE_HL7:
            raise ConnectionInvalidError("An HL7 v2 connection is not pulled; its sender pushes messages to the listener.")
        if connection.type != TYPE_DHIS2 and stream is not None:
            raise ConnectionInvalidError(f"A {connection.type.upper()} connection has no streams.")
        scheduler = await self._scheduler()
        try:
            if connection.type == TYPE_DHIS2:
                workflow_id = await scheduler.start_dhis2_run(str(connection.id), stream or "data")
            elif connection.type == TYPE_FHIR:
                workflow_id = await scheduler.start_fhir_run(str(connection.id))
            else:
                workflow_id = await scheduler.start_run(str(connection.id))
        except Exception as exc:
            raise OrchestratorUnavailableError(f"The run could not be started: {exc}") from exc
        return RunStarted(workflow_id=workflow_id)

    async def backfill(self, connection_id: str, body: BackfillRange, user: UserContext) -> RunStarted:
        """DHIS2: reload a period range of one stream, month by month (metadata: a full read)."""
        _require(user, PERMISSION_RUN)
        connection = await self._load(connection_id, user)
        if connection.type != TYPE_DHIS2:
            raise ConnectionInvalidError("Only DHIS2 connections can be backfilled.")
        scheduler = await self._scheduler()
        request = Dhis2BackfillRequest(
            connection_id=str(connection.id),
            stream=body.stream,
            start=body.start.isoformat() if body.start else None,
            end=body.end.isoformat() if body.end else None,
        )
        try:
            workflow_id = await scheduler.start_dhis2_backfill(request)
        except Exception as exc:
            raise OrchestratorUnavailableError(f"The backfill could not be started: {exc}") from exc
        return RunStarted(workflow_id=workflow_id)

    async def reindex(self, connection_id: str, user: UserContext) -> ReindexResult:
        """Rebuild the connection's search documents from its metadata in ClickHouse."""
        _require(user, PERMISSION_RUN)
        connection = await self._load(connection_id, user)
        if not connection.search_index:
            raise ConnectionInvalidError("Search indexing is off for this connection.")
        if self._settings.search is None:
            raise ConnectionInvalidError("No search index (Typesense) is configured.")
        if self._warehouse is None:
            raise WarehouseUnavailableError("ClickHouse is not configured.")
        settings, warehouse = self._settings, self._warehouse

        def rebuild() -> int:
            client = search_index.typesense_client(settings.search, timeout=60)
            collection = settings.connections.search_collection
            search_index.ensure_collection(client, collection)
            search_index.delete_connection(client, collection, connection_id)
            return sum(
                search_index.index_rows(client, collection, rows) for rows in warehouse.iter_metadata(connection_id)
            )

        try:
            return ReindexResult(documents=await asyncio.to_thread(rebuild))
        except Exception as exc:
            raise WarehouseUnavailableError(f"Reindexing failed: {describe_error(exc)}") from exc

    # ── testing ──────────────────────────────────────────────────────────────

    async def test(
        self, body: ConnectionTest, user: UserContext, connection_id: Optional[str] = None
    ) -> ConnectionTestResult:
        """Fetch the first page and show what would be stored — nothing is written."""
        _require(user, PERMISSION_CREATE, PERMISSION_UPDATE)
        stored: Optional[DataConnection] = None
        if connection_id is not None:
            stored = await self._load(connection_id, user)
        spec = body.spec or (_spec(stored) if stored else None)
        if spec is None:
            raise ConnectionInvalidError("Give the connection spec to test.")
        kind = stored.type if stored else (body.type or TYPE_HTTP)
        expected = {
            TYPE_DHIS2: Dhis2ConnectionSpec,
            TYPE_FHIR: FhirConnectionSpec,
            TYPE_HL7: Hl7ConnectionSpec,
        }.get(kind, ConnectionSpec)
        if not isinstance(spec, expected):
            raise ConnectionInvalidError(f"The spec is not that of a {kind} connection.")
        secret = body.secret
        if secret is None and stored is not None and stored.secret_encrypted:
            secret = self._box.decrypt(stored.secret_encrypted)
        if isinstance(spec, Hl7ConnectionSpec):
            return self._test_hl7(spec, body.sample_message, stored)
        if isinstance(spec, Dhis2ConnectionSpec):
            return await self._test_dhis2(spec, secret)
        if isinstance(spec, FhirConnectionSpec):
            return await self._test_fhir(spec, secret, stored, user)
        await self._check_url(spec.request.url)

        runtime = ConnectionRuntime(
            id=str(stored.id) if stored else "test",
            organization=stored.organization if stored else user.organization,
            spec=spec,
            secret=secret if spec.auth.type != "none" else None,
        )
        watermark = request_watermark(
            runtime, body.watermark if body.watermark is not None else (stored.watermark if stored else None)
        )
        client = HttpPullClient(runtime, self._settings.http_connectors, transport=self._transport)
        try:
            page = await client.first_page(watermark)
        except Exception as exc:
            return ConnectionTestResult(ok=False, watermark_sent=watermark, error=describe_error(exc))

        sample = page.records[: self._settings.http_connectors.test_sample_size]
        return ConnectionTestResult(
            ok=True,
            status_code=page.status_code,
            url=page.url.split("?", 1)[0],
            watermark_sent=watermark,
            records=len(page.records),
            sample=sample,
            mapped=[self._preview(runtime, record) for record in sample] if spec.mapping else [],
        )

    @staticmethod
    def _test_hl7(
        spec: Hl7ConnectionSpec, sample: Optional[str], stored: Optional[DataConnection]
    ) -> ConnectionTestResult:
        """Would the listener accept this message from this sender, and what rows would it give?"""
        if not sample or not sample.strip():
            return ConnectionTestResult(ok=False, error="Paste a sample message to test.")
        try:
            message = parse_hl7(sample)
        except Hl7Error as exc:
            return ConnectionTestResult(ok=False, error=f"Not a valid HL7 v2 message: {exc}")
        summary = message_summary(message)
        if not spec.matches(message.sending_application, message.sending_facility):
            return ConnectionTestResult(
                ok=False,
                sample=[summary],
                error=f"The message is from {message.sending_application or '-'}@{message.sending_facility or '-'}, "
                f"not {spec.source().removeprefix('hl7v2://')}; the listener would reject it.",
            )
        if not spec.allows_type(message.message_type):
            return ConnectionTestResult(
                ok=False, sample=[summary], error=f"Message type {message.message_type} is not accepted."
            )
        rows = normalise_hl7(
            hl7_envelope(
                connection_id=str(stored.id) if stored else "test",
                organization=stored.organization if stored else None,
                message=sample,
                received_at=utcnow().isoformat(),
                peer=None,
                message_type=message.message_type,
                control_id=message.control_id,
                store_raw=False,
            )
        )
        preview = [
            {
                "table": "connection_metadata" if "resource" in row else "connection_data",
                **{
                    key: row.get(key)
                    for key in ("data_type", "resource", "record_key", "id", "item_id", "value", "name",
                                "location_id", "occurred_at")
                    if row.get(key) not in (None, "")
                },
            }
            for row in rows
        ]
        return ConnectionTestResult(ok=True, records=len(rows), sample=[summary, *preview])

    async def _test_fhir(
        self, spec: FhirConnectionSpec, secret: Optional[str], stored: Optional[DataConnection], user: UserContext
    ) -> ConnectionTestResult:
        """The server's CapabilityStatement, then the first page of the first resource type."""
        await self._check_url(spec.url)
        runtime = FhirRuntime(
            id=str(stored.id) if stored else "test",
            organization=stored.organization if stored else user.organization,
            spec=spec,
            secret=secret if spec.auth.type != "none" else None,
        )
        client = FhirClient(runtime, self._settings.http_connectors, transport=self._transport)
        url = f"{spec.url}/metadata"
        try:
            capability, clock = await client.capability()
            if capability.get("resourceType") != "CapabilityStatement":
                return ConnectionTestResult(ok=False, url=url, error="The server did not answer with a CapabilityStatement.")
            page = None
            # Closed right away, so the client's connections are released.
            async with aclosing(client.iter_pages(spec.resources[0])) as pages:
                async for page in pages:
                    break
        except Exception as exc:
            return ConnectionTestResult(ok=False, url=url, error=describe_error(exc))
        supported = sorted(
            {r.get("type") for rest in capability.get("rest") or [] for r in rest.get("resource") or [] if r.get("type")}
        )
        missing = [r.type for r in spec.resources if supported and r.type not in supported]
        software = capability.get("software") or {}
        summary = {
            "fhirVersion": capability.get("fhirVersion"),
            "software": " ".join(str(v) for v in (software.get("name"), software.get("version")) if v),
            "serverTime": clock,
            "unsupported": missing,
        }
        resources = page.resources if page else []
        sample = resources[: self._settings.http_connectors.test_sample_size]
        return ConnectionTestResult(
            ok=True,
            status_code=page.status_code if page else 200,
            url=page.url.split("?", 1)[0] if page else url,
            records=len(resources),
            sample=[summary, *sample],
        )

    async def _test_dhis2(self, spec: Dhis2ConnectionSpec, password: Optional[str]) -> ConnectionTestResult:
        """Sign in: the server's `/system/info` and what the user can see."""
        await self._check_url(spec.url)
        client = DHIS2ClientManager(
            base_url=f"{spec.url}/api",
            username=spec.username,
            password=password or "",
            timeout=spec.timeout,
            retry_attempts=1,
            transport=self._transport,
        )
        try:
            info = await client.get_system_info()
            me = await client.get_user_info({"fields": "id,username,displayName,organisationUnits[id,name]"})
        except Exception as exc:
            return ConnectionTestResult(ok=False, url=f"{spec.url}/api/system/info", error=describe_error(exc))
        org_units = me.get("organisationUnits") or []
        return ConnectionTestResult(
            ok=True,
            status_code=200,
            url=f"{spec.url}/api/system/info",
            records=len(org_units),
            sample=[
                {key: info.get(key) for key in ("version", "revision", "serverDate", "systemName") if key in info},
                {
                    "user": me.get("username") or me.get("displayName"),
                    "organisationUnits": ids(org_units) if not spec.org_units else spec.org_units,
                },
            ],
        )

    @staticmethod
    def _preview(runtime: ConnectionRuntime, record: dict[str, Any]) -> MappedPreview:
        spec = runtime.spec
        message = envelope(
            connection_id=runtime.id,
            organization=runtime.organization,
            run_id="test",
            record=record,
            fetched_at=utcnow().isoformat(),
            key_path=spec.response.record_key,
            version_path=spec.response.version_field,
        )
        try:
            values = mapped_row(message, spec.mapping)
        except ValueError as exc:
            return MappedPreview(error=str(exc))
        names = [name for name, _type in spec.mapping.all_columns()]
        return MappedPreview(row={name: None if v is None else str(v) for name, v in zip(names, values)})
