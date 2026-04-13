from __future__ import annotations

from pyiceberg.schema import Schema
from pyiceberg.types import (
    DoubleType,
    LongType,
    NestedField,
    StringType,
    TimestampType,
    IntegerType,
    BooleanType,
    ListType
)



from pyiceberg.schema import Schema
from pyiceberg.types import *

IMAGE_METADATA_SCHEMA = Schema(
    NestedField(1,  "image_id",        StringType(),    required=True),
    NestedField(2,  "observation_id",  StringType(),    required=True),
    NestedField(3,  "s3_uri",          StringType(),    required=True),
    NestedField(4,  "s3_key",          StringType(),    required=True),
    NestedField(5,  "content_type",    StringType(),    required=False),
    NestedField(6,  "size_bytes",      LongType(),      required=False),
    NestedField(7,  "width_px",        IntegerType(),   required=False),
    NestedField(8,  "height_px",       IntegerType(),   required=False),
    NestedField(9,  "sha256_hash",     StringType(),    required=False),
    NestedField(10, "uploaded_at",     TimestampType(), required=True),
)

OBSERVATIONS_ENRICHED_SCHEMA = Schema(
    NestedField(1,  "id",             StringType(),              required=True),
    NestedField(2,  "name",           StringType(),              required=True),
    NestedField(3,  "count",          LongType(),                required=False),
    NestedField(4,  "lat",            DoubleType(),              required=False),
    NestedField(5,  "long",           DoubleType(),              required=False),
    NestedField(6,  "region_name",    StringType(),              required=False),
    NestedField(7,  "comments",       StringType(),              required=False),
    NestedField(8,  "image_id",       StringType(),              required=False),
    NestedField(9,  "s3_uri",         StringType(),              required=False),
    NestedField(10, "image_width_px", IntegerType(),             required=False),
    NestedField(11, "image_height_px",IntegerType(),             required=False),
    NestedField(12, "has_image",      BooleanType(),             required=True),
    NestedField(13, "ml_labels",      ListType(14, StringType(), element_required=False), required=False),
    NestedField(15, "ingested_at",    TimestampType(),           required=True),
    NestedField(16, "source",         StringType(),              required=False),
)

# ── Iceberg schema ────────────────────────────────────────────────────────────

OBSERVATION_SCHEMA = Schema(
    NestedField(1,  "id",           StringType(),    required=True),
    NestedField(2,  "name",         StringType(),    required=True),
    NestedField(3,  "count",        LongType(),      required=False),
    NestedField(4,  "lat",          DoubleType(),    required=False),
    NestedField(5,  "long",         DoubleType(),    required=False),
    NestedField(6,  "image_path",   StringType(),    required=False),
    NestedField(7,  "comments",     StringType(),    required=False),
    NestedField(8,  "ingested_at",  TimestampType(), required=True),
)

# Partition spec: daily partitions on ingested_at (keeps Bronze files manageable)
from pyiceberg.partitioning import PartitionSpec, PartitionField
from pyiceberg.transforms import DayTransform

PARTITION_SPEC = PartitionSpec(
    PartitionField(source_id=8, field_id=1000, transform=DayTransform(), name="ingested_day")
)
