"""Tests for `POST /observations/v1/stream`.

The route is exercised over HTTP with S3 and the QuixStreams pipeline replaced by
fakes, so the assertions are about the contract the mobile client meets: the flat
camelCase payload it actually posts, an upload that carries no image, and a retry
that must not land twice.
"""

from __future__ import annotations

import json
import queue
from datetime import datetime, timezone
from typing import Any, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from smartai.core.dependencies import (
    get_app_settings,
    get_iceberg_clickhouse_sync,
    get_lakehouse_stream,
    get_observation_state,
    get_s3_client,
)
from smartai.core.settings import Settings
from smartai.server.lakehouse.dependencies import get_observer
from smartai.server.lakehouse.router import router
from smartai.server.lakehouse.schema import ImageCaptureRecord
from smartai.server.lakehouse.service import Observer
from smartai.core.state import MemoryStateStore

URL = "/observations/v1/stream"

#: Exactly what the surveyor app puts in the `metadata` form field.
CLIENT_PAYLOAD: dict[str, Any] = {
    "latitude": 0.3143883,
    "longitude": 32.6756333,
    "timestamp": 1789927739503,
    "imageUri": "file:///data/user/0/org.bombeke.mobile/files/captures/1789927756744.jpg",
    "tag": "damaged",
    "comment": "",
    "synced": False,
    "pid": "8ab6a0e9-0d0e-406f-808e-405dce7df8fa",
    "deleted": False,
    "updatedAt": "2026-09-20T18:09:16.679Z",
    "deviceId": "ebf58df5-77ea-4301-b5d8-27cd108f9073",
    "vc": {"ebf58df5-77ea-4301-b5d8-27cd108f9073": 1},
}

IMAGE_PART = ("capture-8ab6a0e9.jpg", b"\xff\xd8\xff\xe0jpeg-bytes", "image/jpeg")


class FakeStream:
    """Stands in for `LakehouseStreamService`, recording what was published."""

    def __init__(self, *, full: bool = False, running: bool = True) -> None:
        self.full = full
        self._running = running
        self.pushed: list[ImageCaptureRecord] = []

    @property
    def running(self) -> bool:
        return self._running

    def ensure_running(self) -> bool:
        return self._running

    def push(self, record: ImageCaptureRecord) -> None:
        if self.full:
            raise queue.Full()
        self.pushed.append(record)


class FakeS3:
    bucket = "lake"
    image_prefix = "images"

    def __init__(self, *, error: Optional[Exception] = None) -> None:
        self.error = error
        self.puts: list[tuple[str, bytes, str, dict[str, str]]] = []
        self.deleted: list[str] = []

    def build_key(self, device_id: str, capture_id: str, content_type: str) -> str:
        return f"images/raw/2026/09/20/{device_id}/{capture_id}.jpg"

    async def put(self, key: str, data: bytes, content_type: str, **metadata: str) -> str:
        if self.error:
            raise self.error
        self.puts.append((key, data, content_type, metadata))
        return f"s3://{self.bucket}/{key}"

    async def delete(self, key: str) -> None:
        self.deleted.append(key)


class EmptyClickHouse:
    """Nothing materialised yet: every pid is new to the server."""

    async def latest_observations(self, **_: Any) -> list[dict[str, Any]]:
        return []


SURVEYOR = Observer(
    sub="user-1", name="Surveyor", org="org-1", permissions=frozenset({"records:capture"})
)


def build_client(
    stream: Optional[FakeStream] = None,
    s3: Optional[FakeS3] = None,
    settings: Optional[Settings] = None,
) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    state = MemoryStateStore()
    app.dependency_overrides[get_lakehouse_stream] = lambda: (stream or FakeStream())
    app.dependency_overrides[get_s3_client] = lambda: (s3 or FakeS3())
    app.dependency_overrides[get_app_settings] = lambda: (settings or Settings())
    app.dependency_overrides[get_observation_state] = lambda: state
    app.dependency_overrides[get_iceberg_clickhouse_sync] = EmptyClickHouse
    app.dependency_overrides[get_observer] = lambda: SURVEYOR
    return TestClient(app)


def post(
    client: TestClient,
    payload: Optional[dict[str, Any]] = None,
    *,
    image: Optional[tuple[str, bytes, str]] = IMAGE_PART,
    headers: Optional[dict[str, str]] = None,
):
    """Post the multipart request the axios client builds."""
    data = {"metadata": json.dumps(CLIENT_PAYLOAD if payload is None else payload)}
    files = {"image": image} if image else None
    return client.post(URL, data=data, files=files, headers=headers)


# ── the payload the client actually sends ─────────────────────────────────────


def test_the_client_payload_is_accepted_and_streamed():
    stream, s3 = FakeStream(), FakeS3()
    r = post(build_client(stream, s3))

    assert r.status_code == 202, r.text
    record = stream.pushed[0]
    assert record.device_id == "ebf58df5-77ea-4301-b5d8-27cd108f9073"
    # `pid` is the asset the device knows; it comes back for reconciliation.
    assert record.asset_id == "8ab6a0e9-0d0e-406f-808e-405dce7df8fa"
    assert r.json()["client_id"] == record.asset_id


def test_flat_gps_and_epoch_milliseconds_are_mapped_onto_the_record():
    stream = FakeStream()
    post(build_client(stream))
    record = stream.pushed[0]

    assert (record.lat, record.lon) == (0.3143883, 32.6756333)
    assert record.captured_at == datetime.fromtimestamp(1789927739503 / 1000, tz=timezone.utc)
    assert record.ingested_at.tzinfo is not None


def test_the_fault_tag_and_the_comment_land_in_their_own_columns():
    stream = FakeStream()
    post(build_client(stream), {**CLIENT_PAYLOAD, "comment": "pole leaning over the road"})
    record = stream.pushed[0]
    assert record.tag == "damaged"
    assert record.notes == "pole leaning over the road"
    assert record.deleted is False


def test_a_deleted_record_is_streamed_as_a_tombstone():
    stream = FakeStream()
    post(build_client(stream), {**CLIENT_PAYLOAD, "deleted": True}, image=None)
    assert stream.pushed[0].deleted is True


def test_unknown_client_keys_are_ignored():
    """`vc`, `synced` and `imageUri` have no column; they must not fail the request."""
    assert post(build_client()).status_code == 202


def test_the_canonical_payload_still_works():
    stream = FakeStream()
    canonical = {
        "device_id": "dev-1",
        "asset_type": "pole",
        "asset_id": "a-1",
        "location": {"latitude": 0.31, "longitude": 32.58, "accuracy_m": 4.2},
        "captured_at": "2026-09-20T18:09:16.679Z",
        "app_version": "1.4.0",
        "notes": "cracked insulator",
    }
    assert post(build_client(stream), canonical).status_code == 202
    record = stream.pushed[0]
    assert (record.device_id, record.asset_type, record.notes) == (
        "dev-1", "pole", "cracked insulator",
    )
    assert record.gps_accuracy_m == 4.2


# ── the image is optional ─────────────────────────────────────────────────────


def test_an_image_is_uploaded_to_s3_and_the_record_points_at_it():
    stream, s3 = FakeStream(), FakeS3()
    body = post(build_client(stream, s3)).json()
    record = stream.pushed[0]

    key, data, content_type, metadata = s3.puts[0]
    assert data == IMAGE_PART[1] and content_type == "image/jpeg"
    assert metadata["sha256"] == record.image_sha256
    assert record.image_uri == body["image_uri"] == f"s3://lake/{key}"
    assert record.image_bytes == len(IMAGE_PART[1])


def test_metadata_only_sync_is_accepted_with_empty_image_fields():
    """The client uploads metadata alone when the photo is gone or the pole was deleted."""
    stream, s3 = FakeStream(), FakeS3()
    r = post(build_client(stream, s3), image=None)

    assert r.status_code == 202, r.text
    assert s3.puts == []
    assert r.json()["image_uri"] is None
    record = stream.pushed[0]
    # Required in CAPTURE_SCHEMA — empty, never null, or the sink drops the row.
    assert (record.image_uri, record.image_key, record.image_sha256) == ("", "", "")
    assert record.image_bytes == 0


def test_a_generically_typed_part_falls_back_to_the_filename():
    stream, s3 = FakeStream(), FakeS3()
    r = post(build_client(stream, s3), image=("capture.jpg", b"jpeg", "application/octet-stream"))
    assert r.status_code == 202, r.text
    assert stream.pushed[0].content_type == "image/jpeg"


def test_a_non_image_part_is_rejected():
    r = post(build_client(), image=("notes.txt", b"hello", "text/plain"))
    assert r.status_code == 415


def test_an_oversized_image_is_rejected():
    settings = Settings(max_image_bytes=8)
    r = post(build_client(settings=settings), image=("capture.jpg", b"x" * 64, "image/jpeg"))
    assert r.status_code == 413


# ── idempotency ───────────────────────────────────────────────────────────────


def test_a_replayed_idempotency_key_returns_200_and_changes_nothing():
    stream, s3 = FakeStream(), FakeS3()
    client = build_client(stream, s3)
    headers = {"Idempotency-Key": "sync-42"}

    first = post(client, headers=headers)
    second = post(client, headers=headers)

    assert first.status_code == 202 and second.status_code == 200
    assert first.json()["capture_id"] == second.json()["capture_id"]
    # Nothing was uploaded or streamed a second time.
    assert len(s3.puts) == 1 and len(stream.pushed) == 1


def test_without_a_key_the_device_and_capture_time_still_identify_the_capture():
    stream = FakeStream()
    client = build_client(stream)
    assert post(client).json()["capture_id"] == post(client).json()["capture_id"]


def test_a_different_device_gets_a_different_capture_id():
    client = build_client()
    other = {**CLIENT_PAYLOAD, "deviceId": "a-second-device"}
    assert post(client).json()["capture_id"] != post(client, other).json()["capture_id"]


# ── validation ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("payload", [
    {k: v for k, v in CLIENT_PAYLOAD.items() if k != "deviceId"},
    {k: v for k, v in CLIENT_PAYLOAD.items() if k != "latitude"},
    {k: v for k, v in CLIENT_PAYLOAD.items() if k not in ("timestamp", "updatedAt")},
    {**CLIENT_PAYLOAD, "latitude": 91},
    {**CLIENT_PAYLOAD, "longitude": "not-a-number"},
])
def test_an_unusable_payload_is_rejected(payload):
    assert post(build_client(), payload).status_code == 422


def test_update_time_stands_in_for_a_missing_capture_time():
    stream = FakeStream()
    payload = {k: v for k, v in CLIENT_PAYLOAD.items() if k != "timestamp"}
    post(build_client(stream), payload)
    assert stream.pushed[0].captured_at == datetime(
        2026, 9, 20, 18, 9, 16, 679000, tzinfo=timezone.utc
    )


def test_metadata_is_required():
    r = build_client().post(URL, files={"image": IMAGE_PART})
    assert r.status_code == 422
    assert "metadata is required" in r.json()["detail"]


def test_a_null_optional_field_falls_back_to_its_default():
    stream = FakeStream()
    post(build_client(stream), {**CLIENT_PAYLOAD, "tag": None, "deleted": None})
    record = stream.pushed[0]
    assert record.asset_type == "other"
    assert record.notes is None and record.tag is None and record.deleted is False


# ── failure modes ─────────────────────────────────────────────────────────────


def test_a_stopped_pipeline_is_refused_before_anything_reaches_s3():
    s3 = FakeS3()
    r = post(build_client(FakeStream(running=False), s3))
    assert r.status_code == 503
    assert s3.puts == []


def test_a_full_buffer_removes_the_image_it_just_uploaded():
    s3 = FakeS3()
    r = post(build_client(FakeStream(full=True), s3))
    assert r.status_code == 503
    assert s3.deleted == [s3.puts[0][0]]


def test_a_full_buffer_on_a_metadata_only_sync_has_nothing_to_clean_up():
    s3 = FakeS3()
    r = post(build_client(FakeStream(full=True), s3), image=None)
    assert r.status_code == 503
    assert s3.deleted == []


# ── wiring ────────────────────────────────────────────────────────────────────


def test_the_route_documents_an_optional_image_and_the_idempotency_header():
    app = FastAPI()
    app.include_router(router)
    spec = app.openapi()["paths"][URL]["post"]

    assert "Idempotency-Key" in {p["name"] for p in spec.get("parameters", [])}
    schema_ref = spec["requestBody"]["content"]["multipart/form-data"]["schema"]
    assert not spec["requestBody"].get("required") or "required" not in schema_ref
