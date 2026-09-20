"""Tests for `GET /observations/v1/stream`.

The route is exercised over HTTP with the ClickHouse service and the S3 manager
replaced by fakes, so the assertions are about the contract the endpoint offers:
which query parameters it accepts, what it rejects, what it hands the service, and
how it reports a ClickHouse outage.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

import pytest
from clickhouse_connect.driver.exceptions import ClickHouseError, OperationalError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from smartai.core.dependencies import (
    get_app_settings,
    get_iceberg_clickhouse_sync,
    get_s3_client,
)
from smartai.core.settings import Settings
from smartai.server.lakehouse.router import router
from smartai.server.lakehouse.schema import CaptureQueryParams, SyncStats

URL = "/observations/v1/stream"


def make_row(capture_id: str = "cap-001", **overrides: Any) -> dict[str, Any]:
    row = dict(
        capture_id=capture_id, device_id="dev-1", asset_type="pole", asset_id=None,
        lat=0.31, lon=32.58, altitude_m=None, gps_accuracy_m=4.2,
        captured_at=datetime(2026, 9, 18, 9, 0, tzinfo=timezone.utc),
        ingested_at=datetime(2026, 9, 18, 9, 1, tzinfo=timezone.utc),
        app_version="1.4.0", notes="cracked insulator", tag="leaning", deleted=False,
        image_uri="s3://lake/images/raw/2026/09/18/dev-1/cap-001.jpg",
        image_key="images/raw/2026/09/18/dev-1/cap-001.jpg",
        image_bytes=123456, image_sha256="ab" * 32, content_type="image/jpeg",
    )
    row.update(overrides)
    return row


class FakeSync:
    """Stands in for `IcebergClickHouseSync`, recording what the route asks of it."""

    table = "lakehouse.image_captures"

    def __init__(
        self,
        rows: Optional[list[dict[str, Any]]] = None,
        total: Optional[int] = None,
        *,
        error: Optional[Exception] = None,
    ) -> None:
        self.rows = [make_row()] if rows is None else rows
        self.total = len(self.rows) if total is None else total
        self.error = error
        self.sync_calls: list[bool] = []
        self.params: Optional[CaptureQueryParams] = None

    def describe_source(self) -> str:
        return "icebergS3('https://lake.s3.../image_captures', '***', '***')"

    async def sync(self, *, force: bool = False) -> SyncStats:
        if self.error:
            raise self.error
        self.sync_calls.append(force)
        return SyncStats(ran=True, rows_written=3, duration_ms=12.0,
                         watermark=datetime(2026, 9, 18, 9, 1, tzinfo=timezone.utc))

    async def query(self, params: CaptureQueryParams):
        if self.error:
            raise self.error
        self.params = params
        return list(self.rows), self.total


class FakeS3:
    def __init__(self, *, url: Optional[str] = "https://signed.example/img?sig=abc") -> None:
        self.url = url
        self.signed: list[tuple[str, int]] = []

    def key_from_uri(self, s3_uri: str) -> Optional[str]:
        prefix = "s3://lake/"
        return s3_uri[len(prefix):] if s3_uri.startswith(prefix) else None

    async def presigned_url(self, key: str, expires_in: int = 3600) -> Optional[str]:
        self.signed.append((key, expires_in))
        return self.url


def build_client(sync: FakeSync, s3: Optional[FakeS3] = None,
                 settings: Optional[Settings] = None) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_iceberg_clickhouse_sync] = lambda: sync
    app.dependency_overrides[get_s3_client] = lambda: (s3 or FakeS3())
    app.dependency_overrides[get_app_settings] = lambda: (settings or Settings())
    return TestClient(app)


# ── happy path ────────────────────────────────────────────────────────────────


def test_no_parameters_returns_the_default_page():
    sync = FakeSync(rows=[make_row(f"cap-{i:03d}") for i in range(3)], total=3)
    body = build_client(sync).get(URL).json()

    assert [i["capture_id"] for i in body["items"]] == ["cap-000", "cap-001", "cap-002"]
    assert body["total"] == 3
    assert body["limit"] == 50 and body["offset"] == 0
    assert body["has_more"] is False
    assert body["table"] == "lakehouse.image_captures"
    assert body["source"].startswith("icebergS3(")
    assert body["sync"]["ran"] is True and body["sync"]["rows_written"] == 3
    # Defaults: the route materialises before reading, without forcing.
    assert sync.sync_calls == [False]


def test_response_carries_the_full_capture_record():
    body = build_client(FakeSync()).get(URL).json()
    item = body["items"][0]
    assert item["device_id"] == "dev-1"
    assert item["captured_at"] == "2026-09-18T09:00:00Z"
    assert item["image_bytes"] == 123456
    assert item["image_url"] is None  # not requested


def test_an_empty_table_is_an_empty_page_not_an_error():
    body = build_client(FakeSync(rows=[], total=0)).get(URL).json()
    assert body["items"] == [] and body["total"] == 0 and body["has_more"] is False


# ── parameters reach the service ──────────────────────────────────────────────


def test_filters_are_parsed_and_handed_to_the_service():
    sync = FakeSync()
    build_client(sync).get(URL, params={
        "device_id": "dev-7", "asset_type": "transformer", "asset_id": "a-1",
        "capture_id": "cap-9", "captured_from": "2026-09-18T08:00:00Z",
        "captured_to": "2026-09-18T09:00:00Z", "ingested_since": "2026-09-18T08:30:00Z",
        "min_lat": -1.5, "max_lat": 2.5, "min_lon": 30.0, "max_lon": 35.0,
        "q": "crack", "order_by": "ingested_at", "order": "asc",
        "limit": 10, "offset": 20,
    })
    p = sync.params
    assert (p.device_id, p.asset_type.value, p.asset_id) == ("dev-7", "transformer", "a-1")
    assert p.captured_from == datetime(2026, 9, 18, 8, 0, tzinfo=timezone.utc)
    assert (p.min_lat, p.max_lon) == (-1.5, 35.0)
    assert (p.q, p.order_by.value, p.order.value) == ("crack", "ingested_at", "asc")
    assert (p.limit, p.offset) == (10, 20)


def test_the_tag_and_tombstone_filters_reach_the_service():
    sync = FakeSync()
    build_client(sync).get(URL, params={"tag": "leaning", "include_deleted": "true"})
    assert sync.params.tag == "leaning"
    assert sync.params.include_deleted is True


def test_tombstones_are_excluded_unless_asked_for():
    sync = FakeSync()
    build_client(sync).get(URL)
    assert sync.params.include_deleted is False


def test_a_tombstone_row_is_served_as_deleted():
    sync = FakeSync(rows=[make_row(deleted=True, tag="damaged")])
    item = build_client(sync).get(URL, params={"include_deleted": "true"}).json()["items"][0]
    assert item["deleted"] is True and item["tag"] == "damaged"


def test_a_row_written_before_the_columns_existed_reads_as_not_deleted():
    sync = FakeSync(rows=[make_row(deleted=None, tag=None)])
    item = build_client(sync).get(URL).json()["items"][0]
    assert item["deleted"] is False and item["tag"] is None


def test_naive_datetimes_are_treated_as_utc():
    sync = FakeSync()
    build_client(sync).get(URL, params={"captured_from": "2026-09-18T08:00:00"})
    assert sync.params.captured_from.tzinfo is timezone.utc


def test_refresh_forces_a_sync():
    sync = FakeSync()
    build_client(sync).get(URL, params={"refresh": "true"})
    assert sync.sync_calls == [True]


def test_sync_false_skips_materialisation_and_says_so():
    sync = FakeSync()
    body = build_client(sync).get(URL, params={"sync": "false"}).json()
    assert sync.sync_calls == []
    assert body["sync"]["ran"] is False
    assert body["sync"]["skipped_reason"] == "sync=false"
    assert body["items"], "a skipped sync still serves what is materialised"


# ── paging ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "offset, returned, total, expected",
    [(0, 3, 10, True), (7, 3, 10, False), (0, 0, 0, False), (5, 2, 8, True)],
)
def test_has_more_reflects_what_is_left_after_this_page(offset, returned, total, expected):
    sync = FakeSync(rows=[make_row(f"c{i}") for i in range(returned)], total=total)
    body = build_client(sync).get(URL, params={"offset": offset, "limit": 3}).json()
    assert body["has_more"] is expected


def test_reported_limit_is_capped_by_max_page_size():
    settings = Settings(clickhouse={"max_page_size": 25})
    body = build_client(FakeSync(), settings=settings).get(URL, params={"limit": 100}).json()
    assert body["limit"] == 25


# ── image URLs ────────────────────────────────────────────────────────────────


def test_image_urls_are_presigned_on_request():
    s3 = FakeS3()
    settings = Settings(clickhouse={"image_url_ttl_seconds": 900})
    body = build_client(FakeSync(), s3, settings).get(
        URL, params={"include_image_urls": "true"}).json()

    assert body["items"][0]["image_url"] == "https://signed.example/img?sig=abc"
    assert s3.signed == [("images/raw/2026/09/18/dev-1/cap-001.jpg", 900)]


def test_image_url_falls_back_to_the_key_derived_from_the_uri():
    """`image_key` is NOT NULL in ClickHouse, but it can still be blank."""
    s3 = FakeS3()
    sync = FakeSync(rows=[make_row(image_key="")])
    r = build_client(sync, s3).get(URL, params={"include_image_urls": "true"})
    assert r.status_code == 200
    assert s3.signed[0][0] == "images/raw/2026/09/18/dev-1/cap-001.jpg"
    assert r.json()["items"][0]["image_url"] == "https://signed.example/img?sig=abc"


def test_a_row_outside_our_bucket_is_not_signed():
    s3 = FakeS3()
    sync = FakeSync(rows=[make_row(image_key="", image_uri="s3://other-bucket/x.jpg")])
    r = build_client(sync, s3).get(URL, params={"include_image_urls": "true"})
    assert r.status_code == 200
    assert s3.signed == []
    assert r.json()["items"][0]["image_url"] is None


def test_a_failed_signature_leaves_the_url_null_without_failing_the_request():
    s3 = FakeS3(url=None)
    r = build_client(FakeSync(), s3).get(URL, params={"include_image_urls": "true"})
    assert r.status_code == 200
    assert r.json()["items"][0]["image_url"] is None


def test_nothing_is_signed_unless_asked():
    s3 = FakeS3()
    build_client(FakeSync(), s3).get(URL)
    assert s3.signed == []


# ── validation ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("params", [
    {"limit": 0},
    {"limit": 5000},
    {"offset": -1},
    {"asset_type": "spaceship"},
    {"order_by": "; DROP TABLE x"},
    {"order": "sideways"},
    {"min_lat": 91},
    {"max_lon": 181},
    {"captured_from": "not-a-date"},
    {"unknown_param": "x"},
])
def test_bad_parameters_are_rejected(params):
    assert build_client(FakeSync()).get(URL, params=params).status_code == 422


def test_an_injection_string_is_accepted_as_a_plain_filter_value():
    """It must reach the service as data; the SQL layer binds it as a parameter."""
    sync = FakeSync(rows=[], total=0)
    r = build_client(sync).get(URL, params={"device_id": "dev-0' OR 1=1 --"})
    assert r.status_code == 200
    assert sync.params.device_id == "dev-0' OR 1=1 --"
    assert r.json()["total"] == 0


# ── failure modes ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("error", [
    ClickHouseError("connection refused"),
    OperationalError("server unreachable"),
])
def test_a_clickhouse_outage_is_reported_as_bad_gateway(error):
    r = build_client(FakeSync(error=error)).get(URL)
    assert r.status_code == 502
    assert "ClickHouse unavailable" in r.json()["detail"]


# ── wiring ────────────────────────────────────────────────────────────────────


def test_the_route_is_registered_with_its_documented_contract():
    app = FastAPI()
    app.include_router(router)
    spec = app.openapi()["paths"][URL]["get"]

    assert "ingest query" in spec["tags"]
    assert spec["summary"].startswith("Stream s3 uploaded Iceberg files")
    assert spec["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "StreamQueryResponse"
    )
    # Every filter is an optional query parameter.
    names = {p["name"] for p in spec["parameters"]}
    assert {"limit", "offset", "device_id", "asset_type", "captured_from", "q",
            "order_by", "sync", "refresh", "include_image_urls", "tag",
            "include_deleted"} <= names
    assert not any(p.get("required") for p in spec["parameters"])


def test_the_streaming_post_route_still_exists_alongside_the_get():
    app = FastAPI()
    app.include_router(router)
    assert set(app.openapi()["paths"][URL]) == {"get", "post"}
