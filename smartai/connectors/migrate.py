"""Move the per-type ClickHouse tables into the shared connection tables, then drop them.

    uv run python -m smartai.connectors.migrate [--dry-run] [--keep] [--legacy-database dhis2]

Before the shared tables (`smartai.connectors.tables`), each kind of connection
had its own:

* ``dhis2_data`` / ``dhis2_metadata``           DHIS2 connections (QuixStreams pipeline)
* ``http_records`` + one typed table per mapping HTTP connections
* ``dhis2.dhis2_data_values`` / ``dhis2.dhis2_metadata`` / ``dhis2.dhis2_sync_metadata``
                                                the older `/sync-data` ingestion, in its
                                                own database

Each row is rebuilt as the source record it came from and run through today's
normalisers, so a migrated row is exactly what a fresh pull would write. Rows
are mapped to their connection through the Postgres registry (DHIS2 by
`source_id`; the old ``dhis2`` database to the connection whose `source_id` is
``--legacy-source``, default ``default``). A legacy table is dropped once all its
rows are copied; one with rows no connection claims is kept (and reported)
unless ``--force``. A mapped HTTP table becomes a view over the shared tables.

Idempotent: run it again and it only finds what is left. ``bootstrap.sh`` runs it
before the pipelines start.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from datetime import datetime
from typing import Any, Callable, Iterable, Iterator, Optional

from clickhouse_connect import get_client
from clickhouse_connect.driver.client import Client
from pydantic import BaseModel, Field
from sqlmodel import select

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.connectors.dhis2.schema import envelope as dhis2_envelope
from smartai.connectors.dhis2.schema import normalise_data, normalise_metadata
from smartai.connectors.views import view_statements
from smartai.connectors.http.models import ConnectionSpec
from smartai.connectors.http.schema import data_values, drop_view_sql, mapping_view_sql, metadata_values, normalise
from smartai.connectors.pipelines.clickhouse_sink import qualified_table, quote_identifier
from smartai.connectors.tables import (
    CONNECTION_COLUMN_NAMES,
    DATA_COLUMN_NAMES,
    METADATA_COLUMN_NAMES,
    connection_row,
    connections_table_ddl,
    data_row,
    data_table_ddl,
    iso,
    metadata_row,
    metadata_table_ddl,
)
from smartai.core.settings import Settings, get_base_settings
from smartai.server.connections.models import (
    TYPE_DHIS2,
    TYPE_HTTP,
    DataConnection,
    rename_legacy_connection_tables,
    upgrade_connection_tables,
)
from smartai.server.connections.warehouse import mirror_values
from smartai.server.forms.models import upgrade_form_tables

logger = logging.getLogger(__name__)

BATCH = 10_000
LEGACY_DHIS2_DATA = "dhis2_data"
LEGACY_DHIS2_METADATA = "dhis2_metadata"
LEGACY_HTTP_RECORDS = "http_records"


class KnownConnection(BaseModel):
    id: str
    type: str
    source_id: str
    spec: dict[str, Any] = Field(default_factory=dict)
    search_index: bool = False


class MigrationReport(BaseModel):
    copied: dict[str, int] = Field(default_factory=dict)
    unmapped: dict[str, int] = Field(default_factory=dict)
    dropped: list[str] = Field(default_factory=list)
    kept: list[str] = Field(default_factory=list)
    views: list[str] = Field(default_factory=list)


# ── rebuilding source records (pure) ──────────────────────────────────────────


def _payload(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, (str, bytes)) and value:
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _ts(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return iso(value)
    return value or None


def _drop_empty(record: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in record.items() if v not in (None, "")}


def dhis2_data_record(row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """An old `dhis2_data` row as `(kind, the DHIS2 record it came from)`."""
    kind, payload = row["data_type"], _payload(row.get("payload"))
    if kind == "event":
        values = (
            [_drop_empty({"dataElement": row["data_element_id"], "value": row["value"], "storedBy": row.get("stored_by")})]
            if row.get("data_element_id")
            else []
        )
        record = {
            "event": row["event_id"],
            "program": row.get("program_id"),
            "programStage": row.get("program_stage_id"),
            "enrollment": row.get("enrollment_id"),
            "trackedEntity": row.get("tracked_entity_id"),
            "orgUnit": row["organisation_unit_id"],
            "attributeOptionCombo": row.get("attribute_option_combo_id"),
            "occurredAt": _ts(row.get("occurred_at")),
            "createdAt": _ts(row.get("created_at")),
            "updatedAt": _ts(row.get("last_updated")),
            "storedBy": None if values else row.get("stored_by"),
            **payload,
        }
        return kind, {**_drop_empty(record), "deleted": bool(row.get("deleted")), "dataValues": values}
    if kind == "enrollment":
        record = {
            "enrollment": row["enrollment_id"],
            "trackedEntity": row.get("tracked_entity_id"),
            "program": row.get("program_id"),
            "orgUnit": row["organisation_unit_id"],
            "status": row.get("value"),
            "enrolledAt": _ts(row.get("occurred_at")),
            "createdAt": _ts(row.get("created_at")),
            "updatedAt": _ts(row.get("last_updated")),
            "storedBy": row.get("stored_by"),
            **payload,
        }
        return kind, {**_drop_empty(record), "deleted": bool(row.get("deleted"))}
    record = {
        "dataElement": row["data_element_id"],
        "period": row["period"],
        "orgUnit": row["organisation_unit_id"],
        "categoryOptionCombo": row.get("category_option_combo_id"),
        "attributeOptionCombo": row.get("attribute_option_combo_id"),
        "value": row.get("value"),
        "storedBy": row.get("stored_by"),
        "created": _ts(row.get("created_at")),
        "lastUpdated": _ts(row.get("last_updated")),
        **payload,
    }
    record = _drop_empty(record)
    record.setdefault("value", row.get("value") or "")
    return "aggregate", {**record, "deleted": bool(row.get("deleted"))}


def migrate_dhis2_data_row(row: dict[str, Any], connection: KnownConnection) -> list[dict[str, Any]]:
    kind, record = dhis2_data_record(row)
    message = dhis2_envelope(
        row["source_id"], kind, record, str(row.get("ingestion_run_id") or ""), connection_id=connection.id
    )
    return [r for r in normalise_data(message) if not r.get("reject_reason")]


def migrate_dhis2_metadata_row(row: dict[str, Any], connection: KnownConnection) -> Optional[dict[str, Any]]:
    record = _payload(row.get("payload")) or {"id": row["id"], "name": row.get("name"), "code": row.get("code")}
    message = dhis2_envelope(
        row["source_id"],
        "metadata",
        record,
        str(row.get("ingestion_run_id") or ""),
        row["resource"],
        connection_id=connection.id,
    )
    return normalise_metadata(message)


def migrate_http_record_row(row: dict[str, Any], connection: KnownConnection) -> dict[str, Any]:
    """An old `http_records` row as a row of the table its connection targets today."""
    spec = ConnectionSpec.model_validate(connection.spec)
    fetched = row["fetched_at"]
    message = normalise(
        {
            "connection_id": connection.id,
            "run_id": row.get("run_id") or "",
            "record_key": row["record_key"],
            "version": row.get("version") or "",
            "fetched_at": fetched.isoformat() if isinstance(fetched, datetime) else fetched,
            "record": _payload(row.get("payload")),
            "target": spec.target.model_dump(),
            "index": connection.search_index,
        }
    )
    if message.get("reject_reason"):
        raise ValueError(message["reject_reason"])
    return metadata_values(message) if spec.target.table == "metadata" else data_values(message)


def migrate_legacy_value_row(row: dict[str, Any], connection: KnownConnection) -> list[dict[str, Any]]:
    """A `dhis2.dhis2_data_values` row (the old `/sync-data` ingestion)."""
    record = _drop_empty(
        {
            "dataElement": row["data_element_id"],
            "period": row["period"],
            "orgUnit": row["org_unit_id"],
            "categoryOptionCombo": row.get("category_option_combo"),
            "attributeOptionCombo": row.get("attribute_option_combo"),
            "lastUpdated": _ts(row.get("last_updated")),
        }
    )
    value = row.get("value")
    record["value"] = "" if value is None else str(value)
    message = dhis2_envelope(connection.source_id, "aggregate", record, "", connection_id=connection.id)
    return [r for r in normalise_data(message) if not r.get("reject_reason")]


def migrate_legacy_metadata_row(row: dict[str, Any], connection: KnownConnection) -> Optional[dict[str, Any]]:
    """A `dhis2.dhis2_metadata` row (`entity_type`, `data` JSON)."""
    data = row.get("data")
    record = data if isinstance(data, dict) else _payload(data)
    record = {"id": row["id"], **record}
    message = dhis2_envelope(
        connection.source_id, "metadata", record, "", row["entity_type"], connection_id=connection.id
    )
    return normalise_metadata(message)


# ── running it ────────────────────────────────────────────────────────────────


class Migration:
    def __init__(self, client: Client, settings: Settings, connections: list[KnownConnection], *, dry_run: bool) -> None:
        self.client = client
        self.settings = settings
        self.database = settings.connections.database or settings.clickhouse.database
        self.connections = connections
        self.dry_run = dry_run
        self.report = MigrationReport()

    # helpers

    def columns(self, database: str, table: str) -> dict[str, str]:
        """Column name -> type of a table, empty if it does not exist."""
        result = self.client.query(
            "SELECT name, type FROM system.columns WHERE database = {db:String} AND table = {t:String}",
            parameters={"db": database, "t": table},
        )
        return {name: type_ for name, type_ in result.result_rows}

    def engine(self, database: str, table: str) -> Optional[str]:
        result = self.client.query(
            "SELECT engine FROM system.tables WHERE database = {db:String} AND name = {t:String}",
            parameters={"db": database, "t": table},
        )
        return result.result_rows[0][0] if result.result_rows else None

    def is_table(self, database: str, table: str) -> bool:
        engine = self.engine(database, table)
        return engine is not None and engine not in ("View", "MaterializedView")

    def rows(self, database: str, table: str, names: Iterable[str]) -> Iterator[list[dict[str, Any]]]:
        names = [n for n in names]
        select_list = ", ".join(quote_identifier(n) for n in names)
        sql = f"SELECT {select_list} FROM {qualified_table(database, table)}"
        with self.client.query_row_block_stream(sql) as stream:
            for block in stream:
                yield [dict(zip(names, row)) for row in block]

    def insert(self, table: str, rows: list[list[Any]], names: tuple[str, ...]) -> None:
        if rows and not self.dry_run:
            self.client.insert(table, rows, column_names=list(names), database=self.database)

    def command(self, sql: str) -> None:
        logger.info("%s%s", "(dry run) " if self.dry_run else "", " ".join(sql.split())[:200])
        if not self.dry_run:
            self.client.command(sql)

    def copy(
        self,
        database: str,
        table: str,
        resolve: Callable[[dict[str, Any]], Optional[KnownConnection]],
        convert: Callable[[dict[str, Any], KnownConnection], Any],
    ) -> None:
        """Copy every row of a legacy table; count the ones no connection claims."""
        c = self.settings.connections
        names = list(self.columns(database, table))
        copied = unmapped = 0
        for block in self.rows(database, table, names):
            data: list[list[Any]] = []
            metadata: list[list[Any]] = []
            for row in block:
                connection = resolve(row)
                if connection is None:
                    unmapped += 1
                    continue
                try:
                    converted = convert(row, connection)
                except (KeyError, TypeError, ValueError) as exc:
                    logger.warning("%s: row not migrated: %s", table, exc)
                    unmapped += 1
                    continue
                for value in converted if isinstance(converted, list) else [converted]:
                    if value is None:
                        continue
                    if "resource" in value:
                        metadata.append(metadata_row(value))
                    else:
                        data.append(data_row(value))
            self.insert(c.data_table, data, DATA_COLUMN_NAMES)
            self.insert(c.metadata_table, metadata, METADATA_COLUMN_NAMES)
            copied += len(data) + len(metadata)
        self.report.copied[f"{database}.{table}"] = copied
        if unmapped:
            self.report.unmapped[f"{database}.{table}"] = unmapped
        logger.info("%s.%s: %s rows copied, %s not claimed by a connection", database, table, copied, unmapped)

    def drop(self, database: str, table: str, *, force: bool, keep: bool) -> None:
        name = f"{database}.{table}"
        if keep or (self.report.unmapped.get(name) and not force):
            self.report.kept.append(name)
            return
        self.command(f"DROP TABLE IF EXISTS {qualified_table(database, table)}")
        self.report.dropped.append(name)

    # steps

    def ensure_shared_tables(self) -> None:
        c, db = self.settings.connections, self.database
        self.command(f"CREATE DATABASE IF NOT EXISTS {quote_identifier(db)}")
        mirror = self.columns(db, c.connections_table)
        if mirror and "usage" not in mirror:
            # The `/sync-data` ingestion's own `connections` table, if it shares the database.
            self.command(f"DROP TABLE {qualified_table(db, c.connections_table)}")
            self.report.dropped.append(f"{db}.{c.connections_table}")
        for statement in (
            connections_table_ddl(db, c.connections_table),
            data_table_ddl(db, c.data_table),
            metadata_table_ddl(db, c.metadata_table),
        ):
            self.command(statement)

    def mirror(self, rows: list[dict[str, Any]]) -> None:
        if rows and not self.dry_run:
            self.client.insert(
                self.settings.connections.connections_table,
                [connection_row(r) for r in rows],
                column_names=list(CONNECTION_COLUMN_NAMES),
                database=self.database,
            )

    def migrate_dhis2(self, *, force: bool, keep: bool) -> None:
        by_source = {c.source_id: c for c in self.connections if c.type == TYPE_DHIS2}
        resolve = lambda row: by_source.get(row.get("source_id") or "")  # noqa: E731
        data_cols = self.columns(self.database, LEGACY_DHIS2_DATA)
        if self.is_table(self.database, LEGACY_DHIS2_DATA) and "data_element_id" in data_cols:
            self.copy(self.database, LEGACY_DHIS2_DATA, resolve, migrate_dhis2_data_row)
            self.drop(self.database, LEGACY_DHIS2_DATA, force=force, keep=keep)
        meta_cols = self.columns(self.database, LEGACY_DHIS2_METADATA)
        if self.is_table(self.database, LEGACY_DHIS2_METADATA) and "resource" in meta_cols:
            self.copy(self.database, LEGACY_DHIS2_METADATA, resolve, migrate_dhis2_metadata_row)
            self.drop(self.database, LEGACY_DHIS2_METADATA, force=force, keep=keep)

    def migrate_http(self, *, force: bool, keep: bool) -> None:
        by_id = {c.id: c for c in self.connections if c.type == TYPE_HTTP}
        resolve = lambda row: by_id.get(str(row.get("connection_id") or ""))  # noqa: E731
        if self.is_table(self.database, LEGACY_HTTP_RECORDS):
            self.copy(self.database, LEGACY_HTTP_RECORDS, resolve, migrate_http_record_row)
            self.drop(self.database, LEGACY_HTTP_RECORDS, force=force, keep=keep)

    def mapped_views(self, *, keep: bool) -> None:
        """A mapped HTTP table becomes a view over the shared tables (its rows are in `http_records`)."""
        c = self.settings.connections
        for connection in self.connections:
            if connection.type != TYPE_HTTP or not connection.spec.get("mapping"):
                continue
            spec = ConnectionSpec.model_validate(connection.spec)
            table = spec.mapping.table
            if self.is_table(self.database, table):
                if keep:
                    self.report.kept.append(f"{self.database}.{table}")
                    continue
                self.command(f"DROP TABLE {qualified_table(self.database, table)}")
                self.report.dropped.append(f"{self.database}.{table}")
            elif self.engine(self.database, table) == "View":
                self.command(drop_view_sql(self.database, table))
            self.command(mapping_view_sql(self.database, c.data_table, c.metadata_table, connection.id, spec))
            self.report.views.append(table)

    def migrate_legacy_database(self, legacy: str, legacy_source: str, *, force: bool, keep: bool) -> None:
        """The old `/sync-data` ingestion's `dhis2` database."""
        if legacy == self.database and "entity_type" not in self.columns(legacy, LEGACY_DHIS2_METADATA):
            # Same database, and `dhis2_metadata` is the newer per-type table handled above.
            tables = ("dhis2_data_values",)
        else:
            tables = ("dhis2_data_values", LEGACY_DHIS2_METADATA)
        connection = next(
            (c for c in self.connections if c.type == TYPE_DHIS2 and c.source_id == legacy_source), None
        )
        resolve = lambda _row: connection  # noqa: E731
        if "dhis2_data_values" in tables and self.is_table(legacy, "dhis2_data_values"):
            self.copy(legacy, "dhis2_data_values", resolve, migrate_legacy_value_row)
            self.drop(legacy, "dhis2_data_values", force=force, keep=keep)
        if LEGACY_DHIS2_METADATA in tables and "entity_type" in self.columns(legacy, LEGACY_DHIS2_METADATA):
            self.copy(legacy, LEGACY_DHIS2_METADATA, resolve, migrate_legacy_metadata_row)
            self.drop(legacy, LEGACY_DHIS2_METADATA, force=force, keep=keep)
        if self.is_table(legacy, "dhis2_sync_metadata") and not keep:
            self.command(f"DROP TABLE {qualified_table(legacy, 'dhis2_sync_metadata')}")
            self.report.dropped.append(f"{legacy}.dhis2_sync_metadata")
        legacy_connections = self.columns(legacy, "connections")
        if legacy_connections and "usage" not in legacy_connections and not keep:
            self.command(f"DROP TABLE {qualified_table(legacy, 'connections')}")
            self.report.dropped.append(f"{legacy}.connections")

    def views(self) -> None:
        c = self.settings.connections
        for statement in view_statements(self.database, c.data_table, c.metadata_table):
            self.command(statement)


async def load_connections(settings: Settings) -> tuple[list[KnownConnection], list[dict[str, Any]]]:
    """The registry, and its rows as the ClickHouse mirror wants them."""
    pg = PostgreSQLManager(settings.postgres)
    try:
        await pg.init_db(upgrade_form_tables, upgrade_connection_tables, prepare=(rename_legacy_connection_tables,))
        async with pg.session() as session:
            rows = (await session.exec(select(DataConnection))).all()
            known = [
                KnownConnection(
                    id=str(row.id),
                    type=row.type,
                    source_id=str((row.spec or {}).get("source_id") or row.id),
                    spec=row.spec or {},
                    search_index=row.search_index,
                )
                for row in rows
            ]
            return known, [mirror_values(row) for row in rows]
    finally:
        await pg.close()


def run(
    settings: Settings,
    *,
    dry_run: bool = False,
    keep: bool = False,
    force: bool = False,
    legacy_database: Optional[str] = "dhis2",
    legacy_source: str = "default",
) -> MigrationReport:
    known, mirror = asyncio.run(load_connections(settings))
    ch = settings.clickhouse
    client = get_client(host=ch.host, port=ch.port, username=ch.username, password=ch.password, secure=ch.secure)
    try:
        migration = Migration(client, settings, known, dry_run=dry_run)
        migration.ensure_shared_tables()
        migration.mirror(mirror)
        # The views first: they no longer read the legacy tables, which can then go.
        migration.views()
        migration.migrate_dhis2(force=force, keep=keep)
        migration.migrate_http(force=force, keep=keep)
        migration.mapped_views(keep=keep)
        if legacy_database:
            exists = client.query(
                "SELECT count() FROM system.databases WHERE name = {db:String}", parameters={"db": legacy_database}
            ).result_rows[0][0]
            if exists:
                migration.migrate_legacy_database(legacy_database, legacy_source, force=force, keep=keep)
        return migration.report
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="read and convert, write nothing")
    parser.add_argument("--keep", action="store_true", help="copy, but drop no legacy table")
    parser.add_argument("--force", action="store_true", help="drop legacy tables even with unclaimed rows")
    parser.add_argument("--legacy-database", default="dhis2", help="database of the old /sync-data tables ('' to skip)")
    parser.add_argument("--legacy-source", default="default", help="source_id of the DHIS2 connection they belong to")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    report = run(
        get_base_settings(),
        dry_run=args.dry_run,
        keep=args.keep,
        force=args.force,
        legacy_database=args.legacy_database or None,
        legacy_source=args.legacy_source,
    )
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
