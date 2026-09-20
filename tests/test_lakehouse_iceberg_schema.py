"""Tests for the Iceberg side of the capture table.

`CAPTURE_SCHEMA` is the contract both sinks write through, so what matters here
is that a record coerces onto it — including a record written before a column
existed — and that a table created by an earlier release is brought up to it
rather than failing every append.
"""

from __future__ import annotations

from typing import Any, Optional

import pyarrow as pa
import pytest
from pyiceberg.schema import Schema
from pyiceberg.types import BooleanType, NestedField, StringType

from smartai.connectors.pipelines.lakehouse_sink import align_table_schema
from smartai.server.lakehouse.schema import (
    CAPTURE_SCHEMA,
    CAPTURE_TABLE_SPEC,
    CaptureMetadata,
    ImageCaptureRecord,
)


def capture_event(capture_id: str = "c1", **overrides: Any) -> dict[str, Any]:
    event = dict(
        capture_id=capture_id, device_id="dev-1", asset_type="pole", asset_id="a1",
        lat=0.31, lon=32.58, altitude_m=None, gps_accuracy_m=4.2,
        captured_at="2026-09-18T09:00:00Z", ingested_at="2026-09-18T09:01:00+00:00",
        app_version="1.4.0", notes="cracked insulator", image_uri="s3://lake/a.jpg",
        image_key="a.jpg", image_bytes=10, image_sha256="ab", content_type="image/jpeg",
    )
    event.update(overrides)
    return event


# ── the columns themselves ────────────────────────────────────────────────────


@pytest.mark.parametrize("column", ["tag", "deleted"])
def test_the_column_exists_and_is_optional(column):
    """Iceberg only allows optional columns to be added to a live table."""
    field = CAPTURE_SCHEMA.find_field(column)
    assert field.required is False


def test_a_record_carries_its_tag_and_tombstone_onto_the_table():
    arrow = CAPTURE_TABLE_SPEC.to_arrow(
        [capture_event("c1", tag="leaning", deleted=True), capture_event("c2", tag=None)]
    )
    assert arrow.column("tag").to_pylist() == ["leaning", None]
    assert arrow.column("deleted").to_pylist() == [True, False]


def test_a_row_from_before_the_columns_existed_still_coerces():
    """Old Kafka payloads and old Iceberg rows have neither key."""
    row = CAPTURE_TABLE_SPEC.coerce(capture_event())
    assert row["tag"] is None
    # Null meant "not deleted" back when there was no column to say otherwise.
    assert row["deleted"] is False
    assert CAPTURE_TABLE_SPEC.to_arrow([capture_event()]).num_rows == 1


def test_the_arrow_schema_matches_the_iceberg_schema():
    arrow_schema = CAPTURE_TABLE_SPEC.arrow_schema
    assert arrow_schema.names == [f.name for f in CAPTURE_SCHEMA.fields]
    assert arrow_schema.field("deleted").type == pa.bool_()
    assert arrow_schema.field("deleted").nullable and arrow_schema.field("tag").nullable


def test_the_published_record_round_trips_through_the_table_spec():
    meta = CaptureMetadata.model_validate(
        {
            "deviceId": "dev-1", "pid": "a1", "latitude": 0.31, "longitude": 32.58,
            "timestamp": 1789927739503, "tag": "damaged", "deleted": True,
        }
    )
    record = ImageCaptureRecord.from_metadata(capture_id="c1", meta=meta)
    arrow = CAPTURE_TABLE_SPEC.to_arrow([record.model_dump(mode="json")])

    assert arrow.column("tag").to_pylist() == ["damaged"]
    assert arrow.column("deleted").to_pylist() == [True]


# ── schema evolution ──────────────────────────────────────────────────────────


class FakeUpdate:
    def __init__(self, table: "FakeTable") -> None:
        self._table = table
        self.unioned: Optional[Schema] = None

    def union_by_name(self, schema: Schema) -> None:
        self.unioned = schema

    def __enter__(self) -> "FakeUpdate":
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.unioned is not None:
            self._table._schema = self.unioned
            self._table.commits += 1


class FakeTable:
    def __init__(self, schema: Schema) -> None:
        self._schema = schema
        self.commits = 0

    def name(self) -> tuple[str, str]:
        return ("bronze", "image_captures")

    def schema(self) -> Schema:
        return self._schema

    def update_schema(self) -> FakeUpdate:
        return FakeUpdate(self)


def older_schema() -> Schema:
    """The capture table as an earlier release created it."""
    return Schema(*[f for f in CAPTURE_SCHEMA.fields if f.name not in ("tag", "deleted")])


def test_an_older_table_gains_the_columns_it_is_missing():
    table = FakeTable(older_schema())
    align_table_schema(table, CAPTURE_SCHEMA)

    assert table.commits == 1
    assert {f.name for f in table.schema().fields} == {f.name for f in CAPTURE_SCHEMA.fields}


def test_an_up_to_date_table_is_left_alone():
    table = FakeTable(CAPTURE_SCHEMA)
    align_table_schema(table, CAPTURE_SCHEMA)
    assert table.commits == 0


def test_columns_the_table_has_and_the_spec_does_not_are_kept():
    """Evolution only ever adds — a column another writer added stays put."""
    extra = Schema(
        *CAPTURE_SCHEMA.fields,
        NestedField(98, "reviewed_by", StringType(), required=False),
        NestedField(99, "reviewed", BooleanType(), required=False),
    )
    table = FakeTable(extra)
    align_table_schema(table, CAPTURE_SCHEMA)
    assert table.commits == 0
    assert table.schema().find_field("reviewed_by") is not None
