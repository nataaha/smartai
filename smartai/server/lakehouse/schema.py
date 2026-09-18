"""Request/response models and Iceberg table definitions for the lakehouse API.

The Iceberg schemas here are the single source of truth shared by the FastAPI
routes and the QuixStreams sinks. Gravitino owns the catalog metadata; these
definitions are only used to *create* a table when it does not exist yet and to
build PyArrow batches whose layout matches the table exactly.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Optional

import pyarrow as pa
from pydantic import BaseModel, ConfigDict, Field, field_validator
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


class CaptureMetadata(BaseModel):
    """JSON part of the multipart upload sent by the mobile app."""

    device_id: str = Field(..., min_length=1, max_length=128)
    asset_type: AssetType = AssetType.other
    asset_id: Optional[str] = Field(None, max_length=128)
    location: GeoPoint
    captured_at: datetime
    app_version: Optional[str] = Field(None, max_length=32)
    notes: Optional[str] = Field(None, max_length=1024)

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

    def kafka_key(self) -> bytes:
        # Partition by device so a device's captures stay ordered.
        return self.device_id.encode("utf-8")

    @classmethod
    def from_metadata(
        cls,
        *,
        capture_id: str,
        meta: CaptureMetadata,
        image_uri: str,
        image_key: str,
        image_bytes: int,
        image_sha256: str,
        content_type: str,
        ingested_at: Optional[datetime] = None,
    ) -> "ImageCaptureRecord":
        """Merge the request metadata with the S3 path of the stored image."""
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
        )


class IngestResponse(BaseModel):
    capture_id: str
    image_uri: str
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
    #: Presigned https URL for the image, when `include_image_urls` was requested.
    image_url: Optional[str] = None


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
