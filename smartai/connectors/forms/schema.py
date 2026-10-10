"""The ClickHouse `form_events` table: one row per form event.

Fed from the `forms.events` topic (see `smartai.server.forms.events`). The
instance data travels as a JSON string, so one table serves every form;
query it with ClickHouse's JSON functions, e.g.
``JSONExtractString(data, 'firstName')``.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from smartai.connectors.pipelines.clickhouse_sink import qualified_table, quote_identifier

EVENT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("event_id", "UUID"),
    ("event_type", "LowCardinality(String)"),
    ("form_key", "LowCardinality(String)"),
    ("form_version", "UInt32"),
    ("instance_id", "UUID"),
    ("action", "LowCardinality(String)"),
    ("from_state", "LowCardinality(String)"),
    ("to_state", "LowCardinality(String)"),
    ("actor", "String"),
    ("comment", "String"),
    ("data", "String"),
    ("occurred_at", "DateTime64(3, 'UTC')"),
    ("ingested_at", "DateTime64(3, 'UTC')"),
    #: Sub-form records: the instance they belong to (e.g. the patient profile).
    ("parent_id", "Nullable(UUID)"),
)
EVENT_COLUMN_NAMES: tuple[str, ...] = tuple(name for name, _type in EVENT_COLUMNS)


def events_table_ddl(database: str, table: str) -> str:
    """`CREATE TABLE IF NOT EXISTS` for the form events table.

    The relay delivers at-least-once; ReplacingMergeTree keyed on the event id
    collapses an event that was sent twice.
    """
    columns = ",\n            ".join(f"{quote_identifier(n)} {t}" for n, t in EVENT_COLUMNS)
    return f"""
        CREATE TABLE IF NOT EXISTS {qualified_table(database, table)} (
            {columns}
        )
        ENGINE = ReplacingMergeTree(ingested_at)
        ORDER BY (form_key, instance_id, occurred_at, event_id)
    """


def _timestamp(value: Any) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def event_row(value: dict[str, Any]) -> list[Any]:
    """A `FormEventMessage` (as JSON) as a ClickHouse row in `EVENT_COLUMNS` order.

    Raises on a message without its ids or timestamp; the sink drops such a record.
    """
    row: list[Any] = []
    for name in EVENT_COLUMN_NAMES:
        item = value.get(name)
        if name in ("event_id", "instance_id"):
            item = uuid.UUID(str(item))
        elif name == "parent_id":
            item = uuid.UUID(str(item)) if item else None
        elif name == "form_version":
            item = int(item or 0)
        elif name == "data":
            item = item if isinstance(item, str) else json.dumps(item or {}, separators=(",", ":"))
        elif name == "occurred_at":
            item = _timestamp(item)
        elif name == "ingested_at":
            item = datetime.now(timezone.utc)
        else:
            item = "" if item is None else str(item)
        row.append(item)
    return row
