"""Unit tests for the ClickHouse serving layer over the Iceberg lakehouse.

Everything here runs without ClickHouse, Kafka or S3: the ClickHouse client is a
fake that records the statements it is handed, so the tests assert on the SQL the
code *generates*. That is the part worth pinning down — the live behaviour of the
statements themselves was verified against a real ClickHouse separately.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional

import pytest
from clickhouse_connect.driver.exceptions import ClickHouseError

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
from smartai.connectors.sinks.clickhouse import (
    _SOURCE_EXPRESSIONS,
    IcebergClickHouseSync,
    _is_missing_table,
    _quote_literal,
    _to_utc,
)
from smartai.core.settings import Settings
from smartai.server.lakehouse.schema import CAPTURE_SCHEMA, CaptureQueryParams


def run(coro):
    """Drive a coroutine to completion (no pytest-asyncio in this project)."""
    return asyncio.run(coro)


# ── fakes ─────────────────────────────────────────────────────────────────────


class FakeResult:
    def __init__(self, rows: list[list[Any]], columns: tuple[str, ...] = ()) -> None:
        self.result_rows = rows
        self._columns = columns

    def named_results(self):
        return (dict(zip(self._columns, row)) for row in self.result_rows)


class FakeSummary:
    def __init__(self, written_rows: int = 0) -> None:
        self.written_rows = written_rows


class FakeClickHouse:
    """Stands in for `ClickhouseManager`, recording every statement."""

    def __init__(
        self,
        *,
        watermark: Optional[datetime] = None,
        row_count: int = 0,
        rows: Optional[list[list[Any]]] = None,
        written_rows: int = 0,
        fail_insert: Optional[Exception] = None,
        source_columns: Optional[tuple[str, ...]] = None,
    ) -> None:
        self.statements: list[tuple[str, dict[str, Any]]] = []
        self.closed = False
        self._watermark = watermark
        self._row_count = row_count
        self._rows = rows or []
        self._written_rows = written_rows
        self._fail_insert = fail_insert
        self._source_columns = CAPTURE_COLUMN_NAMES if source_columns is None else source_columns

    def _record(self, sql: str, kwargs: dict[str, Any]) -> None:
        self.statements.append((" ".join(sql.split()), kwargs.get("parameters") or {}))

    @property
    def sql(self) -> list[str]:
        return [s for s, _ in self.statements]

    def find(self, fragment: str) -> tuple[str, dict[str, Any]]:
        for sql, params in self.statements:
            if fragment in sql:
                return sql, params
        raise AssertionError(f"no statement containing {fragment!r} in {self.sql}")

    async def initialize(self): return self
    async def close(self): self.closed = True

    async def command(self, sql, **kwargs):
        self._record(sql, kwargs)
        if sql.lstrip().upper().startswith("INSERT"):
            if self._fail_insert is not None:
                raise self._fail_insert
            return FakeSummary(self._written_rows)
        return FakeSummary()

    async def query(self, sql, **kwargs):
        self._record(sql, kwargs)
        if sql.lstrip().upper().startswith("DESCRIBE"):
            return FakeResult([[name] for name in self._source_columns])
        if "max(ingested_at)" in sql:
            wm = self._watermark
            return FakeResult([[wm, self._row_count if wm else 0]])
        if "count()" in sql:
            return FakeResult([[self._row_count]])
        return FakeResult(self._rows, CAPTURE_COLUMN_NAMES)


def make_settings(**clickhouse: Any) -> Settings:
    ch = dict(database="lakehouse", capture_table="image_captures", sync_min_interval=0.0)
    ch.update(clickhouse)
    return Settings(
        aws={
            "access_key_id": "AKIA_TEST",
            "secret_access_key": "SECRET_TEST",
            "region": "us-east-1",
            "bucket_name": "lake",
        },
        iceberg={
            "warehouse": "s3://lake/warehouse",
            "namespace": "bronze",
            "capture_table": "image_captures",
        },
        clickhouse=ch,
    )


def make_sync(fake: FakeClickHouse, **clickhouse: Any) -> IcebergClickHouseSync:
    return IcebergClickHouseSync(settings=make_settings(**clickhouse), manager=fake)


# ── settings ──────────────────────────────────────────────────────────────────


def test_legacy_dw_section_is_read_as_clickhouse():
    s = Settings(dw={"host": "ch.internal", "port": 9000, "user": "bob",
                     "password": "pw", "database": "warehouse"})
    assert (s.clickhouse.host, s.clickhouse.port) == ("ch.internal", 9000)
    # `user` is the YAML spelling; the model exposes it as `username`.
    assert s.clickhouse.username == "bob"
    assert s.clickhouse.database == "warehouse"


def test_explicit_clickhouse_section_wins_over_dw():
    s = Settings(dw={"host": "old"}, clickhouse={"host": "new"})
    assert s.clickhouse.host == "new"


def test_iceberg_table_location_uses_namespace_and_table():
    s = make_settings()
    assert s.iceberg_table_location("image_captures") == (
        "s3://lake/warehouse/bronze/image_captures"
    )
    assert s.iceberg_table_location() == "s3://lake/warehouse/bronze/observations"


def test_s3_http_url_uses_virtual_hosted_style_on_aws():
    assert make_settings().iceberg_table_http_url("image_captures") == (
        "https://lake.s3.us-east-1.amazonaws.com/warehouse/bronze/image_captures"
    )


def test_s3_http_url_uses_path_style_for_a_custom_endpoint():
    """A MinIO-style store must not be addressed as `<bucket>.<host>`."""
    s = Settings(
        aws={"bucket_name": "lake", "endpoint": "http://minio:9000", "path_style_access": True},
        iceberg={"warehouse": "s3://lake/warehouse", "namespace": "bronze"},
    )
    assert s.iceberg_table_http_url("image_captures") == (
        "http://minio:9000/lake/warehouse/bronze/image_captures"
    )


def test_s3_http_url_passes_through_a_non_s3_uri():
    assert make_settings().s3_http_url("https://example.test/x") == "https://example.test/x"


# ── source expression ─────────────────────────────────────────────────────────


def test_source_expression_is_iceberg_s3_with_credentials():
    src = make_sync(FakeClickHouse()).source_expression()
    assert src == (
        "icebergS3('https://lake.s3.us-east-1.amazonaws.com/warehouse/bronze/image_captures', "
        "'AKIA_TEST', 'SECRET_TEST')"
    )


def test_source_expression_uses_nosign_without_credentials():
    s = Settings(
        aws={"bucket_name": "lake", "region": "us-east-1"},
        iceberg={"warehouse": "s3://lake/warehouse", "namespace": "bronze"},
    )
    src = IcebergClickHouseSync(settings=s, manager=FakeClickHouse()).source_expression()
    assert src.endswith(", NOSIGN)")


def test_source_expression_uses_cluster_function_when_a_cluster_is_set():
    src = make_sync(FakeClickHouse(), cluster="prod").source_expression()
    assert src.startswith("icebergS3Cluster('prod', ")


def test_source_expression_for_rest_catalog_backticks_the_namespace():
    """ClickHouse has no nested namespaces: `ns.table` is one identifier."""
    src = make_sync(FakeClickHouse(), source_mode="rest_catalog").source_expression()
    assert src == "`iceberg_catalog`.`bronze.image_captures`"


def test_describe_source_masks_credentials_including_escaped_ones():
    s = make_settings()
    s.aws.secret_access_key = "se'cret"  # needs SQL escaping
    described = IcebergClickHouseSync(settings=s, manager=FakeClickHouse()).describe_source()
    assert "se'cret" not in described and "se\\'cret" not in described
    assert "AKIA_TEST" not in described
    assert described.count("'***'") == 2


def test_quote_literal_escapes_quotes_and_backslashes():
    assert _quote_literal("a'b") == "'a\\'b'"
    assert _quote_literal("a\\b") == "'a\\\\b'"


def test_quote_identifier_escapes_backticks():
    assert quote_identifier("we`ird") == "`we``ird`"
    assert qualified_table("db", "tbl") == "`db`.`tbl`"


# ── schema definition ─────────────────────────────────────────────────────────


def test_capture_columns_match_the_iceberg_schema():
    """Guards against the ClickHouse table drifting from CAPTURE_SCHEMA."""
    assert CAPTURE_COLUMN_NAMES == tuple(f.name for f in CAPTURE_SCHEMA.fields)


def test_every_capture_column_has_a_source_expression():
    assert set(_SOURCE_EXPRESSIONS) == set(CAPTURE_COLUMN_NAMES)


def test_optional_iceberg_fields_map_to_nullable_columns():
    types = dict(CAPTURE_COLUMNS)
    for field in CAPTURE_SCHEMA.fields:
        nullable = types[field.name].startswith("Nullable(")
        assert nullable is (not field.required), field.name


def test_the_migrations_add_every_column_idempotently():
    """A table created before a column was added still gains it on startup."""
    statements = capture_table_migrations("lakehouse", "image_captures")
    assert len(statements) == len(CAPTURE_COLUMNS)
    assert (
        "ALTER TABLE `lakehouse`.`image_captures` "
        "ADD COLUMN IF NOT EXISTS `deleted` Nullable(Bool)"
    ) in statements
    assert all(s.startswith("ALTER TABLE `lakehouse`.`image_captures` ADD COLUMN IF NOT EXISTS")
               for s in statements)


def test_capture_table_ddl_is_a_replacing_merge_tree_keyed_on_capture():
    ddl = capture_table_ddl("lakehouse", "image_captures")
    assert "CREATE TABLE IF NOT EXISTS `lakehouse`.`image_captures`" in ddl
    assert "ENGINE = ReplacingMergeTree(ingested_at)" in ddl
    assert "ORDER BY (asset_type, device_id, capture_id)" in ddl
    assert "PARTITION BY toYYYYMM(captured_at)" in ddl
    for name in CAPTURE_COLUMN_NAMES:
        assert f"`{name}`" in ddl


def test_image_bytes_is_cast_because_iceberg_reads_it_as_int64():
    assert _SOURCE_EXPRESSIONS["image_bytes"] == "toUInt64(assumeNotNull(image_bytes))"


# ── materialisation ───────────────────────────────────────────────────────────


def test_cold_sync_reads_the_whole_table():
    fake = FakeClickHouse(watermark=None, written_rows=12)
    stats = run(make_sync(fake).sync())

    sql, params = fake.find("INSERT INTO")
    assert "ingested_at >=" not in sql, "an empty table must not be filtered by watermark"
    assert params == {}
    assert stats.ran and stats.rows_written == 12


def test_warm_sync_resumes_from_the_watermark_minus_the_lookback():
    wm = datetime(2026, 9, 18, 10, 0, tzinfo=timezone.utc)
    fake = FakeClickHouse(watermark=wm, row_count=5, written_rows=3)
    stats = run(make_sync(fake, sync_lookback_seconds=60).sync())

    sql, params = fake.find("INSERT INTO")
    assert "ingested_at >= parseDateTime64BestEffort({since:String}, 6, 'UTC')" in sql
    assert params["since"] == "2026-09-18T09:59:00+00:00"
    assert stats.rows_written == 3


def test_sync_insert_lists_columns_and_guards_required_fields():
    fake = FakeClickHouse()
    run(make_sync(fake).sync())
    sql, _ = fake.find("INSERT INTO")

    columns = ", ".join(f"`{n}`" for n in CAPTURE_COLUMN_NAMES)
    assert f"INSERT INTO `lakehouse`.`image_captures` ({columns})" in sql
    for column in ("capture_id", "device_id", "captured_at", "ingested_at", "image_uri"):
        assert f"`{column}` IS NOT NULL" in sql


def test_sync_reads_columns_the_iceberg_table_lacks_as_nulls():
    """An Iceberg table written before `tag`/`deleted` existed must still sync."""
    older = tuple(n for n in CAPTURE_COLUMN_NAMES if n not in ("tag", "deleted"))
    fake = FakeClickHouse(source_columns=older, written_rows=4)
    stats = run(make_sync(fake).sync())

    sql, _ = fake.find("INSERT INTO")
    select = sql.split(" SELECT ", 1)[1].split(" FROM ", 1)[0]
    assert "CAST(NULL, 'Nullable(String)'), CAST(NULL, 'Nullable(Bool)')" in select
    assert "tag" not in select and "deleted" not in select
    assert stats.ran and stats.rows_written == 4


def test_sync_selects_every_column_the_iceberg_table_has():
    fake = FakeClickHouse()
    run(make_sync(fake).sync())
    sql, _ = fake.find("INSERT INTO")
    assert "CAST(NULL" not in sql
    assert ", tag, deleted, pid, seq, doc," in sql
    assert ", decided_by FROM icebergS3(" in sql


def test_ensure_ready_creates_the_database_and_table_once():
    fake = FakeClickHouse()
    sync = make_sync(fake)
    run(sync.ensure_ready())
    run(sync.ensure_ready())
    assert len([s for s in fake.sql if s.startswith("CREATE DATABASE")]) == 1
    assert len([s for s in fake.sql if s.startswith("CREATE TABLE")]) == 1


def test_sync_is_throttled_and_force_overrides_it():
    fake = FakeClickHouse()
    sync = make_sync(fake, sync_min_interval=300.0)

    first = run(sync.sync())
    second = run(sync.sync())
    forced = run(sync.sync(force=True))

    assert first.ran
    assert not second.ran and "min interval" in second.skipped_reason
    assert forced.ran
    assert len([s for s in fake.sql if s.startswith("INSERT")]) == 2


def test_concurrent_syncs_collapse_into_one():
    fake = FakeClickHouse()
    sync = make_sync(fake, sync_min_interval=300.0)

    async def race():
        return await asyncio.gather(*(sync.sync() for _ in range(5)))

    results = run(race())
    assert sum(r.ran for r in results) == 1
    assert len([s for s in fake.sql if s.startswith("INSERT")]) == 1


def test_a_missing_iceberg_table_is_reported_not_raised():
    """A cold start where nothing has been written yet is not a request failure."""
    fake = FakeClickHouse(fail_insert=ClickHouseError("FILE_DOESNT_EXIST: no such key"))
    stats = run(make_sync(fake).sync())
    assert not stats.ran
    assert stats.skipped_reason == "iceberg table has no data yet"


def test_other_clickhouse_errors_propagate():
    fake = FakeClickHouse(fail_insert=ClickHouseError("MEMORY_LIMIT_EXCEEDED"))
    with pytest.raises(ClickHouseError):
        run(make_sync(fake).sync())


def test_is_missing_table_only_matches_absence():
    assert _is_missing_table(ClickHouseError("Code: 60. UNKNOWN_TABLE"))
    assert _is_missing_table(ClickHouseError("NoSuchKey"))
    assert not _is_missing_table(ClickHouseError("MEMORY_LIMIT_EXCEEDED"))


def test_rest_catalog_requires_a_warehouse_name():
    """ClickHouse rejects a DataLakeCatalog database without one."""
    s = make_settings(source_mode="rest_catalog")
    s.iceberg.rest_warehouse = None
    s.iceberg.catalog = None
    sync = IcebergClickHouseSync(settings=s, manager=FakeClickHouse())
    with pytest.raises(RuntimeError, match="rest_warehouse"):
        run(sync._ensure_catalog_database())


def test_rest_catalog_ddl_carries_the_catalog_settings():
    s = make_settings(source_mode="rest_catalog")
    s.iceberg.rest_warehouse = "my_catalog"
    s.iceberg.rest_uri = "http://gravitino:9001/iceberg"
    fake = FakeClickHouse()
    run(IcebergClickHouseSync(settings=s, manager=fake)._ensure_catalog_database())

    sql, _ = fake.find("DataLakeCatalog")
    assert "ENGINE = DataLakeCatalog( 'http://gravitino:9001/iceberg'" in sql
    assert "catalog_type = 'rest'" in sql
    assert "warehouse = 'my_catalog'" in sql
    assert "storage_endpoint = 'https://lake.s3.us-east-1.amazonaws.com'" in sql


# ── query ─────────────────────────────────────────────────────────────────────


def test_query_reads_with_final_and_a_stable_order():
    fake = FakeClickHouse(row_count=7)
    run(make_sync(fake).query(CaptureQueryParams()))

    sql, params = fake.find("SELECT `capture_id`")
    assert "FROM `lakehouse`.`image_captures` FINAL" in sql
    assert "ORDER BY `captured_at` DESC, capture_id ASC" in sql
    assert "LIMIT {limit:UInt32} OFFSET {offset:UInt64}" in sql
    assert params["limit"] == 50 and params["offset"] == 0

    count_sql, _ = fake.find("count()")
    assert "FINAL" in count_sql


def test_query_page_size_is_capped_by_max_page_size():
    fake = FakeClickHouse()
    run(make_sync(fake, max_page_size=25).query(CaptureQueryParams(limit=1000)))
    _, params = fake.find("SELECT `capture_id`")
    assert params["limit"] == 25


def test_query_orders_by_the_requested_column():
    fake = FakeClickHouse()
    run(make_sync(fake).query(CaptureQueryParams(order_by="ingested_at", order="asc")))
    sql, _ = fake.find("SELECT `capture_id`")
    assert "ORDER BY `ingested_at` ASC" in sql


def test_filters_are_bound_as_parameters_never_inlined():
    params_in = CaptureQueryParams(
        capture_id="c1", device_id="dev-1", asset_type="pole", asset_id="a1",
        captured_from="2026-09-18T08:00:00Z", captured_to="2026-09-18T09:00:00Z",
        ingested_since="2026-09-18T08:30:00Z",
        min_lat=-1.0, max_lat=1.0, min_lon=30.0, max_lon=35.0, q="crack",
    )
    where, bound = IcebergClickHouseSync._build_filters(params_in)
    clause = " AND ".join(where)

    assert "`capture_id` = {capture_id:String}" in clause
    assert "`captured_at` >= parseDateTime64BestEffort({captured_from:String}, 6, 'UTC')" in clause
    assert "`captured_at` < parseDateTime64BestEffort({captured_to:String}, 6, 'UTC')" in clause
    assert "`ingested_at` >= parseDateTime64BestEffort({ingested_since:String}, 6, 'UTC')" in clause
    assert "`lat` >= {min_lat:Float64}" in clause and "`lon` <= {max_lon:Float64}" in clause
    assert "positionCaseInsensitive(coalesce(notes, ''), {q:String}) > 0" in clause

    assert bound["asset_type"] == "pole"
    assert bound["captured_from"] == "2026-09-18T08:00:00+00:00"
    # No user value is ever spliced into the SQL text.
    for value in ("c1", "dev-1", "pole", "a1", "crack"):
        assert value not in clause


def test_the_tag_filter_is_bound_like_any_other_equality():
    where, bound = IcebergClickHouseSync._build_filters(CaptureQueryParams(tag="leaning"))
    assert "`tag` = {tag:String}" in " AND ".join(where)
    assert bound["tag"] == "leaning"


def test_tombstones_are_hidden_unless_they_are_asked_for():
    where, bound = IcebergClickHouseSync._build_filters(CaptureQueryParams())
    # Null is every row written before the column existed, i.e. not deleted.
    assert where == ["ifNull(`deleted`, false) = false"] and bound == {}

    where, bound = IcebergClickHouseSync._build_filters(
        CaptureQueryParams(include_deleted=True)
    )
    assert where == [] and bound == {}


def test_a_sql_injection_attempt_stays_a_parameter_value():
    evil = "dev-0' OR 1=1 --"
    where, bound = IcebergClickHouseSync._build_filters(CaptureQueryParams(device_id=evil))
    assert bound["device_id"] == evil
    assert "OR 1=1" not in " ".join(where)


def test_naive_timestamps_from_clickhouse_are_returned_as_utc():
    naive = datetime(2026, 9, 18, 8, 0)
    row = [
        "c1", "dev-1", "pole", None, 0.3, 32.5, None, None, naive, naive,
        None, None, "s3://lake/a.jpg", "a.jpg", 10, "ab", "image/jpeg",
    ]
    fake = FakeClickHouse(rows=[row], row_count=1)
    rows, total = run(make_sync(fake).query(CaptureQueryParams()))
    assert total == 1
    assert rows[0]["captured_at"] == naive.replace(tzinfo=timezone.utc)
    assert rows[0]["ingested_at"].tzinfo is timezone.utc


def test_to_utc_ignores_non_datetimes():
    assert _to_utc(None) is None and _to_utc("nope") is None


def test_close_releases_the_client():
    fake = FakeClickHouse()
    sync = make_sync(fake)
    run(sync.ensure_ready())
    run(sync.close())
    assert fake.closed and sync._ready is False


# ── Kafka sinks ───────────────────────────────────────────────────────────────


class FakeRecord:
    def __init__(self, value, offset=0):
        self.value = value
        self.key = b"dev-1"
        self.timestamp = 1789700000000
        self.offset = offset
        self.headers = {}


class FakeBatch:
    topic, partition = "observations.raw", 0

    def __init__(self, records):
        self._records = records
        self.size = len(records)

    def __iter__(self):
        return iter(self._records)


def capture_event(capture_id: str = "c1", **overrides: Any) -> dict[str, Any]:
    event = dict(
        capture_id=capture_id, device_id="dev-1", asset_type="pole", asset_id=None,
        lat=0.31, lon=32.58, altitude_m=None, gps_accuracy_m=4.2,
        captured_at="2026-09-18T09:00:00Z", ingested_at="2026-09-18T09:01:00+00:00",
        app_version="1.4.0", notes="n", image_uri="s3://lake/a.jpg", image_key="a.jpg",
        image_bytes=10, image_sha256="ab", content_type="image/jpeg",
    )
    event.update(overrides)
    return event


def test_explicit_sink_arguments_beat_the_config():
    sink = ClickHouseSink(host="explicit.host", database="explicit_db", table="t",
                          app_settings=make_settings(host="config.host"))
    assert sink._host == "explicit.host"
    assert sink._database == "explicit_db"


def test_sink_falls_back_to_config_for_unset_arguments():
    settings = make_settings(host="config.host", port=9999, stream_table="raw_json")
    sink = ClickHouseSink(app_settings=settings)
    assert (sink._host, sink._port, sink._table) == ("config.host", 9999, "raw_json")


def test_capture_sink_targets_the_capture_table():
    sink = ClickHouseCaptureSink(app_settings=make_settings(capture_table="captures"))
    assert sink._table == "captures"
    assert sink._column_names == list(CAPTURE_COLUMN_NAMES)


def test_the_capture_sink_writes_the_tag_and_the_tombstone_flag():
    sink = ClickHouseCaptureSink(app_settings=make_settings())
    event = capture_event("c1", tag="leaning", deleted=True)
    row = dict(zip(CAPTURE_COLUMN_NAMES, sink._build_rows(FakeBatch([FakeRecord(event)]))[0]))
    assert row["tag"] == "leaning" and row["deleted"] is True


def test_an_event_from_before_the_columns_existed_is_not_deleted():
    sink = ClickHouseCaptureSink(app_settings=make_settings())
    rows = sink._build_rows(FakeBatch([FakeRecord(capture_event("c1"))]))
    row = dict(zip(CAPTURE_COLUMN_NAMES, rows[0]))
    assert row["tag"] is None and row["deleted"] is False


def test_capture_sink_builds_one_row_per_event_in_column_order():
    sink = ClickHouseCaptureSink(app_settings=make_settings())
    rows = sink._build_rows(FakeBatch([FakeRecord(capture_event("c1"))]))
    assert len(rows) == 1 and len(rows[0]) == len(CAPTURE_COLUMN_NAMES)

    row = dict(zip(CAPTURE_COLUMN_NAMES, rows[0]))
    assert row["capture_id"] == "c1"
    assert row["captured_at"] == datetime(2026, 9, 18, 9, 0, tzinfo=timezone.utc)
    assert row["image_bytes"] == 10


def test_capture_sink_accepts_the_legacy_latitude_longitude_shape():
    event = capture_event("c2")
    event.pop("lat"), event.pop("lon")
    event["latitude"], event["longitude"] = 1.5, 2.5

    rows = ClickHouseCaptureSink(app_settings=make_settings())._build_rows(
        FakeBatch([FakeRecord(event)])
    )
    row = dict(zip(CAPTURE_COLUMN_NAMES, rows[0]))
    assert (row["lat"], row["lon"]) == (1.5, 2.5)


def test_capture_sink_drops_unusable_records_instead_of_failing_the_batch():
    """A poison record must not block the offset and crash-loop the pipeline."""
    absent_field = capture_event("bad-absent")
    absent_field.pop("image_uri")  # coercion raises KeyError
    batch = FakeBatch([
        FakeRecord(capture_event("good-1")),
        FakeRecord(absent_field),
        FakeRecord("not-an-object"),
        FakeRecord(capture_event("good-2")),
    ])
    rows = ClickHouseCaptureSink(app_settings=make_settings())._build_rows(batch)
    assert [r[0] for r in rows] == ["good-1", "good-2"]


@pytest.mark.parametrize("field", ["image_uri", "image_key", "image_sha256", "content_type"])
def test_capture_sink_drops_a_record_whose_required_field_is_null(field):
    """An explicit null coerces cleanly, so only the required-field check catches it."""
    null_field = capture_event("bad-null", **{field: None})
    batch = FakeBatch([FakeRecord(capture_event("good")), FakeRecord(null_field)])

    rows = ClickHouseCaptureSink(app_settings=make_settings())._build_rows(batch)
    assert [r[0] for r in rows] == ["good"]


def test_capture_sink_keeps_a_record_whose_optional_field_is_null():
    """The required-field check must not be over-eager about nullable columns."""
    rows = ClickHouseCaptureSink(app_settings=make_settings())._build_rows(
        FakeBatch([FakeRecord(capture_event("ok", asset_id=None, notes=None,
                                            altitude_m=None, app_version=None))])
    )
    assert [r[0] for r in rows] == ["ok"]


def test_generic_sink_keeps_the_payload_and_topic_metadata():
    sink = ClickHouseSink(app_settings=make_settings(), add_topic_metadata=True)
    rows = sink._build_rows(FakeBatch([FakeRecord({"a": 1}, offset=7)]))
    row = dict(zip(sink._column_names, rows[0]))
    assert row["topic"] == "observations.raw" and row["offset"] == 7
    assert row["payload"]["a"] == 1 and row["payload"]["__offset"] == 7
    assert row["version"] == 7
