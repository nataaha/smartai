"""Unit tests for the DHIS2 stream pipeline — no Kafka, ClickHouse or DHIS2.

Covers what turns a raw DHIS2 record into a ClickHouse row (normalisers, row
builders, dedup), the SQL that defines the tables and views, and what the source
asks DHIS2 for. The SQL is asserted on as text; it has not been run here.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Optional

from smartai.connectors.dhis2.pipeline import is_new_version
from smartai.connectors.dhis2.schema import (
    envelope,
    normalise_data,
    normalise_metadata,
    record_key,
    view_statements,
)
from smartai.connectors.dhis2.source import iter_envelopes, resolve_since
from smartai.connectors.dhis2.state import LegacyStateStore
from smartai.connectors.pipelines.clickhouse_sink import ClickHouseTableSink
from smartai.connectors.tables import (
    DATA_COLUMN_NAMES,
    DATA_COLUMNS,
    METADATA_COLUMN_NAMES,
    data_row,
    data_table_ddl,
    metadata_row,
    metadata_table_ddl,
)
from smartai.core.settings import DHIS2Settings, DHIS2SourceSettings, Settings

RUN_ID = "0b0e7a52-2f0c-4a57-9d0e-3c8a4f6f1a11"
CONNECTION_ID = "5f0c8d3e-0000-4000-8000-000000000001"


def run(coro):
    return asyncio.run(coro)


def aggregate(**overrides) -> dict[str, Any]:
    record = {
        "dataElement": "abc123",
        "period": "202609",
        "orgUnit": "xyz789",
        "categoryOptionCombo": "coc1",
        "attributeOptionCombo": "aoc1",
        "value": "142",
        "storedBy": "admin",
        "created": "2026-09-01T08:00:00.000+0000",
        "lastUpdated": "2026-09-29T10:00:00.000",
    }
    record.update(overrides)
    return envelope("ug", "aggregate", record, RUN_ID, connection_id=CONNECTION_ID)


EVENT = {
    "event": "ev1",
    "program": "p1",
    "programStage": "ps1",
    "enrollment": "en1",
    "trackedEntity": "te1",
    "orgUnit": "ou1",
    "occurredAt": "2026-09-28T00:00:00.000",
    "updatedAt": "2026-09-29T11:00:00.000",
    "status": "COMPLETED",
    "deleted": False,
    "dataValues": [
        {"dataElement": "de1", "value": "12", "storedBy": "nurse"},
        {"dataElement": "de2", "value": "true"},
    ],
}


# ── settings ──────────────────────────────────────────────────────────────────


def test_flat_dhis2_config_becomes_a_default_source():
    dhis2 = DHIS2Settings(url="https://dhis.test/", username="u", password="p")
    assert [s.id for s in dhis2.sources] == ["default"]
    assert dhis2.source("default").api_url == "https://dhis.test/api"


def test_multiple_sources_are_looked_up_by_id():
    dhis2 = DHIS2Settings(sources=[{"id": "ug", "url": "https://ug"}, {"id": "ke", "url": "https://ke"}])
    assert dhis2.source("ke").url == "https://ke"
    try:
        dhis2.source("tz")
    except KeyError:
        pass
    else:
        raise AssertionError("expected KeyError")


# ── normalisers ───────────────────────────────────────────────────────────────


def test_aggregate_record_becomes_one_data_row():
    (row,) = normalise_data(aggregate())
    assert (row["connection_id"], row["source_id"], row["connection_type"]) == (CONNECTION_ID, "ug", "dhis2")
    assert row["data_type"] == "aggregate"
    assert row["record_key"] == "abc123:202609:xyz789:coc1:aoc1"
    assert (row["item_id"], row["location_id"], row["period"], row["value"]) == ("abc123", "xyz789", "202609", "142")
    assert row["run_id"] == RUN_ID
    assert row["created_at"] == "2026-09-01T08:00:00.000"  # zone suffix dropped
    assert row["last_updated"] == row["version"] == "2026-09-29T10:00:00.000"
    assert row["payload"]["categoryOptionCombo"] == "coc1"  # the record as DHIS2 sent it
    assert "reject_reason" not in row
    assert set(DATA_COLUMN_NAMES) - set(row) == {"ingested_at"}


def test_invalid_aggregate_records_are_rejected_with_a_reason():
    assert normalise_data(aggregate(value=None))[0]["reject_reason"] == "missing value"
    assert normalise_data(aggregate(orgUnit=""))[0]["reject_reason"] == "missing orgUnit"
    assert normalise_data({"source_id": "ug", "kind": "aggregate", "record": "x"})[0]["reject_reason"]
    assert "unknown kind" in normalise_data(envelope("ug", "other", {}, RUN_ID))[0]["reject_reason"]


def test_deleted_aggregate_without_value_is_kept():
    (row,) = normalise_data(aggregate(value=None, deleted=True))
    assert row["deleted"] is True and row["value"] == ""


def test_event_is_exploded_into_one_row_per_data_value():
    rows = normalise_data(envelope("ug", "event", EVENT, RUN_ID))
    assert [(r["record_key"], r["item_id"], r["value"]) for r in rows] == [
        ("ev1:de1", "de1", "12"),
        ("ev1:de2", "de2", "true"),
    ]
    assert rows[0]["payload"]["dataValue"]["storedBy"] == "nurse"
    for row in rows:
        assert row["data_type"] == "event"
        assert row["location_id"] == "ou1"
        assert row["period"] == "20260928"
        assert row["payload"]["programStage"] == "ps1" and "dataValues" not in row["payload"]
        assert row["last_updated"] == "2026-09-29T11:00:00.000"


def test_event_without_data_values_still_gets_a_row():
    (row,) = normalise_data(envelope("ug", "event", {**EVENT, "dataValues": []}, RUN_ID))
    assert row["record_key"] == "ev1" and row["item_id"] == ""


def test_enrollment_keeps_attributes_in_payload():
    record = {
        "enrollment": "en1",
        "trackedEntity": "te1",
        "program": "p1",
        "orgUnit": "ou1",
        "status": "ACTIVE",
        "enrolledAt": "2026-09-01T00:00:00.000",
        "updatedAt": "2026-09-02T00:00:00.000",
        "attributes": [{"attribute": "a1", "value": "Jane"}],
    }
    (row,) = normalise_data(envelope("ug", "enrollment", record, RUN_ID))
    assert row["data_type"] == "enrollment"
    assert row["record_key"] == "en1"
    assert row["value"] == "ACTIVE"
    assert row["payload"]["attributes"] == [{"attribute": "a1", "value": "Jane"}]


def test_metadata_row_extracts_the_join_columns():
    record = {
        "id": "ou2",
        "name": "Kampala",
        "shortName": "KLA",
        "level": 2,
        "path": "/ou1/ou2",
        "parent": {"id": "ou1"},
        "lastUpdated": "2026-09-01T00:00:00.000",
    }
    row = normalise_metadata(
        envelope("ug", "metadata", record, RUN_ID, resource="organisationUnits", connection_id=CONNECTION_ID, index=True)
    )
    assert (row["resource"], row["id"], row["parent_id"], row["level"]) == ("organisationUnits", "ou2", "ou1", 2)
    assert (row["connection_id"], row["connection_type"], row["index"]) == (CONNECTION_ID, "dhis2", True)
    assert row["payload"] == record
    assert normalise_metadata(envelope("ug", "metadata", {}, RUN_ID, resource="dataSets")) is None

    stage = normalise_metadata(
        envelope("ug", "metadata", {"id": "ps1", "program": {"id": "p1"}}, RUN_ID, resource="programStages")
    )
    assert stage["parent_id"] == "p1"


def test_record_keys_are_the_natural_ids():
    assert record_key(aggregate()) == "ug:abc123:202609:xyz789:coc1:aoc1"
    assert record_key(envelope("ug", "event", EVENT, RUN_ID)) == "ug:event:ev1"
    assert record_key(envelope("ug", "metadata", {"id": "de1"}, RUN_ID, resource="dataElements")) == "ug:dataElements:de1"


# ── ClickHouse rows and SQL ───────────────────────────────────────────────────


def test_data_row_matches_the_column_order_and_types():
    row = dict(zip(DATA_COLUMN_NAMES, data_row(normalise_data(aggregate())[0])))
    assert len(row) == len(DATA_COLUMNS)
    assert row["last_updated"] == datetime(2026, 9, 29, 10, 0)
    assert row["occurred_at"] is None
    assert row["payload"].startswith("{") and '"dataElement":"abc123"' in row["payload"]
    assert row["run_id"] == RUN_ID
    assert row["deleted"] == 0
    assert row["ingested_at"].tzinfo is not None


def test_rows_without_a_version_still_insert():
    row = dict(zip(DATA_COLUMN_NAMES, data_row({"data_type": "aggregate"})))
    assert isinstance(row["last_updated"], datetime)
    assert row["payload"] == "{}"

    meta = dict(zip(METADATA_COLUMN_NAMES, metadata_row({"id": "x", "payload": {"id": "x"}, "level": None})))
    assert meta["payload"] == '{"id":"x"}' and meta["level"] == 0


def test_views_read_the_shared_tables():
    views = view_statements("lakehouse", "connection_data", "connection_metadata")
    text = "\n".join(views)
    for name in ("dhis2_data_elements", "dhis2_org_units", "dhis2_category_option_combos",
                 "dhis2_data_sets", "dhis2_data_set_elements", "dhis2_programs", "dhis2_data_enriched"):
        assert f"CREATE OR REPLACE VIEW `lakehouse`.`{name}`" in text
    assert "`lakehouse`.`dhis2_data`" not in text and "`lakehouse`.`dhis2_metadata`" not in text
    enriched = views[-1]
    assert "FROM `lakehouse`.`connection_data` FINAL" in enriched
    assert "connection_type = 'dhis2' AND deleted = 0" in enriched
    assert "CAST(`payload`.`categoryOptionCombo` AS Nullable(String))" in enriched
    assert enriched.count("LEFT JOIN") == 6
    assert "toJSONString(payload), 'dataSetElements'" in text


class FakeClient:
    def __init__(self) -> None:
        self.commands: list[str] = []

    def command(self, sql: str) -> None:
        self.commands.append(" ".join(sql.split()))


class FakeItem:
    def __init__(self, value: Any, offset: int = 0) -> None:
        self.value = value
        self.offset = offset


def make_sink(**kwargs) -> ClickHouseTableSink:
    return ClickHouseTableSink(
        table="connection_data",
        columns=DATA_COLUMNS,
        ddl=data_table_ddl,
        row_builder=data_row,
        database="lakehouse",
        app_settings=Settings(),
        **kwargs,
    )


def test_table_sink_creates_table_columns_and_extras():
    sink = make_sink(extra_statements=lambda db, table: (f"CREATE VIEW {db}.v AS SELECT 1",))
    client = FakeClient()
    sink._ensure_schema(client)

    assert client.commands[0].startswith("CREATE TABLE IF NOT EXISTS `lakehouse`.`connection_data`")
    alters = [c for c in client.commands if c.startswith("ALTER TABLE")]
    assert len(alters) == len(DATA_COLUMNS)
    assert client.commands[-1] == "CREATE VIEW lakehouse.v AS SELECT 1"
    assert sink._column_names == list(DATA_COLUMN_NAMES)


def test_table_sink_builds_rows_and_drops_bad_records():
    def builder(value: dict[str, Any]) -> Optional[list[Any]]:
        if value.get("boom"):
            raise ValueError("bad record")
        return data_row(value)

    sink = make_sink()
    sink._row_builder = builder
    good = normalise_data(aggregate())[0]
    rows = sink._build_rows([FakeItem(good), FakeItem("not a dict", 1), FakeItem({"boom": True}, 2)])
    assert len(rows) == 1 and len(rows[0]) == len(DATA_COLUMNS)


# ── dedup ─────────────────────────────────────────────────────────────────────


class FakeState:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value


def test_dedup_passes_only_newer_versions():
    state = FakeState()
    row = {"item_id": "de1", "last_updated": "2026-09-29T10:00:00.000"}
    assert is_new_version(row, state) is True
    assert is_new_version(row, state) is False  # overlap re-read
    assert is_new_version({**row, "last_updated": "2026-09-29T09:00:00.000"}, state) is False
    assert is_new_version({**row, "last_updated": "2026-09-29T11:00:00.000"}, state) is True
    # another data value of the same event is tracked separately
    assert is_new_version({**row, "item_id": "de2"}, state) is True
    # unversioned rows always pass
    assert is_new_version({"item_id": "de1"}, state) is True


# ── source ────────────────────────────────────────────────────────────────────


class FakeDHIS2:
    """Stands in for DHIS2ClientManager; records what it was asked for."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    async def get_datasets(self, params=None):
        return [{"id": "ds1"}]

    async def get_user_info(self, params=None):
        return {"organisationUnits": [{"id": "root"}]}

    async def get_programs(self, params=None):
        return [{"id": "p1", "programType": "WITH_REGISTRATION"}, {"id": "p2", "programType": "WITHOUT_REGISTRATION"}]

    async def iter_data_values(self, *args, **kwargs):
        self.calls.append(("data", args, kwargs))
        yield [{"dataElement": "de1"}, {"dataElement": "de2"}]

    async def iter_tracker(self, *args, **kwargs):
        self.calls.append(("tracker", args, kwargs))
        yield [{args[0]: "x"}]

    async def iter_metadata(self, *args, **kwargs):
        self.calls.append(("metadata", args, kwargs))
        yield [{"id": "m1"}]


def job(stream: str, mode: str = "incremental", **extra) -> dict[str, Any]:
    return {"source_id": "ug", "stream": stream, "mode": mode, "run_id": RUN_ID, **extra}


async def envelopes(client, source, job_, since):
    return [m async for m in iter_envelopes(client, source, job_, since)]


def test_resolve_since_uses_watermark_then_initial_lookback():
    source = DHIS2SourceSettings(id="ug", initial_lookback_days=30)
    now = datetime(2026, 9, 30, 12, 0)
    assert resolve_since(job("data", since="2026-09-29T10:00:00.000"), source, now) == "2026-09-29T10:00:00.000"
    assert resolve_since(job("data"), source, now) == "2026-08-31T12:00:00.000"
    assert resolve_since(job("metadata"), source, now) is None  # first metadata sync is full
    assert resolve_since(job("data", mode="backfill", start="2026-01-01", end="2026-01-31"), source, now) is None


def test_incremental_data_job_discovers_data_sets_and_org_units():
    client = FakeDHIS2()
    messages = run(envelopes(client, DHIS2SourceSettings(id="ug"), job("data"), "2026-09-29T10:00:00.000"))

    assert [m["kind"] for m in messages] == ["aggregate", "aggregate"]
    assert messages[0]["source_id"] == "ug" and messages[0]["run_id"] == RUN_ID
    _, args, kwargs = client.calls[0]
    assert args == (["ds1"], ["root"])
    assert kwargs == {"last_updated": "2026-09-29T10:00:00.000"}


def test_backfill_data_job_uses_the_period_range_and_configured_scope():
    client = FakeDHIS2()
    source = DHIS2SourceSettings(id="ug", data_sets=["dsA"], org_units=["ouA"])
    run(envelopes(client, source, job("data", "backfill", start="2026-01-01", end="2026-01-31"), None))
    _, args, kwargs = client.calls[0]
    assert args == (["dsA"], ["ouA"])
    assert kwargs == {"start_date": "2026-01-01", "end_date": "2026-01-31"}


def test_tracker_job_reads_events_for_all_programs_and_enrollments_for_registration_ones():
    client = FakeDHIS2()
    messages = run(envelopes(client, DHIS2SourceSettings(id="ug"), job("tracker"), "2026-09-29T10:00:00.000"))

    assert [m["kind"] for m in messages] == ["event", "enrollment"]
    (_, events_args, events_kwargs), (_, enrollment_args, _) = client.calls
    assert events_args == ("events", ["p1", "p2"])
    assert events_kwargs["updated_after"] == "2026-09-29T10:00:00.000"
    assert enrollment_args == ("enrollments", ["p1"])


def test_metadata_job_reads_each_configured_resource():
    client = FakeDHIS2()
    source = DHIS2SourceSettings(id="ug", metadata_resources=["dataElements", "organisationUnits"])
    messages = run(envelopes(client, source, job("metadata"), None))

    assert [m["resource"] for m in messages] == ["dataElements", "organisationUnits"]
    assert all(m["kind"] == "metadata" for m in messages)
    assert "valueType" in client.calls[0][2]["fields"]
    assert "parent[id]" in client.calls[1][2]["fields"]


# ── legacy watermark store ───────────────────────────────────────────────────────────


class FakeCollection:
    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}

    async def find_one(self, query):
        return self.docs.get(query["_id"])



def test_legacy_state_store_reads_the_old_watermarks():
    collection = FakeCollection()
    collection.docs["ug:data"] = {"_id": "ug:data", "watermark": "2026-09-29T10:15:00.000"}
    collection.docs["ug:metadata"] = {"_id": "ug:metadata", "watermark": None}
    store = LegacyStateStore(collection=collection)
    assert run(store.watermarks("ug")) == {"data": "2026-09-29T10:15:00.000"}
    assert run(store.watermarks("ke")) == {}
