"""ClickHouse serving layer over the Iceberg lakehouse.

Two ways into the same ClickHouse table exist:

* :func:`create_quix_clickhouse_app` / :func:`create_capture_clickhouse_app` — Kafka
  pipelines that sink records as they stream past (run as standalone deployments).
* :class:`IcebergClickHouseSync` — reads the Iceberg files the API already wrote to
  S3 *through ClickHouse itself* and materialises them into the serving table, then
  answers filtered/paged queries against it. This is what
  ``GET /observations/v1/stream`` drives.

ClickHouse reads Iceberg one of two ways (`clickhouse.source_mode`):

``table_function`` (default)
    ``icebergS3('<table location>', '<key>', '<secret>')`` — points straight at the
    table's S3 prefix, so no catalog wiring is needed. Set `clickhouse.cluster` to
    use ``icebergS3Cluster(...)`` and spread the scan over a cluster instead.
``rest_catalog``
    A ``DataLakeCatalog`` database over Gravitino's Iceberg REST endpoint, queried as
    ``<catalog_db>.`<namespace>.<table>` ``. ClickHouse resolves the table through the
    catalog, so it needs its own S3 credentials configured server-side, and a
    multi-catalog Gravitino: ClickHouse requires a ``warehouse`` setting, which
    Gravitino reads as a catalog name that a single-catalog deployment does not have.

The materialisation is incremental: it resumes from ``max(ingested_at)`` in the
serving table, minus a small lookback so records the streaming sink committed
slightly out of order are not missed. Re-read rows collapse in the
``ReplacingMergeTree``, and reads use ``FINAL``, so the overlap is free of duplicates.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from clickhouse_connect.driver.exceptions import ClickHouseError

from quixstreams import Application

from smartai.connection.clickhouse_manager import ClickhouseManager
from smartai.connectors.pipelines.clickhouse_sink import (
    CAPTURE_COLUMN_NAMES,
    CAPTURE_COLUMNS,
    ClickHouseCaptureSink,
    ClickHouseSink,
    capture_table_ddl,
    capture_table_migrations,
    qualified_table,
    quote_identifier,
)
from smartai.connectors.sink_config import BrokerSinkConfig
from smartai.core.settings import Settings, get_base_settings
from smartai.server.lakehouse.schema import (
    CaptureQueryParams,
    CaptureSortField,
    ObservationScope,
    SortOrder,
    SyncStats,
)

logger = logging.getLogger(__name__)

__all__ = (
    "IcebergClickHouseSync",
    "create_capture_clickhouse_app",
    "create_quix_clickhouse_app",
)

#: Epoch start — the watermark used when the serving table is still empty.
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

#: How each serving column is read out of the Iceberg source. Optional Iceberg
#: fields arrive as Nullable, so the columns the serving table declares NOT NULL
#: are unwrapped; rows that really are missing one are filtered out below.
_SOURCE_EXPRESSIONS: dict[str, str] = {
    "capture_id": "assumeNotNull(capture_id)",
    "device_id": "assumeNotNull(device_id)",
    "asset_type": "assumeNotNull(asset_type)",
    "asset_id": "asset_id",
    "lat": "assumeNotNull(lat)",
    "lon": "assumeNotNull(lon)",
    "altitude_m": "altitude_m",
    "gps_accuracy_m": "gps_accuracy_m",
    "captured_at": "toDateTime64(assumeNotNull(captured_at), 6, 'UTC')",
    "ingested_at": "toDateTime64(assumeNotNull(ingested_at), 6, 'UTC')",
    "app_version": "app_version",
    "notes": "notes",
    "image_uri": "assumeNotNull(image_uri)",
    "image_key": "assumeNotNull(image_key)",
    "image_bytes": "toUInt64(assumeNotNull(image_bytes))",
    "image_sha256": "assumeNotNull(image_sha256)",
    "content_type": "assumeNotNull(content_type)",
    "tag": "tag",
    "deleted": "deleted",
    "pid": "pid",
    "seq": "seq",
    "doc": "doc",
    "captured_by": "captured_by",
    "captured_by_name": "captured_by_name",
    "org": "org",
    "category": "category",
    "capture_group": "capture_group",
    "photo_url": "photo_url",
    "review_state": "review_state",
    "reject_reason": "reject_reason",
    "decided_at": "toDateTime64(decided_at, 6, 'UTC')",
    "decided_by": "decided_by",
}

#: Columns that must be present for a row to be materialisable at all.
_REQUIRED_SOURCE_COLUMNS = ("capture_id", "device_id", "captured_at", "ingested_at", "image_uri")


def _quote_literal(value: str) -> str:
    """Escape a value for a single-quoted ClickHouse string literal."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _to_utc(value: Any) -> Optional[datetime]:
    """ClickHouse hands back naive datetimes for DateTime64(..., 'UTC') columns."""
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# ── Kafka pipelines ───────────────────────────────────────────────────────────


def create_quix_clickhouse_app(
    config: Optional[BrokerSinkConfig] = None,
    *,
    settings: Optional[Settings] = None,
) -> Application:
    """Consume the raw topic and land every message in the generic JSON table."""
    s = settings or get_base_settings()
    config = config or BrokerSinkConfig.from_settings(s)

    app = Application(
        broker_address=config.broker_address,
        # QuixStreams has no `application_id`; the app id is the consumer group.
        consumer_group=config.app_id or "quix-clickhouse-sink",
        auto_offset_reset=config.auto_offset_reset,
        commit_interval=config.commit_interval,
        commit_every=config.commit_every,
    )

    topic = app.topic(config.topic_name, value_deserializer="json", key_deserializer="bytes")
    sdf = app.dataframe(topic=topic)
    sdf.sink(ClickHouseSink(app_settings=s, add_topic_metadata=True))
    return app


def create_capture_clickhouse_app(
    config: Optional[BrokerSinkConfig] = None,
    *,
    settings: Optional[Settings] = None,
) -> Application:
    """Consume the raw topic and land captures in the typed serving table.

    This is the real-time twin of :class:`IcebergClickHouseSync`: both write the
    same `ReplacingMergeTree`, so running either, or both, is safe.
    """
    s = settings or get_base_settings()
    config = config or BrokerSinkConfig.from_settings(s, app_id="clickhouse-capture-sink")

    app = Application(
        broker_address=config.broker_address,
        consumer_group=config.app_id or "clickhouse-capture-sink",
        auto_offset_reset=config.auto_offset_reset,
        commit_interval=config.commit_interval,
        commit_every=config.commit_every,
    )

    topic = app.topic(config.topic_name, value_deserializer="json", key_deserializer="bytes")
    sdf = app.dataframe(topic=topic)
    sdf.sink(ClickHouseCaptureSink(app_settings=s))
    return app


# ── Iceberg -> ClickHouse materialisation + query service ─────────────────────


class IcebergClickHouseSync:
    """Materialises the Iceberg capture table into ClickHouse and queries it.

    The instance is a long-lived singleton created at startup (`smartai.app`); the
    ClickHouse connection and the DDL are established lazily on first use, so a
    ClickHouse that is not up yet never blocks application boot.
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        *,
        manager: Optional[ClickhouseManager] = None,
    ) -> None:
        self._settings = settings or get_base_settings()
        self._ch = self._settings.clickhouse
        self._manager = manager or self._build_manager()
        self._ready = False
        self._ready_lock = asyncio.Lock()
        self._sync_lock = asyncio.Lock()
        self._last_sync = 0.0

    def _build_manager(self) -> ClickhouseManager:
        ch = self._ch
        manager = ClickhouseManager(
            host=ch.host,
            port=ch.port,
            user=ch.username,
            password=ch.password,
            database=ch.database,
        )
        # ClickhouseManager re-reads the legacy `dw:` profile in its constructor;
        # the `clickhouse:` settings are the authority here, so restore them.
        manager.host = ch.host
        manager.port = ch.port
        manager.user = ch.username
        manager.password = ch.password
        manager.database = ch.database
        return manager

    # ── identity ─────────────────────────────────────────────────────────────

    @property
    def table(self) -> str:
        """Fully qualified serving table, e.g. ``lakehouse.image_captures``."""
        return f"{self._ch.database}.{self._ch.capture_table}"

    @property
    def _target(self) -> str:
        return qualified_table(self._ch.database, self._ch.capture_table)

    def source_expression(self) -> str:
        """The SQL expression ClickHouse reads the Iceberg table through."""
        if self._ch.source_mode == "rest_catalog":
            namespace = self._settings.iceberg.namespace
            table = self._settings.iceberg.capture_table
            return (
                f"{quote_identifier(self._ch.catalog_database)}."
                # ClickHouse has no nested namespaces, so the Iceberg namespace and
                # table name together form one backticked identifier.
                f"{quote_identifier(f'{namespace}.{table}')}"
            )

        url = self._settings.iceberg_table_http_url(self._settings.iceberg.capture_table)
        args = [_quote_literal(url)]
        aws = self._settings.aws
        if aws.access_key_id and aws.secret_access_key:
            args += [_quote_literal(aws.access_key_id), _quote_literal(aws.secret_access_key)]
        else:
            # Public/anonymous bucket — icebergS3 needs to be told not to sign.
            args.append("NOSIGN")

        if self._ch.cluster:
            return f"icebergS3Cluster({_quote_literal(self._ch.cluster)}, {', '.join(args)})"
        return f"icebergS3({', '.join(args)})"

    def describe_source(self) -> str:
        """`source_expression` with the S3 credentials masked, safe to hand out."""
        source = self.source_expression()
        aws = self._settings.aws
        for secret in (aws.secret_access_key, aws.access_key_id):
            if not secret:
                continue
            # Mask the escaped literal as it appears in the SQL, then the raw value
            # as a backstop — a secret needing escaping must not slip through.
            source = source.replace(_quote_literal(secret), "'***'").replace(secret, "***")
        return source

    # ── setup ────────────────────────────────────────────────────────────────

    async def ensure_ready(self) -> None:
        """Create the database, the serving table and (if used) the catalog DB."""
        if self._ready:
            return
        async with self._ready_lock:
            if self._ready:
                return
            await self._manager.initialize()
            await self._manager.command(
                f"CREATE DATABASE IF NOT EXISTS {quote_identifier(self._ch.database)}"
            )
            await self._manager.command(
                capture_table_ddl(self._ch.database, self._ch.capture_table)
            )
            # Columns added after a deployment's table was first created.
            for statement in capture_table_migrations(
                self._ch.database, self._ch.capture_table
            ):
                await self._manager.command(statement)
            if self._ch.source_mode == "rest_catalog":
                await self._ensure_catalog_database()
            self._ready = True

    async def _ensure_catalog_database(self) -> None:
        """`DataLakeCatalog` database over Gravitino's Iceberg REST endpoint."""
        iceberg = self._settings.iceberg
        bucket = iceberg.warehouse[len("s3://") :].split("/", 1)[0]
        storage_endpoint = self._settings.s3_http_url(f"s3://{bucket}")
        token = iceberg.auth_token or ""
        # ClickHouse rejects a DataLakeCatalog database without a `warehouse`, and
        # Gravitino resolves that value as a *catalog name*, not a path. A
        # single-catalog Gravitino has no name to give — it only answers /v1/config
        # with no warehouse at all — so this mode needs the multi-catalog backend,
        # with `iceberg.rest_warehouse` (or `iceberg.catalog`) naming a real catalog.
        # `table_function` mode has no such requirement, which is why it is default.
        warehouse = iceberg.rest_warehouse or iceberg.catalog
        if not warehouse:
            raise RuntimeError(
                "clickhouse.source_mode='rest_catalog' needs iceberg.rest_warehouse "
                "(or iceberg.catalog) to name a catalog the Iceberg REST server serves."
            )
        settings_sql = [
            "catalog_type = 'rest'",
            f"storage_endpoint = {_quote_literal(storage_endpoint)}",
            f"warehouse = {_quote_literal(warehouse)}",
        ]

        sql = f"""
            CREATE DATABASE IF NOT EXISTS {quote_identifier(self._ch.catalog_database)}
            ENGINE = DataLakeCatalog(
                {_quote_literal(iceberg.rest_catalog_uri)},
                {_quote_literal(token)},
                {_quote_literal(token)}
            )
            SETTINGS {', '.join(settings_sql)}
        """
        # The Iceberg database engine is behind a beta flag whose name changed;
        # try the current one and fall back to the experimental spelling.
        for flag in ("allow_database_iceberg", "allow_experimental_database_iceberg"):
            try:
                await self._manager.command(sql, settings={flag: 1})
                return
            except ClickHouseError as exc:
                if "Unknown setting" not in str(exc):
                    raise
        raise RuntimeError("ClickHouse does not support the Iceberg database engine")

    # ── materialisation ──────────────────────────────────────────────────────

    async def watermark(self) -> Optional[datetime]:
        """Newest `ingested_at` already materialised, or None when empty."""
        result = await self._manager.query(
            f"SELECT max(ingested_at) AS w, count() AS c FROM {self._target}"
        )
        if not result.result_rows:
            return None
        watermark, rows = result.result_rows[0][0], result.result_rows[0][1]
        return _to_utc(watermark) if rows else None

    async def sync(self, *, force: bool = False) -> SyncStats:
        """Append everything new in Iceberg to the serving table.

        Throttled to `clickhouse.sync_min_interval`, so a burst of requests does
        not turn into a burst of full Iceberg scans; `force` bypasses the throttle.
        """
        await self.ensure_ready()

        elapsed = time.monotonic() - self._last_sync
        if not force and self._last_sync and elapsed < self._ch.sync_min_interval:
            return SyncStats(
                ran=False,
                watermark=await self.watermark(),
                skipped_reason=(
                    f"last sync was {elapsed:.1f}s ago "
                    f"(min interval {self._ch.sync_min_interval}s)"
                ),
            )

        async with self._sync_lock:
            # Another request may have synced while this one waited for the lock.
            elapsed = time.monotonic() - self._last_sync
            if not force and self._last_sync and elapsed < self._ch.sync_min_interval:
                return SyncStats(
                    ran=False,
                    watermark=await self.watermark(),
                    skipped_reason="a concurrent sync just ran",
                )
            return await self._run_sync()

    async def _run_sync(self) -> SyncStats:
        started = time.monotonic()
        watermark = await self.watermark()
        since = (
            None
            if watermark is None
            else max(_EPOCH, watermark - timedelta(seconds=self._ch.sync_lookback_seconds))
        )

        columns = ", ".join(quote_identifier(name) for name in CAPTURE_COLUMN_NAMES)
        conditions = [f"{quote_identifier(c)} IS NOT NULL" for c in _REQUIRED_SOURCE_COLUMNS]
        parameters: dict[str, Any] = {}
        if since is not None:
            conditions.append(
                "ingested_at >= parseDateTime64BestEffort({since:String}, 6, 'UTC')"
            )
            parameters["since"] = since.isoformat()

        try:
            # Resolved per sync: the Iceberg schema can gain columns at any time.
            select = self._select_list(await self.source_columns())
            sql = (
                f"INSERT INTO {self._target} ({columns}) "
                f"SELECT {select} FROM {self.source_expression()} "
                f"WHERE {' AND '.join(conditions)}"
            )
            summary = await self._manager.command(sql, parameters=parameters or None)
        except ClickHouseError as exc:
            # An empty/not-yet-created Iceberg table is a normal cold-start state,
            # not an error worth failing the request over.
            if _is_missing_table(exc):
                logger.info("iceberg capture table not readable yet: %s", exc)
                return SyncStats(
                    ran=False,
                    watermark=watermark,
                    duration_ms=round((time.monotonic() - started) * 1000, 2),
                    skipped_reason="iceberg table has no data yet",
                )
            raise

        self._last_sync = time.monotonic()
        rows_written = int(getattr(summary, "written_rows", 0) or 0)
        new_watermark = await self.watermark()
        stats = SyncStats(
            ran=True,
            rows_written=rows_written,
            watermark=new_watermark,
            duration_ms=round((time.monotonic() - started) * 1000, 2),
        )
        logger.info(
            "materialised %s row(s) from %s into %s in %sms",
            rows_written,
            self.describe_source(),
            self.table,
            stats.duration_ms,
        )
        return stats

    async def source_columns(self) -> set[str]:
        """Column names the Iceberg source currently exposes."""
        result = await self._manager.query(f"DESCRIBE TABLE {self.source_expression()}")
        return {row[0] for row in result.result_rows}

    @staticmethod
    def _select_list(available: set[str]) -> str:
        """`_SOURCE_EXPRESSIONS` in serving-column order, tolerating schema lag.

        The Iceberg table only gains a newly added optional column (e.g. `tag`,
        `deleted`) once a writer aligns its schema, so until then those columns
        are read as typed NULLs instead of failing the whole sync.
        """
        expressions = []
        for name, column_type in CAPTURE_COLUMNS:
            if name in available or not column_type.startswith("Nullable("):
                expressions.append(_SOURCE_EXPRESSIONS[name])
            else:
                expressions.append(f"CAST(NULL, {_quote_literal(column_type)})")
        return ", ".join(expressions)

    # ── query ────────────────────────────────────────────────────────────────

    async def query(self, params: CaptureQueryParams) -> tuple[list[dict[str, Any]], int]:
        """Filtered, paged read of the serving table; returns `(rows, total)`."""
        await self.ensure_ready()

        where, parameters = self._build_filters(params)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        columns = ", ".join(quote_identifier(name) for name in CAPTURE_COLUMN_NAMES)
        limit = min(params.limit, self._ch.max_page_size)

        # FINAL collapses the ReplacingMergeTree's not-yet-merged duplicates, so a
        # capture re-read inside the watermark lookback is only ever returned once.
        count_result = await self._manager.query(
            f"SELECT count() FROM {self._target} FINAL{clause}", parameters=parameters
        )
        total = int(count_result.result_rows[0][0]) if count_result.result_rows else 0

        order_by = CaptureSortField(params.order_by).value
        direction = "DESC" if SortOrder(params.order) is SortOrder.desc else "ASC"
        rows_result = await self._manager.query(
            f"SELECT {columns} FROM {self._target} FINAL{clause} "
            # capture_id breaks ties so paging stays stable across requests.
            f"ORDER BY {quote_identifier(order_by)} {direction}, capture_id ASC "
            f"LIMIT {{limit:UInt32}} OFFSET {{offset:UInt64}}",
            parameters={**parameters, "limit": limit, "offset": params.offset},
        )

        rows: list[dict[str, Any]] = []
        for row in rows_result.named_results():
            record = dict(row)
            for field in ("captured_at", "ingested_at"):
                record[field] = _to_utc(record.get(field))
            rows.append(record)
        return rows, total

    @staticmethod
    def _build_filters(params: CaptureQueryParams) -> tuple[list[str], dict[str, Any]]:
        """Turn the query parameters into a WHERE clause + bound parameters.

        Every user-supplied value is bound as a ClickHouse query parameter; only
        column names (from a closed enum) are ever interpolated into the SQL.
        """
        where: list[str] = []
        parameters: dict[str, Any] = {}

        equality = {
            "capture_id": params.capture_id,
            "device_id": params.device_id,
            "asset_type": params.asset_type.value if params.asset_type else None,
            "asset_id": params.asset_id,
            "tag": params.tag,
        }
        for column, value in equality.items():
            if value is not None:
                where.append(f"{quote_identifier(column)} = {{{column}:String}}")
                parameters[column] = value

        times = {
            "captured_from": ("captured_at", ">="),
            "captured_to": ("captured_at", "<"),
            "ingested_since": ("ingested_at", ">="),
        }
        for name, (column, operator) in times.items():
            value = getattr(params, name)
            if value is not None:
                where.append(
                    f"{quote_identifier(column)} {operator} "
                    f"parseDateTime64BestEffort({{{name}:String}}, 6, 'UTC')"
                )
                parameters[name] = value.isoformat()

        bounds = {
            "min_lat": ("lat", ">="),
            "max_lat": ("lat", "<="),
            "min_lon": ("lon", ">="),
            "max_lon": ("lon", "<="),
        }
        for name, (column, operator) in bounds.items():
            value = getattr(params, name)
            if value is not None:
                where.append(f"{quote_identifier(column)} {operator} {{{name}:Float64}}")
                parameters[name] = value

        if not params.include_deleted:
            # Null is every row written before the column existed, i.e. not deleted.
            where.append(f"ifNull({quote_identifier('deleted')}, false) = false")

        if params.q:
            where.append("positionCaseInsensitive(coalesce(notes, ''), {q:String}) > 0")
            parameters["q"] = params.q

        return where, parameters

    # ── mobile sync queries ──────────────────────────────────────────────────
    #
    # Each accepted push is its own row (a new `seq`); re-pushes that only attach
    # a photo or a review decision reuse the row's `capture_id`, so FINAL
    # collapses them. "The observation" is therefore the highest-`seq` row per
    # `pid`, which is what `LIMIT 1 BY pid` picks out.

    @staticmethod
    def _scope_filter(scope: Optional[ObservationScope]) -> tuple[list[str], dict[str, Any]]:
        if scope is None:
            return [], {}
        if scope.own_only or not scope.org:
            return ["captured_by = {scope_sub:String}"], {"scope_sub": scope.sub}
        return (
            ["(captured_by = {scope_sub:String} OR org = {scope_org:String})"],
            {"scope_sub": scope.sub, "scope_org": scope.org},
        )

    def _latest_per_pid_sql(self, inner_where: list[str]) -> str:
        columns = ", ".join(quote_identifier(name) for name in CAPTURE_COLUMN_NAMES)
        where = " AND ".join(["ifNull(pid, '') != ''", *inner_where])
        return (
            f"SELECT {columns} FROM {self._target} FINAL WHERE {where} "
            "ORDER BY ifNull(seq, 0) DESC, ingested_at DESC LIMIT 1 BY pid"
        )

    @staticmethod
    def _rows(result) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for row in result.named_results():
            record = dict(row)
            for field in ("captured_at", "ingested_at", "decided_at"):
                record[field] = _to_utc(record.get(field))
            rows.append(record)
        return rows

    async def observation_changes(
        self,
        *,
        after_seq: int,
        limit: int,
        max_seq: Optional[int] = None,
        scope: Optional[ObservationScope] = None,
    ) -> list[dict[str, Any]]:
        """Latest version of every observation changed after `after_seq`, oldest first.

        Tombstones are included. `max_seq` holds back changes whose predecessors
        are not visible yet, so a cursor never skips over one.
        """
        await self.ensure_ready()
        where, parameters = self._scope_filter(scope)
        where.append("ifNull(seq, 0) > {after_seq:UInt64}")
        parameters["after_seq"] = after_seq
        if max_seq is not None:
            where.append("ifNull(seq, 0) <= {max_seq:UInt64}")
            parameters["max_seq"] = max_seq
        sql = (
            f"SELECT * FROM ({self._latest_per_pid_sql(where)}) "
            "ORDER BY seq ASC LIMIT {limit:UInt32}"
        )
        result = await self._manager.query(sql, parameters={**parameters, "limit": limit})
        return self._rows(result)

    async def latest_observations(
        self,
        *,
        scope: Optional[ObservationScope] = None,
        pids: Optional[list[str]] = None,
        capture_groups: Optional[list[str]] = None,
        captured_since: Optional[datetime] = None,
        exclude_captured_by: Optional[str] = None,
        include_deleted: bool = False,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """Latest version of each matching observation, oldest capture first."""
        await self.ensure_ready()
        where, parameters = self._scope_filter(scope)
        if pids is not None:
            where.append("pid IN {pids:Array(String)}")
            parameters["pids"] = list(pids)
        if capture_groups is not None:
            where.append("capture_group IN {capture_groups:Array(String)}")
            parameters["capture_groups"] = list(capture_groups)
        if captured_since is not None:
            where.append(
                "captured_at >= parseDateTime64BestEffort({captured_since:String}, 6, 'UTC')"
            )
            parameters["captured_since"] = captured_since.isoformat()
        if exclude_captured_by is not None:
            where.append("ifNull(captured_by, '') != {exclude_captured_by:String}")
            parameters["exclude_captured_by"] = exclude_captured_by
        # Deletion is a property of the latest version, so filter after picking it.
        outer = "" if include_deleted else " WHERE ifNull(deleted, false) = false"
        sql = (
            f"SELECT * FROM ({self._latest_per_pid_sql(where)}){outer} "
            "ORDER BY captured_at ASC, pid ASC LIMIT {limit:UInt32}"
        )
        result = await self._manager.query(sql, parameters={**parameters, "limit": limit})
        return self._rows(result)

    async def visible_seqs(self, seqs: list[int]) -> set[int]:
        """Which of `seqs` have reached the serving table."""
        if not seqs:
            return set()
        await self.ensure_ready()
        result = await self._manager.query(
            f"SELECT DISTINCT seq FROM {self._target} WHERE seq IN {{seqs:Array(UInt64)}}",
            parameters={"seqs": list(seqs)},
        )
        return {int(row[0]) for row in result.result_rows if row[0] is not None}

    # ── teardown ─────────────────────────────────────────────────────────────

    async def close(self) -> None:
        self._ready = False
        await self._manager.close()


def _is_missing_table(exc: Exception) -> bool:
    """True for "the Iceberg table/prefix isn't there yet" style ClickHouse errors."""
    message = str(exc)
    return any(
        marker in message
        for marker in (
            "UNKNOWN_TABLE",
            "FILE_DOESNT_EXIST",
            "NoSuchKey",
            "No such file or directory",
            "does not exist",
            "Table is empty",
        )
    )


def main() -> None:
    """Run the capture sink standalone: `uv run python -m smartai.connectors.sinks.clickhouse`."""
    logging.basicConfig(level=logging.INFO)
    create_capture_clickhouse_app().run()


if __name__ == "__main__":
    main()
