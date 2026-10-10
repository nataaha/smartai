"""HL7 v2 messages: the Kafka envelope, rows of the shared tables, and the Superset views.

The listener puts each accepted message on `hl7.raw.messages` as received; the
pipeline parses it into rows of the tables every connection shares
(`smartai.connectors.tables`):

* one `connection_data` row per message — `data_type` `message`, `record_key` the
  control id (MSH-10), `item_id` the message type (`ADT^A01`), `value` the
  patient id (PID-3), `location_id` the point of care (PV1-3) or the sending
  facility, `occurred_at` the event time (EVN-2, else MSH-7); the parsed segments
  (and the raw text) in `payload`;
* one `connection_data` row per OBX — `data_type` `observation`, `item_id` the
  observation identifier (OBX-3), `value` the value (OBX-5), `occurred_at` the
  observation time (OBX-14, else OBR-7), with the unit, range, flags, status and
  order in `payload`;
* one `connection_metadata` row per patient (PID) — `resource` `Patient`, `id`
  the patient id, `name`, the gender in `type` — the lookup list form fields
  search.

A message resent with the same control id collapses onto the newest copy.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from smartai.connectors.hl7.parser import Hl7Error, Hl7Message, Segment, hl7_timestamp, message_summary, parse
from smartai.connectors.pipelines.clickhouse_sink import qualified_table, quote_identifier
from smartai.connectors.tables import iso, json_text

CONNECTION_TYPE = "hl7v2"


def envelope(
    *,
    connection_id: str,
    organization: Optional[str],
    message: str,
    received_at: str,
    peer: Optional[str],
    message_type: str,
    control_id: str,
    store_raw: bool = True,
    index: bool = False,
) -> dict[str, Any]:
    """The Kafka message for one accepted HL7 v2 message (the text as received)."""
    return {
        "connection_id": connection_id,
        "organization": organization,
        "received_at": received_at,
        "peer": peer,
        "message_type": message_type,
        "control_id": control_id,
        "store_raw": store_raw,
        "index": index,
        "message": message,
    }


def message_key(envelope_: dict[str, Any]) -> str:
    return f"{envelope_['connection_id']}:{envelope_['control_id']}"


# ── HL7 values ────────────────────────────────────────────────────────────────


def _utc_naive(value: Optional[datetime]) -> Optional[str]:
    return iso(value.astimezone(timezone.utc).replace(tzinfo=None)) if value else None


def _patient_name(message: Hl7Message, pid: Optional[Segment]) -> str:
    family, given = message.value(pid, 5, 1), message.value(pid, 5, 2)
    return " ".join(part for part in (given, family) if part)


def _observation_value(message: Hl7Message, obx: Segment) -> str:
    """OBX-5 decoded; coded values (CE/CWE) give their code, structured numerics (SN) their number."""
    kind = message.value(obx, 2).upper()
    if kind in ("CE", "CWE", "CNE", "CF"):
        return message.value(obx, 5, 1)
    if kind == "SN":
        comparator, number = message.value(obx, 5, 1), message.value(obx, 5, 2)
        return f"{comparator}{number}" if comparator not in ("", "=") else number
    return message.unescape(message.raw(obx, 5).split(message.encoding.repetition)[0])


# ── rows ──────────────────────────────────────────────────────────────────────


def _reject(envelope_: Any, reason: str) -> list[dict[str, Any]]:
    return [{"reject_reason": reason, "message": envelope_}]


def normalise(envelope_: Any) -> list[dict[str, Any]]:
    """An envelope as rows of the shared tables (data rows, plus a metadata row —
    `resource` set — for the patient). A bad one comes back as one row with
    `reject_reason` set."""
    if not isinstance(envelope_, dict) or not envelope_.get("connection_id"):
        return _reject(envelope_, "not an HL7 envelope")
    try:
        message = parse(str(envelope_.get("message") or ""))
    except Hl7Error as exc:
        return _reject(envelope_, str(exc))

    msh, pid, pv1 = message.first("MSH"), message.first("PID"), message.first("PV1")
    received = hl7_timestamp_iso(envelope_.get("received_at"))
    sent = _utc_naive(hl7_timestamp(message.get("MSH", 7))) or received
    occurred = _utc_naive(hl7_timestamp(message.get("EVN", 2))) or sent
    patient_id = message.value(pid, 3, 1)
    facility = message.sending_facility
    location = message.value(pv1, 3, 1) or facility
    control_id = message.control_id
    common = {
        "connection_id": envelope_["connection_id"],
        "source_id": envelope_["connection_id"],
        "connection_type": CONNECTION_TYPE,
        "created_at": None,
        # The sender's time, so a resent message replaces (not duplicates) the first.
        "last_updated": sent,
        "deleted": False,
        "run_id": "",
    }
    payload: dict[str, Any] = {
        **message_summary(message),
        "received_at": envelope_.get("received_at"),
        "peer": envelope_.get("peer"),
        "segments": message.to_json(),
    }
    if envelope_.get("store_raw", True):
        payload["raw"] = envelope_.get("message")
    rows: list[dict[str, Any]] = [
        {
            **common,
            "data_type": "message",
            "record_key": control_id,
            "version": message.get("MSH", 7),
            "item_id": message.message_type,
            "location_id": location,
            "period": occurred[:10].replace("-", "") if occurred else "",
            "value": patient_id,
            "occurred_at": occurred,
            "payload": payload,
        }
    ]

    obr: Optional[Segment] = None
    order_number = 0
    for index, segment in enumerate(message.segments):
        if segment.name == "OBR":
            obr, order_number = segment, order_number + 1
            continue
        if segment.name != "OBX":
            continue
        observed = (
            _utc_naive(hl7_timestamp(message.value(segment, 14)))
            or _utc_naive(hl7_timestamp(message.value(obr, 7)))
            or occurred
        )
        set_id = message.value(segment, 1) or str(index)
        rows.append(
            {
                **common,
                "data_type": "observation",
                "record_key": f"{control_id}:{order_number}:{set_id}",
                "version": message.get("MSH", 7),
                "item_id": message.value(segment, 3, 1),
                "location_id": location,
                "period": observed[:10].replace("-", "") if observed else "",
                "value": _observation_value(message, segment),
                "occurred_at": observed,
                "payload": {
                    "control_id": control_id,
                    "message_type": message.message_type,
                    "patient_id": patient_id,
                    "order_id": message.value(obr, 3, 1) or message.value(obr, 2, 1),
                    "order_code": message.value(obr, 4, 1),
                    "order_text": message.value(obr, 4, 2),
                    "value_type": message.value(segment, 2),
                    "code_text": message.value(segment, 3, 2),
                    "code_system": message.value(segment, 3, 3),
                    "unit": message.value(segment, 6, 1),
                    "reference_range": message.value(segment, 7),
                    "abnormal_flags": message.value(segment, 8),
                    "status": message.value(segment, 11),
                    "obx": message.segment_fields(segment),
                },
            }
        )

    if patient_id:
        rows.append(
            {
                **common,
                "resource": "Patient",
                "id": patient_id,
                "name": _patient_name(message, pid),
                "code": message.value(pid, 3, 4),  # assigning authority
                "parent_id": facility,
                "path": "",
                "level": 0,
                "value_type": "",
                "type": message.value(pid, 8),
                "payload": {
                    "patient_id": patient_id,
                    "identifiers": message.raw(pid, 3),
                    "family": message.value(pid, 5, 1),
                    "given": message.value(pid, 5, 2),
                    "birth_date": message.value(pid, 7),
                    "gender": message.value(pid, 8),
                    "address": message.raw(pid, 11),
                    "phone": message.value(pid, 13),
                    "pid": message.segment_fields(pid),
                    "facility": facility,
                },
                "index": bool(envelope_.get("index")),
            }
        )
    return rows


def hl7_timestamp_iso(value: Any) -> Optional[str]:
    """`received_at` (ISO, from the listener) as naive UTC ISO."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return _utc_naive(parsed)


def is_metadata(row: dict[str, Any]) -> bool:
    return "resource" in row


# ── views (Superset) ──────────────────────────────────────────────────────────

VIEW_NAMES: tuple[str, ...] = ("hl7_messages", "hl7_observations", "hl7_patients")


def view_statements(database: str, data_table: str, metadata_table: str) -> tuple[str, ...]:
    """`hl7_messages`, `hl7_observations` and `hl7_patients` — current rows, typed."""
    data = qualified_table(database, data_table)
    metadata = qualified_table(database, metadata_table)
    hl7 = f"connection_type = '{CONNECTION_TYPE}'"

    def columns(pairs: tuple[tuple[str, str], ...]) -> str:
        return ", ".join(f"{expr} AS {quote_identifier(name)}" for name, expr in pairs)

    messages = columns(
        (
            ("connection_id", "connection_id"),
            ("control_id", "record_key"),
            ("message_type", "item_id"),
            ("patient_id", "value"),
            ("location_id", "location_id"),
            ("sending_application", json_text("sending_application")),
            ("sending_facility", json_text("sending_facility")),
            ("version", json_text("version")),
            ("occurred_at", "occurred_at"),
            ("sent_at", "last_updated"),
        )
    )
    observations = columns(
        (
            ("connection_id", "connection_id"),
            ("control_id", json_text("control_id")),
            ("patient_id", json_text("patient_id")),
            ("order_id", json_text("order_id")),
            ("order_code", json_text("order_code")),
            ("code", "item_id"),
            ("code_text", json_text("code_text")),
            ("value", "value"),
            ("value_numeric", "toFloat64OrNull(value)"),
            ("unit", json_text("unit")),
            ("reference_range", json_text("reference_range")),
            ("abnormal_flags", json_text("abnormal_flags")),
            ("status", json_text("status")),
            ("location_id", "location_id"),
            ("observed_at", "occurred_at"),
        )
    )
    return (
        f"CREATE OR REPLACE VIEW {qualified_table(database, 'hl7_messages')} AS SELECT {messages} "
        f"FROM {data} FINAL WHERE {hl7} AND data_type = 'message' AND deleted = 0",
        f"CREATE OR REPLACE VIEW {qualified_table(database, 'hl7_observations')} AS SELECT {observations} "
        f"FROM {data} FINAL WHERE {hl7} AND data_type = 'observation' AND deleted = 0",
        f"CREATE OR REPLACE VIEW {qualified_table(database, 'hl7_patients')} AS SELECT connection_id, "
        f"id AS patient_id, name, type AS gender, {json_text('birth_date')} AS birth_date, "
        f"code AS assigning_authority, parent_id AS facility, last_updated "
        f"FROM {metadata} FINAL WHERE {hl7} AND resource = 'Patient' AND deleted = 0",
    )
