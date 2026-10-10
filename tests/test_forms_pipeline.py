"""Form events on their way to ClickHouse: the table and the row built from a Kafka message."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest

from smartai.connectors.forms.schema import EVENT_COLUMN_NAMES, event_row, events_table_ddl
from smartai.server.forms.events import event_message
from smartai.server.forms.models import FormEvent


def test_the_table_collapses_redelivered_events():
    ddl = events_table_ddl("lakehouse", "form_events")
    assert "CREATE TABLE IF NOT EXISTS `lakehouse`.`form_events`" in ddl
    assert "ReplacingMergeTree(ingested_at)" in ddl
    assert "ORDER BY (form_key, instance_id, occurred_at, event_id)" in ddl


def test_an_event_row_survives_the_trip_through_kafka_json():
    event = FormEvent(
        instance_id=uuid.uuid4(), form_key="patient-registration", form_version=3, event_type="transitioned",
        action="approve", from_state="review", to_state="approved", actor="sup", comment=None,
        payload={"data": {"firstName": "Ada", "age": 36}},
        occurred_at=datetime(2026, 9, 30, 12, 0, 1, 500000, tzinfo=timezone.utc),
    )
    wire = json.loads(json.dumps(event_message(event).model_dump(mode="json")))
    row = dict(zip(EVENT_COLUMN_NAMES, event_row(wire)))

    assert (row["event_id"], row["instance_id"]) == (event.id, event.instance_id)
    assert (row["event_type"], row["form_key"], row["form_version"]) == ("transitioned", "patient-registration", 3)
    assert (row["action"], row["from_state"], row["to_state"], row["actor"]) == ("approve", "review", "approved", "sup")
    assert row["comment"] == ""  # the column is not nullable
    assert json.loads(row["data"]) == {"firstName": "Ada", "age": 36}
    assert row["occurred_at"] == event.occurred_at
    assert row["ingested_at"].tzinfo is timezone.utc
    assert row["parent_id"] is None


def test_a_sub_form_event_keeps_its_parent():
    parent = uuid.uuid4()
    event = FormEvent(
        instance_id=uuid.uuid4(), form_key="lab-result", form_version=1, event_type="created", actor="ada",
        payload={"data": {}, "parentId": str(parent)}, occurred_at=datetime(2026, 10, 4, tzinfo=timezone.utc),
    )
    wire = json.loads(json.dumps(event_message(event).model_dump(mode="json")))
    assert dict(zip(EVENT_COLUMN_NAMES, event_row(wire)))["parent_id"] == parent


def test_a_naive_timestamp_is_read_as_utc_and_a_broken_message_raises():
    base = {"event_id": str(uuid.uuid4()), "instance_id": str(uuid.uuid4()), "occurred_at": "2026-09-30T12:00:00"}
    row = dict(zip(EVENT_COLUMN_NAMES, event_row(base)))
    assert row["occurred_at"] == datetime(2026, 9, 30, 12, tzinfo=timezone.utc)
    assert (row["form_version"], row["data"]) == (0, "{}")
    with pytest.raises(ValueError):
        event_row({**base, "event_id": "not-a-uuid"})
