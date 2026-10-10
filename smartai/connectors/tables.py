"""The ClickHouse tables every connection shares.

Three tables hold what all connections (HTTP and DHIS2) bring in, whatever the source::

    connections          one row per connection — a mirror of the Postgres
                         `connections` table (identity, type, source, usage,
                         capabilities), so data and metadata join to it.
    connection_metadata  reference objects: DHIS2 data elements, org units,
                         programs, ...; an HTTP connection's lookup lists.
                         Keyed by (connection_id, resource, id).
    connection_data      facts / records: DHIS2 data values, events and
                         enrollments; an HTTP connection's records.
                         Keyed by (connection_id, data_type, record_key).

The source record is kept whole in `payload`, a native `JSON` column (ClickHouse
>= 25.3), so nothing is lost and any path can be queried
(`payload.categoryOptionCombo`). The few fields every query filters, joins or
sorts on are promoted to typed columns (name, code, parent, period, value, ...).

Both data tables are `ReplacingMergeTree(last_updated, deleted)`: replaying a
Kafka offset or re-reading an overlapping window collapses to the newest version
of a row, and a row whose newest version says `deleted = 1` disappears under
`FINAL`. Per-type views (`dhis2_*`) and an HTTP connection's mapped table (a view
too, see :func:`mapping_view_sql`) sit on top; nothing else is stored.

Pure: no I/O, so the pipelines, the API and the migration share it.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Sequence

from smartai.connectors.pipelines.clickhouse_sink import qualified_table, quote_identifier

__all__ = (
    "CONNECTION_COLUMNS",
    "DATA_COLUMNS",
    "METADATA_COLUMNS",
    "connection_row",
    "connections_table_ddl",
    "data_row",
    "data_table_ddl",
    "json_text",
    "metadata_row",
    "metadata_table_ddl",
    "payload_path",
)

Columns = tuple[tuple[str, str], ...]

CONNECTION_COLUMNS: Columns = (
    ("id", "String"),
    ("organization", "LowCardinality(String)"),
    ("name", "String"),
    #: `http` or `dhis2`.
    ("type", "LowCardinality(String)"),
    #: `pull`, `forms` or `both`.
    ("usage", "LowCardinality(String)"),
    #: Where it reads from: the server / request URL (no query string).
    ("source", "String"),
    #: The tag in every row: a DHIS2 connection's `source_id`, an HTTP connection's id.
    ("source_id", "String"),
    ("description", "String"),
    #: What it offers: pull, forms, data, metadata, live_query, search_index.
    ("capabilities", "Array(LowCardinality(String))"),
    ("status", "LowCardinality(String)"),
    #: The connection spec, secrets excluded.
    ("spec", "JSON"),
    ("deleted", "UInt8"),
    ("updated_at", "DateTime64(3, 'UTC')"),
)

METADATA_COLUMNS: Columns = (
    ("connection_id", "LowCardinality(String)"),
    ("source_id", "LowCardinality(String)"),
    ("connection_type", "LowCardinality(String)"),
    #: DHIS2: `dataElements`, `organisationUnits`, ...; HTTP: the connection's resource name.
    ("resource", "LowCardinality(String)"),
    ("id", "String"),
    ("name", "String"),
    ("code", "String"),
    ("parent_id", "String"),
    ("path", "String"),
    ("level", "UInt8"),
    ("value_type", "LowCardinality(String)"),
    #: DHIS2: domain, period or program type.
    ("type", "LowCardinality(String)"),
    ("payload", "JSON"),
    ("created_at", "Nullable(DateTime64(3))"),
    ("last_updated", "DateTime64(3)"),
    ("deleted", "UInt8"),
    ("run_id", "String"),
    ("ingested_at", "DateTime64(3, 'UTC')"),
)

DATA_COLUMNS: Columns = (
    ("connection_id", "LowCardinality(String)"),
    ("source_id", "LowCardinality(String)"),
    ("connection_type", "LowCardinality(String)"),
    #: DHIS2: `aggregate`, `event` or `enrollment`; HTTP: `record` (or the connection's resource).
    ("data_type", "LowCardinality(String)"),
    #: Unique within (connection, data type).
    ("record_key", "String"),
    #: The source's own version (an `updated_at`, a content hash).
    ("version", "String"),
    #: What was measured — DHIS2: the data element.
    ("item_id", "String"),
    #: Where — DHIS2: the organisation unit.
    ("location_id", "String"),
    ("period", "String"),
    ("value", "String"),
    ("occurred_at", "Nullable(DateTime64(3))"),
    ("created_at", "Nullable(DateTime64(3))"),
    ("last_updated", "DateTime64(3)"),
    ("deleted", "UInt8"),
    ("payload", "JSON"),
    ("run_id", "String"),
    ("ingested_at", "DateTime64(3, 'UTC')"),
)

CONNECTION_COLUMN_NAMES = tuple(name for name, _type in CONNECTION_COLUMNS)
METADATA_COLUMN_NAMES = tuple(name for name, _type in METADATA_COLUMNS)
DATA_COLUMN_NAMES = tuple(name for name, _type in DATA_COLUMNS)


def _columns_sql(columns: Columns) -> str:
    return ",\n            ".join(f"{quote_identifier(n)} {t}" for n, t in columns)


def connections_table_ddl(database: str, table: str) -> str:
    return f"""
        CREATE TABLE IF NOT EXISTS {qualified_table(database, table)} (
            {_columns_sql(CONNECTION_COLUMNS)}
        )
        ENGINE = ReplacingMergeTree(updated_at, deleted)
        ORDER BY id
    """


def metadata_table_ddl(database: str, table: str) -> str:
    return f"""
        CREATE TABLE IF NOT EXISTS {qualified_table(database, table)} (
            {_columns_sql(METADATA_COLUMNS)},
            INDEX idx_name lower(name) TYPE ngrambf_v1(3, 4096, 2, 0) GRANULARITY 4,
            INDEX idx_code code TYPE bloom_filter GRANULARITY 4
        )
        ENGINE = ReplacingMergeTree(last_updated, deleted)
        ORDER BY (connection_id, resource, id)
    """


def data_table_ddl(database: str, table: str) -> str:
    return f"""
        CREATE TABLE IF NOT EXISTS {qualified_table(database, table)} (
            {_columns_sql(DATA_COLUMNS)},
            INDEX idx_item item_id TYPE bloom_filter GRANULARITY 4,
            INDEX idx_location location_id TYPE bloom_filter GRANULARITY 4
        )
        ENGINE = ReplacingMergeTree(last_updated, deleted)
        ORDER BY (connection_id, data_type, record_key)
    """


# ── payload paths in SQL ──────────────────────────────────────────────────────


def payload_path(path: str, column: str = "payload") -> str:
    """SQL reading a dotted path of the JSON column as `Nullable(String)`.

    Object keys are JSON subcolumns (`payload.parent.id`, read without parsing);
    a path with a list position (`items.0.id`) falls back to extracting from the
    serialised payload.
    """
    parts = [part for part in path.split(".") if part != ""]
    if not parts:
        raise ValueError("empty path")
    if any(part.lstrip("-").isdigit() for part in parts):
        args = ", ".join(
            str(int(part) + 1 if int(part) >= 0 else int(part)) if part.lstrip("-").isdigit() else _string(part)
            for part in parts
        )
        raw = f"JSONExtractRaw(toJSONString({quote_identifier(column)}), {args})"
        return f"nullIf(trim(BOTH '\"' FROM {raw}), '')"
    sub = ".".join(quote_identifier(part) for part in [column, *parts])
    return f"CAST({sub} AS Nullable(String))"


def json_text(path: str, column: str = "payload") -> str:
    """A payload path as a `String` ('' when missing)."""
    return f"ifNull({payload_path(path, column)}, '')"


def _string(value: str) -> str:
    """A SQL string literal."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


sql_string = _string


# ── values ────────────────────────────────────────────────────────────────────


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), default=str)
    return str(value)


def parse_naive(value: Any) -> Optional[datetime]:
    """A timestamp as a naive datetime (a zone suffix is dropped, not converted):
    DHIS2 times are in the server's local clock and stored as they come."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if not value or not isinstance(value, str):
        return None
    raw = value.strip().replace("Z", "")
    if len(raw) > 5 and raw[-5] in "+-" and raw[-4:].isdigit():
        raw = raw[:-5]  # "+0000" style offset, which fromisoformat may not take
    elif len(raw) > 6 and raw[-6] in "+-" and raw[-3] == ":":
        raw = raw[:-6]
    try:
        return datetime.fromisoformat(raw).replace(tzinfo=None)
    except ValueError:
        return None


def iso(value: Any) -> Optional[str]:
    parsed = parse_naive(value)
    return parsed.isoformat(timespec="milliseconds") if parsed else None


def _payload(value: Any) -> str:
    if isinstance(value, str):
        return value
    return canonical_json(value if isinstance(value, dict) else {})


_TIMESTAMPS = {"occurred_at", "created_at", "last_updated"}


def _row(value: dict[str, Any], columns: Sequence[str]) -> list[Any]:
    now = datetime.now(timezone.utc)
    row: list[Any] = []
    for name in columns:
        item = value.get(name)
        if name in _TIMESTAMPS:
            item = parse_naive(item)
            if item is None and name == "last_updated":
                # The version column cannot be null; an unversioned record is "now".
                item = now.replace(tzinfo=None)
        elif name == "payload":
            item = _payload(item)
        elif name == "ingested_at":
            item = now
        elif name == "deleted":
            item = 1 if item else 0
        elif name == "level":
            item = item if isinstance(item, int) and 0 <= item <= 255 else 0
        else:
            item = text(item)
        row.append(item)
    return row


def metadata_row(value: dict[str, Any]) -> list[Any]:
    """A normalised metadata dict as a row in `METADATA_COLUMNS` order."""
    return _row(value, METADATA_COLUMN_NAMES)


def data_row(value: dict[str, Any]) -> list[Any]:
    """A normalised data dict as a row in `DATA_COLUMNS` order."""
    return _row(value, DATA_COLUMN_NAMES)


def connection_row(value: dict[str, Any]) -> list[Any]:
    """A connection (see `smartai.server.connections.warehouse`) as a row in `CONNECTION_COLUMNS` order."""
    row: list[Any] = []
    for name in CONNECTION_COLUMN_NAMES:
        item = value.get(name)
        if name == "capabilities":
            item = [str(c) for c in item or []]
        elif name == "spec":
            item = _payload(item)
        elif name == "deleted":
            item = 1 if item else 0
        elif name == "updated_at":
            item = item if isinstance(item, datetime) else datetime.now(timezone.utc)
            item = item if item.tzinfo else item.replace(tzinfo=timezone.utc)
        else:
            item = text(item)
        row.append(item)
    return row



def in_list(values: Iterable[str]) -> str:
    """`('a', 'b')` for `IN`; `('')` when empty, which matches nothing useful."""
    items = [_string(v) for v in values]
    return f"({', '.join(items) or chr(39) * 2})"
