"""Tests for the HTTP connections pipeline pieces: envelopes, rows, DDL, the routed
sink and dedup — no Kafka or ClickHouse."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from smartai.connectors.http.models import ConnectionSpec, TableMapping
from smartai.connectors.http.pipeline import is_new_version
from smartai.connectors.http.schema import (
    coerce,
    column_sql,
    data_values,
    envelope,
    is_metadata,
    mapped_row,
    mapping_view_sql,
    message_key,
    metadata_values,
    normalise,
)
from smartai.connectors.pipelines.clickhouse_sink import ClickHouseRoutedSink
from smartai.connectors.tables import DATA_COLUMN_NAMES, METADATA_COLUMN_NAMES, data_row, metadata_row
from smartai.core.settings import Settings

MAPPING = TableMapping(
    table="patients",
    columns=[
        {"name": "patient_id", "type": "Int64", "path": "id"},
        {"name": "name", "type": "String"},
        {"name": "born", "type": "Nullable(Date)", "path": "dob"},
        {"name": "town", "type": "Nullable(String)", "path": "address.town"},
    ],
)


def message(record: dict[str, Any], target: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    return envelope(
        connection_id="c1",
        organization="moh",
        run_id="run-1",
        record=record,
        fetched_at="2026-10-02T08:00:00.000+00:00",
        key_path="id",
        target=target,
        **kwargs,
    )


def test_envelope_keys_and_versions():
    with_key = message({"id": 7, "name": "Ada"})
    assert with_key["record_key"] == "7" and message_key(with_key) == "c1:7"
    # Without a key or version field the content hash stands in, stable across key order.
    a = envelope(connection_id="c", organization=None, run_id="r", record={"x": 1, "y": 2}, fetched_at="2026-10-02T08:00:00Z")
    b = envelope(connection_id="c", organization=None, run_id="r", record={"y": 2, "x": 1}, fetched_at="2026-10-02T08:00:00Z")
    assert a["record_key"] == b["record_key"] == a["version"] and len(a["record_key"]) == 64


def test_normalise_rejects_malformed_envelopes():
    assert normalise(message({"id": 1})).get("reject_reason") is None
    assert normalise("x")["reject_reason"] == "message is not an object"
    assert normalise({**message({"id": 1}), "record": [1]})["reject_reason"] == "record is not an object"
    assert normalise({**message({"id": 1}), "fetched_at": "yesterday"})["reject_reason"] == "fetched_at is not a timestamp"


def test_records_become_data_rows_by_default():
    target = {"table": "data", "resource": "visits", "fields": {"item": "kind", "location": "site.id", "value": "n"}}
    msg = message({"id": 1, "kind": "anc", "site": {"id": "S1"}, "n": 3}, target)
    assert not is_metadata(msg)
    row = data_values(msg)
    assert (row["connection_id"], row["source_id"], row["connection_type"]) == ("c1", "c1", "http")
    assert (row["data_type"], row["record_key"], row["item_id"], row["location_id"], row["value"]) == (
        "visits", "1", "anc", "S1", "3"
    )
    assert row["last_updated"] == "2026-10-02T08:00:00.000"  # the fetch, in UTC
    built = dict(zip(DATA_COLUMN_NAMES, data_row(row)))
    assert built["last_updated"] == datetime(2026, 10, 2, 8, 0)
    assert built["payload"] == '{"id":1,"kind":"anc","n":3,"site":{"id":"S1"}}'
    assert data_values(message({"id": 2}))["data_type"] == "records"


def test_metadata_target_rows_feed_lookups():
    target = {"table": "metadata", "resource": "facilities", "fields": {"name": "title", "code": "code", "parent": "district.id"}}
    msg = message({"id": "F1", "title": "Gulu Hospital", "code": "GH", "district": {"id": "D1"}}, target, index=True)
    assert is_metadata(msg)
    row = metadata_values(msg)
    assert (row["resource"], row["id"], row["name"], row["code"], row["parent_id"]) == (
        "facilities", "F1", "Gulu Hospital", "GH", "D1"
    )
    assert row["index"] is True
    assert len(metadata_row(row)) == len(METADATA_COLUMN_NAMES)


def test_mapped_rows_preview_what_the_view_reads():
    row = mapped_row(message({"id": "7", "name": "Ada", "dob": "1990-05-01", "address": {"town": "Gulu"}}), MAPPING)
    assert row[0:2] == ["c1", "7"]
    assert row[3:] == [7, "Ada", date(1990, 5, 1), "Gulu"]
    assert mapped_row(message({"id": 8, "name": "Ben"}), MAPPING)[5:] == [None, None]
    with pytest.raises(ValueError, match="patient_id"):
        mapped_row(message({"id": "x", "name": "Bad"}), MAPPING)


def test_mapping_is_a_view_over_the_shared_tables():
    spec = ConnectionSpec.model_validate({"request": {"url": "https://x.test"}, "mapping": MAPPING.model_dump()})
    view = " ".join(mapping_view_sql("lake", "connection_data", "connection_metadata", "c1", spec).split())
    assert view.startswith("CREATE OR REPLACE VIEW `lake`.`patients` AS SELECT")
    assert "connection_id AS _connection_id, record_key AS _record_key" in view
    assert "FROM `lake`.`connection_data` FINAL WHERE connection_id = 'c1' AND data_type = 'records'" in view
    assert "ifNull(toInt64OrNull(CAST(`payload`.`id` AS Nullable(String))), 0) AS `patient_id`" in view
    assert "CAST(`payload`.`address`.`town` AS Nullable(String)) AS `town`" in view

    metadata = spec.model_copy(update={"target": spec.target.model_copy(update={"table": "metadata"})})
    view = " ".join(mapping_view_sql("lake", "connection_data", "connection_metadata", "c1", metadata).split())
    assert "id AS _record_key" in view and "`connection_metadata` FINAL" in view and "resource = 'records'" in view


def test_column_sql_by_type():
    def sql(**column):
        from smartai.connectors.http.models import ColumnMapping

        return column_sql(ColumnMapping(name="c", **column))

    assert sql(type="Nullable(Bool)").startswith("CAST(lower(")
    assert sql(type="DateTime64(3, 'UTC')").startswith("ifNull(parseDateTime64BestEffortOrNull(")
    assert "JSONExtractRaw(toJSONString(`payload`), 'items', 1, 'id')" in sql(path="items.0.id")


def test_coercion():
    assert coerce("1", "Int64") == 1
    assert coerce("yes", "Bool") is True
    assert coerce({"a": 1}, "String") == '{"a":1}'
    assert coerce("", "Nullable(Float64)") is None
    assert coerce(None, "String") == ""
    assert coerce("2026-10-02T08:00:00Z", "DateTime64(3, 'UTC')") == datetime(2026, 10, 2, 8, tzinfo=timezone.utc)
    assert coerce(str(uuid.UUID(int=1)), "UUID") == uuid.UUID(int=1)
    with pytest.raises(ValueError):
        coerce(None, "Int64")


def test_mapping_validation():
    with pytest.raises(ValidationError):
        TableMapping(table="bad name", columns=[{"name": "a"}])
    with pytest.raises(ValidationError):
        TableMapping(table="t", columns=[{"name": "a", "type": "Array(String)"}])
    with pytest.raises(ValidationError):
        TableMapping(table="t", columns=[{"name": "a"}], order_by=["a"])  # Nullable sort key
    with pytest.raises(ValidationError):
        TableMapping(table="t", columns=[{"name": "_secret"}])


# ── sinks ─────────────────────────────────────────────────────────────────────


class FakeClickHouse:
    def __init__(self) -> None:
        self.commands: list[str] = []

    def command(self, sql: str) -> None:
        self.commands.append(" ".join(sql.split()))

    def close(self) -> None:
        pass


class FakeState:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value


def test_dedup_drops_unchanged_re_reads():
    state = FakeState()
    assert is_new_version({"version": "v1"}, state) is True
    assert is_new_version({"version": "v1"}, state) is False
    assert is_new_version({"version": "v2"}, state) is True
    assert is_new_version({}, state) is True


def test_sink_creates_its_database_before_binding_a_client_to_it(monkeypatch):
    """A client bound to a missing database cannot connect (UNKNOWN_DATABASE)."""
    from smartai.connectors.pipelines import clickhouse_sink

    clients: list[tuple[Any, FakeClickHouse]] = []

    def get_client(**kwargs: Any) -> FakeClickHouse:
        client = FakeClickHouse()
        client.query = lambda sql: None
        clients.append((kwargs.get("database"), client))
        return client

    monkeypatch.setattr(clickhouse_sink, "get_client", get_client)
    sink = ClickHouseRoutedSink(route=lambda value: None, database="lake", app_settings=Settings())
    sink.setup()

    (unbound, bootstrap), (bound, _client) = clients
    assert (unbound, bound) == (None, "lake")
    assert bootstrap.commands == ["CREATE DATABASE IF NOT EXISTS `lake`"]
