"""Request/response models and Iceberg table definitions for the lakehouse API.

The Iceberg schemas here are the single source of truth shared by the FastAPI
routes and the QuixStreams sinks. Gravitino owns the catalog metadata; these
definitions are only used to *create* a table when it does not exist yet and to
build PyArrow batches whose layout matches the table exactly.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Literal, Optional

import pyarrow as pa
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pyiceberg.io.pyarrow import schema_to_pyarrow
from pyiceberg.partitioning import PartitionField, PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.transforms import DayTransform, IdentityTransform
from pyiceberg.types import (
    BooleanType,
    DoubleType,
    IntegerType,
    ListType,
    LongType,
    NestedField,
    StringType,
    TimestampType,
    TimestamptzType,
)

# ── Iceberg schemas ───────────────────────────────────────────────────────────

IMAGE_METADATA_SCHEMA = Schema(
    NestedField(1, "image_id", StringType(), required=True),
    NestedField(2, "observation_id", StringType(), required=True),
    NestedField(3, "s3_uri", StringType(), required=True),
    NestedField(4, "s3_key", StringType(), required=True),
    NestedField(5, "content_type", StringType(), required=False),
    NestedField(6, "size_bytes", LongType(), required=False),
    NestedField(7, "width_px", IntegerType(), required=False),
    NestedField(8, "height_px", IntegerType(), required=False),
    NestedField(9, "sha256_hash", StringType(), required=False),
    NestedField(10, "uploaded_at", TimestampType(), required=True),
)

OBSERVATIONS_ENRICHED_SCHEMA = Schema(
    NestedField(1, "id", StringType(), required=True),
    NestedField(2, "name", StringType(), required=True),
    NestedField(3, "count", LongType(), required=False),
    NestedField(4, "lat", DoubleType(), required=False),
    NestedField(5, "long", DoubleType(), required=False),
    NestedField(6, "region_name", StringType(), required=False),
    NestedField(7, "comments", StringType(), required=False),
    NestedField(8, "image_id", StringType(), required=False),
    NestedField(9, "s3_uri", StringType(), required=False),
    NestedField(10, "image_width_px", IntegerType(), required=False),
    NestedField(11, "image_height_px", IntegerType(), required=False),
    NestedField(12, "has_image", BooleanType(), required=True),
    NestedField(13, "ml_labels", ListType(14, StringType(), element_required=False), required=False),
    NestedField(15, "ingested_at", TimestampType(), required=True),
    NestedField(16, "source", StringType(), required=False),
)

# Bronze observation table written synchronously by POST /observations.
OBSERVATION_SCHEMA = Schema(
    NestedField(1, "id", StringType(), required=True),
    NestedField(2, "name", StringType(), required=True),
    NestedField(3, "count", LongType(), required=False),
    NestedField(4, "lat", DoubleType(), required=False),
    NestedField(5, "long", DoubleType(), required=False),
    NestedField(6, "image_path", StringType(), required=False),
    NestedField(7, "comments", StringType(), required=False),
    NestedField(8, "ingested_at", TimestampType(), required=True),
)

# Daily partitions on ingested_at keep the Bronze files manageable.
PARTITION_SPEC = PartitionSpec(
    PartitionField(source_id=8, field_id=1000, transform=DayTransform(), name="ingested_day")
)

# Bronze image-capture table fed by the streaming pipeline
# (FastAPI -> FastAPISource -> Kafka -> IcebergBatchingSink).
CAPTURE_SCHEMA = Schema(
    NestedField(1, "capture_id", StringType(), required=True),
    NestedField(2, "device_id", StringType(), required=True),
    NestedField(3, "asset_type", StringType(), required=True),
    NestedField(4, "asset_id", StringType(), required=False),
    NestedField(5, "lat", DoubleType(), required=True),
    NestedField(6, "lon", DoubleType(), required=True),
    NestedField(7, "altitude_m", DoubleType(), required=False),
    NestedField(8, "gps_accuracy_m", DoubleType(), required=False),
    NestedField(9, "captured_at", TimestamptzType(), required=True),
    NestedField(10, "ingested_at", TimestamptzType(), required=True),
    NestedField(11, "app_version", StringType(), required=False),
    NestedField(12, "notes", StringType(), required=False),
    NestedField(13, "image_uri", StringType(), required=True),
    NestedField(14, "image_key", StringType(), required=True),
    NestedField(15, "image_bytes", LongType(), required=True),
    NestedField(16, "image_sha256", StringType(), required=True),
    NestedField(17, "content_type", StringType(), required=True),
    # Added after the table's first release; Iceberg only allows optional columns
    # to be added, so rows written before carry null here.
    NestedField(18, "tag", StringType(), required=False),
    NestedField(19, "deleted", BooleanType(), required=False),
    # Mobile sync (see `smartai.server.lakehouse.service`). `doc` is the full
    # observation JSON, kept opaque so unknown fields round-trip to other devices;
    # the rest are the columns the sync/review queries filter on.
    NestedField(20, "pid", StringType(), required=False),
    NestedField(21, "seq", LongType(), required=False),
    NestedField(22, "doc", StringType(), required=False),
    NestedField(23, "captured_by", StringType(), required=False),
    NestedField(24, "captured_by_name", StringType(), required=False),
    NestedField(25, "org", StringType(), required=False),
    NestedField(26, "category", StringType(), required=False),
    NestedField(27, "capture_group", StringType(), required=False),
    NestedField(28, "photo_url", StringType(), required=False),
    NestedField(29, "review_state", StringType(), required=False),
    NestedField(30, "reject_reason", StringType(), required=False),
    NestedField(31, "decided_at", TimestamptzType(), required=False),
    NestedField(32, "decided_by", StringType(), required=False),
)

# Capture day + asset type match the most common query filters.
CAPTURE_PARTITION_SPEC = PartitionSpec(
    PartitionField(source_id=9, field_id=1000, transform=DayTransform(), name="captured_day"),
    PartitionField(source_id=3, field_id=1001, transform=IdentityTransform(), name="asset_type"),
)


# ── Arrow coercion ────────────────────────────────────────────────────────────


def _parse_timestamp(value: Any, *, tz_aware: bool) -> Optional[datetime]:
    """Kafka payloads are JSON, so timestamps arrive as ISO-8601 strings."""
    if value is None:
        dt = datetime.now(timezone.utc)
    elif isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(value, tz=timezone.utc)
    else:
        raise TypeError(f"unsupported timestamp value: {value!r}")

    if tz_aware:
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    # Iceberg `timestamp` (without zone) needs naive UTC values.
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _coerce_capture_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "capture_id": row["capture_id"],
        "device_id": row["device_id"],
        "asset_type": row.get("asset_type") or AssetType.other.value,
        "asset_id": row.get("asset_id"),
        # Older events used `latitude`/`longitude`; accept both so they still sink.
        "lat": float(row["lat"] if row.get("lat") is not None else row["latitude"]),
        "lon": float(row["lon"] if row.get("lon") is not None else row["longitude"]),
        "altitude_m": None if row.get("altitude_m") is None else float(row["altitude_m"]),
        "gps_accuracy_m": (
            None if row.get("gps_accuracy_m") is None else float(row["gps_accuracy_m"])
        ),
        "captured_at": _parse_timestamp(row.get("captured_at"), tz_aware=True),
        "ingested_at": _parse_timestamp(row.get("ingested_at"), tz_aware=True),
        "app_version": row.get("app_version"),
        "notes": row.get("notes"),
        "image_uri": row["image_uri"],
        "image_key": row["image_key"],
        "image_bytes": int(row["image_bytes"]),
        "image_sha256": row["image_sha256"],
        "content_type": row["content_type"],
        "tag": row.get("tag"),
        # A record written before the column existed reads back null, which is
        # what "not deleted" meant then.
        "deleted": bool(row.get("deleted")),
        "pid": row.get("pid"),
        "seq": None if row.get("seq") is None else int(row["seq"]),
        "doc": row.get("doc"),
        "captured_by": row.get("captured_by"),
        "captured_by_name": row.get("captured_by_name"),
        "org": row.get("org"),
        "category": row.get("category"),
        "capture_group": row.get("capture_group"),
        "photo_url": row.get("photo_url"),
        "review_state": row.get("review_state"),
        "reject_reason": row.get("reject_reason"),
        # `_parse_timestamp` reads a missing value as "now", which is wrong here.
        "decided_at": (
            None
            if row.get("decided_at") is None
            else _parse_timestamp(row["decided_at"], tz_aware=True)
        ),
        "decided_by": row.get("decided_by"),
    }


def _coerce_observation_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row.get("name") or "unknown",
        "count": None if row.get("count") is None else int(row["count"]),
        "lat": None if row.get("lat") is None else float(row["lat"]),
        "long": None if row.get("long") is None else float(row["long"]),
        "image_path": row.get("image_path"),
        "comments": row.get("comments"),
        "ingested_at": _parse_timestamp(row.get("ingested_at"), tz_aware=False),
    }


@dataclass(frozen=True)
class IcebergTableSpec:
    """Everything a sink needs to create a table and build matching Arrow batches."""

    iceberg_schema: Schema
    partition_spec: PartitionSpec
    #: Column used for dedup / Kafka message keys.
    key_field: str
    #: Maps a decoded Kafka JSON payload onto the Arrow schema.
    coerce: Callable[[dict[str, Any]], dict[str, Any]]

    @property
    def arrow_schema(self) -> pa.Schema:
        # Derived from the Iceberg schema so nullability and field ids always match.
        return schema_to_pyarrow(self.iceberg_schema)

    def to_arrow(self, rows: list[dict[str, Any]]) -> pa.Table:
        return pa.Table.from_pylist([self.coerce(r) for r in rows], schema=self.arrow_schema)


CAPTURE_TABLE_SPEC = IcebergTableSpec(
    iceberg_schema=CAPTURE_SCHEMA,
    partition_spec=CAPTURE_PARTITION_SPEC,
    key_field="capture_id",
    coerce=_coerce_capture_row,
)

OBSERVATION_TABLE_SPEC = IcebergTableSpec(
    iceberg_schema=OBSERVATION_SCHEMA,
    partition_spec=PARTITION_SPEC,
    key_field="id",
    coerce=_coerce_observation_row,
)


# ── API models ────────────────────────────────────────────────────────────────


class AssetType(str, Enum):
    transformer = "transformer"
    pole = "pole"
    conductor = "conductor"
    substation = "substation"
    meter = "meter"
    other = "other"


class GeoPoint(BaseModel):
    """GPS coordinates recorded alongside the image."""

    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    altitude_m: Optional[float] = None
    accuracy_m: Optional[float] = Field(default=None, ge=0)


def _first(data: dict[str, Any], *keys: str) -> Any:
    """First key that carries a usable value, ignoring nulls and empty strings."""
    for key in keys:
        value = data.get(key)
        if value is not None and value != "":
            return value
    return None


def _fill(data: dict[str, Any], field: str, *aliases: str) -> None:
    """Copy the first alias that carries a value onto the canonical field name."""
    if data.get(field) is None:
        value = _first(data, *aliases)
        if value is not None:
            data[field] = value


def _client_timestamp(value: Any) -> Any:
    """Epoch milliseconds (what the device's `Date.now()` returns), or ISO-8601.

    Anything else is handed to pydantic untouched.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        value = int(value)
    if isinstance(value, (int, float)):
        # Seconds that large would be the year 5138, so it must be milliseconds.
        seconds = value / 1000 if abs(value) > 1e11 else float(value)
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    return value


#: Fields that fall back to their declared default when the client sends an
#: explicit null, instead of failing validation on it.
_OPTIONAL_META_FIELDS = ("asset_type", "asset_id", "app_version", "notes", "tag", "deleted")


class CaptureMetadata(BaseModel):
    """JSON part of the multipart upload sent by the mobile app.

    The surveyor app posts its own record shape — flat, camelCase, GPS at the top
    level, the capture time as epoch milliseconds — e.g.::

        {"latitude": 0.314, "longitude": 32.675, "timestamp": 1789927739503,
         "tag": "damaged", "comment": "", "pid": "8ab6a0e9-...",
         "deleted": false, "updatedAt": "2026-09-20T18:09:16.679Z",
         "deviceId": "ebf58df5-...", "vc": {"ebf58df5-...": 1}}

    A `mode="before"` validator maps that onto the canonical fields below, so a
    payload already in canonical form passes through untouched. Keys with no
    column of their own (`vc`, `synced`, `imageUri`, `trackId`, ...) are ignored.
    """

    device_id: str = Field(..., min_length=1, max_length=128)
    asset_type: AssetType = AssetType.other
    asset_id: Optional[str] = Field(None, max_length=128)
    location: GeoPoint
    captured_at: datetime
    app_version: Optional[str] = Field(None, max_length=32)
    notes: Optional[str] = Field(None, max_length=1024)
    #: Fault category the surveyor chose after the shot, e.g. "leaning".
    tag: Optional[str] = Field(None, max_length=64)
    #: The device deleted this record and is syncing the deletion.
    deleted: bool = False

    @model_validator(mode="before")
    @classmethod
    def _accept_client_shape(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        d = dict(data)

        _fill(d, "device_id", "deviceId")
        _fill(d, "asset_type", "assetType")
        # `pid` is the id the device generated for the asset and keeps forever.
        _fill(d, "asset_id", "assetId", "pid", "dhis2Id", "id")
        _fill(d, "app_version", "appVersion")
        _fill(d, "notes", "comment", "comments")

        if not isinstance(d.get("location"), dict):
            latitude = _first(d, "latitude", "lat")
            longitude = _first(d, "longitude", "lon", "lng")
            if latitude is not None and longitude is not None:
                d["location"] = {
                    "latitude": latitude,
                    "longitude": longitude,
                    "altitude_m": _first(d, "altitude_m", "altitudeM", "altitude"),
                    "accuracy_m": _first(
                        d, "accuracy_m", "accuracyM", "accuracy", "gpsAccuracy"
                    ),
                }

        if d.get("captured_at") is None:
            captured_at = _client_timestamp(_first(d, "capturedAt", "timestamp", "updatedAt"))
            if captured_at is not None:
                d["captured_at"] = captured_at

        # An explicit null must not beat the field's default.
        for field in _OPTIONAL_META_FIELDS:
            if d.get(field) is None:
                d.pop(field, None)
        return d

    @field_validator("captured_at")
    @classmethod
    def _tz_aware(cls, v: datetime) -> datetime:
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


class ImageCaptureRecord(BaseModel):
    """Canonical event published to Kafka. One row == one uploaded image."""

    capture_id: str
    device_id: str
    asset_type: str
    asset_id: Optional[str] = None
    # GPS location of the capture; names match the Iceberg CAPTURE_SCHEMA columns.
    lat: float
    lon: float
    altitude_m: Optional[float] = None
    gps_accuracy_m: Optional[float] = None
    captured_at: datetime
    ingested_at: datetime
    app_version: Optional[str] = None
    notes: Optional[str] = None
    # Object-store pointer, not the bytes themselves.
    image_uri: str
    image_key: str
    image_bytes: int
    image_sha256: str
    content_type: str
    #: Fault category the surveyor chose after the shot, e.g. "leaning".
    tag: Optional[str] = None
    #: Tombstone: the device deleted this record and synced the deletion.
    deleted: bool = False
    # Mobile sync columns; null for captures posted in the canonical shape.
    pid: Optional[str] = None
    #: Monotonic change number that orders the `/changes` feed.
    seq: Optional[int] = None
    #: The whole observation document as JSON, returned to devices unchanged.
    doc: Optional[str] = None
    captured_by: Optional[str] = None
    captured_by_name: Optional[str] = None
    org: Optional[str] = None
    category: Optional[str] = None
    #: Observations sharing a capture (captureId, else photoId, else pid).
    capture_group: Optional[str] = None
    #: https URL of the photo uploaded for this observation.
    photo_url: Optional[str] = None
    review_state: Optional[str] = None
    reject_reason: Optional[str] = None
    decided_at: Optional[datetime] = None
    decided_by: Optional[str] = None

    def kafka_key(self) -> bytes:
        # Partition by device so a device's captures stay ordered.
        return self.device_id.encode("utf-8")

    @classmethod
    def from_metadata(
        cls,
        *,
        capture_id: str,
        meta: CaptureMetadata,
        image_uri: str = "",
        image_key: str = "",
        image_bytes: int = 0,
        image_sha256: str = "",
        content_type: str = "",
        ingested_at: Optional[datetime] = None,
    ) -> "ImageCaptureRecord":
        """Merge the request metadata with the S3 path of the stored image.

        The image fields default to empty: a capture can be synced without one (a
        deletion, or a photo the device no longer has). They are required in
        `CAPTURE_SCHEMA`, so such a record carries empty values rather than
        nulls, which the sink would drop.
        """
        return cls(
            capture_id=capture_id,
            device_id=meta.device_id,
            asset_type=meta.asset_type.value,
            asset_id=meta.asset_id,
            lat=meta.location.latitude,
            lon=meta.location.longitude,
            altitude_m=meta.location.altitude_m,
            gps_accuracy_m=meta.location.accuracy_m,
            captured_at=meta.captured_at,
            ingested_at=ingested_at or datetime.now(timezone.utc),
            app_version=meta.app_version,
            notes=meta.notes,
            image_uri=image_uri,
            image_key=image_key,
            image_bytes=image_bytes,
            image_sha256=image_sha256,
            content_type=content_type,
            tag=meta.tag,
            deleted=meta.deleted,
        )


class IngestResponse(BaseModel):
    capture_id: str
    #: Null when the capture was synced without an image.
    image_uri: Optional[str] = None
    #: The id the device knows the asset by (`pid`), echoed back so the client can
    #: reconcile the response with the record it sent.
    client_id: Optional[str] = None
    status: str = "accepted"


# ── Query models for GET /observations/v1/stream ──────────────────────────────


class CaptureSortField(str, Enum):
    """Columns the capture query may be ordered by (whitelist — goes into SQL)."""

    captured_at = "captured_at"
    ingested_at = "ingested_at"
    device_id = "device_id"
    asset_type = "asset_type"
    capture_id = "capture_id"
    image_bytes = "image_bytes"


class SortOrder(str, Enum):
    asc = "asc"
    desc = "desc"


class CaptureQueryParams(BaseModel):
    """Filters and paging for the capture query. Every field is optional."""

    model_config = ConfigDict(extra="forbid")

    # Paging.
    limit: int = Field(default=50, ge=1, le=1000, description="Page size.")
    offset: int = Field(default=0, ge=0, description="Rows to skip.")

    # Equality filters.
    capture_id: Optional[str] = Field(default=None, description="Exact capture id.")
    device_id: Optional[str] = Field(default=None, description="Exact device id.")
    asset_type: Optional[AssetType] = Field(default=None, description="Asset type.")
    asset_id: Optional[str] = Field(default=None, description="Exact asset id.")
    tag: Optional[str] = Field(default=None, description="Exact fault tag, e.g. 'leaning'.")

    # Time ranges (on the capture time, and on ingestion for incremental polling).
    captured_from: Optional[datetime] = Field(default=None, description="captured_at >= this.")
    captured_to: Optional[datetime] = Field(default=None, description="captured_at < this.")
    ingested_since: Optional[datetime] = Field(
        default=None, description="ingested_at >= this — poll for what is new."
    )

    # Bounding box on the GPS coordinates recorded with the image.
    min_lat: Optional[float] = Field(default=None, ge=-90, le=90)
    max_lat: Optional[float] = Field(default=None, ge=-90, le=90)
    min_lon: Optional[float] = Field(default=None, ge=-180, le=180)
    max_lon: Optional[float] = Field(default=None, ge=-180, le=180)

    # Free-text match against the notes field.
    q: Optional[str] = Field(default=None, max_length=256, description="Substring of notes.")

    # Ordering.
    order_by: CaptureSortField = CaptureSortField.captured_at
    order: SortOrder = SortOrder.desc

    # Behaviour.
    sync: bool = Field(
        default=True,
        description="Materialise new Iceberg rows into ClickHouse before querying.",
    )
    refresh: bool = Field(
        default=False,
        description="Force a sync even if one ran within the throttle interval.",
    )
    include_image_urls: bool = Field(
        default=False,
        description="Add a short-lived presigned https URL for each image.",
    )
    include_deleted: bool = Field(
        default=False,
        description="Include captures the device has deleted (tombstones).",
    )

    @field_validator("captured_from", "captured_to", "ingested_since")
    @classmethod
    def _tz_aware_filter(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v is None:
            return None
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


class CaptureRow(BaseModel):
    """One materialised capture, as served from the ClickHouse sink table."""

    capture_id: str
    device_id: str
    asset_type: str
    asset_id: Optional[str] = None
    lat: float
    lon: float
    altitude_m: Optional[float] = None
    gps_accuracy_m: Optional[float] = None
    captured_at: datetime
    ingested_at: datetime
    app_version: Optional[str] = None
    notes: Optional[str] = None
    image_uri: str
    image_key: str
    image_bytes: int
    image_sha256: str
    content_type: str
    tag: Optional[str] = None
    deleted: bool = False
    pid: Optional[str] = None
    seq: Optional[int] = None
    captured_by: Optional[str] = None
    org: Optional[str] = None
    category: Optional[str] = None
    capture_group: Optional[str] = None
    photo_url: Optional[str] = None
    review_state: Optional[str] = None
    reject_reason: Optional[str] = None
    decided_at: Optional[datetime] = None
    #: Presigned https URL for the image, when `include_image_urls` was requested.
    image_url: Optional[str] = None

    @field_validator("deleted", mode="before")
    @classmethod
    def _null_is_not_deleted(cls, v: Any) -> bool:
        # Null for every row written before the column was added.
        return bool(v)


class SyncStats(BaseModel):
    """What the Iceberg -> ClickHouse materialisation did for this request."""

    ran: bool = False
    rows_written: int = 0
    #: `ingested_at` the next sync will resume from.
    watermark: Optional[datetime] = None
    duration_ms: float = 0.0
    #: Why the sync was skipped, when `ran` is False.
    skipped_reason: Optional[str] = None


class StreamQueryResponse(BaseModel):
    """Query results read back out of the ClickHouse sink table."""

    items: list[CaptureRow] = Field(default_factory=list)
    #: Total rows matching the filters, ignoring limit/offset.
    total: int = 0
    limit: int = 50
    offset: int = 0
    #: True when more rows match than this page returned.
    has_more: bool = False
    #: The Iceberg source ClickHouse read (table function or catalog table).
    source: str = ""
    #: The ClickHouse table the rows were served from.
    table: str = ""
    sync: SyncStats = Field(default_factory=SyncStats)


# ── Mobile sync: /observations/v1/{stream,changes,uploads,review,records} ─────
#
# camelCase on the wire (`alias_generator=to_camel`); the Python side uses
# snake_case. See the backend API contract the mobile client is built against.

Category = Literal["energy", "water", "telecom", "roads"]
AssetStatus = Literal[
    "good", "inclined", "vegetation", "cracked", "rust", "sagging_lines",
    "under_construction", "leaking", "blocked", "eroded", "potholes", "vandalised",
]
LocationFlag = Literal["gps_unverified", "mock_location", "duplicate_nearby"]
VectorClock = dict[str, int]


class CamelModel(BaseModel):
    """camelCase on the wire; unknown fields kept so they round-trip to other devices."""

    model_config = ConfigDict(extra="allow", alias_generator=to_camel, populate_by_name=True)


def iso_to_ms(value: Any) -> Optional[int]:
    """Epoch milliseconds of an ISO-8601 string (or of a number already in ms)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    return None


def ms_to_iso(ms: Optional[int]) -> Optional[str]:
    if ms is None:
        return None
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Observation(CamelModel):
    """One observation ("pole") pushed by a device.

    The server treats it as an opaque document: only the fields below are
    validated, because the sync and conflict logic depends on them. Everything
    else (classification, tagging form, `captureMetadata`, ...) is kept exactly as
    sent, so a later version of the app can add fields without a server change.
    """

    pid: str = Field(..., min_length=1, max_length=128)
    id: Optional[str] = None
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    #: Epoch ms of capture.
    timestamp: Optional[int] = None
    vc: VectorClock = Field(default_factory=dict)
    updated_at: str
    device_id: str = Field(..., min_length=1, max_length=128)
    deleted: bool = False
    #: Epoch ms per field, for the field-level merge.
    field_updated_at: Optional[dict[str, int]] = None
    #: Set by the server from the token; whatever the client sends is replaced.
    captured_by: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _normalise(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        d = dict(data)
        # The client accepts "id" when pid is missing, so the server does too.
        if not d.get("pid") and d.get("id"):
            d["pid"] = d["id"]
        # `vc` may arrive as a JSON string.
        if isinstance(d.get("vc"), str):
            try:
                d["vc"] = json.loads(d["vc"]) if d["vc"] else {}
            except json.JSONDecodeError:
                pass
        if d.get("vc") is None:
            d.pop("vc", None)
        if d.get("deleted") is None:
            d.pop("deleted", None)
        return d

    @field_validator("updated_at")
    @classmethod
    def _parsable_updated_at(cls, v: str) -> str:
        if iso_to_ms(v) is None:
            raise ValueError("updatedAt must be an ISO 8601 timestamp")
        return v

    @model_validator(mode="after")
    def _position_unless_deleted(self) -> "Observation":
        if not self.deleted and (self.latitude is None or self.longitude is None):
            raise ValueError("latitude and longitude are required unless deleted")
        return self


class ChangesPage(CamelModel):
    """`GET /observations/v1/changes` — observations and tombstones after a cursor."""

    items: list[dict[str, Any]] = Field(default_factory=list)
    next_cursor: Optional[str] = None
    has_more: bool = False


@dataclass(frozen=True)
class ObservationScope:
    """Whose observations a caller may read: their own, plus their org's."""

    sub: str
    org: Optional[str] = None
    own_only: bool = False


# ── photo uploads ─────────────────────────────────────────────────────────────


class UploadStartRequest(CamelModel):
    entity_id: str = Field(..., min_length=1, max_length=128)
    sha256: str = Field(..., pattern=r"^[0-9a-fA-F]{64}$")
    byte_size: int = Field(..., gt=0)
    file_name: Optional[str] = Field(default=None, max_length=256)
    content_type: str = "image/jpeg"

    @field_validator("sha256")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.lower()


class UploadSession(CamelModel):
    upload_id: str
    chunk_size: int
    offset: int
    complete: Optional[bool] = None
    url: Optional[str] = None


class UploadStatus(CamelModel):
    offset: int
    chunk_size: int


class UploadOffset(CamelModel):
    offset: int


class UploadCompleteRequest(CamelModel):
    sha256: str = Field(..., pattern=r"^[0-9a-fA-F]{64}$")

    @field_validator("sha256")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.lower()


class UploadCompleteResponse(CamelModel):
    url: str


# ── review / records ──────────────────────────────────────────────────────────

RejectReason = Literal["wrong_class", "poor_photo", "bad_location", "duplicate", "other"]


class ReviewReason(CamelModel):
    kind: Literal["low_confidence", "gps_unverified", "heavy_edits", "duplicate"]
    confidence: Optional[float] = None
    accuracy_m: Optional[float] = None
    edited: Optional[int] = None
    total: Optional[int] = None
    distance_m: Optional[float] = None

    @model_serializer(mode="wrap")
    def _only_the_kinds_fields(self, handler: Any) -> dict[str, Any]:
        # Discriminated on `kind`: the fields of the other kinds are noise.
        return {k: v for k, v in handler(self).items() if v is not None}


class Enumerator(CamelModel):
    id: str
    name: str


class CaptureSummary(CamelModel):
    id: str
    category: Category
    title: str
    detail: Optional[str] = None
    asset_id: Optional[str] = None
    captured_at: str
    accuracy_m: float
    sync_status: Literal["pending", "uploading", "synced", "failed"] = "synced"
    flagged: bool
    captured_by: Optional[Enumerator] = None


class RecordPhoto(CamelModel):
    uri: Optional[str] = None


class CaptureLocation(CamelModel):
    latitude: float
    longitude: float
    accuracy: Optional[float] = None
    altitude: Optional[float] = None
    satellites: Optional[int] = None
    flags: list[LocationFlag] = Field(default_factory=list)


class DetectionAttribute(CamelModel):
    key: Literal[
        "material", "inclination", "estimatedAge", "estimatedSize",
        "estimatedHeight", "vegetationCover", "countInFrame", "distanceFromRoad",
    ]
    value: Optional[str] = None
    source: Literal["ai", "ar", "sensor", "gis", "user"]
    confidence: Optional[Literal["high", "medium", "low"]] = None


class CaptureRecord(CamelModel):
    id: str
    category: Category
    title: str
    asset_id: Optional[str] = None
    captured_at: str
    photos: list[RecordPhoto] = Field(default_factory=list)
    location: CaptureLocation
    attributes: list[DetectionAttribute] = Field(default_factory=list)
    statuses: list[AssetStatus] = Field(default_factory=list)
    suggested_statuses: list[AssetStatus] = Field(default_factory=list)
    functional: Literal["yes", "no", "unknown"] = "unknown"
    comment: str = ""
    #: pids of the observations that make up this capture.
    pole_ids: list[str] = Field(default_factory=list)
    captured_by: Optional[Enumerator] = None


class TeamRecord(CamelModel):
    summary: CaptureSummary
    record: CaptureRecord


class ReviewItem(CamelModel):
    #: Queue item id.
    id: str
    #: The capture this item reviews; the PATCH goes to this id.
    capture_id: Optional[str] = None
    category: Category
    title: str
    enumerator: str
    captured_at: str
    reason: ReviewReason


class ReviewBatchResponse(CamelModel):
    batch_id: str
    items: list[ReviewItem] = Field(default_factory=list)
    records: list[TeamRecord] = Field(default_factory=list)


class ReviewDecisionRequest(CamelModel):
    outcome: Literal["approved", "rejected"]
    reject_reason: Optional[RejectReason] = None
    decided_at: Optional[str] = None


class MyReviewStatus(CamelModel):
    capture_id: str
    state: Literal["waiting", "approved", "rejected"]
    reject_reason: Optional[RejectReason] = None
    decided_at: Optional[str] = None
