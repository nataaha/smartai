"""ClickHouse as the connections API and worker see it.

* the `connections` mirror of the Postgres registry (one row per change;
  `ReplacingMergeTree` keeps the newest, a deleted connection's row says so);
* an HTTP connection's mapped table — a view over the shared tables;
* metadata lookups for form fields (the "cache" mode).

The pipelines create the tables too; whoever is first wins (`IF NOT EXISTS`).
Blocking `clickhouse-connect` calls; the API runs them through `asyncio.to_thread`.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Iterator, Optional
from urllib.parse import urlsplit

from clickhouse_connect import get_client
from clickhouse_connect.driver.client import Client

from smartai.connectors.dhis2.models import Dhis2ConnectionSpec
from smartai.connectors.fhir.models import FhirConnectionSpec
from smartai.connectors.hl7.models import Hl7ConnectionSpec
from smartai.connectors.views import view_statements
from smartai.connectors.http.models import ConnectionSpec
from smartai.connectors.http.schema import drop_view_sql, mapping_view_sql
from smartai.connectors.pipelines.clickhouse_sink import qualified_table, quote_identifier
from smartai.connectors.tables import (
    CONNECTION_COLUMN_NAMES,
    connection_row,
    connections_table_ddl,
    data_table_ddl,
    metadata_table_ddl,
)
from smartai.core.settings import Settings
from smartai.server.connections.models import (
    STATUS_ACTIVE,
    TYPE_DHIS2,
    TYPE_FHIR,
    TYPE_HL7,
    USAGE_BOTH,
    USAGE_FORMS,
    USAGE_PULL,
    DataConnection,
)

logger = logging.getLogger(__name__)

# ── what a connection is (pure) ───────────────────────────────────────────────


AnyConnectionSpec = ConnectionSpec | Dhis2ConnectionSpec | FhirConnectionSpec | Hl7ConnectionSpec


def spec_of(connection: DataConnection) -> AnyConnectionSpec:
    if connection.type == TYPE_DHIS2:
        return Dhis2ConnectionSpec.model_validate(connection.spec)
    if connection.type == TYPE_FHIR:
        return FhirConnectionSpec.model_validate(connection.spec)
    if connection.type == TYPE_HL7:
        return Hl7ConnectionSpec.model_validate(connection.spec)
    return ConnectionSpec.model_validate(connection.spec)


def source_of(spec: AnyConnectionSpec) -> str:
    """The URL a connection reads from, without query string or credentials
    (an HL7 v2 sender: `hl7v2://<application>@<facility>`)."""
    if isinstance(spec, Hl7ConnectionSpec):
        return spec.source()
    url = spec.request.url if isinstance(spec, ConnectionSpec) else spec.url
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}{parts.path}"


def source_id_of(connection: DataConnection) -> str:
    """The tag in the connection's rows."""
    if connection.type == TYPE_DHIS2:
        return str((connection.spec or {}).get("source_id") or connection.id)
    return str(connection.id)


def pulls(usage: str) -> bool:
    return usage in (USAGE_PULL, USAGE_BOTH)


def serves_forms(usage: str) -> bool:
    return usage in (USAGE_FORMS, USAGE_BOTH)


def resources_of(connection: DataConnection) -> list[str]:
    """What form fields can look values up in."""
    spec = spec_of(connection)
    if isinstance(spec, Dhis2ConnectionSpec):
        return list(spec.metadata_resources)
    if isinstance(spec, FhirConnectionSpec):
        return spec.lookup_resources()
    if isinstance(spec, Hl7ConnectionSpec):
        return ["Patient"]
    return [spec.target.resource]


def capabilities_of(connection: DataConnection) -> list[str]:
    """`pull`, `forms`, `data`, `metadata`, `live_query`, `search_index`."""
    spec = spec_of(connection)
    found: list[str] = []
    if pulls(connection.usage):
        found.append("pull")
    if serves_forms(connection.usage):
        found.append("forms")
    if isinstance(spec, Dhis2ConnectionSpec):
        found += ["data", "metadata", "live_query"]
    elif isinstance(spec, Hl7ConnectionSpec):
        found += ["data", "metadata"]
    elif isinstance(spec, FhirConnectionSpec):
        tables = {resource.target for resource in spec.resources}
        found += [table for table in ("data", "metadata") if table in tables]
        found.append("live_query")
    else:
        found.append(spec.target.table)
        if spec.lookup is not None:
            found.append("live_query")
    if connection.search_index:
        found.append("search_index")
    return found


def mirror_values(connection: DataConnection, *, deleted: bool = False) -> dict[str, Any]:
    """A connection as a row of the ClickHouse `connections` mirror."""
    return {
        "id": str(connection.id),
        "organization": connection.organization or "",
        "name": connection.name,
        "type": connection.type,
        "usage": connection.usage,
        "source": connection.source or "",
        "source_id": source_id_of(connection),
        "description": connection.description or "",
        "capabilities": capabilities_of(connection),
        "status": connection.status if connection.status else STATUS_ACTIVE,
        "spec": connection.spec or {},
        "deleted": deleted,
        "updated_at": datetime.now(timezone.utc),
    }


# ── ClickHouse ────────────────────────────────────────────────────────────────


class ConnectionWarehouse:
    """One per process; the client is created on first use."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: Optional[Client] = None
        self._lock = threading.Lock()

    @property
    def database(self) -> str:
        return self._settings.connections.database or self._settings.clickhouse.database

    def _get_client(self) -> Client:
        with self._lock:
            if self._client is None:
                ch = self._settings.clickhouse
                options = dict(host=ch.host, port=ch.port, username=ch.username, password=ch.password, secure=ch.secure)
                bootstrap = get_client(**options)
                try:
                    bootstrap.command(f"CREATE DATABASE IF NOT EXISTS {quote_identifier(self.database)}")
                finally:
                    bootstrap.close()
                client = get_client(database=self.database, **options)
                self._ensure_tables(client)
                self._client = client
            return self._client

    def _ensure_tables(self, client: Client) -> None:
        c, db = self._settings.connections, self.database
        for statement in (
            connections_table_ddl(db, c.connections_table),
            data_table_ddl(db, c.data_table),
            metadata_table_ddl(db, c.metadata_table),
            *view_statements(db, c.data_table, c.metadata_table),
        ):
            client.command(statement)

    def _run(self, call):
        try:
            return call(self._get_client())
        except Exception:
            # A broken connection is rebuilt next time.
            with self._lock:
                self._client = None
            raise

    def close(self) -> None:
        with self._lock:
            if self._client is not None:
                self._client.close()
                self._client = None

    # ── the mirror ───────────────────────────────────────────────────────────

    def mirror(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        table = self._settings.connections.connections_table
        self._run(
            lambda client: client.insert(
                table, [connection_row(row) for row in rows], column_names=list(CONNECTION_COLUMN_NAMES)
            )
        )

    def mirrored_ids(self) -> set[str]:
        table = qualified_table(self.database, self._settings.connections.connections_table)
        result = self._run(lambda client: client.query(f"SELECT id FROM {table} FINAL"))
        return {row[0] for row in result.result_rows}

    # ── mapped views ─────────────────────────────────────────────────────────

    def apply_view(self, connection_id: str, spec: Optional[ConnectionSpec], previous: Optional[str] = None) -> None:
        """(Re)create the connection's mapped view; drop the one it had under another name."""
        c = self._settings.connections
        statements: list[str] = []
        table = spec.mapping.table if spec is not None and spec.mapping else None
        if previous and previous != table:
            statements.append(drop_view_sql(self.database, previous))
        if table:
            statements.append(mapping_view_sql(self.database, c.data_table, c.metadata_table, connection_id, spec))

        def run(client: Client) -> None:
            for statement in statements:
                client.command(statement)

        if statements:
            self._run(run)

    def table_kind(self, name: str) -> Optional[str]:
        """The engine of an existing table or view (`View`, `MergeTree`, ...), or None."""
        result = self._run(
            lambda client: client.query(
                "SELECT engine FROM system.tables WHERE database = {db:String} AND name = {name:String}",
                parameters={"db": self.database, "name": name},
            )
        )
        return result.result_rows[0][0] if result.result_rows else None

    # ── lookups ──────────────────────────────────────────────────────────────

    def search_metadata(
        self,
        connection_id: str,
        resource: str,
        q: str = "",
        limit: int = 20,
        *,
        ids: Optional[list[str]] = None,
        parent_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Metadata rows of a connection resource: matching `q` on name/code/id, or with these ids."""
        table = qualified_table(self.database, self._settings.connections.metadata_table)
        where = ["connection_id = {cid:String}", "resource = {resource:String}", "deleted = 0"]
        parameters: dict[str, Any] = {"cid": connection_id, "resource": resource, "q": q or "", "limit": limit}
        if ids:
            where.append("id IN {ids:Array(String)}")
            parameters["ids"] = ids
        if parent_id:
            where.append("parent_id = {parent:String}")
            parameters["parent"] = parent_id
        if q:
            where.append("(positionCaseInsensitiveUTF8(name, {q:String}) > 0 OR code = {q:String} OR id = {q:String})")
        sql = (
            f"SELECT id, name, code, parent_id, path, level FROM {table} FINAL "
            f"WHERE {' AND '.join(where)} "
            "ORDER BY positionCaseInsensitiveUTF8(name, {q:String}) = 1 DESC, length(name), name "
            "LIMIT {limit:UInt32}"
        )
        result = self._run(lambda client: client.query(sql, parameters=parameters))
        names = ("id", "name", "code", "parent_id", "path", "level")
        return [dict(zip(names, row)) for row in result.result_rows]

    def iter_metadata(self, connection_id: str, batch: int = 5000) -> Iterator[list[dict[str, Any]]]:
        """Every current metadata row of a connection, in batches (for reindexing)."""
        table = qualified_table(self.database, self._settings.connections.metadata_table)
        names = ("connection_id", "resource", "id", "name", "code", "parent_id", "path", "level")
        offset = 0
        while True:
            result = self._run(
                lambda client: client.query(
                    f"SELECT {', '.join(names)} FROM {table} FINAL "
                    "WHERE connection_id = {cid:String} AND deleted = 0 "
                    "ORDER BY resource, id LIMIT {limit:UInt32} OFFSET {offset:UInt64}",
                    parameters={"cid": connection_id, "limit": batch, "offset": offset},
                )
            )
            rows = [dict(zip(names, row)) for row in result.result_rows]
            if not rows:
                return
            yield rows
            offset += len(rows)


_warehouse: Optional[ConnectionWarehouse] = None


def get_warehouse(settings: Settings) -> ConnectionWarehouse:
    """The process-wide warehouse (one ClickHouse client)."""
    global _warehouse
    if _warehouse is None:
        _warehouse = ConnectionWarehouse(settings)
    return _warehouse
