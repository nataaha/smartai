"""Mobile sync: observation push/pull, resumable photo uploads, supervisor review.

Where things live
-----------------
* **Observation data** takes the same path as every other capture: the API pushes
  an :class:`ImageCaptureRecord` onto the QuixStreams source -> Kafka -> Iceberg on
  S3 -> ClickHouse. Every GET the app makes is answered from ClickHouse
  (:class:`IcebergClickHouseSync`); none of them reads S3.
* **Photos** go to S3 only, content-addressed by sha256, under a prefix of their
  own. A row carries the photo's URL, never its bytes.
* **Write-side bookkeeping** (idempotency keys, `seq`, the latest version of each
  `pid` for the conflict check, upload sessions, review decisions) lives in the
  :class:`StateStore`, because the stream is asynchronous and a write has to settle
  these before it returns.

Versions and `seq`
------------------
Every accepted write gets a new `seq` from the state store, so it shows up in
`/changes`. Attaching a photo or a review decision to an observation re-pushes its
latest row with the same `capture_id` and `seq`: ClickHouse's ReplacingMergeTree
keeps the newer copy, and devices are not sent the unchanged document again.

A `seq` can reach ClickHouse after a higher one (different Kafka partitions commit
independently). `/changes` therefore never serves past the lowest `seq` still in
flight, so a cursor cannot skip a change that has not landed yet.
"""

from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, status
from pydantic import ValidationError

from smartai.connection.storage_manager import AWSS3Manager
from smartai.connectors.sinks.clickhouse import IcebergClickHouseSync
from smartai.connectors.sinks.lakehouse import LakehouseStreamService
from smartai.core.settings import Settings
from smartai.server.lakehouse.conflict import resolve
from smartai.server.lakehouse.records import (
    Capture,
    capture_group_of,
    enumerator_of,
    group_captures,
    review_reason,
    row_doc,
    team_record,
    title_of,
)
from smartai.server.lakehouse.schema import (
    AssetType,
    CaptureMetadata,
    ChangesPage,
    ImageCaptureRecord,
    IngestResponse,
    MyReviewStatus,
    Observation,
    ObservationScope,
    ReviewBatchResponse,
    ReviewDecisionRequest,
    ReviewItem,
    TeamRecord,
    UploadCompleteResponse,
    UploadSession,
    UploadStartRequest,
    UploadStatus,
    iso_to_ms,
    ms_to_iso,
)
from smartai.core.state import StateStore

logger = logging.getLogger(__name__)

#: Namespace for deriving a stable `capture_id` from a client-supplied key.
CAPTURE_NAMESPACE = uuid.UUID("6f2b0e3a-4f1e-5a7d-9c11-2f4d0a7b8c31")

#: Client-local fields, never stored.
_CLIENT_LOCAL_KEYS = ("synced", "syncedAt", "imageUri")

#: Image columns carried from one version of an observation to the next.
_IMAGE_FIELDS = ("image_uri", "image_key", "image_bytes", "image_sha256", "content_type", "photo_url")
_REVIEW_FIELDS = ("review_state", "reject_reason", "decided_at", "decided_by")

_CONTENT_RANGE = re.compile(r"^\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$")

# State-store keys.
_SEQ = "seq"
_PENDING = "pending"


def _idem_key(key: str) -> str:
    return f"idem:{key}"


def _head_key(pid: str) -> str:
    return f"head:{pid}"


def _photo_link_key(pid: str) -> str:
    return f"photo-link:{pid}"


def _photo_key(sha256: str) -> str:
    return f"photo:{sha256}"


def _upload_key(upload_id: str) -> str:
    return f"upload:{upload_id}"


def _upload_index_key(entity_id: str, sha256: str) -> str:
    return f"upload-by:{entity_id}:{sha256}"


def _decision_key(capture_id: str) -> str:
    return f"review:decision:{capture_id}"


def _review_idem_key(key: str) -> str:
    return f"review:idem:{key}"


def _served_key(sub: str) -> str:
    return f"review:served:{sub}"


def capture_id_for(meta: CaptureMetadata, idempotency_key: Optional[str]) -> str:
    """Stable id for a capture, so a retried sync updates instead of duplicating.

    The client's `Idempotency-Key` header is used when it sends one; otherwise the
    device id plus the asset id and capture time identify the same capture across
    retries. Both the S3 key and the ClickHouse serving table
    (`ReplacingMergeTree` keyed on `capture_id`) then collapse the repeat onto the
    row already there. With nothing to key on, each request is its own capture.
    """
    seed = idempotency_key or (
        f"{meta.asset_id}:{meta.captured_at.isoformat()}" if meta.asset_id else None
    )
    if not seed:
        return str(uuid.uuid4())
    return str(uuid.uuid5(CAPTURE_NAMESPACE, f"{meta.device_id}:{seed}"))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _unavailable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)


@dataclass(frozen=True)
class Observer:
    """The authenticated caller, reduced to what the sync endpoints check."""

    sub: str
    name: str
    org: Optional[str]
    permissions: frozenset[str]
    is_admin: bool = False
    enforce: bool = True

    def can(self, permission: str) -> bool:
        if not self.enforce or self.is_admin:
            return True
        return permission in self.permissions or "records:*" in self.permissions

    @property
    def is_supervisor(self) -> bool:
        return self.can("records:review")

    def scope(self, *, own_only: bool = False) -> ObservationScope:
        return ObservationScope(sub=self.sub, org=self.org, own_only=own_only)


@dataclass
class PushResult:
    status_code: int
    response: IngestResponse


#: Uploads the request's image (if any) under the given capture id and returns
#: the image columns, or None when the request carried no image.
ImageWriter = Callable[[str], Awaitable[Optional[dict[str, Any]]]]


class ObservationSyncService:
    def __init__(
        self,
        *,
        state: StateStore,
        clickhouse: IcebergClickHouseSync,
        stream: Optional[LakehouseStreamService],
        s3: AWSS3Manager,
        settings: Settings,
    ) -> None:
        self.state = state
        self.clickhouse = clickhouse
        self.stream = stream
        self.s3 = s3
        self.settings = settings
        self.config = settings.observations

    # ── plumbing ─────────────────────────────────────────────────────────────

    def _lock(self, name: str):
        return self.state.lock(name, timeout=self.config.lock_timeout_seconds)

    def _publish(self, record: ImageCaptureRecord) -> None:
        """Hand a record to the stream; 503 (retryable) when it cannot take it."""
        if self.stream is None or not self.stream.ensure_running():
            raise _unavailable("Lakehouse streaming pipeline is not running.")
        try:
            self.stream.push(record)
        except queue.Full as exc:
            raise _unavailable("Ingest buffer is full; retry shortly.") from exc

    async def _materialise(self) -> None:
        """Pull new Iceberg rows into ClickHouse before reading (throttled)."""
        await self.clickhouse.sync()

    async def load_head(self, pid: str) -> Optional[ImageCaptureRecord]:
        """Latest stored version of `pid`: the state store, else ClickHouse."""
        cached = await self.state.get_json(_head_key(pid))
        if cached is not None:
            return ImageCaptureRecord.model_validate(cached)
        try:
            rows = await self.clickhouse.latest_observations(
                pids=[pid], include_deleted=True, limit=1
            )
        except Exception:
            # Only reached when the cache has lost this pid; a ClickHouse outage
            # must not stop ingestion of new records, which are the common case.
            logger.warning("could not read %s back from ClickHouse", pid, exc_info=True)
            return None
        if not rows:
            return None
        row = dict(rows[0])
        row["deleted"] = bool(row.get("deleted"))
        return ImageCaptureRecord.model_validate(row)

    async def _save_head(self, record: ImageCaptureRecord) -> None:
        assert record.pid
        await self.state.set_json(
            _head_key(record.pid),
            record.model_dump(mode="json"),
            ttl=self.config.head_ttl_seconds,
        )

    async def _republish(self, head: ImageCaptureRecord, **changes: Any) -> ImageCaptureRecord:
        """Re-push the latest version with `changes`; same capture_id and seq."""
        record = head.model_copy(update={**changes, "ingested_at": _now()})
        self._publish(record)
        await self._save_head(record)
        return record

    # ── push ─────────────────────────────────────────────────────────────────

    async def push(
        self,
        raw: dict[str, Any],
        *,
        observer: Observer,
        idempotency_key: Optional[str],
        write_image: Optional[ImageWriter] = None,
    ) -> PushResult:
        """Insert, update or delete one observation (`POST /observations/v1/stream`)."""
        try:
            observation = Observation.model_validate(raw)
        except ValidationError as exc:
            raise _unprocessable(str(exc)) from exc

        if idempotency_key:
            seen = await self.state.get_json(_idem_key(idempotency_key))
            if seen is not None:
                return PushResult(status.HTTP_200_OK, IngestResponse(**seen))

        async with self._lock(f"pid:{observation.pid}"):
            if idempotency_key:
                seen = await self.state.get_json(_idem_key(idempotency_key))
                if seen is not None:
                    return PushResult(status.HTTP_200_OK, IngestResponse(**seen))

            head = await self.load_head(observation.pid)
            if head and head.captured_by and head.captured_by != observer.sub and not observer.is_supervisor:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This record belongs to another user.",
                )

            incoming = observation.model_dump(by_alias=True, exclude_unset=True, mode="json")
            incoming["pid"] = observation.pid
            incoming["vc"] = observation.vc
            for key in _CLIENT_LOCAL_KEYS:
                incoming.pop(key, None)
            stored_doc = row_doc(head.model_dump()) if head else None

            resolution, doc = resolve(stored_doc or None, incoming)
            if resolution == "keep":
                assert head is not None
                response = IngestResponse(
                    capture_id=head.capture_id, client_id=observation.pid, status="stale"
                )
                await self._remember(idempotency_key, response)
                return PushResult(status.HTTP_200_OK, response)

            # Authorship comes from the token. A supervisor editing someone
            # else's record keeps the original author.
            doc["capturedBy"] = (head.captured_by if head else None) or observer.sub
            record = await self._build_record(
                doc, head, observer, idempotency_key, write_image
            )

            try:
                self._publish(record)
            except HTTPException:
                await self.state.zrem(_PENDING, str(record.seq))
                if record.image_key and (not head or record.image_key != head.image_key):
                    await self._discard_image(record.image_key)
                raise

            await self._save_head(record)
            await self.state.delete(_photo_link_key(observation.pid))
            response = IngestResponse(
                capture_id=record.capture_id,
                image_uri=record.image_uri or None,
                client_id=observation.pid,
                status="merged" if resolution == "merge" else "accepted",
            )
            await self._remember(idempotency_key, response)
            return PushResult(status.HTTP_202_ACCEPTED, response)

    async def _remember(self, idempotency_key: Optional[str], response: IngestResponse) -> None:
        if idempotency_key:
            await self.state.set_json(
                _idem_key(idempotency_key),
                response.model_dump(mode="json"),
                ttl=self.config.idempotency_ttl_seconds,
            )

    async def _discard_image(self, key: str) -> None:
        try:
            await self.s3.delete(key)
        except (BotoCoreError, ClientError):
            logger.exception("failed to remove orphaned image %s", key)

    async def _build_record(
        self,
        doc: dict[str, Any],
        head: Optional[ImageCaptureRecord],
        observer: Observer,
        idempotency_key: Optional[str],
        write_image: Optional[ImageWriter],
    ) -> ImageCaptureRecord:
        """The row for a new version: the canonical capture columns + the sync ones."""
        meta_input = dict(doc)
        if meta_input.get("latitude") is None or meta_input.get("longitude") is None:
            # A tombstone carries no position; keep the last known one (the
            # columns are required), or 0/0 for a record never seen with one.
            meta_input["latitude"] = head.lat if head else 0.0
            meta_input["longitude"] = head.lon if head else 0.0
        label = str(doc.get("label") or "").lower()
        if not meta_input.get("assetType") and label in AssetType._value2member_map_:
            meta_input["assetType"] = label
        try:
            meta = CaptureMetadata.model_validate(meta_input)
        except ValidationError as exc:
            raise _unprocessable(str(exc)) from exc

        capture_id = capture_id_for(meta, idempotency_key)
        image = await write_image(capture_id) if write_image else None
        if image is None:
            if head is not None:
                image = {field: getattr(head, field) for field in _IMAGE_FIELDS}
            else:
                image = await self.state.get_json(_photo_link_key(str(doc["pid"])))
        # Allocated and marked in flight in one step, so `/changes` can never
        # see a later seq land while this one is still unaccounted for.
        seq = await self.state.reserve_seq(_SEQ, _PENDING, time.time())

        record = ImageCaptureRecord.from_metadata(
            capture_id=capture_id,
            meta=meta,
            **{k: v for k, v in (image or {}).items() if k != "photo_url" and v is not None},
        )
        review = {field: getattr(head, field) for field in _REVIEW_FIELDS} if head else {}
        return record.model_copy(
            update={
                **review,
                "pid": str(doc["pid"]),
                "seq": seq,
                "doc": json.dumps(doc, separators=(",", ":")),
                "captured_by": doc["capturedBy"],
                "captured_by_name": (
                    head.captured_by_name
                    if head and head.captured_by and head.captured_by != observer.sub
                    else observer.name
                ),
                "org": (head.org if head and head.org else observer.org),
                "category": doc.get("category"),
                "capture_group": capture_group_of(doc),
                "photo_url": (image or {}).get("photo_url"),
            }
        )

    # ── pull ─────────────────────────────────────────────────────────────────

    async def _safe_seq(self) -> Optional[int]:
        """Highest seq below every change still in flight (None: nothing in flight)."""
        pending = await self.state.zitems(_PENDING)
        if not pending:
            return None
        seqs = {int(member): score for member, score in pending}
        visible = await self.clickhouse.visible_seqs(sorted(seqs))
        cutoff = time.time() - self.config.pending_seq_timeout_seconds
        stale = {seq for seq, pushed_at in seqs.items() if pushed_at < cutoff} - visible
        if stale:
            logger.warning(
                "seq %s never reached ClickHouse; no longer holding /changes back for it",
                sorted(stale),
            )
        done = visible | stale
        if done:
            await self.state.zrem(_PENDING, *(str(seq) for seq in done))
        remaining = [seq for seq in seqs if seq not in done]
        return min(remaining) - 1 if remaining else None

    async def changes(
        self, *, observer: Observer, cursor: Optional[str], limit: int
    ) -> ChangesPage:
        try:
            after_seq = int(cursor) if cursor else 0
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Invalid cursor.") from exc
        limit = max(1, min(limit, self.config.changes_max_limit))

        await self._materialise()
        max_seq = await self._safe_seq()
        rows = await self.clickhouse.observation_changes(
            after_seq=after_seq,
            limit=limit + 1,
            max_seq=max_seq,
            scope=observer.scope(),
        )
        has_more = len(rows) > limit
        rows = rows[:limit]
        return ChangesPage(
            items=[self._feed_item(row) for row in rows],
            next_cursor=str(rows[-1]["seq"]) if rows else cursor,
            has_more=has_more,
        )

    @staticmethod
    def _feed_item(row: dict[str, Any]) -> dict[str, Any]:
        doc = row_doc(row)
        doc.setdefault("pid", row.get("pid"))
        if doc.get("deleted") or row.get("deleted"):
            return {
                "pid": doc["pid"],
                "id": doc.get("id"),
                "deleted": True,
                "vc": doc.get("vc") or {},
                "updatedAt": doc.get("updatedAt"),
                "deviceId": doc.get("deviceId"),
            }
        if doc.get("latitude") is None or doc.get("longitude") is None:
            doc["latitude"], doc["longitude"] = row.get("lat"), row.get("lon")
        if row.get("captured_by"):
            doc["capturedBy"] = row["captured_by"]
        return doc

    # ── photo uploads ────────────────────────────────────────────────────────

    def _photo_key(self, sha256: str, content_type: str) -> str:
        return self.s3.photo_key(sha256, content_type, self.config.photo_prefix)

    def _photo_record(self, key: str, sha256: str, byte_size: int, content_type: str) -> dict[str, Any]:
        return {
            "image_uri": self.s3.uri(key),
            "image_key": key,
            "image_bytes": byte_size,
            "image_sha256": sha256,
            "content_type": content_type,
            "photo_url": self.s3.public_url(key, self.config.photo_base_url),
        }

    async def link_photo(self, pid: str, photo: dict[str, Any]) -> None:
        """Attach a stored photo to observation `pid` (the client never sends the URL)."""
        async with self._lock(f"pid:{pid}"):
            head = await self.load_head(pid)
            if head is None:
                # The observation has not been pushed yet; its first push picks this up.
                await self.state.set_json(
                    _photo_link_key(pid), photo, ttl=self.config.head_ttl_seconds
                )
                return
            if head.image_sha256 == photo["image_sha256"] and head.photo_url == photo["photo_url"]:
                return
            await self._republish(head, **photo)

    async def start_upload(self, request: UploadStartRequest) -> UploadSession:
        content_type = request.content_type.lower().split(";")[0].strip()
        if content_type not in {"image/jpeg", "image/jpg", "image/png", "image/webp", "image/tiff"}:
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=f"Unsupported type {content_type}."
            )
        if request.byte_size > self.settings.max_image_bytes:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Photo exceeds the {self.settings.max_image_bytes} byte limit.",
            )
        chunk_size = self.config.upload_chunk_size

        # Already stored (another observation of the same photo, or a retry).
        photo = await self._known_photo(request.sha256, content_type)
        if photo is not None:
            await self.link_photo(request.entity_id, photo)
            return UploadSession(
                upload_id="",
                chunk_size=chunk_size,
                offset=request.byte_size,
                complete=True,
                url=photo["photo_url"],
            )

        index = _upload_index_key(request.entity_id, request.sha256)
        existing = await self.state.get(index)
        if existing:
            session = await self.state.get_json(_upload_key(existing))
            if session is not None and session["byte_size"] == request.byte_size:
                return UploadSession(
                    upload_id=existing, chunk_size=chunk_size, offset=session["received"]
                )

        upload_id = f"up_{uuid.uuid4().hex}"
        session = {
            "entity_id": request.entity_id,
            "sha256": request.sha256,
            "byte_size": request.byte_size,
            "file_name": request.file_name,
            "content_type": content_type,
            "received": 0,
            "parts": [],
            "complete": False,
            "linked": False,
            "url": None,
        }
        await self._save_session(upload_id, session)
        await self.state.set(index, upload_id, ttl=self.config.upload_session_ttl_seconds)
        return UploadSession(upload_id=upload_id, chunk_size=chunk_size, offset=0)

    async def _known_photo(self, sha256: str, content_type: str) -> Optional[dict[str, Any]]:
        photo = await self.state.get_json(_photo_key(sha256))
        if photo is not None:
            return photo
        key = self._photo_key(sha256, content_type)
        try:
            exists = await self.s3.exists(key)
        except (BotoCoreError, ClientError):
            logger.warning("could not check S3 for %s", key, exc_info=True)
            return None
        if not exists:
            return None
        # Size unknown without a read; the column is informational.
        photo = self._photo_record(key, sha256, 0, content_type)
        await self.state.set_json(_photo_key(sha256), photo)
        return photo

    async def _save_session(self, upload_id: str, session: dict[str, Any]) -> None:
        await self.state.set_json(
            _upload_key(upload_id), session, ttl=self.config.upload_session_ttl_seconds
        )

    async def _session(self, upload_id: str) -> dict[str, Any]:
        session = await self.state.get_json(_upload_key(upload_id)) if upload_id else None
        if session is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Upload session not found.")
        return session

    async def upload_status(self, upload_id: str) -> UploadStatus:
        session = await self._session(upload_id)
        return UploadStatus(offset=session["received"], chunk_size=self.config.upload_chunk_size)

    async def write_chunk(self, upload_id: str, content_range: Optional[str], body: bytes) -> int:
        match = _CONTENT_RANGE.match(content_range or "")
        if not match:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, detail="Content-Range must be 'bytes start-end/total'."
            )
        start, end, total = (int(g) for g in match.groups())
        if end < start or len(body) != end - start + 1:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, detail="Body length does not match Content-Range."
            )

        async with self._lock(f"upload:{upload_id}"):
            session = await self._session(upload_id)
            received = session["received"]
            if session["complete"]:
                return received
            if total != session["byte_size"] or end >= total:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, detail="Content-Range total does not match byteSize."
                )
            if start > received:
                # A gap; the client only ever resumes from the offset it was given.
                raise HTTPException(
                    status.HTTP_409_CONFLICT, detail=f"Expected offset {received}, got {start}."
                )
            if end < received:
                # Already stored: the response to this chunk was lost. Not a conflict.
                return received

            tail = body[received - start :]
            part_key = self._staging_key(upload_id, received)
            try:
                await self.s3.put(part_key, tail, "application/octet-stream", upload_id=upload_id)
            except (BotoCoreError, ClientError) as exc:
                raise HTTPException(
                    status.HTTP_502_BAD_GATEWAY, detail=f"S3 write failed: {exc}"
                ) from exc
            session["parts"].append(part_key)
            session["received"] = received + len(tail)
            await self._save_session(upload_id, session)
            return session["received"]

    def _staging_key(self, upload_id: str, offset: int) -> str:
        prefix = self.s3.image_prefix.strip("/")
        head = f"{prefix}/" if prefix else ""
        return f"{head}{self.config.staging_prefix.strip('/')}/{upload_id}/{offset:012d}"

    async def complete_upload(self, upload_id: str, sha256: str) -> UploadCompleteResponse:
        async with self._lock(f"upload:{upload_id}"):
            session = await self.state.get_json(_upload_key(upload_id)) if upload_id else None
            if session is None:
                # Finished earlier and the session has since expired.
                photo = await self.state.get_json(_photo_key(sha256))
                if photo is not None:
                    return UploadCompleteResponse(url=photo["photo_url"])
                raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Upload session not found.")

            if sha256 != session["sha256"]:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, detail="sha256 does not match the upload session."
                )
            if session["complete"]:
                if not session["linked"]:
                    await self._link_session(upload_id, session)
                return UploadCompleteResponse(url=session["url"])
            if session["received"] != session["byte_size"]:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    detail=f"Received {session['received']} of {session['byte_size']} bytes.",
                )

            try:
                data = b"".join([await self.s3.get_bytes(key) for key in session["parts"]])
            except (BotoCoreError, ClientError) as exc:
                raise HTTPException(
                    status.HTTP_502_BAD_GATEWAY, detail=f"S3 read failed: {exc}"
                ) from exc
            if hashlib.sha256(data).hexdigest() != session["sha256"] or len(data) != session["byte_size"]:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, detail="Assembled photo does not match sha256."
                )

            key = self._photo_key(session["sha256"], session["content_type"])
            try:
                await self.s3.put(
                    key,
                    data,
                    session["content_type"],
                    sha256=session["sha256"],
                    entity_id=session["entity_id"],
                )
            except (BotoCoreError, ClientError) as exc:
                raise HTTPException(
                    status.HTTP_502_BAD_GATEWAY, detail=f"S3 write failed: {exc}"
                ) from exc
            photo = self._photo_record(key, session["sha256"], len(data), session["content_type"])
            await self.state.set_json(_photo_key(session["sha256"]), photo)

            for part in session["parts"]:
                try:
                    await self.s3.delete(part)
                except (BotoCoreError, ClientError):
                    logger.warning("could not remove staged chunk %s", part, exc_info=True)

            session.update(complete=True, url=photo["photo_url"], parts=[])
            await self._save_session(upload_id, session)
            await self._link_session(upload_id, session)
            return UploadCompleteResponse(url=photo["photo_url"])

    async def _link_session(self, upload_id: str, session: dict[str, Any]) -> None:
        photo = await self.state.get_json(_photo_key(session["sha256"]))
        await self.link_photo(session["entity_id"], photo)
        session["linked"] = True
        await self._save_session(upload_id, session)

    # ── review ───────────────────────────────────────────────────────────────

    def _window_start(self) -> datetime:
        return _now() - timedelta(days=self.config.records_window_days)

    async def _team_captures(self, **filters: Any) -> list[Capture]:
        await self._materialise()
        rows = await self.clickhouse.latest_observations(
            captured_since=self._window_start(),
            limit=self.config.records_max_observations,
            **filters,
        )
        return group_captures(rows)

    async def review_batch(self, observer: Observer, limit: int) -> ReviewBatchResponse:
        limit = max(1, min(limit, self.config.review_batch_max))
        captures = await self._team_captures(
            scope=observer.scope(), exclude_captured_by=observer.sub
        )
        served = await self.state.smembers(_served_key(observer.sub))

        items: list[ReviewItem] = []
        records: list[TeamRecord] = []
        for capture in captures:
            if len(items) >= limit:
                break
            if capture.id in served or capture.review_state:
                continue
            reason = review_reason(capture, self.config)
            if reason is None or await self.state.get(_decision_key(capture.id)):
                continue
            record = team_record(capture, self.config)
            enumerator = enumerator_of(capture)
            items.append(
                ReviewItem(
                    id=f"rq_{capture.id}",
                    capture_id=capture.id,
                    category=record.summary.category,
                    title=title_of(capture, self.config),
                    enumerator=enumerator.name if enumerator else "",
                    captured_at=capture.captured_at,
                    reason=reason,
                )
            )
            records.append(record)

        if items:
            await self.state.sadd(_served_key(observer.sub), *(i.capture_id for i in items))
        return ReviewBatchResponse(batch_id=f"rb_{uuid.uuid4().hex}", items=items, records=records)

    async def decide(
        self,
        capture_id: str,
        decision: ReviewDecisionRequest,
        *,
        observer: Observer,
        idempotency_key: Optional[str],
    ) -> dict[str, Any]:
        if decision.outcome == "rejected" and decision.reject_reason is None:
            raise _unprocessable("rejectReason is required when the outcome is rejected.")
        decided_ms = iso_to_ms(decision.decided_at) if decision.decided_at else int(time.time() * 1000)
        if decided_ms is None:
            raise _unprocessable("decidedAt must be an ISO 8601 timestamp.")
        if idempotency_key and await self.state.get(_review_idem_key(idempotency_key)):
            return {}

        async with self._lock(f"review:{capture_id}"):
            if idempotency_key and await self.state.get(_review_idem_key(idempotency_key)):
                return {}
            existing = await self.state.get_json(_decision_key(capture_id))
            if existing is not None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT, detail="This capture has already been decided."
                )

            await self._materialise()
            rows = await self.clickhouse.latest_observations(
                capture_groups=[capture_id],
                limit=self.config.records_max_observations,
            )
            if not rows:
                raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Capture not found.")
            in_team = observer.org is not None and observer.org == rows[0].get("org")
            if observer.enforce and not observer.is_admin and not in_team:
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN, detail="This capture is not in your team."
                )
            if any(row.get("review_state") in ("approved", "rejected") for row in rows):
                raise HTTPException(
                    status.HTTP_409_CONFLICT, detail="This capture has already been decided."
                )

            decided_at = ms_to_iso(decided_ms)
            fields = {
                "review_state": decision.outcome,
                "reject_reason": decision.reject_reason if decision.outcome == "rejected" else None,
                "decided_at": datetime.fromtimestamp(decided_ms / 1000, tz=timezone.utc),
                "decided_by": observer.sub,
            }
            for row in rows:
                pid = str(row["pid"])
                async with self._lock(f"pid:{pid}"):
                    head = await self.load_head(pid)
                    if head is not None:
                        await self._republish(head, **fields)

            await self.state.set_json(
                _decision_key(capture_id),
                {**fields, "decided_at": decided_at, "idempotency_key": idempotency_key},
            )
            if idempotency_key:
                await self.state.set(
                    _review_idem_key(idempotency_key),
                    capture_id,
                    ttl=self.config.idempotency_ttl_seconds,
                )
        return {}

    # ── records ──────────────────────────────────────────────────────────────

    async def my_records(self, observer: Observer) -> list[MyReviewStatus]:
        captures = await self._team_captures(scope=observer.scope(own_only=True))
        statuses: list[MyReviewStatus] = []
        for capture in captures:
            state = capture.review_state
            if state:
                row = capture.decision_row
                decided_at = row.get("decided_at")
                statuses.append(
                    MyReviewStatus(
                        capture_id=capture.id,
                        state=state,
                        reject_reason=row.get("reject_reason") if state == "rejected" else None,
                        decided_at=(
                            ms_to_iso(int(decided_at.timestamp() * 1000))
                            if isinstance(decided_at, datetime)
                            else None
                        ),
                    )
                )
            elif review_reason(capture, self.config) is not None:
                statuses.append(MyReviewStatus(capture_id=capture.id, state="waiting"))
        return statuses

    async def team_records(self, observer: Observer) -> list[TeamRecord]:
        captures = await self._team_captures(scope=observer.scope())
        return [team_record(capture, self.config) for capture in captures]
