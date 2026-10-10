"""HTTP connection records: the Kafka envelope, the rows of the shared tables, and
the typed view a table mapping defines.

A record lands in one of the tables every connection shares
(`smartai.connectors.tables`), as its spec's `target` says:

* `data` — a `connection_data` row: `data_type` is the target's resource,
  `record_key`/`version` come from `response.record_key`/`version_field` (or the
  content hash), the promoted fields (item, location, period, value, occurred
  at) from `target.fields`.
* `metadata` — a `connection_metadata` row: `id` is the record key, name, code
  and parent from `target.fields`. Form fields look values up in these.

The JSON record is kept whole in `payload`. `last_updated` is when the record
was fetched, so a re-read collapses onto the newest copy. A connection with a
`TableMapping` gets a view (:func:`mapping_view_sql`) reading typed columns out
of the payload — not a table of its own.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, timezone
from typing import Any, Optional

from smartai.connectors.http.models import (
    ColumnMapping,
    ConnectionSpec,
    TableMapping,
    TargetSpec,
    parse_timestamp,
    resolve_path,
)
from smartai.connectors.pipelines.clickhouse_sink import qualified_table, quote_identifier
from smartai.connectors.tables import iso, payload_path, sql_string, text

CONNECTION_TYPE = "http"


# ── envelope ──────────────────────────────────────────────────────────────────


def _canonical(record: Any) -> str:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), default=str)


def content_hash(record: Any) -> str:
    return hashlib.sha256(_canonical(record).encode()).hexdigest()


def record_identity(record: dict[str, Any], key_path: Optional[str], version_path: Optional[str]) -> tuple[str, str]:
    """`(record_key, version)`: the configured fields, or the content hash."""
    digest = content_hash(record)
    key = resolve_path(record, key_path) if key_path else None
    version = resolve_path(record, version_path) if version_path else None
    return (digest if key in (None, "") else str(key), digest if version in (None, "") else str(version))


def envelope(
    *,
    connection_id: str,
    organization: Optional[str],
    run_id: str,
    record: dict[str, Any],
    fetched_at: str,
    key_path: Optional[str] = None,
    version_path: Optional[str] = None,
    target: Optional[dict[str, Any]] = None,
    index: bool = False,
) -> dict[str, Any]:
    """The Kafka message for one pulled record. The target travels with it, so the
    pipeline never has to look the connection up."""
    key, version = record_identity(record, key_path, version_path)
    return {
        "connection_id": connection_id,
        "organization": organization,
        "run_id": run_id,
        "record_key": key,
        "version": version,
        "fetched_at": fetched_at,
        "record": record,
        "target": target,
        "index": index,
    }


def message_key(message: dict[str, Any]) -> str:
    """Kafka key: one partition order per connection and record."""
    return f"{message['connection_id']}:{message['record_key']}"


# ── rows ──────────────────────────────────────────────────────────────────────


def normalise(message: Any) -> dict[str, Any]:
    """Check an envelope; a bad one comes back with `reject_reason` set."""
    if not isinstance(message, dict):
        return {"reject_reason": "message is not an object", "message": message}
    for field in ("connection_id", "record_key", "fetched_at"):
        if not message.get(field):
            return {"reject_reason": f"missing {field}", "message": message}
    if not isinstance(message.get("record"), dict):
        return {"reject_reason": "record is not an object", "message": message}
    if parse_timestamp(message["fetched_at"]) is None:
        return {"reject_reason": "fetched_at is not a timestamp", "message": message}
    return message


def _target(message: dict[str, Any]) -> TargetSpec:
    return TargetSpec.model_validate(message.get("target") or {})


def is_metadata(message: dict[str, Any]) -> bool:
    return (message.get("target") or {}).get("table") == "metadata"


def _fetched(message: dict[str, Any]) -> str:
    """The fetch time as naive UTC, the shared tables' `last_updated`."""
    return iso(_utc(message["fetched_at"]).replace(tzinfo=None))


def _field(record: dict[str, Any], path: Optional[str]) -> str:
    return text(resolve_path(record, path)) if path else ""


def data_values(message: dict[str, Any]) -> dict[str, Any]:
    """A checked envelope as a `connection_data` row dict."""
    record, target = message["record"], _target(message)
    fields = target.fields
    occurred = resolve_path(record, fields.occurred_at) if fields.occurred_at else None
    occurred_at = parse_timestamp(occurred)
    return {
        "connection_id": message["connection_id"],
        "source_id": message["connection_id"],
        "connection_type": CONNECTION_TYPE,
        "data_type": target.resource,
        "record_key": message["record_key"],
        "version": message.get("version") or "",
        "item_id": _field(record, fields.item),
        "location_id": _field(record, fields.location),
        "period": _field(record, fields.period),
        "value": _field(record, fields.value),
        "occurred_at": iso(occurred_at.astimezone(timezone.utc)) if occurred_at else None,
        "created_at": None,
        "last_updated": _fetched(message),
        "deleted": False,
        "payload": record,
        "run_id": message.get("run_id") or "",
    }


def metadata_values(message: dict[str, Any]) -> dict[str, Any]:
    """A checked envelope as a `connection_metadata` row dict."""
    record, target = message["record"], _target(message)
    fields = target.fields
    return {
        "connection_id": message["connection_id"],
        "source_id": message["connection_id"],
        "connection_type": CONNECTION_TYPE,
        "resource": target.resource,
        "id": message["record_key"],
        "name": _field(record, fields.name),
        "code": _field(record, fields.code),
        "parent_id": _field(record, fields.parent),
        "path": "",
        "level": 0,
        "value_type": "",
        "type": "",
        "payload": record,
        "created_at": None,
        "last_updated": _fetched(message),
        "deleted": False,
        "run_id": message.get("run_id") or "",
        "index": bool(message.get("index")),
    }


def _utc(value: Any) -> datetime:
    parsed = parse_timestamp(value)
    if parsed is None:
        raise ValueError(f"not a timestamp: {value!r}")
    return parsed.astimezone(timezone.utc)


# ── table mapping: a typed view ───────────────────────────────────────────────

_DEFAULTS = {
    "Int32": "0",
    "Int64": "0",
    "UInt64": "0",
    "Float64": "0",
    "Bool": "false",
    "Date": "toDate(0)",
    "DateTime64(3, 'UTC')": "toDateTime64(0, 3, 'UTC')",
    "UUID": "toUUID('00000000-0000-0000-0000-000000000000')",
}


def column_sql(column: ColumnMapping) -> str:
    """The SQL reading one mapped column out of the payload, as its type."""
    nullable = column.type.startswith("Nullable(")
    inner = column.type[len("Nullable(") : -1] if nullable else column.type
    raw = payload_path(column.path or column.name)
    if inner in ("String", "LowCardinality(String)"):
        return raw if nullable else f"ifNull({raw}, '')"
    if inner in ("Int32", "Int64", "UInt64", "Float64"):
        expr = f"to{inner}OrNull({raw})"
    elif inner == "Bool":
        expr = f"CAST(lower({raw}) IN ('1', 'true', 'yes', 'y') AS Nullable(Bool))"
    elif inner == "Date":
        expr = f"toDate(parseDateTime64BestEffortOrNull({raw}, 3, 'UTC'))"
    elif inner == "DateTime64(3, 'UTC')":
        expr = f"parseDateTime64BestEffortOrNull({raw}, 3, 'UTC')"
    elif inner == "UUID":
        expr = f"toUUIDOrNull({raw})"
    else:  # pragma: no cover - ColumnMapping only admits the types above
        raise ValueError(f"unsupported column type {column.type}")
    return expr if nullable else f"ifNull({expr}, {_DEFAULTS[inner]})"


def mapping_view_sql(
    database: str, data_table: str, metadata_table: str, connection_id: str, spec: ConnectionSpec
) -> str:
    """`CREATE OR REPLACE VIEW <mapping.table>`: the connection's current rows, typed."""
    mapping: TableMapping = spec.mapping
    metadata = spec.target.table == "metadata"
    source = qualified_table(database, metadata_table if metadata else data_table)
    kind = "resource" if metadata else "data_type"
    key = "id" if metadata else "record_key"
    columns = ",\n            ".join(f"{column_sql(c)} AS {quote_identifier(c.name)}" for c in mapping.columns)
    return f"""
        CREATE OR REPLACE VIEW {qualified_table(database, mapping.table)} AS
        SELECT
            connection_id AS _connection_id,
            {key} AS _record_key,
            toDateTime64(last_updated, 3, 'UTC') AS _fetched_at,
            {columns}
        FROM {source} FINAL
        WHERE connection_id = {sql_string(connection_id)}
          AND {kind} = {sql_string(spec.target.resource)}
          AND deleted = 0
    """


def drop_view_sql(database: str, table: str) -> str:
    return f"DROP VIEW IF EXISTS {qualified_table(database, table)}"


# ── preview (the "test" endpoint) ─────────────────────────────────────────────


def coerce(value: Any, type_: str) -> Any:
    """A JSON value as the ClickHouse column type wants it. Raises when it cannot be.

    Mirrors what :func:`column_sql` does in ClickHouse, for the test preview.
    """
    nullable = type_.startswith("Nullable(")
    inner = type_[len("Nullable(") : -1] if nullable else type_
    is_string = inner in ("String", "LowCardinality(String)")
    if value is None or (value == "" and not is_string):
        if nullable:
            return None
        if is_string:
            return ""
        raise ValueError(f"missing value for {type_}")
    if is_string:
        return value if isinstance(value, str) else _canonical(value)
    if inner in ("Int32", "Int64", "UInt64"):
        return int(value)
    if inner == "Float64":
        return float(value)
    if inner == "Bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "y")
        return bool(value)
    if inner == "Date":
        if isinstance(value, str) and len(value) == 10:
            return date.fromisoformat(value)
        return _utc(value).date()
    if inner == "DateTime64(3, 'UTC')":
        return _utc(value)
    if inner == "UUID":
        return uuid.UUID(str(value))
    raise ValueError(f"unsupported column type {type_}")


def mapped_row(message: dict[str, Any], mapping: TableMapping) -> list[Any]:
    """The record as a row of the mapped view, `mapping.all_columns()` order."""
    record = message["record"]
    row: list[Any] = [message["connection_id"], message["record_key"], _utc(message["fetched_at"])]
    for column in mapping.columns:
        try:
            row.append(coerce(resolve_path(record, column.path or column.name), column.type))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"column {column.name}: {exc}") from exc
    return row
