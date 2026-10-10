"""QuixStreams ClickHouse sinks, plus the definition of the capture serving table.

Three sinks live here:

* :class:`ClickHouseSink` — generic: one row per Kafka message, the payload kept in
  a JSON column. Lands any topic without modelling it first.
* :class:`ClickHouseTableSink` — typed and configurable: the caller supplies the
  columns, the DDL and a function turning a record into a row. Used for the tables
  every connection shares (see :mod:`smartai.connectors.tables`).
* :class:`ClickHouseRoutedSink` — typed, many tables: a function routes each record
  to a table it describes; tables are created on first use.
* :class:`ClickHouseCaptureSink` — typed: writes image-capture events into the same
  ``ReplacingMergeTree`` table that
  :class:`smartai.connectors.sinks.clickhouse.IcebergClickHouseSync` materialises the
  Iceberg Bronze table into, so the streaming path and the Iceberg-files path
  converge on one queryable table.

:data:`CAPTURE_COLUMNS` / :func:`capture_table_ddl` are the single definition of that
table. Its columns mirror :data:`~smartai.server.lakehouse.schema.CAPTURE_SCHEMA`, and
rows are normalised through the same ``CAPTURE_TABLE_SPEC.coerce`` the Iceberg sink
uses, so both sides always agree.
"""

from __future__ import annotations

import logging
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

from clickhouse_connect import get_client
from pydantic import BaseModel
from clickhouse_connect.driver.client import Client
from clickhouse_connect.driver.exceptions import ClickHouseError, OperationalError

from quixstreams.sinks.base import BatchingSink, SinkBackpressureError, SinkBatch
from quixstreams.sinks.base.item import SinkItem

from smartai.core.settings import Settings, get_base_settings
from smartai.server.lakehouse.schema import CAPTURE_TABLE_SPEC, IcebergTableSpec

__all__ = (
    "CAPTURE_COLUMNS",
    "CAPTURE_COLUMN_NAMES",
    "ClickHouseCaptureSink",
    "ClickHouseRoutedSink",
    "ClickHouseSink",
    "RoutedRow",
    "ClickHouseTableSink",
    "capture_table_ddl",
    "capture_table_migrations",
    "qualified_table",
    "quote_identifier",
)

logger = logging.getLogger(__name__)

_ATTEMPT_BACKOFF = 5
_SINK_BACKOFF = 30
_MAX_ATTEMPTS = 3

# Explicit column order — never rely on dict insertion order matching the table.
_COLUMNS = [
    "topic",
    "partition",
    "offset",
    "timestamp",
    "key",
    "payload",
    "extracted_keys",
    "version",
]

#: The capture table, column by column, in insert order. Iceberg `timestamptz`
#: becomes DateTime64(6, 'UTC'); optional Iceberg fields become Nullable.
CAPTURE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("capture_id", "String"),
    ("device_id", "String"),
    ("asset_type", "LowCardinality(String)"),
    ("asset_id", "Nullable(String)"),
    ("lat", "Float64"),
    ("lon", "Float64"),
    ("altitude_m", "Nullable(Float64)"),
    ("gps_accuracy_m", "Nullable(Float64)"),
    ("captured_at", "DateTime64(6, 'UTC')"),
    ("ingested_at", "DateTime64(6, 'UTC')"),
    ("app_version", "Nullable(String)"),
    ("notes", "Nullable(String)"),
    ("image_uri", "String"),
    ("image_key", "String"),
    ("image_bytes", "UInt64"),
    ("image_sha256", "String"),
    ("content_type", "LowCardinality(String)"),
    ("tag", "Nullable(String)"),
    ("deleted", "Nullable(Bool)"),
    # Mobile sync columns (see smartai.server.lakehouse.service).
    ("pid", "Nullable(String)"),
    ("seq", "Nullable(UInt64)"),
    ("doc", "Nullable(String)"),
    ("captured_by", "Nullable(String)"),
    ("captured_by_name", "Nullable(String)"),
    ("org", "Nullable(String)"),
    ("category", "Nullable(String)"),
    ("capture_group", "Nullable(String)"),
    ("photo_url", "Nullable(String)"),
    ("review_state", "Nullable(String)"),
    ("reject_reason", "Nullable(String)"),
    ("decided_at", "Nullable(DateTime64(6, 'UTC'))"),
    ("decided_by", "Nullable(String)"),
)

CAPTURE_COLUMN_NAMES: tuple[str, ...] = tuple(name for name, _type in CAPTURE_COLUMNS)


def quote_identifier(name: str) -> str:
    """Backtick-quote a ClickHouse identifier (these come from config, not users)."""
    return "`" + name.replace("`", "``") + "`"


def qualified_table(database: str, table: str) -> str:
    return f"{quote_identifier(database)}.{quote_identifier(table)}"


def capture_table_ddl(database: str, table: str) -> str:
    """`CREATE TABLE IF NOT EXISTS` for the capture serving table.

    ``ReplacingMergeTree(ingested_at)`` keyed on the capture id makes both writers
    idempotent: replaying a Kafka offset, or re-reading an Iceberg window after the
    watermark lookback, collapses to the newest row per capture on merge — and
    immediately when the table is read with ``FINAL``.
    """
    columns = ",\n            ".join(f"{quote_identifier(n)} {t}" for n, t in CAPTURE_COLUMNS)
    return f"""
        CREATE TABLE IF NOT EXISTS {qualified_table(database, table)} (
            {columns}
        )
        ENGINE = ReplacingMergeTree(ingested_at)
        PARTITION BY toYYYYMM(captured_at)
        ORDER BY (asset_type, device_id, capture_id)
    """


def capture_table_migrations(database: str, table: str) -> tuple[str, ...]:
    """`ADD COLUMN IF NOT EXISTS` for every capture column, in order.

    `capture_table_ddl` only creates the table when it is absent, so a serving
    table made before a column was added never gains it. These statements are
    idempotent metadata-only ALTERs, so they are safe to run on every startup and
    they make the next column added here reach existing deployments too.
    """
    target = qualified_table(database, table)
    return tuple(
        f"ALTER TABLE {target} ADD COLUMN IF NOT EXISTS {quote_identifier(name)} {type_}"
        for name, type_ in CAPTURE_COLUMNS
    )


class ClickHouseSink(BatchingSink):
    """
    Quix Streams ClickHouse sink (batching, retry-safe) for clickhouse-connect 1.3.0.

    The target table is created on setup() if absent. Recommended engine:

        ReplacingMergeTree(version) ORDER BY (topic, partition, offset)

    Any connection argument left as `None` is filled in from the `clickhouse:`
    (legacy `dw:`) section of the YAML config — an explicitly passed value always
    wins.

    :param host: ClickHouse host
    :param database: database name
    :param table: table name
    :param port: HTTP(S) port (default 8123; 8443 for secure)
    :param add_message_metadata: add __key, __timestamp, __headers to payload
    :param add_topic_metadata: add __topic, __partition, __offset to payload
    :param value_selector: optional final transform applied to the record value
                           before insert; must return a dict
    """

    def __init__(
        self,
        host: Optional[str] = None,
        database: Optional[str] = None,
        table: Optional[str] = None,
        port: Optional[int] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        secure: Optional[bool] = None,
        add_message_metadata: bool = False,
        add_topic_metadata: bool = False,
        value_selector: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        settings: Optional[Dict[str, Any]] = None,
        app_settings: Optional[Settings] = None,
    ) -> None:
        super().__init__()
        # Config fills the gaps; whatever the caller passed explicitly is kept.
        ch = self._clickhouse_settings(app_settings)
        self._host = host if host is not None else ch.host
        self._database = database if database is not None else ch.database
        self._table = table if table is not None else ch.stream_table
        self._port = port if port is not None else ch.port
        self._username = username if username is not None else ch.username
        self._password = password if password is not None else ch.password
        self._secure = secure if secure is not None else ch.secure
        self._add_message_metadata = add_message_metadata
        self._add_topic_metadata = add_topic_metadata
        self._value_selector = value_selector
        self._settings = settings or {}

        self._client: Optional[Client] = None

    # ------------------------------------------------------------------ config

    @staticmethod
    def _clickhouse_settings(app_settings: Optional[Settings]):
        """`clickhouse:`/`dw:` settings, falling back to defaults if unreadable."""
        if app_settings is not None:
            return app_settings.clickhouse
        try:
            return get_base_settings().clickhouse
        except Exception as exc:  # config loading is best-effort
            logger.warning("could not load ClickHouse config: %s", exc)
            from smartai.core.settings import ClickHouseSettings

            return ClickHouseSettings()

    # ------------------------------------------------------------------ client

    def _ensure_database(self) -> None:
        """Create the target database if missing.

        A client bound to a database that does not exist fails to connect
        (UNKNOWN_DATABASE), so this goes through a client bound to none.
        """
        bootstrap = get_client(
            host=self._host,
            port=self._port,
            username=self._username,
            password=self._password,
            secure=self._secure,
        )
        try:
            bootstrap.command(f"CREATE DATABASE IF NOT EXISTS {quote_identifier(self._database)}")
        finally:
            bootstrap.close()

    def _get_client(self) -> Client:
        """Lazily create and reuse a long-lived client, creating its database first."""
        if self._client is None:
            self._ensure_database()
            self._client = get_client(
                host=self._host,
                port=self._port,
                database=self._database,
                username=self._username,
                password=self._password,
                secure=self._secure,
                settings=self._settings,
            )
        return self._client

    def setup(self) -> None:
        """Called once by Quix Streams before processing starts."""
        client = self._get_client()
        client.query("SELECT 1")
        self._ensure_schema(client)

    def _ensure_schema(self, client: Client) -> None:
        create_sql = f"""
        CREATE TABLE IF NOT EXISTS {qualified_table(self._database, self._table)} (
            topic String,
            partition UInt32,
            offset UInt64,
            timestamp DateTime64(3, 'UTC'),
            key String,
            payload JSON,
            extracted_keys Array(String),
            version UInt64
        )
        ENGINE = ReplacingMergeTree(version)
        ORDER BY (topic, partition, offset)
        """
        client.command(create_sql)

    # ------------------------------------------------------------------ helpers

    def _add_metadata(
        self, topic: str, partition: int, record: SinkItem, value: Dict[str, Any]
    ) -> Dict[str, Any]:
        if self._add_message_metadata:
            value["__key"] = None if record.key is None else str(record.key)
            value["__timestamp"] = datetime.fromtimestamp(
                record.timestamp / 1000, tz=timezone.utc
            ).isoformat()
            value["__headers"] = dict(record.headers or {})

        if self._add_topic_metadata:
            value["__topic"] = topic
            value["__partition"] = partition
            value["__offset"] = record.offset

        return value

    def _build_rows(self, batch: SinkBatch) -> List[List[Any]]:
        """One row per Kafka message, payload kept whole in the JSON column."""
        rows: List[List[Any]] = []
        for record in batch:
            payload: Dict[str, Any] = dict(record.value)
            if self._value_selector:
                payload = self._value_selector(payload)

            if self._add_message_metadata or self._add_topic_metadata:
                payload = self._add_metadata(batch.topic, batch.partition, record, payload)

            rows.append(
                [
                    batch.topic,
                    batch.partition,
                    record.offset,
                    datetime.fromtimestamp(record.timestamp / 1000, tz=timezone.utc),
                    "" if record.key is None else str(record.key),
                    payload,  # dict inserted directly into JSON column (chc 1.x)
                    list(payload.keys()),
                    record.offset,  # version
                ]
            )
        return rows

    @property
    def _column_names(self) -> List[str]:
        return list(_COLUMNS)

    # ------------------------------------------------------------------ write

    def write(self, batch: SinkBatch) -> None:
        start = time.monotonic()
        min_ts = sys.maxsize
        max_ts = -1
        for record in batch:
            min_ts = min(min_ts, record.timestamp)
            max_ts = max(max_ts, record.timestamp)

        rows = self._build_rows(batch)
        if not rows:
            return

        self._insert(self._table, self._column_names, rows)
        logger.info(
            "Sent batch to ClickHouse; messages_processed=%s database=%s "
            "table=%s min_timestamp=%s max_timestamp=%s time_elapsed=%ss",
            batch.size,
            self._database,
            self._table,
            min_ts,
            max_ts,
            round(time.monotonic() - start, 2),
        )

    def _insert(self, table: str, column_names: List[str], rows: List[List[Any]]) -> None:
        """Insert with a few quick retries; then back off and let QuixStreams replay."""
        attempts_remaining = _MAX_ATTEMPTS
        while attempts_remaining:
            try:
                self._get_client().insert(
                    table=table,
                    database=self._database,
                    data=rows,
                    column_names=column_names,
                )
                return
            except (ClickHouseError, OperationalError) as e:
                attempts_remaining -= 1
                logger.error("ClickHouse write error: %s", e)
                # Drop a possibly-broken connection so it gets rebuilt.
                self._reset_client()
                self._on_client_reset()
                if attempts_remaining:
                    logger.error(
                        "Retrying in %ss. Attempts remaining: %s",
                        _ATTEMPT_BACKOFF,
                        attempts_remaining,
                    )
                    time.sleep(_ATTEMPT_BACKOFF)

        logger.error(
            "Consecutive ClickHouse write attempts failed; backing off for %ss",
            _SINK_BACKOFF,
        )
        raise SinkBackpressureError(retry_after=_SINK_BACKOFF)

    def _on_client_reset(self) -> None:
        """Hook for subclasses caching per-connection state."""

    # ------------------------------------------------------------------ teardown

    def _reset_client(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

    def on_paused(self) -> None:
        # Release the connection while the sink is paused.
        self._reset_client()


class ClickHouseCaptureSink(ClickHouseSink):
    """Typed sink for image-capture events — writes the capture serving table.

    Records are coerced with the very same `IcebergTableSpec` the Iceberg sink
    uses, so a capture reaching ClickHouse over Kafka is byte-for-byte the row the
    Iceberg materialisation would produce for it.

    A record that cannot be coerced (missing a required field, unparsable
    timestamp) is dropped with a log line rather than failing the batch: the offset
    would otherwise never commit and the pipeline would crash-loop on it.
    """

    def __init__(
        self,
        host: Optional[str] = None,
        database: Optional[str] = None,
        table: Optional[str] = None,
        table_spec: IcebergTableSpec = CAPTURE_TABLE_SPEC,
        app_settings: Optional[Settings] = None,
        **kwargs: Any,
    ) -> None:
        ch = self._clickhouse_settings(app_settings)
        super().__init__(
            host=host,
            database=database,
            table=table if table is not None else ch.capture_table,
            app_settings=app_settings,
            **kwargs,
        )
        self.table_spec = table_spec
        self._required = [f.name for f in table_spec.iceberg_schema.fields if f.required]

    def _ensure_schema(self, client: Client) -> None:
        client.command(capture_table_ddl(self._database, self._table))
        for statement in capture_table_migrations(self._database, self._table):
            client.command(statement)

    @property
    def _column_names(self) -> List[str]:
        return list(CAPTURE_COLUMN_NAMES)

    def _build_rows(self, batch: SinkBatch) -> List[List[Any]]:
        rows: List[List[Any]] = []
        for record in batch:
            value = record.value
            if not isinstance(value, dict):
                logger.warning("skipping non-object record: %r", value)
                continue
            if self._value_selector:
                value = self._value_selector(dict(value))
            try:
                coerced = self.table_spec.coerce(value)
                missing = [name for name in self._required if coerced.get(name) is None]
                if missing:
                    raise ValueError(f"missing required field(s): {', '.join(missing)}")
            except Exception as exc:
                logger.error(
                    "dropping record %r for %s.%s: %s",
                    value.get(self.table_spec.key_field),
                    self._database,
                    self._table,
                    exc,
                )
                continue
            rows.append([coerced.get(name) for name in CAPTURE_COLUMN_NAMES])
        return rows


class ClickHouseTableSink(ClickHouseSink):
    """Typed sink for a table described by the caller.

    :param table: target table name.
    :param columns: `(name, type)` pairs, in insert order.
    :param ddl: `(database, table) -> CREATE TABLE IF NOT EXISTS ...`.
    :param row_builder: turns a record value into a row in `columns` order, or
        `None` to skip it. A record it raises on is dropped with a log line rather
        than failing the batch (the offset would otherwise never commit).
    :param extra_statements: `(database, table) -> statements` run after the table
        exists — views, dictionaries.
    """

    def __init__(
        self,
        table: str,
        columns: Sequence[tuple[str, str]],
        ddl: Callable[[str, str], str],
        row_builder: Callable[[Dict[str, Any]], Optional[List[Any]]],
        extra_statements: Optional[Callable[[str, str], Sequence[str]]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(table=table, **kwargs)
        self._columns = tuple(columns)
        self._ddl = ddl
        self._row_builder = row_builder
        self._extra_statements = extra_statements

    def _ensure_schema(self, client: Client) -> None:
        client.command(self._ddl(self._database, self._table))
        target = qualified_table(self._database, self._table)
        for name, type_ in self._columns:
            client.command(
                f"ALTER TABLE {target} ADD COLUMN IF NOT EXISTS {quote_identifier(name)} {type_}"
            )
        if self._extra_statements:
            for statement in self._extra_statements(self._database, self._table):
                client.command(statement)

    @property
    def _column_names(self) -> List[str]:
        return [name for name, _type in self._columns]

    def _build_rows(self, batch: SinkBatch) -> List[List[Any]]:
        rows: List[List[Any]] = []
        for record in batch:
            value = record.value
            if not isinstance(value, dict):
                logger.warning("skipping non-object record: %r", value)
                continue
            if self._value_selector:
                value = self._value_selector(dict(value))
            try:
                row = self._row_builder(value)
            except Exception as exc:
                logger.error(
                    "dropping record at offset %s for %s.%s: %s",
                    record.offset,
                    self._database,
                    self._table,
                    exc,
                )
                continue
            if row is not None:
                rows.append(row)
        return rows


class RoutedRow(BaseModel):
    """Where one record goes: the table, its columns and the DDL creating it."""

    table: str
    columns: list[tuple[str, str]]
    statements: list[str]
    row: List[Any]


class ClickHouseRoutedSink(ClickHouseSink):
    """Typed sink writing each record to the table its `route` names.

    :param route: turns a record value into a :class:`RoutedRow`, or `None` to skip
        it. A record it raises on is dropped with a log line. The row's
        `statements` (CREATE / ALTER ... IF NOT EXISTS) run the first time a table
        is seen with those columns, and again after a reconnect.
    """

    def __init__(self, route: Callable[[Dict[str, Any]], Optional[RoutedRow]], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._route = route
        self._ready: set[tuple[str, tuple[tuple[str, str], ...]]] = set()

    def _ensure_schema(self, client: Client) -> None:
        """Tables are created as records for them arrive."""

    def _on_client_reset(self) -> None:
        self._ready.clear()

    def write(self, batch: SinkBatch) -> None:
        groups: dict[tuple[str, tuple[tuple[str, str], ...]], tuple[Sequence[str], List[List[Any]]]] = {}
        for record in batch:
            value = record.value
            if not isinstance(value, dict):
                continue
            try:
                routed = self._route(value)
            except Exception as exc:
                logger.error("dropping record at offset %s: %s", record.offset, exc)
                continue
            if routed is None:
                continue
            key = (routed.table, tuple((n, t) for n, t in routed.columns))
            groups.setdefault(key, (routed.statements, []))[1].append(routed.row)

        for key, (statements, rows) in groups.items():
            table, columns = key
            if key not in self._ready:
                try:
                    client = self._get_client()
                    for statement in statements:
                        client.command(statement)
                except (ClickHouseError, OperationalError) as exc:
                    logger.error("could not prepare %s.%s: %s", self._database, table, exc)
                    self._reset_client()
                    self._ready.clear()
                    raise SinkBackpressureError(retry_after=_SINK_BACKOFF) from exc
                self._ready.add(key)
            self._insert(table, [name for name, _type in columns], rows)
            logger.info("Sent %s rows to ClickHouse table %s.%s", len(rows), self._database, table)
