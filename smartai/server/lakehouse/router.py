"""Observation ingest and query API.

Two write paths share this router:

* **Synchronous** (`POST /observations`, `/observations/batch`) — the image goes to
  S3 and the record is appended straight to the Bronze Iceberg table.
* **Streaming** (`POST /observations/v1/stream`) — the image goes to S3 and the
  metadata, enriched with the S3 path and the GPS coordinates, is pushed to the
  QuixStreams `FastAPISource`. From there it flows onto the Kafka raw topic and is
  sinked into the Iceberg capture table on S3 by `IcebergBatchingSink`. Gravitino
  serves the Iceberg REST catalog that owns the schema.

One read path serves them back:

* `GET /observations/v1/stream` — ClickHouse reads the Iceberg files S3 already
  holds (via `icebergS3`/`icebergS3Cluster`, or a `DataLakeCatalog` database over
  Gravitino), materialises the new ones into its own ReplacingMergeTree sink table,
  and the filtered/paged query results are returned from there. See
  `smartai.connectors.sinks.clickhouse.IcebergClickHouseSync`.

The mobile app's sync contract sits on the same two paths (see
`smartai.server.lakehouse.service`): pushes go through `POST /v1/stream`, photos
through the resumable `/v1/uploads` flow into S3, and `/v1/changes`,
`/v1/review/batch` and `/v1/records/*` are answered from ClickHouse.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import mimetypes
import queue
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Annotated, Any, Iterator, Optional

from botocore.exceptions import BotoCoreError, ClientError
from clickhouse_connect.driver.exceptions import ClickHouseError, OperationalError
from fastapi import (
    APIRouter,
    File,
    Form,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from smartai.connection.storage_manager import AWSS3Manager
from smartai.connectors.sinks.lakehouse import LakehouseStreamService
from smartai.core.dependencies import (
    AppStateDepends,
    IcebergClickHouseDepends,
    LakehouseStreamDepends,
    S3Depends,
    SettingsDepends,
)
from smartai.core.settings import AppState
from smartai.server.lakehouse.dependencies import (
    CAPTURE,
    READ_TEAM,
    REVIEW,
    ObservationSyncDepends,
    ObserverDepends,
    require,
)
from smartai.server.lakehouse.schema import (
    OBSERVATION_TABLE_SPEC,
    CaptureMetadata,
    CaptureQueryParams,
    CaptureRow,
    ChangesPage,
    ImageCaptureRecord,
    IngestResponse,
    MyReviewStatus,
    ReviewBatchResponse,
    ReviewDecisionRequest,
    StreamQueryResponse,
    SyncStats,
    TeamRecord,
    UploadCompleteRequest,
    UploadCompleteResponse,
    UploadOffset,
    UploadSession,
    UploadStartRequest,
    UploadStatus,
)
from smartai.server.lakehouse.service import Observer, capture_id_for
from smartai.core.state import StateUnavailable

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/observations",
    tags=["observation"],
    # dependencies=[Depends(get_current_user)]
)

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp", "image/tiff"}

#: React Native sometimes labels a multipart file part generically; the filename
#: still carries the real extension, so fall back to guessing from it.
GENERIC_CONTENT_TYPES = {"", "application/octet-stream", "binary/octet-stream"}

# ── Pydantic models ───────────────────────────────────────────────────────────


class ObservationRecord(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    count: int | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    long: float | None = Field(default=None, ge=-180, le=180)
    image_path: str | None = None
    comments: str | None = None
    ingested_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ObservationResponse(BaseModel):
    id: str
    image_path: str | None = None
    iceberg_snapshot_id: int | None = None
    message: str = "Record written successfully"


class BatchObservationRequest(BaseModel):
    records: list[ObservationRecord]


class HealthResponse(BaseModel):
    status: str
    catalog: str
    table: str
    s3_bucket: str
    stream: str


# ── Helpers ───────────────────────────────────────────────────────────────────


def _content_type_of(image: UploadFile) -> Optional[str]:
    """The part's declared type, or the one implied by its filename."""
    content_type = (image.content_type or "").lower().split(";")[0].strip()
    if content_type in GENERIC_CONTENT_TYPES and image.filename:
        guessed, _encoding = mimetypes.guess_type(image.filename)
        return guessed
    return content_type or None


def _require_image_type(content_type: Optional[str]) -> str:
    if (content_type or "").lower() not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported image type: {content_type}. "
            f"Allowed: {', '.join(sorted(ALLOWED_IMAGE_TYPES))}",
        )
    return (content_type or "").lower()


async def _read_image(image: UploadFile, max_bytes: int) -> bytes:
    """Read the upload, rejecting anything over the configured size limit."""
    if image.size is not None and image.size > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Image exceeds the {max_bytes / 1_048_576:.0f} MB limit.",
        )
    data = await image.read()
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty image.")
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Image exceeds the {max_bytes / 1_048_576:.0f} MB limit "
            f"({len(data) / 1_048_576:.1f} MB).",
        )
    return data


async def _upload_image(
    s3: AWSS3Manager,
    image: UploadFile,
    record_id: str,
    data: bytes,
    *,
    device_id: str = "observations",
    **metadata: str,
) -> tuple[str, str]:
    """Store the image in S3; returns `(s3_uri, s3_key)`."""
    content_type = _require_image_type(_content_type_of(image))
    key = s3.build_key(device_id, record_id, content_type)
    try:
        uri = await s3.put(key, data, content_type, record_id=record_id, **metadata)
    except (BotoCoreError, ClientError) as exc:
        logger.exception("S3 upload failed for %s", key)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"S3 upload failed: {exc}",
        ) from exc
    return uri, key


def _append_observations(app_state: AppState, records: list[ObservationRecord]) -> Optional[int]:
    """Append records to the Bronze Iceberg table; returns the new snapshot id."""
    if app_state.catalog is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Iceberg catalog is not available; check the lakehouse configuration.",
        )
    table = app_state.catalog.load_table(app_state.table_identifier)
    arrow_table = OBSERVATION_TABLE_SPEC.to_arrow([r.model_dump(mode="json") for r in records])
    table.append(arrow_table)
    snapshot = table.current_snapshot()
    return snapshot.snapshot_id if snapshot else None


async def _write_to_iceberg(
    app_state: AppState, records: list[ObservationRecord]
) -> Optional[int]:
    # PyIceberg is blocking; keep it off the event loop.
    return await asyncio.to_thread(_append_observations, app_state, records)


def _require_stream(stream: Optional[LakehouseStreamService]) -> LakehouseStreamService:
    if stream is None or not stream.ensure_running():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Lakehouse streaming pipeline is not running.",
        )
    return stream


def _parse_json(raw: Optional[str]) -> dict[str, Any]:
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="metadata is required (JSON-encoded CaptureMetadata, "
            "sent as a form field or a query parameter).",
        )
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="metadata must be a JSON object.",
        )
    return data


def _parse_metadata(data: dict[str, Any]) -> CaptureMetadata:
    try:
        return CaptureMetadata.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


def _is_observation(data: dict[str, Any]) -> bool:
    """The mobile sync shape (a versioned observation), not the canonical capture."""
    return bool(data.get("pid") or data.get("updatedAt"))


@contextmanager
def _backend_errors() -> Iterator[None]:
    """Map infrastructure failures onto statuses the client retries (5xx)."""
    try:
        yield
    except StateUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except (ClickHouseError, OperationalError) as exc:
        logger.exception("ClickHouse query failed")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"ClickHouse unavailable: {exc}",
        ) from exc


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.get("/health", response_model=HealthResponse, tags=["ops"])
async def health(
    app_state: AppStateDepends,
    s3: S3Depends,
    stream: LakehouseStreamDepends,
) -> HealthResponse:
    """Liveness check — verifies the Iceberg catalog and S3 are reachable."""
    if app_state.catalog is None:
        raise HTTPException(status_code=503, detail="Iceberg catalog is not configured.")
    try:
        await asyncio.to_thread(app_state.catalog.load_table, app_state.table_identifier)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Iceberg unavailable: {exc}") from exc

    return HealthResponse(
        status="ok",
        catalog=str(app_state.catalog.name),
        table=".".join(app_state.table_identifier),
        s3_bucket=s3.bucket,
        stream="running" if (stream is not None and stream.running) else "stopped",
    )


@router.post(
    "/",
    response_model=ObservationResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["ingest"],
    summary="Submit one observation with an optional image",
)
async def create_observation(
    app_state: AppStateDepends,
    s3: S3Depends,
    settings: SettingsDepends,
    name: Annotated[str, Form()],
    count: Annotated[int | None, Form()] = None,
    lat: Annotated[float | None, Form()] = None,
    long: Annotated[float | None, Form()] = None,
    comments: Annotated[str | None, Form()] = None,
    image: Annotated[UploadFile | None, File()] = None,
) -> ObservationResponse:
    """
    Accept a multipart/form-data request with observation fields and an
    optional image file. The image is stored in S3; its URI is embedded
    in the Iceberg record together with the GPS coordinates.
    """
    record = ObservationRecord(name=name, count=count, lat=lat, long=long, comments=comments)

    if image and image.filename:
        data = await _read_image(image, settings.max_image_bytes)
        record.image_path, _key = await _upload_image(s3, image, record.id, data)

    snapshot_id = await _write_to_iceberg(app_state, [record])

    return ObservationResponse(
        id=record.id,
        image_path=record.image_path,
        iceberg_snapshot_id=snapshot_id,
    )


@router.post(
    "/batch",
    response_model=list[ObservationResponse],
    status_code=status.HTTP_201_CREATED,
    tags=["ingest"],
    summary="Submit multiple observations without images (JSON body)",
)
async def create_observations_batch(
    app_state: AppStateDepends,
    payload: BatchObservationRequest,
) -> list[ObservationResponse]:
    """
    Bulk-insert observations as a JSON array. Images must be uploaded
    separately via POST /observations or POST /observations/{id}/image.
    Ideal for Kafka consumer workers writing micro-batches.
    """
    if not payload.records:
        raise HTTPException(status_code=400, detail="records list must not be empty.")
    if len(payload.records) > 1000:
        raise HTTPException(status_code=400, detail="Maximum batch size is 1000 records.")

    snapshot_id = await _write_to_iceberg(app_state, payload.records)

    return [
        ObservationResponse(
            id=r.id,
            image_path=r.image_path,
            iceberg_snapshot_id=snapshot_id,
        )
        for r in payload.records
    ]


@router.post(
    "/{record_id}/image",
    response_model=ObservationResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["ingest"],
    summary="Attach an image to an existing record ID",
)
async def attach_image(
    app_state: AppStateDepends,
    s3: S3Depends,
    settings: SettingsDepends,
    record_id: str,
    image: Annotated[UploadFile, File()],
) -> ObservationResponse:
    """
    Upload an image for a record that was already written (e.g. via the
    batch endpoint). Writes a new Iceberg record containing only the ID
    and image_path; downstream Silver transforms should MERGE on ID.
    """
    data = await _read_image(image, settings.max_image_bytes)
    image_path, _key = await _upload_image(s3, image, record_id, data)

    # Write a minimal update record — Silver layer merges on `id`
    update_record = ObservationRecord(
        id=record_id, name="__image_update__", image_path=image_path
    )
    snapshot_id = await _write_to_iceberg(app_state, [update_record])

    return ObservationResponse(
        id=record_id,
        image_path=image_path,
        iceberg_snapshot_id=snapshot_id,
    )


@router.delete(
    "/{record_id}/image",
    tags=["ingest"],
    summary="Remove an image from S3 by record ID (by known S3 key pattern)",
)
async def delete_image(s3: S3Depends, record_id: str, date: str, device_id: str = "observations"):
    """
    Delete an image from S3. Provide the ISO date (YYYY-MM-DD) the image
    was uploaded on. Iceberg records are immutable; the deletion is
    soft-deleted at the Silver transform stage.

    Example: DELETE /observations/abc-123/image?date=2026-04-11
    """
    prefix_root = s3.image_prefix.strip("/")
    head = f"{prefix_root}/" if prefix_root else ""
    prefix = f"{head}raw/{date.replace('-', '/')}/{device_id}/{record_id}"
    try:
        deleted = await s3.delete_prefix(prefix)
    except (BotoCoreError, ClientError) as exc:
        raise HTTPException(status_code=502, detail=f"S3 delete failed: {exc}") from exc

    if not deleted:
        raise HTTPException(
            status_code=404, detail=f"No image found for record {record_id} on {date}"
        )

    return JSONResponse({"message": f"Deleted {deleted} object(s) for record {record_id}"})


@router.get(
    "/table/snapshots",
    tags=["ops"],
    summary="List recent Iceberg snapshots for the Bronze table",
)
async def list_snapshots(app_state: AppStateDepends, limit: int = 10) -> list[dict[str, Any]]:
    """Useful for debugging — shows recent Iceberg commits."""
    if app_state.catalog is None:
        raise HTTPException(status_code=503, detail="Iceberg catalog is not configured.")
    table = await asyncio.to_thread(app_state.catalog.load_table, app_state.table_identifier)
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


async def _store_capture_image(
    s3: AWSS3Manager,
    image: UploadFile,
    capture_id: str,
    device_id: str,
    max_bytes: int,
) -> dict[str, Any]:
    """Read, guard and store a posted image; returns the record's image columns."""
    content_type = _require_image_type(_content_type_of(image))
    data = await _read_image(image, max_bytes)
    image_sha256 = hashlib.sha256(data).hexdigest()
    # Keyed by day/device/capture, so a retry overwrites its own object.
    image_uri, image_key = await _upload_image(
        s3, image, capture_id, data, device_id=device_id, sha256=image_sha256
    )
    return {
        "image_uri": image_uri,
        "image_key": image_key,
        "image_bytes": len(data),
        "image_sha256": image_sha256,
        "content_type": content_type,
    }


@router.post(
    "/v1/stream",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["ingest"],
    summary="Stream an image capture: S3 upload + Kafka -> Iceberg",
)
async def ingest_capture(
    response: Response,
    s3: S3Depends,
    settings: SettingsDepends,
    stream: LakehouseStreamDepends,
    sync_service: ObservationSyncDepends,
    observer: Annotated[Observer, Depends(require(CAPTURE))],
    image: Annotated[UploadFile | None, File(description="The captured image")] = None,
    metadata: Annotated[
        Optional[str], Form(description="JSON-encoded CaptureMetadata or Observation")
    ] = None,
    metadata_query: Annotated[
        Optional[str],
        Query(alias="metadata", description="JSON-encoded CaptureMetadata (query alternative)"),
    ] = None,
    idempotency_key: Annotated[
        Optional[str],
        Header(alias="Idempotency-Key", description="Makes a retried sync update, not duplicate"),
    ] = None,
) -> IngestResponse:
    """Upload the image to S3, then stream the enriched metadata to the lakehouse.

    The request is `multipart/form-data`: a `metadata` field holding the JSON
    record (either the canonical `CaptureMetadata` shape or the flat, camelCase
    one the surveyor app sends — see `CaptureMetadata`) and, optionally, an
    `image` file part. The mobile client omits the image when it syncs a deletion
    or can no longer find the photo, so a metadata-only request is accepted and
    streamed with empty image fields.

    A mobile **observation** (it carries `pid`/`updatedAt`) is a versioned
    document: insert, update and delete (a tombstone) all come through here.
    A seen `Idempotency-Key` returns 200 and changes nothing; an incoming version
    the stored one already dominates is kept out (200); anything else is stored,
    field-merged when the clocks are concurrent, and given a new `seq` so it
    appears in `GET /v1/changes`. Photos arrive separately via `/v1/uploads`.

    The record published downstream carries the GPS coordinates from the request
    plus the `s3://` path of the stored image — the bytes themselves never touch
    Kafka.
    """
    # 1. Refuse early when the pipeline is down, so no orphaned image lands in S3.
    _require_stream(stream)

    # 2. Parse metadata (form field wins over the query parameter).
    data = _parse_json(metadata or metadata_query)
    has_image = image is not None and bool(image.filename)

    if _is_observation(data):
        async def write_image(capture_id: str) -> Optional[dict[str, Any]]:
            if not has_image:
                return None
            device_id = str(data.get("deviceId") or data.get("device_id") or "observations")
            return await _store_capture_image(
                s3, image, capture_id, device_id, settings.max_image_bytes
            )

        with _backend_errors():
            result = await sync_service.push(
                data,
                observer=observer,
                idempotency_key=idempotency_key,
                write_image=write_image,
            )
        response.status_code = result.status_code
        return result.response

    meta = _parse_metadata(data)
    capture_id = capture_id_for(meta, idempotency_key)

    # 3. Read, guard and store the image — when the request carries one at all.
    image_fields: dict[str, Any] = {}
    if has_image:
        image_fields = await _store_capture_image(
            s3, image, capture_id, meta.device_id, settings.max_image_bytes
        )
    image_key = image_fields.get("image_key", "")

    # 4. Build the canonical record: metadata + GPS + S3 path.
    record = ImageCaptureRecord.from_metadata(capture_id=capture_id, meta=meta, **image_fields)

    # 5. Hand it to the QuixStreams source; the sink appends it to Iceberg.
    try:
        _require_stream(stream)
        stream.push(record)
    except (HTTPException, queue.Full) as exc:
        # The record never made it downstream; don't leave the image behind.
        if image_key:
            try:
                await s3.delete(image_key)
            except (BotoCoreError, ClientError):
                logger.exception("failed to remove orphaned image %s", image_key)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Ingest buffer is full; retry shortly.",
        ) from exc

    return IngestResponse(
        capture_id=capture_id,
        image_uri=record.image_uri or None,
        client_id=meta.asset_id,
    )


async def _attach_image_urls(
    s3: AWSS3Manager, rows: list[dict[str, Any]], ttl_seconds: int
) -> None:
    """Add a short-lived presigned https URL to each row, in place."""
    for row in rows:
        key = row.get("image_key") or s3.key_from_uri(row.get("image_uri") or "")
        if key:
            row["image_url"] = await s3.presigned_url(key, expires_in=ttl_seconds)


@router.get(
    "/v1/stream",
    response_model=StreamQueryResponse,
    tags=["ingest query"],
    summary=(
        "Stream s3 uploaded Iceberg files (for images and metadata), and "
        "automatically sink it to clickhouse sink, then expose the query results "
        "from Clickhouse Sink on this route"
    ),
)
async def query_capture_stream(
    sync: IcebergClickHouseDepends,
    s3: S3Depends,
    settings: SettingsDepends,
    params: Annotated[CaptureQueryParams, Query()],
) -> StreamQueryResponse:
    """Query the captures streamed into the lakehouse.

    Every parameter is optional — with none of them, the newest 50 captures come
    back. The request first materialises whatever Iceberg files S3 has gained since
    the last run into the ClickHouse sink table (throttled by
    `clickhouse.sync_min_interval`; `refresh=true` forces it, `sync=false` skips it
    and serves what is already materialised), then reads the page back out of that
    table.
    """
    try:
        stats = (
            await sync.sync(force=params.refresh)
            if params.sync
            else SyncStats(ran=False, skipped_reason="sync=false")
        )
        rows, total = await sync.query(params)
    except (ClickHouseError, OperationalError) as exc:
        logger.exception("ClickHouse query failed for %s", sync.table)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"ClickHouse unavailable: {exc}",
        ) from exc

    if params.include_image_urls and rows:
        await _attach_image_urls(s3, rows, settings.clickhouse.image_url_ttl_seconds)

    limit = min(params.limit, settings.clickhouse.max_page_size)
    return StreamQueryResponse(
        items=[CaptureRow.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=params.offset,
        has_more=params.offset + len(rows) < total,
        source=sync.describe_source(),
        table=sync.table,
        sync=stats,
    )


# ── Mobile sync: pull, photo uploads, review ──────────────────────────────────
#
# Every GET below is answered from the ClickHouse serving table; none reads S3.


@router.get(
    "/v1/changes",
    response_model=ChangesPage,
    tags=["sync"],
    summary="Delta pull: observations and tombstones changed after a cursor",
)
async def pull_changes(
    service: ObservationSyncDepends,
    observer: ObserverDepends,
    cursor: Annotated[Optional[str], Query(description="Opaque; omit on first sync")] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> ChangesPage:
    """Up to `limit` changes after `cursor`, oldest first, latest version per `pid`.

    `nextCursor` echoes the cursor sent when nothing changed; `hasMore` asks the
    client to pull again straight away. Scope: the caller's own records plus
    their organisation's.
    """
    with _backend_errors():
        return await service.changes(observer=observer, cursor=cursor, limit=limit)


@router.post(
    "/v1/uploads",
    response_model=UploadSession,
    response_model_exclude_none=True,
    tags=["sync"],
    summary="Start (or resume, or deduplicate) a resumable photo upload",
)
async def start_photo_upload(
    body: UploadStartRequest,
    service: ObservationSyncDepends,
    observer: ObserverDepends,
) -> UploadSession:
    """A photo the server already has (same sha256) is linked to `entityId` and
    reported complete; an unfinished session for the same `(entityId, sha256)` is
    resumed from its offset."""
    with _backend_errors():
        return await service.start_upload(body)


@router.get(
    "/v1/uploads/{upload_id}",
    response_model=UploadStatus,
    tags=["sync"],
    summary="Resume point of an upload session (404 once it has expired)",
)
async def photo_upload_status(
    upload_id: str, service: ObservationSyncDepends, observer: ObserverDepends
) -> UploadStatus:
    with _backend_errors():
        return await service.upload_status(upload_id)


@router.put(
    "/v1/uploads/{upload_id}/chunks",
    response_model=UploadOffset,
    tags=["sync"],
    summary="Append one chunk (application/octet-stream + Content-Range)",
)
async def put_photo_chunk(
    upload_id: str,
    request: Request,
    service: ObservationSyncDepends,
    observer: ObserverDepends,
    content_range: Annotated[Optional[str], Header(alias="Content-Range")] = None,
) -> UploadOffset:
    """A chunk overlapping bytes already held (its response was lost) answers 200
    with the current offset and only the new tail is written; 409 is kept for a
    chunk that starts past the offset."""
    body = await request.body()
    with _backend_errors():
        return UploadOffset(offset=await service.write_chunk(upload_id, content_range, body))


@router.post(
    "/v1/uploads/{upload_id}/complete",
    response_model=UploadCompleteResponse,
    tags=["sync"],
    summary="Verify the assembled photo, store it in S3 and link it to its observation",
)
async def complete_photo_upload(
    upload_id: str,
    body: UploadCompleteRequest,
    service: ObservationSyncDepends,
    observer: ObserverDepends,
) -> UploadCompleteResponse:
    """400 when the byte count or sha256 does not match; calling it again on a
    finished session returns the same URL."""
    with _backend_errors():
        return await service.complete_upload(upload_id, body.sha256)


@router.get(
    "/v1/review/batch",
    response_model=ReviewBatchResponse,
    tags=["review"],
    summary="Next captures routed to this supervisor, with full records for offline review",
)
async def review_batch(
    service: ObservationSyncDepends,
    observer: Annotated[Observer, Depends(require(REVIEW))],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ReviewBatchResponse:
    with _backend_errors():
        return await service.review_batch(observer, limit)


@router.patch(
    "/v1/stream/{capture_id}/review",
    tags=["review"],
    summary="Record a supervisor's decision on a capture",
)
async def review_capture(
    capture_id: str,
    body: ReviewDecisionRequest,
    service: ObservationSyncDepends,
    observer: Annotated[Observer, Depends(require(REVIEW))],
    idempotency_key: Annotated[Optional[str], Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    """409 when another supervisor already decided; a replay with the same
    `Idempotency-Key` returns 200."""
    with _backend_errors():
        return await service.decide(
            capture_id, body, observer=observer, idempotency_key=idempotency_key
        )


@router.get(
    "/v1/records/mine",
    response_model=list[MyReviewStatus],
    response_model_exclude_none=True,
    tags=["review"],
    summary="Where the caller's own routed captures stand",
)
async def my_records(
    service: ObservationSyncDepends, observer: ObserverDepends
) -> list[MyReviewStatus]:
    with _backend_errors():
        return await service.my_records(observer)


@router.get(
    "/v1/records/team",
    response_model=list[TeamRecord],
    tags=["review"],
    summary="Every capture of the supervisor's team (last `records_window_days`)",
)
async def team_records(
    service: ObservationSyncDepends,
    observer: Annotated[Observer, Depends(require(READ_TEAM))],
) -> list[TeamRecord]:
    with _backend_errors():
        return await service.team_records(observer)
