"""
FastAPI service — writes observation records to Apache Iceberg (Bronze layer)
and uploads images to AWS S3.

Dependencies:
    pip install fastapi uvicorn python-multipart boto3 pyiceberg pyarrow
                pydantic-settings python-dotenv

Environment variables (see .env.example):
    AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_REGION
    S3_BUCKET_NAME, S3_IMAGE_PREFIX
    ICEBERG_CATALOG_URI, ICEBERG_WAREHOUSE, ICEBERG_NAMESPACE
"""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timezone
from typing import Annotated

import pyarrow as pa
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import (
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
    Depends,
    APIRouter
)
from fastapi.responses import JSONResponse


from pydantic import BaseModel, Field
from smartai.auth.utils import get_current_user


from pyiceberg.types import *
from smartai.connectors.pipelines.fastapi_source import FastAPISource
from smartai.core.dependencies import get_settings
from smartai.core.settings import AppState



router = APIRouter(
    prefix="/observations",
    tags =["observation"],
    dependencies=[Depends(get_current_user)]
)

# ── Pydantic models ───────────────────────────────────────────────────────────

class ObservationRecord(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    count: int | None = None
    lat: float | None = None
    long: float | None = None
    image_path: str | None = None
    comments: str | None = None
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ObservationResponse(BaseModel):
    id: str
    image_path: str | None
    iceberg_snapshot_id: int
    message: str = "Record written successfully"


class BatchObservationRequest(BaseModel):
    records: list[ObservationRecord]


class HealthResponse(BaseModel):
    status: str
    catalog: str
    table: str
    s3_bucket: str

source = FastAPISource(name="ObservationsApiSource")

# ── Helpers ───────────────────────────────────────────────────────────────────

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/tiff"}
MAX_IMAGE_BYTES = 50 * 1024 * 1024  # 50 MB


def _upload_image_to_s3(file: UploadFile, record_id: str, app_state: AppState = Depends(get_settings)) -> str:
    """Upload image bytes to S3 and return the s3:// URI."""
    if file.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported image type: {file.content_type}. "
                   f"Allowed: {', '.join(ALLOWED_IMAGE_TYPES)}",
        )

    data = file.file.read()
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Image exceeds 50 MB limit ({len(data) / 1_048_576:.1f} MB).",
        )

    ext = (file.filename or "image.jpg").rsplit(".", 1)[-1].lower()
    date_prefix = datetime.now(timezone.utc).strftime("%Y/%m/%d")
    s3_key = f"{app_state.s3_settings.image_prefix}/{date_prefix}/{record_id}.{ext}"

    try:
        app_state.s3.put_object(
            Bucket=app_state.s3_settings.bucket_name,
            Key=s3_key,
            Body=io.BytesIO(data),
            ContentType=file.content_type,
            Metadata={"record-id": record_id},
        )
    except (BotoCoreError, ClientError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"S3 upload failed: {exc}",
        ) from exc

    return f"s3://{app_state.s3_settings.bucket_name}/{s3_key}"


def _write_to_iceberg(records: list[ObservationRecord], app_state: AppState = Depends(get_settings)) -> int:
    """Append records to the Iceberg table and return the new snapshot ID."""
    table = app_state.catalog.load_table(app_state.table_identifier)

    arrow_table = pa.table(
        {
            "id":          pa.array([r.id for r in records],          type=pa.string()),
            "name":        pa.array([r.name for r in records],        type=pa.string()),
            "count":       pa.array([r.count for r in records],       type=pa.int64()),
            "lat":         pa.array([r.lat for r in records],         type=pa.float64()),
            "long":        pa.array([r.long for r in records],        type=pa.float64()),
            "image_path":  pa.array([r.image_path for r in records],  type=pa.string()),
            "comments":    pa.array([r.comments for r in records],    type=pa.string()),
            "ingested_at": pa.array(
                [r.ingested_at.replace(tzinfo=None) for r in records],
                type=pa.timestamp("us"),
            ),
        }
    )

    table.append(arrow_table)
    return table.current_snapshot().snapshot_id  # type: ignore[union-attr]


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/health", response_model=HealthResponse, tags=["ops"])
def health(app_state: AppState = Depends(get_settings)):
    """Liveness check — verifies catalog and S3 are reachable."""
    try:
        app_state.catalog.load_table(app_state.table_identifier)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Iceberg unavailable: {exc}")
    return HealthResponse(
        status="ok"
    )


@router.post(
    "/observations",
    response_model=ObservationResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["ingest"],
    summary="Submit one observation with an optional image",
)
async def create_observation(
    name: Annotated[str, Form()],
    count: Annotated[int | None, Form()] = None,
    lat: Annotated[float | None, Form()] = None,
    long: Annotated[float | None, Form()] = None,
    comments: Annotated[str | None, Form()] = None,
    image: Annotated[UploadFile | None, File()] = None,
):
    """
    Accept a multipart/form-data request with observation fields and an
    optional image file. The image is stored in S3; its URI is embedded
    in the Iceberg record.
    """
    record = ObservationRecord(name=name, count=count, lat=lat, long=long, comments=comments)

    if image and image.filename:
        record.image_path = _upload_image_to_s3(image, record.id)

    snapshot_id = _write_to_iceberg([record])
    source.push(record)
    return ObservationResponse(
        id=record.id,
        image_path=record.image_path,
        iceberg_snapshot_id=snapshot_id,
    )


@router.post(
    "/observations/batch",
    response_model=list[ObservationResponse],
    status_code=status.HTTP_201_CREATED,
    tags=["ingest"],
    summary="Submit multiple observations without images (JSON body)",
)
async def create_observations_batch(payload: BatchObservationRequest):
    """
    Bulk-insert observations as a JSON array. Images must be uploaded
    separately via POST /observations or POST /observations/{id}/image.
    Ideal for Kafka consumer workers writing micro-batches.
    """
    if not payload.records:
        raise HTTPException(status_code=400, detail="records list must not be empty.")
    if len(payload.records) > 1000:
        raise HTTPException(status_code=400, detail="Maximum batch size is 1000 records.")

    snapshot_id = _write_to_iceberg(payload.records)

    return [
        ObservationResponse(
            id=r.id,
            image_path=r.image_path,
            iceberg_snapshot_id=snapshot_id,
        )
        for r in payload.records
    ]


@router.post(
    "/observations/{record_id}/image",
    response_model=ObservationResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["ingest"],
    summary="Attach an image to an existing record ID",
)
async def attach_image(
    record_id: str,
    image: Annotated[UploadFile, File()],
):
    """
    Upload an image for a record that was already written (e.g. via the
    batch endpoint). Writes a new Iceberg record containing only the ID
    and image_path; downstream Silver transforms should MERGE on ID.
    """
    image_path = _upload_image_to_s3(image, record_id)

    # Write a minimal update record — Silver layer merges on `id`
    update_record = ObservationRecord(id=record_id, name="__image_update__", image_path=image_path)
    snapshot_id = _write_to_iceberg([update_record])

    return ObservationResponse(
        id=record_id,
        image_path=image_path,
        iceberg_snapshot_id=snapshot_id,
    )


@router.delete(
    "/observations/{record_id}/image",
    tags=["ingest"],
    summary="Remove an image from S3 by record ID (by known S3 key pattern)",
)
async def delete_image(record_id: str, date: str, app_state: AppState = Depends(get_settings)):
    """
    Delete an image from S3. Provide the ISO date (YYYY-MM-DD) the image
    was uploaded on. Iceberg records are immutable; the deletion is
    soft-deleted at the Silver transform stage.

    Example: DELETE /observations/abc-123/image?date=2026-04-11
    """
    prefix = f"{app_state.s3_settings.image_prefix}/{date.replace('-', '/')}/{record_id}"
    try:
        resp = app_state.s3.list_objects_v2(Bucket=app_state.s3_settings.bucket_name, Prefix=prefix)
        objects = resp.get("Contents", [])
        if not objects:
            raise HTTPException(status_code=404, detail=f"No image found for record {record_id} on {date}")
        for obj in objects:
            app_state.s3.delete_object(Bucket=app_state.s3_settings.bucket_name, Key=obj["Key"])
    except (BotoCoreError, ClientError) as exc:
        raise HTTPException(status_code=502, detail=f"S3 delete failed: {exc}")

    return JSONResponse({"message": f"Deleted {len(objects)} object(s) for record {record_id}"})


@router.get(
    "/observations/table/snapshots",
    tags=["ops"],
    summary="List recent Iceberg snapshots for the Bronze table",
)
def list_snapshots(limit: int = 10, app_state: AppState = Depends(get_settings)):
    """Useful for debugging — shows recent Iceberg commits."""
    table = app_state.catalog.load_table(app_state.table_identifier)
    snapshots = table.metadata.snapshots or []
    recent = sorted(snapshots, key=lambda s: s.timestamp_ms, reverse=True)[:limit]
    return [
        {
            "snapshot_id": s.snapshot_id,
            "timestamp": datetime.fromtimestamp(s.timestamp_ms / 1000, tz=timezone.utc).isoformat(),
            "operation": s.summary.get("operation") if s.summary else None,
            "added_records": s.summary.get("added-records") if s.summary else None,
        }
        for s in recent
    ]