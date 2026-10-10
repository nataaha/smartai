"""DHIS2 records: Kafka envelopes, normalisers and the Superset views.

DHIS2 rows land in the tables every connection shares (`smartai.connectors.tables`):

* ``connection_data`` — aggregate data values, tracker event data values and
  enrollments; ``data_type`` says which. ``item_id`` is the data element,
  ``location_id`` the organisation unit; everything else (category option
  combos, event, program, stage, ...) is in the ``payload`` JSON, the record as
  DHIS2 sent it.
* ``connection_metadata`` — data elements, category option combos, organisation
  units, data sets, programs, ... one row per object, keyed by
  ``(connection_id, resource, id)``.

:func:`view_statements` defines the ``dhis2_*`` views over them that Superset
queries. DHIS2 timestamps carry no zone (they are in the server's local time);
they are stored as they come.
"""

from __future__ import annotations

from typing import Any, Optional

from smartai.connectors.pipelines.clickhouse_sink import qualified_table, quote_identifier
from smartai.connectors.tables import iso, json_text, parse_naive, text

__all__ = (
    "CONNECTION_TYPE",
    "METADATA_FIELDS",
    "envelope",
    "metadata_fields",
    "normalise_data",
    "normalise_metadata",
    "record_key",
    "view_statements",
)

CONNECTION_TYPE = "dhis2"

# ── Kafka envelope ────────────────────────────────────────────────────────────

KIND_AGGREGATE = "aggregate"
KIND_EVENT = "event"
KIND_ENROLLMENT = "enrollment"
KIND_METADATA = "metadata"


def envelope(
    source_id: str,
    kind: str,
    record: dict[str, Any],
    run_id: str,
    resource: Optional[str] = None,
    *,
    connection_id: str = "",
    index: bool = False,
) -> dict[str, Any]:
    """Wrap a raw DHIS2 record with where and when it was fetched.

    `index`: also put the (metadata) record in the Typesense search index.
    """
    return {
        "connection_id": connection_id,
        "source_id": source_id,
        "kind": kind,
        "resource": resource,
        "run_id": run_id,
        "index": index,
        "record": record,
    }


def record_key(message: dict[str, Any]) -> str:
    """Kafka key: the record's natural id, so versions of it stay ordered."""
    record, source_id, kind = message["record"], message["source_id"], message["kind"]
    if kind == KIND_AGGREGATE:
        parts = (
            record.get("dataElement"),
            record.get("period"),
            record.get("orgUnit"),
            record.get("categoryOptionCombo"),
            record.get("attributeOptionCombo"),
        )
        return ":".join([source_id, *(str(p or "") for p in parts)])
    if kind == KIND_EVENT:
        return f"{source_id}:event:{record.get('event')}"
    if kind == KIND_ENROLLMENT:
        return f"{source_id}:enrollment:{record.get('enrollment')}"
    return f"{source_id}:{message.get('resource')}:{record.get('id')}"


# ── metadata field selections ─────────────────────────────────────────────────

_BASE_FIELDS = "id,name,shortName,code,displayName,created,lastUpdated"

#: `fields=` requested per metadata resource.
METADATA_FIELDS: dict[str, str] = {
    "dataElements": f"{_BASE_FIELDS},valueType,aggregationType,domainType,categoryCombo[id]",
    "categoryOptionCombos": f"{_BASE_FIELDS},categoryCombo[id],categoryOptions[id,name]",
    "organisationUnits": f"{_BASE_FIELDS},level,path,parent[id],openingDate,closedDate",
    "dataSets": f"{_BASE_FIELDS},periodType,categoryCombo[id],dataSetElements[dataElement[id]]",
    "programs": f"{_BASE_FIELDS},programType,trackedEntityType[id]",
    "programStages": f"{_BASE_FIELDS},program[id],repeatable,sortOrder",
    "trackedEntityAttributes": f"{_BASE_FIELDS},valueType,aggregationType",
}


def metadata_fields(resource: str) -> str:
    return METADATA_FIELDS.get(resource, _BASE_FIELDS)


# ── views (Superset) ─────────────────────────────────────────────────────────


def _metadata_views() -> dict[str, tuple[str, str]]:
    """view suffix -> (metadata resource, select list over the metadata table)."""
    short_name = f"{json_text('shortName')} AS short_name"
    return {
        "data_elements": (
            "dataElements",
            f"connection_id, source_id, id AS data_element_id, name, {short_name}, code, value_type, "
            f"{json_text('aggregationType')} AS aggregation_type, type AS domain_type, last_updated",
        ),
        "category_option_combos": (
            "categoryOptionCombos",
            "connection_id, source_id, id AS category_option_combo_id, name, code, last_updated",
        ),
        "org_units": (
            "organisationUnits",
            f"connection_id, source_id, id AS organisation_unit_id, name, {short_name}, code, parent_id, "
            "level, path, last_updated",
        ),
        "data_sets": (
            "dataSets",
            f"connection_id, source_id, id AS data_set_id, name, {short_name}, code, type AS period_type, "
            "last_updated",
        ),
        "programs": (
            "programs",
            f"connection_id, source_id, id AS program_id, name, {short_name}, code, type AS program_type, "
            "last_updated",
        ),
        "program_stages": (
            "programStages",
            "connection_id, source_id, id AS program_stage_id, name, code, parent_id AS program_id, last_updated",
        ),
        "tracked_entity_attributes": (
            "trackedEntityAttributes",
            f"connection_id, source_id, id AS tracked_entity_attribute_id, name, {short_name}, code, value_type, "
            "last_updated",
        ),
    }


#: The fact columns of `dhis2_data_enriched`, read from the shared data table.
_FACT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("connection_id", "connection_id"),
    ("source_id", "source_id"),
    ("data_type", "data_type"),
    ("record_key", "record_key"),
    ("data_element_id", "item_id"),
    ("period", "period"),
    ("organisation_unit_id", "location_id"),
    ("category_option_combo_id", json_text("categoryOptionCombo")),
    ("attribute_option_combo_id", json_text("attributeOptionCombo")),
    ("value", "value"),
    ("event_id", json_text("event")),
    ("enrollment_id", json_text("enrollment")),
    ("tracked_entity_id", json_text("trackedEntity")),
    ("program_id", json_text("program")),
    ("program_stage_id", json_text("programStage")),
    ("stored_by", f"if({json_text('dataValue.storedBy')} != '', {json_text('dataValue.storedBy')}, {json_text('storedBy')})"),
    ("occurred_at", "occurred_at"),
    ("created_at", "created_at"),
    ("last_updated", "last_updated"),
)

VIEW_NAMES: tuple[str, ...] = (
    *(f"dhis2_{suffix}" for suffix in _metadata_views()),
    "dhis2_data_set_elements",
    "dhis2_data_enriched",
)


def view_statements(database: str, data_table: str, metadata_table: str) -> tuple[str, ...]:
    """Views over the shared tables, for Superset.

    One view per metadata resource (``dhis2_data_elements``, ``dhis2_org_units``, ...),
    ``dhis2_data_set_elements`` (which data elements a data set collects), and
    ``dhis2_data_enriched`` — the current, non-deleted facts with names attached.
    """
    data = qualified_table(database, data_table)
    metadata = qualified_table(database, metadata_table)
    dhis2 = f"connection_type = '{CONNECTION_TYPE}'"

    def view(suffix: str) -> str:
        return qualified_table(database, f"dhis2_{suffix}")

    def names(resource: str, extra: str = "") -> str:
        return (
            f"(SELECT connection_id, id, name{extra} FROM {metadata} FINAL "
            f"WHERE {dhis2} AND resource = '{resource}')"
        )

    statements = [
        f"CREATE OR REPLACE VIEW {view(suffix)} AS "
        f"SELECT {select} FROM {metadata} FINAL WHERE {dhis2} AND resource = '{resource}' AND deleted = 0"
        for suffix, (resource, select) in _metadata_views().items()
    ]
    statements.append(
        f"CREATE OR REPLACE VIEW {view('data_set_elements')} AS "
        f"SELECT connection_id, source_id, id AS data_set_id, "
        f"JSONExtractString(arrayJoin(JSONExtractArrayRaw(toJSONString(payload), 'dataSetElements')), "
        f"'dataElement', 'id') AS data_element_id "
        f"FROM {metadata} FINAL WHERE {dhis2} AND resource = 'dataSets' AND deleted = 0"
    )

    facts = ",\n                ".join(f"{expr} AS {quote_identifier(name)}" for name, expr in _FACT_COLUMNS)
    statements.append(
        f"""
        CREATE OR REPLACE VIEW {view('data_enriched')} AS
        SELECT
            d.*,
            toFloat64OrNull(d.value) AS value_numeric,
            de.name AS data_element_name,
            ou.name AS organisation_unit_name,
            ou.level AS organisation_unit_level,
            ou.path AS organisation_unit_path,
            ou.parent_id AS organisation_unit_parent_id,
            coc.name AS category_option_combo_name,
            aoc.name AS attribute_option_combo_name,
            p.name AS program_name,
            ps.name AS program_stage_name
        FROM (
            SELECT
                {facts}
            FROM {data} FINAL
            WHERE {dhis2} AND deleted = 0
        ) AS d
        LEFT JOIN {names('dataElements')} AS de
            ON de.connection_id = d.connection_id AND de.id = d.data_element_id
        LEFT JOIN {names('organisationUnits', ', level, path, parent_id')} AS ou
            ON ou.connection_id = d.connection_id AND ou.id = d.organisation_unit_id
        LEFT JOIN {names('categoryOptionCombos')} AS coc
            ON coc.connection_id = d.connection_id AND coc.id = d.category_option_combo_id
        LEFT JOIN {names('categoryOptionCombos')} AS aoc
            ON aoc.connection_id = d.connection_id AND aoc.id = d.attribute_option_combo_id
        LEFT JOIN {names('programs')} AS p
            ON p.connection_id = d.connection_id AND p.id = d.program_id
        LEFT JOIN {names('programStages')} AS ps
            ON ps.connection_id = d.connection_id AND ps.id = d.program_stage_id
        """
    )
    return tuple(statements)


# ── normalisers (raw envelope -> row dicts of the shared tables) ──────────────


def _ref(value: Any) -> str:
    """Id out of a DHIS2 reference (`{"id": ...}`) or a bare id."""
    if isinstance(value, dict):
        return text(value.get("id"))
    return text(value)


def _data_row(message: dict[str, Any], data_type: str, record_key_: str, **fields: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "connection_id": message.get("connection_id") or "",
        "source_id": message.get("source_id") or "",
        "connection_type": CONNECTION_TYPE,
        "data_type": data_type,
        "record_key": record_key_,
        "version": "",
        "item_id": "",
        "location_id": "",
        "period": "",
        "value": "",
        "occurred_at": None,
        "created_at": None,
        "last_updated": None,
        "deleted": False,
        "payload": {},
        "run_id": message.get("run_id") or "",
    }
    row.update(fields)
    row["version"] = row["last_updated"] or ""
    return row


def _rejected(message: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "reject_reason": reason,
        "connection_id": message.get("connection_id"),
        "source_id": message.get("source_id"),
        "kind": message.get("kind"),
        "run_id": message.get("run_id"),
        "record": message.get("record"),
    }


def _aggregate_rows(message: dict[str, Any], record: dict[str, Any]) -> list[dict[str, Any]]:
    missing = [f for f in ("dataElement", "period", "orgUnit") if not record.get(f)]
    if missing:
        return [_rejected(message, f"missing {', '.join(missing)}")]
    deleted = bool(record.get("deleted"))
    if record.get("value") is None and not deleted:
        return [_rejected(message, "missing value")]
    key = ":".join(
        text(record.get(f))
        for f in ("dataElement", "period", "orgUnit", "categoryOptionCombo", "attributeOptionCombo")
    )
    return [
        _data_row(
            message,
            KIND_AGGREGATE,
            key,
            item_id=record["dataElement"],
            location_id=record["orgUnit"],
            period=text(record["period"]),
            value=text(record.get("value")),
            payload=record,
            created_at=iso(record.get("created")),
            last_updated=iso(record.get("lastUpdated")),
            deleted=deleted,
        )
    ]


def _event_rows(message: dict[str, Any], record: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per event data value; an event without values still gets one row.

    Each row's payload is the event without its `dataValues`, plus its own `dataValue`.
    """
    missing = [f for f in ("event", "orgUnit") if not record.get(f)]
    if missing:
        return [_rejected(message, f"missing {', '.join(missing)}")]
    occurred = parse_naive(record.get("occurredAt"))
    event = {k: v for k, v in record.items() if k != "dataValues"}
    common = dict(
        location_id=record["orgUnit"],
        period=occurred.strftime("%Y%m%d") if occurred else "",
        occurred_at=iso(occurred),
        created_at=iso(record.get("createdAt")),
        # The event's own timestamp, so deleting or editing it re-versions every row.
        last_updated=iso(record.get("updatedAt")),
        deleted=bool(record.get("deleted")),
    )
    values = [v for v in record.get("dataValues") or [] if v.get("dataElement")]
    if not values:
        return [_data_row(message, KIND_EVENT, record["event"], payload=event, **common)]
    return [
        _data_row(
            message,
            KIND_EVENT,
            f"{record['event']}:{value['dataElement']}",
            item_id=value["dataElement"],
            value=text(value.get("value")),
            payload={**event, "dataValue": value},
            **common,
        )
        for value in values
    ]


def _enrollment_rows(message: dict[str, Any], record: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per enrollment; `value` is its status, its attributes are in the payload."""
    missing = [f for f in ("enrollment", "orgUnit") if not record.get(f)]
    if missing:
        return [_rejected(message, f"missing {', '.join(missing)}")]
    enrolled = parse_naive(record.get("enrolledAt"))
    return [
        _data_row(
            message,
            KIND_ENROLLMENT,
            record["enrollment"],
            location_id=record["orgUnit"],
            period=enrolled.strftime("%Y%m%d") if enrolled else "",
            value=text(record.get("status")),
            payload=record,
            occurred_at=iso(enrolled),
            created_at=iso(record.get("createdAt")),
            last_updated=iso(record.get("updatedAt")),
            deleted=bool(record.get("deleted")),
        )
    ]


_DATA_NORMALISERS = {
    KIND_AGGREGATE: _aggregate_rows,
    KIND_EVENT: _event_rows,
    KIND_ENROLLMENT: _enrollment_rows,
}


def normalise_data(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Raw data envelope -> data rows. A record that fails validation comes back
    as a single row carrying `reject_reason` instead."""
    record = message.get("record") if isinstance(message, dict) else None
    if not isinstance(record, dict):
        return [_rejected(message if isinstance(message, dict) else {}, "record is not an object")]
    normaliser = _DATA_NORMALISERS.get(message.get("kind"))
    if normaliser is None:
        return [_rejected(message, f"unknown kind: {message.get('kind')}")]
    return normaliser(message, record)


def normalise_metadata(message: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Raw metadata envelope -> metadata row, or `None` when it has no id."""
    record = message.get("record") if isinstance(message, dict) else None
    if not isinstance(record, dict) or not record.get("id"):
        return None
    level = record.get("level")
    return {
        "connection_id": message.get("connection_id") or "",
        "source_id": message.get("source_id") or "",
        "connection_type": CONNECTION_TYPE,
        "resource": message.get("resource") or "",
        "id": record["id"],
        "name": text(record.get("name") or record.get("displayName")),
        "code": text(record.get("code")),
        "parent_id": _ref(record.get("parent") or record.get("program")),
        "path": text(record.get("path")),
        "level": level if isinstance(level, int) and 0 <= level <= 255 else 0,
        "value_type": text(record.get("valueType")),
        "type": text(record.get("domainType") or record.get("periodType") or record.get("programType")),
        "payload": record,
        "created_at": iso(record.get("created")),
        "last_updated": iso(record.get("lastUpdated")),
        "deleted": False,
        "run_id": message.get("run_id") or "",
        "index": bool(message.get("index")),
    }
