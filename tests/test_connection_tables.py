"""The shared connection tables: payload paths, rows, the migration of the legacy
per-type tables, the Typesense documents, and form values checked against a
connection — no ClickHouse, Typesense or network."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

import pytest

from smartai.connectors import search_index
from smartai.connectors.migrate import (
    KnownConnection,
    dhis2_data_record,
    migrate_dhis2_data_row,
    migrate_dhis2_metadata_row,
    migrate_http_record_row,
    migrate_legacy_metadata_row,
    migrate_legacy_value_row,
)
from smartai.connectors.tables import (
    CONNECTION_COLUMN_NAMES,
    connection_row,
    connections_table_ddl,
    data_table_ddl,
    json_text,
    metadata_table_ddl,
    parse_naive,
    payload_path,
)
from smartai.server.forms.schemas import FormDefinitionSpec, UserContext
from smartai.server.forms.service import FormService
from smartai.server.forms.utils import lookups

DHIS2 = KnownConnection(id="c-dhis2", type="dhis2", source_id="ug")


# ── tables ────────────────────────────────────────────────────────────────────


def test_shared_table_ddl():
    data = " ".join(data_table_ddl("lake", "connection_data").split())
    assert "ENGINE = ReplacingMergeTree(last_updated, deleted) ORDER BY (connection_id, data_type, record_key)" in data
    assert "`payload` JSON" in data
    metadata = " ".join(metadata_table_ddl("lake", "connection_metadata").split())
    assert "ORDER BY (connection_id, resource, id)" in metadata and "ngrambf_v1" in metadata
    assert "ReplacingMergeTree(updated_at, deleted) ORDER BY id" in " ".join(
        connections_table_ddl("lake", "connections").split()
    )


def test_payload_paths():
    assert payload_path("parent.id") == "CAST(`payload`.`parent`.`id` AS Nullable(String))"
    assert json_text("code") == "ifNull(CAST(`payload`.`code` AS Nullable(String)), '')"
    assert payload_path("items.-1.id").startswith("nullIf(trim(BOTH '\"' FROM JSONExtractRaw(toJSONString(`payload`), 'items', -1, 'id')")
    with pytest.raises(ValueError):
        payload_path("")


def test_timestamps_keep_their_wall_clock():
    assert parse_naive("2026-09-01T08:00:00.000+0000") == datetime(2026, 9, 1, 8)
    assert parse_naive("2026-09-01T08:00:00+02:00") == datetime(2026, 9, 1, 8)
    assert parse_naive("nope") is None


def test_connection_row():
    row = dict(
        zip(
            CONNECTION_COLUMN_NAMES,
            connection_row({"id": "c1", "type": "http", "capabilities": ["pull", "data"], "spec": {"a": 1}}),
        )
    )
    assert row["capabilities"] == ["pull", "data"] and row["spec"] == '{"a":1}'
    assert row["deleted"] == 0 and row["organization"] == "" and row["updated_at"].tzinfo is not None


# ── migration of the legacy tables ────────────────────────────────────────────


def test_legacy_aggregate_row_is_rebuilt_and_renormalised():
    old = {
        "source_id": "ug", "data_type": "aggregate", "data_element_id": "de1", "period": "202609",
        "organisation_unit_id": "ou1", "category_option_combo_id": "coc1", "attribute_option_combo_id": "aoc1",
        "value": "5", "payload": '{"comment":"late"}', "stored_by": "admin",
        "created_at": datetime(2026, 9, 1), "last_updated": datetime(2026, 9, 29, 10), "deleted": False,
        "ingestion_run_id": "r1",
    }
    (row,) = migrate_dhis2_data_row(old, DHIS2)
    assert (row["connection_id"], row["record_key"], row["value"]) == ("c-dhis2", "de1:202609:ou1:coc1:aoc1", "5")
    assert row["payload"]["comment"] == "late" and row["payload"]["categoryOptionCombo"] == "coc1"
    assert row["last_updated"] == "2026-09-29T10:00:00.000"


def test_legacy_event_and_enrollment_rows():
    event = {
        "source_id": "ug", "data_type": "event", "data_element_id": "de1", "value": "12", "stored_by": "nurse",
        "event_id": "ev1", "organisation_unit_id": "ou1", "program_id": "p1", "program_stage_id": "ps1",
        "occurred_at": datetime(2026, 9, 28), "last_updated": datetime(2026, 9, 29), "payload": '{"status":"ACTIVE"}',
        "deleted": False,
    }
    kind, record = dhis2_data_record(event)
    assert kind == "event" and record["dataValues"] == [{"dataElement": "de1", "value": "12", "storedBy": "nurse"}]
    (row,) = migrate_dhis2_data_row(event, DHIS2)
    assert row["record_key"] == "ev1:de1" and row["payload"]["status"] == "ACTIVE"

    enrollment = {
        "source_id": "ug", "data_type": "enrollment", "enrollment_id": "en1", "organisation_unit_id": "ou1",
        "value": "ACTIVE", "occurred_at": datetime(2026, 9, 1), "payload": "{}", "deleted": True,
    }
    (row,) = migrate_dhis2_data_row(enrollment, DHIS2)
    assert row["record_key"] == "en1" and row["value"] == "ACTIVE" and row["deleted"] is True


def test_legacy_metadata_and_sync_data_rows():
    meta = {"source_id": "ug", "resource": "organisationUnits", "id": "ou1", "payload": '{"id":"ou1","name":"Gulu","level":3}'}
    row = migrate_dhis2_metadata_row(meta, DHIS2)
    assert (row["connection_id"], row["name"], row["level"]) == ("c-dhis2", "Gulu", 3)

    value = {"data_element_id": "de1", "org_unit_id": "ou1", "period": "2024Q1", "value": 7,
             "category_option_combo": "coc", "attribute_option_combo": "", "last_updated": datetime(2024, 4, 1)}
    (row,) = migrate_legacy_value_row(value, DHIS2)
    assert (row["source_id"], row["value"], row["period"]) == ("ug", "7", "2024Q1")

    legacy_meta = {"id": "de1", "entity_type": "dataElements", "data": {"name": "ANC 1st visit", "code": "ANC1"}}
    row = migrate_legacy_metadata_row(legacy_meta, DHIS2)
    assert (row["resource"], row["id"], row["name"], row["code"]) == ("dataElements", "de1", "ANC 1st visit", "ANC1")


def test_http_records_follow_the_connections_target():
    spec = {
        "request": {"url": "https://api.test/facilities"},
        "target": {"table": "metadata", "resource": "facilities", "fields": {"name": "title"}},
    }
    connection = KnownConnection(id="c-http", type="http", source_id="c-http", spec=spec)
    old = {"connection_id": "c-http", "record_key": "F1", "version": "v", "run_id": "r",
           "fetched_at": datetime(2026, 10, 2, 8), "payload": json.dumps({"uid": "F1", "title": "Gulu Hospital"})}
    row = migrate_http_record_row(old, connection)
    assert (row["resource"], row["id"], row["name"]) == ("facilities", "F1", "Gulu Hospital")
    data = migrate_http_record_row(old, KnownConnection(id="c-http", type="http", source_id="c-http",
                                                         spec={"request": {"url": "https://api.test"}}))
    assert (data["data_type"], data["record_key"]) == ("records", "F1")


# ── Typesense documents ───────────────────────────────────────────────────────


class FakeDocuments:
    def __init__(self) -> None:
        self.imported: list[dict[str, Any]] = []
        self.deleted: list[str] = []

    def import_(self, docs, params):
        self.imported.extend(docs)
        return [{"success": True} for _ in docs]

    def __getitem__(self, doc_id):
        documents = self

        class Doc:
            def delete(self):
                documents.deleted.append(doc_id)

        return Doc()


class FakeTypesense:
    def __init__(self) -> None:
        self.documents = FakeDocuments()
        self.collections = {"connection_metadata": self}


def test_index_rows_upserts_and_deletes():
    client = FakeTypesense()
    rows = [
        {"connection_id": "c1", "resource": "organisationUnits", "id": "ou1", "name": "Gulu", "level": 3},
        {"connection_id": "c1", "resource": "organisationUnits", "id": "ou2", "deleted": True},
    ]
    assert search_index.index_rows(client, "connection_metadata", rows) == 1
    (doc,) = client.documents.imported
    assert doc == {
        "id": "c1:organisationUnits:ou1", "connection_id": "c1", "resource": "organisationUnits",
        "record_id": "ou1", "name": "Gulu", "code": "", "parent_id": "", "path": "", "level": 3,
    }
    assert client.documents.deleted == ["c1:organisationUnits:ou2"]


# ── form values checked against a connection ──────────────────────────────────


def lookup_form() -> FormDefinitionSpec:
    source = {"type": "connection", "connection": "c1", "resource": "facilities", "mode": "cache"}
    return FormDefinitionSpec.model_validate(
        {
            "id": "referral",
            "schema": {
                "type": "object",
                "properties": {
                    "facility": {"type": "string"},
                    "nationalId": {"type": "string"},
                    "note": {"type": "string"},
                    "visits": {"type": "array", "items": {"type": "object", "properties": {"site": {"type": "string"}}}},
                },
            },
            "ui": {
                "fields": [
                    {"name": "facility", "component": "search", "dataSource": source},
                    {
                        "name": "nationalId",
                        "lookup": {**source, "resource": "people", "mode": "live", "message": "Unknown national id."},
                    },
                    {"name": "note"},
                    {"name": "visits", "component": "table", "columns": [{"name": "site", "dataSource": source}]},
                ]
            },
            "permissions": {},
        }
    )


class FakeLookups:
    def __init__(self, known: set[str], down: bool = False) -> None:
        self.known = known
        self.down = down
        self.calls: list[tuple[str, str, str, list[str]]] = []

    async def existing(self, connection_id, resource, mode, values, user) -> set[str]:
        self.calls.append((connection_id, resource, mode, values))
        if self.down:
            raise RuntimeError("source down")
        return {v for v in values if v in self.known}


def test_connection_backed_values_are_found():
    data = {"facility": "F1", "nationalId": "CM1", "note": "x", "visits": [{"site": "F2"}, {"site": ""}]}
    assert lookups(lookup_form(), data) and [path for path, _s, _v in lookups(lookup_form(), data)] == [
        "facility", "nationalId", "visits.0.site"
    ]


def check(known: set[str], data: dict[str, Any], *, strict: bool = True, down: bool = False):
    fake = FakeLookups(known, down)
    service = FormService(None, lookups=fake)  # type: ignore[arg-type]
    user = UserContext(id="u1", organization="moh")
    return asyncio.run(service._resolve_lookups(lookup_form(), data, user=user, strict=strict)), fake


def test_unknown_values_are_rejected_with_the_sources_message():
    errors, fake = check({"F1", "CM1"}, {"facility": "F1", "nationalId": "CM1", "visits": [{"site": "F9"}]})
    assert errors == {"visits.0.site": ["This value was not found."]}
    # One question per connection resource and mode.
    assert sorted(fake.calls) == [("c1", "facilities", "cache", ["F1", "F9"]), ("c1", "people", "live", ["CM1"])]
    errors, _ = check(set(), {"nationalId": "X"})
    assert errors == {"nationalId": ["Unknown national id."]}


def test_an_unreachable_source_only_blocks_a_submission():
    errors, _ = check(set(), {"facility": "F1"}, down=True)
    assert "could not be checked" in errors["facility"][0]
    errors, _ = check(set(), {"facility": "F1"}, strict=False, down=True)
    assert errors == {}
