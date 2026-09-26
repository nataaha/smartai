"""Tests for the mobile sync contract on `/observations/v1/*`.

Push, pull, photo uploads and review are exercised over HTTP. The stream, S3 and
ClickHouse are fakes, and the fake ClickHouse is fed from what the fake stream
received, so these tests follow a record from push to pull the way it travels in
production: stream -> serving table -> GET.
"""

from __future__ import annotations

import hashlib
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
from smartai.server.lakehouse.conflict import compare_vc, merge_fields, resolve
from smartai.server.lakehouse.dependencies import get_observer, observer_from_claims
from smartai.server.lakehouse.router import router
from smartai.server.lakehouse.schema import ImageCaptureRecord, ObservationScope
from smartai.server.lakehouse.service import Observer
from smartai.core.state import MemoryStateStore
from smartai.auth.userModel import User

STREAM = "/observations/v1/stream"
CHANGES = "/observations/v1/changes"
UPLOADS = "/observations/v1/uploads"

ALICE = Observer(
    sub="alice", name="Alice", org="org-1", permissions=frozenset({"records:capture"})
)
BOB = Observer(sub="bob", name="Bob", org="org-1", permissions=frozenset({"records:capture"}))
EVE = Observer(sub="eve", name="Eve", org="org-2", permissions=frozenset({"records:capture"}))
SUPERVISOR = Observer(
    sub="sam",
    name="Sam",
    org="org-1",
    permissions=frozenset({"records:capture", "records:review", "records:read:team"}),
)


# ── fakes ─────────────────────────────────────────────────────────────────────


class FakeStream:
    def __init__(self) -> None:
        self.pushed: list[ImageCaptureRecord] = []
        self.full = False
        self.serving: Optional["FakeServing"] = None

    @property
    def running(self) -> bool:
        return True

    def ensure_running(self) -> bool:
        return True

    def push(self, record: ImageCaptureRecord) -> None:
        if self.full:
            raise queue.Full()
        self.pushed.append(record)
        if self.serving is not None:
            self.serving.land(record)


class FakeServing:
    """The ClickHouse serving table: ReplacingMergeTree on capture_id, read FINAL."""

    table = "lakehouse.image_captures"

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        #: seqs pushed but not yet materialised (simulates Kafka/Iceberg lag).
        self.held: list[ImageCaptureRecord] = []
        self.hold = False

    def land(self, record: ImageCaptureRecord) -> None:
        if self.hold:
            self.held.append(record)
            return
        row = record.model_dump()
        current = self.rows.get(record.capture_id)
        if current is None or current["ingested_at"] <= row["ingested_at"]:
            self.rows[record.capture_id] = row

    def release(self) -> None:
        self.hold = False
        held, self.held = self.held, []
        for record in held:
            self.land(record)

    async def sync(self, *, force: bool = False):
        return None

    @staticmethod
    def _in_scope(row: dict[str, Any], scope: Optional[ObservationScope]) -> bool:
        if scope is None:
            return True
        if row.get("captured_by") == scope.sub:
            return True
        return not scope.own_only and bool(scope.org) and row.get("org") == scope.org

    def _latest(self, predicate) -> list[dict[str, Any]]:
        latest: dict[str, dict[str, Any]] = {}
        for row in self.rows.values():
            if not row.get("pid") or not predicate(row):
                continue
            best = latest.get(row["pid"])
            if best is None or (row["seq"] or 0) > (best["seq"] or 0):
                latest[row["pid"]] = row
        return list(latest.values())

    async def observation_changes(self, *, after_seq, limit, max_seq=None, scope=None):
        rows = self._latest(
            lambda r: self._in_scope(r, scope)
            and (r["seq"] or 0) > after_seq
            and (max_seq is None or (r["seq"] or 0) <= max_seq)
        )
        return sorted(rows, key=lambda r: r["seq"])[:limit]

    async def latest_observations(
        self,
        *,
        scope=None,
        pids=None,
        capture_groups=None,
        captured_since=None,
        exclude_captured_by=None,
        include_deleted=False,
        limit=1000,
    ):
        rows = self._latest(
            lambda r: self._in_scope(r, scope)
            and (pids is None or r["pid"] in pids)
            and (capture_groups is None or r["capture_group"] in capture_groups)
            and (exclude_captured_by is None or r.get("captured_by") != exclude_captured_by)
        )
        rows = [r for r in rows if include_deleted or not r.get("deleted")]
        return sorted(rows, key=lambda r: (r["captured_at"], r["pid"]))[:limit]

    async def visible_seqs(self, seqs):
        present = {r["seq"] for r in self.rows.values()}
        return {s for s in seqs if s in present}


class FakeS3:
    bucket = "lake"
    image_prefix = "images"

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def build_key(self, device_id: str, capture_id: str, content_type: str) -> str:
        return f"images/raw/2026/09/26/{device_id}/{capture_id}.jpg"

    def photo_key(self, sha256: str, content_type: str, folder: str = "photos") -> str:
        return f"images/{folder}/{sha256[:2]}/{sha256}.jpg"

    def uri(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"

    def public_url(self, key: str, base_url: Optional[str] = None) -> str:
        return f"https://files.example/{key}"

    async def put(self, key: str, data: bytes, content_type: str, **metadata: str) -> str:
        self.objects[key] = data
        return self.uri(key)

    async def get_bytes(self, key: str) -> bytes:
        return self.objects[key]

    async def exists(self, key: str) -> bool:
        return key in self.objects

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)


class Harness:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.stream, self.serving, self.s3 = FakeStream(), FakeServing(), FakeS3()
        self.stream.serving = self.serving
        self.state = MemoryStateStore()
        self.observer = ALICE
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_lakehouse_stream] = lambda: self.stream
        app.dependency_overrides[get_s3_client] = lambda: self.s3
        app.dependency_overrides[get_app_settings] = lambda: (settings or Settings())
        app.dependency_overrides[get_observation_state] = lambda: self.state
        app.dependency_overrides[get_iceberg_clickhouse_sync] = lambda: self.serving
        app.dependency_overrides[get_observer] = lambda: self.observer
        self.client = TestClient(app)

    def as_(self, observer: Observer) -> "Harness":
        self.observer = observer
        return self

    def push(self, doc: dict[str, Any], key: Optional[str] = None):
        if key is None:
            key = f"pole-{doc['pid']}-{doc['deviceId']}-{doc.get('vc', {}).get(doc['deviceId'])}"
        return self.client.post(
            STREAM, data={"metadata": json.dumps(doc)}, headers={"Idempotency-Key": key}
        )

    def changes(self, cursor: Optional[str] = None, limit: int = 500) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if cursor is not None:
            params["cursor"] = cursor
        r = self.client.get(CHANGES, params=params)
        assert r.status_code == 200, r.text
        return r.json()


def pole(pid: str = "p-1", device: str = "dev-a", counter: int = 1, **fields: Any) -> dict[str, Any]:
    doc = {
        "pid": pid,
        "latitude": 0.3476,
        "longitude": 32.5825,
        "timestamp": 1790412300123,
        "category": "energy",
        "label": "pole",
        "confidence": 0.93,
        "statuses": ["good"],
        "suggestedStatuses": ["good"],
        "vc": {device: counter},
        "updatedAt": "2026-09-26T10:00:00.000Z",
        "deviceId": device,
        "captureMetadata": {"engine": "ar", "detector": {"model": "iip-yolo-v3.pte"}},
        "futureField": {"kept": True},
    }
    doc.update(fields)
    return doc


# ── push ──────────────────────────────────────────────────────────────────────


def test_push_stores_the_document_opaquely_and_stamps_a_seq():
    h = Harness()
    r = h.push(pole(synced=True, syncedAt="x", imageUri="file:///a.jpg", capturedBy="mallory"))

    assert r.status_code == 202, r.text
    record = h.stream.pushed[0]
    doc = json.loads(record.doc)
    assert record.pid == "p-1" and record.seq == 1
    assert doc["futureField"] == {"kept": True}
    assert doc["captureMetadata"]["detector"]["model"] == "iip-yolo-v3.pte"
    # Client-local fields are dropped; authorship comes from the token.
    assert not {"synced", "syncedAt", "imageUri"} & doc.keys()
    assert doc["capturedBy"] == "alice" and record.captured_by == "alice"
    assert (record.org, record.category, record.asset_type) == ("org-1", "energy", "pole")


def test_a_replayed_key_returns_200_and_changes_nothing():
    h = Harness()
    assert h.push(pole()).status_code == 202
    again = h.push(pole())
    assert again.status_code == 200
    assert len(h.stream.pushed) == 1


def test_a_version_the_stored_one_dominates_is_kept_out():
    h = Harness()
    h.push(pole(counter=3, comment="newer"))
    r = h.push(pole(counter=2, comment="older"))

    assert r.status_code == 200
    assert len(h.stream.pushed) == 1
    assert json.loads(h.stream.pushed[-1].doc)["comment"] == "newer"


def test_a_dominating_version_replaces_the_stored_one_with_a_new_seq():
    h = Harness()
    h.push(pole(counter=1))
    r = h.push(pole(counter=2, comment="edited"))
    assert r.status_code == 202
    assert h.stream.pushed[-1].seq == 2
    assert json.loads(h.stream.pushed[-1].doc)["comment"] == "edited"


def test_concurrent_versions_are_merged_field_by_field():
    h = Harness()
    h.push(pole(
        vc={"dev-a": 2}, deviceId="dev-a", comment="from a", functional="yes",
        fieldUpdatedAt={"comment": 2000, "functional": 1000},
    ))
    h.as_(ALICE).push(pole(
        vc={"dev-b": 1}, deviceId="dev-b", comment="from b", functional="no",
        fieldUpdatedAt={"comment": 1000, "functional": 2000},
    ))

    merged = json.loads(h.stream.pushed[-1].doc)
    assert merged["comment"] == "from a" and merged["functional"] == "no"
    assert merged["vc"] == {"dev-a": 2, "dev-b": 1}
    assert h.stream.pushed[-1].seq == 2


def test_a_tombstone_without_a_position_is_accepted_and_keeps_the_last_one():
    h = Harness()
    h.push(pole())
    tomb = {"pid": "p-1", "id": None, "deleted": True, "vc": {"dev-a": 2},
            "updatedAt": "2026-09-26T10:05:00.000Z", "deviceId": "dev-a"}
    r = h.push(tomb)

    assert r.status_code == 202, r.text
    record = h.stream.pushed[-1]
    assert record.deleted is True
    assert (record.lat, record.lon) == (0.3476, 32.5825)


def test_another_users_record_is_refused_but_a_supervisor_may_edit_it():
    h = Harness()
    h.push(pole())
    assert h.as_(BOB).push(pole(counter=2)).status_code == 403

    r = h.as_(SUPERVISOR).push(pole(counter=3, comment="fixed"))
    assert r.status_code == 202
    # The original author is kept.
    assert h.stream.pushed[-1].captured_by == "alice"


@pytest.mark.parametrize("doc", [
    {k: v for k, v in pole().items() if k != "pid"},
    {k: v for k, v in pole().items() if k != "latitude"},
    {k: v for k, v in pole().items() if k != "deviceId"},
    pole(updatedAt="not a date"),
])
def test_a_truly_invalid_payload_is_422(doc):
    h = Harness()
    r = h.client.post(STREAM, data={"metadata": json.dumps(doc)})
    assert r.status_code == 422


def test_id_stands_in_for_a_missing_pid_and_vc_may_be_a_string():
    h = Harness()
    doc = {k: v for k, v in pole().items() if k != "pid"}
    doc.update(id="legacy-1", vc=json.dumps({"dev-a": 1}))
    r = h.client.post(STREAM, data={"metadata": json.dumps(doc)})
    assert r.status_code == 202, r.text
    assert h.stream.pushed[0].pid == "legacy-1"


def test_a_full_buffer_is_503_and_the_seq_does_not_block_the_feed():
    h = Harness()
    h.stream.full = True
    assert h.push(pole()).status_code == 503
    h.stream.full = False
    h.push(pole(pid="p-2"))
    assert [i["pid"] for i in h.changes()["items"]] == ["p-2"]


# ── pull ──────────────────────────────────────────────────────────────────────


def test_changes_pages_oldest_first_and_echoes_the_cursor_when_idle():
    h = Harness()
    for n in range(3):
        h.push(pole(pid=f"p-{n}"))

    page = h.changes(limit=2)
    assert [i["pid"] for i in page["items"]] == ["p-0", "p-1"]
    assert page["hasMore"] is True and page["nextCursor"] == "2"

    page = h.changes(page["nextCursor"], limit=2)
    assert [i["pid"] for i in page["items"]] == ["p-2"]
    assert page["hasMore"] is False

    idle = h.changes(page["nextCursor"])
    assert idle == {"items": [], "nextCursor": "3", "hasMore": False}


def test_first_sync_with_no_data_returns_a_null_cursor():
    assert Harness().changes() == {"items": [], "nextCursor": None, "hasMore": False}


def test_changes_carry_one_entry_per_pid_the_latest_version():
    h = Harness()
    h.push(pole(counter=1))
    h.push(pole(counter=2, comment="v2"))
    items = h.changes()["items"]
    assert len(items) == 1 and items[0]["comment"] == "v2"
    assert items[0]["futureField"] == {"kept": True}


def test_deletions_stay_in_the_feed_as_tombstones():
    h = Harness()
    h.push(pole())
    h.push({"pid": "p-1", "deleted": True, "vc": {"dev-a": 2},
            "updatedAt": "2026-09-26T10:05:00.000Z", "deviceId": "dev-a"})
    (item,) = h.changes()["items"]
    assert item == {"pid": "p-1", "id": None, "deleted": True, "vc": {"dev-a": 2},
                    "updatedAt": "2026-09-26T10:05:00.000Z", "deviceId": "dev-a"}


def test_the_feed_never_skips_a_seq_still_in_flight():
    h = Harness()
    h.serving.hold = True
    h.push(pole(pid="slow"))          # seq 1, not materialised yet
    h.serving.hold = False
    h.push(pole(pid="fast"))          # seq 2, visible at once

    page = h.changes()
    assert page["items"] == [] and page["nextCursor"] is None

    h.serving.release()
    assert [i["pid"] for i in h.changes()["items"]] == ["slow", "fast"]


def test_changes_are_scoped_to_own_records_and_the_callers_org():
    h = Harness()
    h.as_(ALICE).push(pole(pid="a"))
    h.as_(BOB).push(pole(pid="b", deviceId="dev-b", vc={"dev-b": 1}))
    h.as_(EVE).push(pole(pid="e", deviceId="dev-e", vc={"dev-e": 1}))

    assert {i["pid"] for i in h.as_(ALICE).changes()["items"]} == {"a", "b"}
    assert {i["pid"] for i in h.as_(EVE).changes()["items"]} == {"e"}


def test_a_bad_cursor_is_400():
    assert Harness().client.get(CHANGES, params={"cursor": "abc"}).status_code == 400


# ── photo uploads ─────────────────────────────────────────────────────────────

PHOTO = bytes(range(256)) * 5  # 1280 bytes
SHA = hashlib.sha256(PHOTO).hexdigest()


def small_chunks() -> Settings:
    s = Settings()
    s.observations.upload_chunk_size = 512
    return s


def start(h: Harness, entity: str = "p-1", data: bytes = PHOTO):
    return h.client.post(UPLOADS, json={
        "entityId": entity, "sha256": hashlib.sha256(data).hexdigest(),
        "byteSize": len(data), "fileName": "IMG_0042.jpg", "contentType": "image/jpeg",
    })


def put(h: Harness, upload_id: str, start_at: int, end: int, data: bytes = PHOTO):
    return h.client.put(
        f"{UPLOADS}/{upload_id}/chunks",
        content=data[start_at:end + 1],
        headers={"Content-Type": "application/octet-stream",
                 "Content-Range": f"bytes {start_at}-{end}/{len(data)}"},
    )


def upload(h: Harness, entity: str = "p-1") -> str:
    session = start(h, entity).json()
    uid, size = session["uploadId"], session["chunkSize"]
    for offset in range(0, len(PHOTO), size):
        assert put(h, uid, offset, min(offset + size, len(PHOTO)) - 1).status_code == 200
    r = h.client.post(f"{UPLOADS}/{uid}/complete", json={"sha256": SHA})
    assert r.status_code == 200, r.text
    return r.json()["url"]


def test_a_chunked_upload_lands_in_s3_and_is_linked_to_its_observation():
    h = Harness(small_chunks())
    h.push(pole())
    url = upload(h)

    key = f"images/photos/{SHA[:2]}/{SHA}.jpg"
    assert h.s3.objects[key] == PHOTO
    # Staged chunks are cleaned up; only the photo remains.
    assert list(h.s3.objects) == [key]
    assert url == f"https://files.example/{key}"

    linked = h.stream.pushed[-1]
    assert (linked.photo_url, linked.image_sha256) == (url, SHA)
    # Linking re-pushes the same version: same row, same seq, no new change.
    assert (linked.capture_id, linked.seq) == (h.stream.pushed[0].capture_id, 1)


def test_the_status_endpoint_reports_the_resume_point_and_404_when_unknown():
    h = Harness(small_chunks())
    uid = start(h).json()["uploadId"]
    put(h, uid, 0, 511)
    assert h.client.get(f"{UPLOADS}/{uid}").json() == {"offset": 512, "chunkSize": 512}
    assert h.client.get(f"{UPLOADS}/up_missing").status_code == 404


def test_starting_again_resumes_the_same_session():
    h = Harness(small_chunks())
    uid = start(h).json()["uploadId"]
    put(h, uid, 0, 511)
    again = start(h).json()
    assert (again["uploadId"], again["offset"]) == (uid, 512)


def test_a_repeated_chunk_is_200_with_the_current_offset_not_409():
    h = Harness(small_chunks())
    uid = start(h).json()["uploadId"]
    put(h, uid, 0, 511)
    r = put(h, uid, 0, 511)
    assert r.status_code == 200 and r.json() == {"offset": 512}


def test_an_overlapping_chunk_writes_only_the_new_tail():
    h = Harness(small_chunks())
    uid = start(h).json()["uploadId"]
    put(h, uid, 0, 511)
    assert put(h, uid, 256, 767).json() == {"offset": 768}
    put(h, uid, 768, len(PHOTO) - 1)
    r = h.client.post(f"{UPLOADS}/{uid}/complete", json={"sha256": SHA})
    assert r.status_code == 200, r.text


def test_a_chunk_past_the_offset_is_409():
    h = Harness(small_chunks())
    uid = start(h).json()["uploadId"]
    assert put(h, uid, 512, 1023).status_code == 409


def test_complete_before_all_bytes_or_with_the_wrong_hash_is_400():
    h = Harness(small_chunks())
    uid = start(h).json()["uploadId"]
    put(h, uid, 0, 511)
    assert h.client.post(f"{UPLOADS}/{uid}/complete", json={"sha256": SHA}).status_code == 400
    put(h, uid, 512, len(PHOTO) - 1)
    assert h.client.post(f"{UPLOADS}/{uid}/complete", json={"sha256": "0" * 64}).status_code == 400


def test_completing_twice_returns_the_same_url():
    h = Harness(small_chunks())
    session = start(h).json()
    uid = session["uploadId"]
    put(h, uid, 0, 511), put(h, uid, 512, 1023), put(h, uid, 1024, len(PHOTO) - 1)
    first = h.client.post(f"{UPLOADS}/{uid}/complete", json={"sha256": SHA})
    second = h.client.post(f"{UPLOADS}/{uid}/complete", json={"sha256": SHA})
    assert second.status_code == 200 and second.json() == first.json()


def test_a_known_photo_is_deduplicated_and_linked_to_the_new_entity():
    h = Harness(small_chunks())
    h.push(pole(pid="p-1"))
    h.push(pole(pid="p-2"))
    url = upload(h, "p-1")

    r = start(h, "p-2").json()
    assert r == {"uploadId": "", "chunkSize": 512, "offset": len(PHOTO),
                 "complete": True, "url": url}
    assert h.stream.pushed[-1].pid == "p-2" and h.stream.pushed[-1].photo_url == url


def test_a_photo_uploaded_before_its_observation_is_linked_on_first_push():
    h = Harness(small_chunks())
    url = upload(h, "p-9")
    h.push(pole(pid="p-9"))
    assert h.stream.pushed[-1].photo_url == url


def test_the_photo_survives_later_versions():
    h = Harness(small_chunks())
    h.push(pole())
    url = upload(h)
    h.push(pole(counter=2, comment="edited"))
    assert h.stream.pushed[-1].photo_url == url and h.stream.pushed[-1].seq == 2


def test_a_non_image_or_oversized_upload_is_refused():
    h = Harness(Settings(max_image_bytes=100))
    assert start(h).status_code == 413
    r = h.client.post(UPLOADS, json={"entityId": "p", "sha256": SHA, "byteSize": 10,
                                     "contentType": "text/plain"})
    assert r.status_code == 415


# ── review ────────────────────────────────────────────────────────────────────


def flagged(pid: str = "p-1", **fields: Any) -> dict[str, Any]:
    return pole(pid=pid, confidence=0.3, **fields)


def test_review_needs_the_review_permission():
    h = Harness()
    assert h.as_(ALICE).client.get("/observations/v1/review/batch").status_code == 403


def test_the_batch_routes_flagged_captures_once_with_full_records():
    h = Harness(small_chunks())
    h.as_(ALICE).push(flagged("p-1", photoId="ph-1"))
    h.as_(ALICE).push(flagged("p-2", photoId="ph-1"))    # same photo -> same capture
    h.as_(ALICE).push(pole(pid="p-3"))                   # nothing to review
    h.as_(EVE).push(flagged("p-4", deviceId="dev-e", vc={"dev-e": 1}))  # other org
    url = upload(h.as_(ALICE), "p-1")

    batch = h.as_(SUPERVISOR).client.get("/observations/v1/review/batch").json()
    (item,) = batch["items"]
    assert item["captureId"] == "ph-1"
    assert item["reason"] == {"kind": "low_confidence", "confidence": 0.3}
    assert item["enumerator"] == "Alice" and item["title"] == "Energy · pole ×2"

    (record,) = batch["records"]
    assert sorted(record["record"]["poleIds"]) == ["p-1", "p-2"]
    assert record["record"]["photos"] == [{"uri": url}]
    assert record["summary"]["capturedBy"] == {"id": "alice", "name": "Alice"}

    again = h.client.get("/observations/v1/review/batch").json()
    assert again["items"] == []


def test_a_decision_is_recorded_replayable_and_409_for_a_second_supervisor():
    h = Harness()
    h.as_(ALICE).push(flagged())
    capture = "p-1"
    body = {"outcome": "rejected", "rejectReason": "poor_photo",
            "decidedAt": "2026-09-26T10:05:00.000Z"}
    url = f"/observations/v1/stream/{capture}/review"

    h.as_(SUPERVISOR)
    first = h.client.patch(url, json=body, headers={"Idempotency-Key": "review-1"})
    assert first.status_code == 200, first.text
    record = h.stream.pushed[-1]
    assert (record.review_state, record.reject_reason, record.decided_by) == (
        "rejected", "poor_photo", "sam",
    )
    assert record.seq == 1  # a decision is not a new version of the observation

    replay = h.client.patch(url, json=body, headers={"Idempotency-Key": "review-1"})
    assert replay.status_code == 200
    other = h.client.patch(url, json=body, headers={"Idempotency-Key": "review-2"})
    assert other.status_code == 409


def test_a_supervisor_outside_the_team_is_refused():
    h = Harness()
    h.as_(EVE).push(flagged(deviceId="dev-e", vc={"dev-e": 1}))
    h.as_(SUPERVISOR)
    r = h.client.patch("/observations/v1/stream/p-1/review", json={"outcome": "approved"})
    assert r.status_code == 403


def test_my_records_lists_waiting_and_decided_captures():
    h = Harness()
    h.as_(ALICE).push(flagged("p-1"))
    h.as_(ALICE).push(flagged("p-2"))
    h.as_(ALICE).push(pole(pid="p-3"))
    h.as_(SUPERVISOR).client.patch(
        "/observations/v1/stream/p-2/review",
        json={"outcome": "approved", "decidedAt": "2026-09-26T10:05:00.000Z"},
    )

    mine = h.as_(ALICE).client.get("/observations/v1/records/mine").json()
    assert mine == [
        {"captureId": "p-1", "state": "waiting"},
        {"captureId": "p-2", "state": "approved", "decidedAt": "2026-09-26T10:05:00.000Z"},
    ]


def test_team_records_need_the_permission_and_cover_the_org():
    h = Harness()
    h.as_(ALICE).push(pole(pid="p-1"))
    h.as_(EVE).push(pole(pid="p-9", deviceId="dev-e", vc={"dev-e": 1}))
    assert h.as_(ALICE).client.get("/observations/v1/records/team").status_code == 403

    records = h.as_(SUPERVISOR).client.get("/observations/v1/records/team").json()
    assert [r["record"]["poleIds"] for r in records] == [["p-1"]]
    location = records[0]["record"]["location"]
    assert (location["latitude"], location["longitude"]) == (0.3476, 32.5825)


# ── conflict rules and claims ─────────────────────────────────────────────────


@pytest.mark.parametrize("a, b, expected", [
    ({"x": 1}, {"x": 1}, "EQUAL"),
    ({"x": 2}, {"x": 1}, "AFTER"),
    ({"x": 1}, {"x": 1, "y": 1}, "BEFORE"),
    ({"x": 2}, {"y": 1}, "CONCURRENT"),
])
def test_compare_vc(a, b, expected):
    assert compare_vc(a, b) == expected


def test_a_field_tie_goes_to_the_higher_device_id():
    a = {"pid": "p", "comment": "a", "vc": {"a": 1}, "deviceId": "dev-a",
         "updatedAt": "2026-09-26T10:00:00Z"}
    b = {"pid": "p", "comment": "b", "vc": {"b": 1}, "deviceId": "dev-b",
         "updatedAt": "2026-09-26T10:00:00Z", "deleted": True}
    merged = merge_fields(a, b)
    assert merged["comment"] == "b" and merged["deleted"] is True
    assert merged["vc"] == {"a": 1, "b": 1}


def test_without_clocks_the_later_update_wins():
    stored = {"vc": {}, "updatedAt": "2026-09-26T10:00:00Z"}
    older = {"vc": {"x": 1}, "updatedAt": "2026-09-26T09:00:00Z"}
    assert resolve(stored, older)[0] == "keep"


def test_casdoor_claims_become_an_observer():
    user = User(
        sub="u-1", name="alice", displayName="Alice A", owner="org-1",
        permissions=[{"name": "records:capture"}], roles=[{"name": "records:review"}],
    )
    observer = observer_from_claims(user)
    assert (observer.sub, observer.name, observer.org) == ("u-1", "Alice A", "org-1")
    assert observer.can("records:capture") and observer.is_supervisor
    assert not observer.can("records:read:team")
    assert observer_from_claims(user, enforce=False).can("records:read:team")
