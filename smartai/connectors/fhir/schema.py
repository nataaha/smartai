"""FHIR resources: the Kafka envelope, rows of the shared tables, and the Superset views.

A resource lands in the tables every connection shares (`smartai.connectors.tables`),
whole, in `payload`:

* administrative resources (Organization, Location, Practitioner, ...) become
  `connection_metadata` rows — `resource` is the resource type, `name`/`code`/
  `parent_id`/`type` come from the usual FHIR elements;
* clinical resources (Patient, Encounter, Observation, Condition, ...) become
  `connection_data` rows — `data_type` is the resource type, `record_key` its id,
  `item_id` what was coded (`code`, `vaccineCode`, the medication, the encounter
  class), `location_id` where (location / service provider / managing
  organisation), `value` the result (or status), `occurred_at` its clinical time.

`last_updated` is `meta.lastUpdated` in UTC, so a re-read collapses onto the
newest version. :func:`view_statements` defines the `fhir_*` views.
"""

from __future__ import annotations

from datetime import timezone
from typing import Any, Iterable, Optional

from smartai.connectors.http.models import parse_timestamp
from smartai.connectors.pipelines.clickhouse_sink import qualified_table, quote_identifier
from smartai.connectors.tables import iso, json_text, text

CONNECTION_TYPE = "fhir"

__all__ = (
    "CONNECTION_TYPE",
    "VIEW_NAMES",
    "envelope",
    "message_key",
    "normalise",
    "view_statements",
)


# ── envelope ──────────────────────────────────────────────────────────────────


def envelope(
    *,
    connection_id: str,
    organization: Optional[str],
    run_id: str,
    resource: dict[str, Any],
    table: str,
    index: bool = False,
) -> dict[str, Any]:
    """The Kafka message for one resource read from the server."""
    return {
        "connection_id": connection_id,
        "organization": organization,
        "run_id": run_id,
        "table": table,
        "index": index,
        "resource": resource,
    }


def message_key(message: dict[str, Any]) -> str:
    """Kafka key: one partition order per connection and resource."""
    resource = message["resource"]
    return f"{message['connection_id']}:{resource.get('resourceType')}/{resource.get('id')}"


# ── FHIR elements (pure) ──────────────────────────────────────────────────────


def ref_id(value: Any) -> str:
    """`Patient/123` (or `{"reference": "Patient/123"}`, or a full URL) -> `123`."""
    if isinstance(value, dict):
        value = value.get("reference")
    if not isinstance(value, str) or not value:
        return ""
    return value.rstrip("/").split("/_history/")[0].rsplit("/", 1)[-1]


def coding_code(value: Any) -> str:
    """The first code of a CodeableConcept (or a Coding, or a list of either)."""
    if isinstance(value, list):
        value = value[0] if value else None
    if not isinstance(value, dict):
        return ""
    if value.get("code") is not None and "coding" not in value:
        return text(value.get("code"))
    for coding in value.get("coding") or []:
        if isinstance(coding, dict) and coding.get("code"):
            return text(coding["code"])
    concept = value.get("concept")  # R5 CodeableReference
    if isinstance(concept, dict):
        return coding_code(concept)
    return text(value.get("text"))


def human_name(value: Any) -> str:
    names = value if isinstance(value, list) else [value]
    for name in names:
        if not isinstance(name, dict):
            continue
        if name.get("text"):
            return text(name["text"])
        parts = [*(name.get("given") or []), name.get("family") or ""]
        joined = " ".join(str(p) for p in parts if p)
        if joined:
            return joined
    return ""


def display_name(resource: dict[str, Any]) -> str:
    """What a resource is called: `name` (a string or HumanNames), `title`, a code's text."""
    name = resource.get("name")
    if isinstance(name, str):
        return name
    if isinstance(name, list):
        found = human_name(name)
        if found:
            return found
    for key in ("title", "deviceName"):
        value = resource.get(key)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, list) and value and isinstance(value[0], dict) and value[0].get("name"):
            return text(value[0]["name"])
    code = resource.get("code")
    if isinstance(code, dict):
        return text(code.get("text") or next((c.get("display") for c in code.get("coding") or [] if c.get("display")), ""))
    return ""


def identifier(resource: dict[str, Any]) -> str:
    for item in resource.get("identifier") or []:
        if isinstance(item, dict) and item.get("value"):
            return text(item["value"])
    return ""


def _first(resource: dict[str, Any], *paths: str) -> Any:
    """The first present value of several dotted paths (`a.0.b`)."""
    for path in paths:
        current: Any = resource
        for part in path.split("."):
            if isinstance(current, list):
                current = current[int(part)] if part.isdigit() and int(part) < len(current) else None
            elif isinstance(current, dict):
                current = current.get(part)
            else:
                current = None
            if current is None:
                break
        if current not in (None, "", [], {}):
            return current
    return None


def utc_naive(value: Any) -> Optional[str]:
    """A FHIR instant/dateTime/date as naive UTC ISO (zone converted, not dropped)."""
    parsed = parse_timestamp(value)
    if parsed is None:
        return None
    return iso(parsed.astimezone(timezone.utc).replace(tzinfo=None))


def observed_value(resource: dict[str, Any]) -> str:
    """`value[x]` as text (a quantity's number, a concept's code), or a status."""
    for key, item in resource.items():
        if not key.startswith("value") or key == "value":
            continue
        if key == "valueQuantity" and isinstance(item, dict):
            return text(item.get("value"))
        if key == "valueCodeableConcept":
            return coding_code(item)
        if key == "valuePeriod" and isinstance(item, dict):
            return text(item.get("start"))
        if not isinstance(item, (dict, list)):
            return text(item)
    for path in ("clinicalStatus", "verificationStatus"):
        if resource.get(path):
            return coding_code(resource[path])
    if resource.get("resourceType") == "Patient":
        return text(resource.get("gender"))
    return text(resource.get("status"))


_ITEM_PATHS = (
    "code",
    "vaccineCode",
    "medicationCodeableConcept",
    "medication.concept",
    "class",
    "type.0",
)
_LOCATION_PATHS = (
    "location.0.location",
    "location",
    "serviceProvider",
    "performer.0.actor",
    "performer.0",
    "managingOrganization",
    "organization",
)
_OCCURRED_PATHS = (
    "effectiveDateTime",
    "effectiveInstant",
    "effectivePeriod.start",
    "occurrenceDateTime",
    "occurrencePeriod.start",
    "actualPeriod.start",
    "period.start",
    "onsetDateTime",
    "onsetPeriod.start",
    "performedDateTime",
    "performedPeriod.start",
    "authoredOn",
    "recordedDate",
    "issued",
    "birthDate",
)


def _item(resource: dict[str, Any]) -> str:
    medication = resource.get("medicationReference")
    if medication:
        return ref_id(medication)
    value = _first(resource, *_ITEM_PATHS)
    return coding_code(value) if value is not None else ""


def _location(resource: dict[str, Any]) -> str:
    value = _first(resource, *_LOCATION_PATHS)
    return ref_id(value) if value is not None else ""


# ── rows ──────────────────────────────────────────────────────────────────────


def _reject(message: Any, reason: str) -> dict[str, Any]:
    return {"reject_reason": reason, "message": message}


def normalise(message: Any) -> dict[str, Any]:
    """An envelope as a row dict of `connection_data` or `connection_metadata`
    (`resource` set) — or with `reject_reason` set."""
    if not isinstance(message, dict):
        return _reject(message, "message is not an object")
    resource = message.get("resource")
    if not isinstance(resource, dict):
        return _reject(message, "resource is not an object")
    if not resource.get("resourceType") or not resource.get("id"):
        return _reject(message, "resource has no resourceType or id")
    if not message.get("connection_id"):
        return _reject(message, "missing connection_id")
    meta = resource.get("meta") if isinstance(resource.get("meta"), dict) else {}
    common = {
        "connection_id": message["connection_id"],
        "source_id": message["connection_id"],
        "connection_type": CONNECTION_TYPE,
        "payload": resource,
        "created_at": None,
        "last_updated": utc_naive(meta.get("lastUpdated")),
        "deleted": False,
        "run_id": message.get("run_id") or "",
    }
    if message.get("table") == "metadata":
        return {
            **common,
            "resource": resource["resourceType"],
            "id": text(resource["id"]),
            "name": display_name(resource),
            "code": identifier(resource) or coding_code(resource.get("code")),
            "parent_id": ref_id(_first(resource, "partOf", "organization", "managingOrganization")),
            "path": "",
            "level": 0,
            "value_type": "",
            "type": coding_code(_first(resource, "type.0", "type", "physicalType", "form")),
            "index": bool(message.get("index")),
        }
    occurred = utc_naive(_first(resource, *_OCCURRED_PATHS))
    return {
        **common,
        "data_type": resource["resourceType"],
        "record_key": text(resource["id"]),
        "version": text(meta.get("versionId") or meta.get("lastUpdated") or ""),
        "item_id": _item(resource),
        "location_id": _location(resource),
        "period": occurred[:10].replace("-", "") if occurred else "",
        "value": observed_value(resource),
        "occurred_at": occurred,
    }


def is_metadata(row: dict[str, Any]) -> bool:
    return "resource" in row


# ── views (Superset) ──────────────────────────────────────────────────────────


def _ref(path: str) -> str:
    """The id of a reference at `path` of the payload."""
    return f"replaceRegexpOne({json_text(path)}, '^.*/', '')"


def _display(path: str) -> str:
    return f"if({json_text(path + '.text')} != '', {json_text(path + '.text')}, {json_text(path + '.coding.0.display')})"


def _data_view(view: str, data: str, resource_type: str, columns: Iterable[tuple[str, str]]) -> str:
    select = ",\n            ".join(f"{expr} AS {quote_identifier(name)}" for name, expr in columns)
    return (
        f"CREATE OR REPLACE VIEW {view} AS\n        SELECT\n            connection_id,\n            {select}\n"
        f"        FROM {data} FINAL WHERE connection_type = '{CONNECTION_TYPE}' "
        f"AND data_type = '{resource_type}' AND deleted = 0"
    )


_DATA_VIEWS: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "patients": (
        "Patient",
        (
            ("patient_id", "record_key"),
            ("name", f"if({json_text('name.0.text')} != '', {json_text('name.0.text')}, "
                     f"trim(concat({json_text('name.0.given.0')}, ' ', {json_text('name.0.family')})))"),
            ("gender", "value"),
            ("birth_date", json_text("birthDate")),
            ("identifier", json_text("identifier.0.value")),
            ("managing_organization_id", "location_id"),
            ("deceased", json_text("deceasedBoolean")),
        ),
    ),
    "encounters": (
        "Encounter",
        (
            ("encounter_id", "record_key"),
            ("patient_id", _ref("subject.reference")),
            ("status", "value"),
            ("class", "item_id"),
            ("type", _display("type.0")),
            ("location_id", "location_id"),
            ("service_provider_id", _ref("serviceProvider.reference")),
            ("started_at", "occurred_at"),
            ("ended_at", f"parseDateTime64BestEffortOrNull({json_text('period.end')}, 3, 'UTC')"),
        ),
    ),
    "observations": (
        "Observation",
        (
            ("observation_id", "record_key"),
            ("patient_id", _ref("subject.reference")),
            ("encounter_id", _ref("encounter.reference")),
            ("code", "item_id"),
            ("code_display", _display("code")),
            ("category", json_text("category.0.coding.0.code")),
            ("value", "value"),
            ("value_numeric", "toFloat64OrNull(value)"),
            ("unit", json_text("valueQuantity.unit")),
            ("status", json_text("status")),
            ("effective_at", "occurred_at"),
        ),
    ),
    "conditions": (
        "Condition",
        (
            ("condition_id", "record_key"),
            ("patient_id", _ref("subject.reference")),
            ("encounter_id", _ref("encounter.reference")),
            ("code", "item_id"),
            ("code_display", _display("code")),
            ("clinical_status", "value"),
            ("onset_at", "occurred_at"),
        ),
    ),
}

_METADATA_VIEWS: dict[str, str] = {
    "organizations": "Organization",
    "locations": "Location",
    "practitioners": "Practitioner",
}

VIEW_NAMES: tuple[str, ...] = (
    *(f"fhir_{suffix}" for suffix in _DATA_VIEWS),
    *(f"fhir_{suffix}" for suffix in _METADATA_VIEWS),
)


def view_statements(database: str, data_table: str, metadata_table: str) -> tuple[str, ...]:
    """One view per common resource type: `fhir_patients`, `fhir_encounters`,
    `fhir_observations`, `fhir_conditions` over the data table; `fhir_organizations`,
    `fhir_locations`, `fhir_practitioners` over the metadata table. Current,
    non-deleted rows; every view carries `connection_id` and `last_updated`."""
    data = qualified_table(database, data_table)
    metadata = qualified_table(database, metadata_table)
    statements = [
        _data_view(
            qualified_table(database, f"fhir_{suffix}"), data, resource_type, (*columns, ("last_updated", "last_updated"))
        )
        for suffix, (resource_type, columns) in _DATA_VIEWS.items()
    ]
    for suffix, resource_type in _METADATA_VIEWS.items():
        statements.append(
            f"CREATE OR REPLACE VIEW {qualified_table(database, f'fhir_{suffix}')} AS "
            f"SELECT connection_id, id, name, code AS identifier, parent_id, type, "
            f"{json_text('active')} AS active, last_updated "
            f"FROM {metadata} FINAL WHERE connection_type = '{CONNECTION_TYPE}' "
            f"AND resource = '{resource_type}' AND deleted = 0"
        )
    return tuple(statements)
