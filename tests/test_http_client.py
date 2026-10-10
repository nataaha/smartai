"""Tests for the generic HTTP pull client and the source's pull loop — the remote
API is an `httpx.MockTransport`."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from smartai.connectors.http.client import (
    BlockedURLError,
    HttpPullClient,
    check_host,
    extract_records,
    is_retryable,
    request_watermark,
)
from smartai.connectors.http.models import (
    ConnectionRuntime,
    ConnectionSpec,
    HttpSourceJob,
    format_watermark,
    resolve_path,
)
from smartai.connectors.http.source import pull

run = asyncio.run


def runtime(secret: str | None = None, **spec: Any) -> ConnectionRuntime:
    spec.setdefault("request", {"url": "https://api.example.test/items"})
    spec.setdefault("retry", {"attempts": 3, "wait_min": 0, "wait_max": 0})
    return ConnectionRuntime(id="c1", organization="moh", spec=ConnectionSpec.model_validate(spec), secret=secret)


def collect(rt: ConnectionRuntime, handler, watermark: str | None = None) -> tuple[list, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    async def go():
        client = HttpPullClient(rt, transport=httpx.MockTransport(record))
        return [page async for page in client.iter_pages(watermark)]

    return run(go()), requests


# ── helpers ───────────────────────────────────────────────────────────────────


def test_resolve_path_and_extract_records():
    body = {"data": {"items": [{"id": 1}, 2]}, "meta": [{"next": "x"}]}
    assert resolve_path(body, "data.items.0.id") == 1
    assert resolve_path(body, "meta.0.next") == "x"
    assert resolve_path(body, "nope.x") is None
    assert extract_records(body, "data.items") == [{"id": 1}, {"value": 2}]
    assert extract_records({"id": 1}, "") == [{"id": 1}]
    assert extract_records(body, "missing") == []


def test_watermark_formats():
    assert format_watermark("2026-10-01T10:00:00+00:00", "iso") == "2026-10-01T10:00:00.000Z"
    assert format_watermark("2026-10-01T10:00:00+00:00", "date") == "2026-10-01"
    assert format_watermark("2026-10-01T00:00:00+00:00", "epoch") == "1790812800"
    assert format_watermark("2026-10-01T00:00:00+00:00", "%Y%m%d") == "20261001"
    assert format_watermark("abc-17", "iso") == "abc-17"  # not a timestamp: as is


def test_request_watermark_applies_initial_value_and_overlap():
    rt = runtime(incremental={"mode": "fetch_time", "overlap_seconds": 60, "initial_value": "2026-01-01T00:00:00Z"})
    assert request_watermark(rt, None) == "2026-01-01T00:00:00.000Z"
    assert request_watermark(rt, "2026-10-01T10:00:00.000+00:00") == "2026-10-01T09:59:00.000Z"
    assert request_watermark(runtime(), "2026-10-01T10:00:00Z") is None


def test_link_local_addresses_are_always_blocked():
    with pytest.raises(BlockedURLError):
        check_host("169.254.169.254", block_private=False)
    check_host("10.0.0.5", block_private=False)
    with pytest.raises(BlockedURLError):
        check_host("10.0.0.5", block_private=True)


# ── auth ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("auth", "check"),
    [
        ({"type": "none"}, lambda r: "Authorization" not in r.headers),
        ({"type": "bearer"}, lambda r: r.headers["Authorization"] == "Bearer tok"),
        ({"type": "basic", "username": "ada"}, lambda r: r.headers["Authorization"].startswith("Basic ")),
        ({"type": "api_key", "key_name": "X-Key"}, lambda r: r.headers["X-Key"] == "tok"),
        ({"type": "api_key", "key_name": "key", "key_location": "query"}, lambda r: r.url.params["key"] == "tok"),
    ],
)
def test_auth_types(auth, check):
    (_page,), (request,) = collect(runtime("tok", auth=auth), lambda r: httpx.Response(200, json=[]))
    assert check(request)


# ── pagination ────────────────────────────────────────────────────────────────


def test_page_number_pagination_stops_at_a_short_page():
    def handler(request):
        page = int(request.url.params["page"])
        return httpx.Response(200, json={"results": [{"id": page * 10 + i} for i in range(2 if page < 3 else 1)]})

    pages, requests = collect(
        runtime(pagination={"type": "page", "page_size": 2, "size_param": "per_page"}, response={"records_path": "results"}),
        handler,
    )
    assert [len(p.records) for p in pages] == [2, 2, 1]
    assert [r.url.params["page"] for r in requests] == ["1", "2", "3"]
    assert requests[0].url.params["per_page"] == "2"


def test_offset_pagination():
    def handler(request):
        offset = int(request.url.params["offset"])
        return httpx.Response(200, json=[{"id": offset + i} for i in range(3 if offset < 6 else 0)])

    pages, requests = collect(runtime(pagination={"type": "offset", "page_size": 3, "size_param": "limit"}), handler)
    assert [r.url.params["offset"] for r in requests] == ["0", "3", "6"]
    assert sum(len(p.records) for p in pages) == 6


def test_cursor_pagination():
    def handler(request):
        cursor = request.url.params.get("after")
        nxt = {None: "a", "a": "b", "b": None}[cursor]
        return httpx.Response(200, json={"items": [{"c": cursor}], "next": nxt})

    pages, requests = collect(
        runtime(
            pagination={"type": "cursor", "cursor_path": "next", "cursor_param": "after"},
            response={"records_path": "items"},
        ),
        handler,
    )
    assert len(pages) == 3
    assert [r.url.params.get("after") for r in requests] == [None, "a", "b"]


def test_next_link_pagination_from_body_and_header():
    def body_handler(request):
        if request.url.path == "/items":
            return httpx.Response(200, json={"rows": [{"id": 1}], "links": {"next": "/items/p2?x=1"}})
        return httpx.Response(200, json={"rows": [{"id": 2}], "links": {"next": None}})

    pages, requests = collect(
        runtime("k", auth={"type": "api_key", "key_name": "key", "key_location": "query"},
                pagination={"type": "next_link", "next_link_path": "links.next"}, response={"records_path": "rows"}),
        body_handler,
    )
    assert [p.records[0]["id"] for p in pages] == [1, 2]
    assert str(requests[1].url) == "https://api.example.test/items/p2?x=1&key=k"

    def header_handler(request):
        if "page2" in str(request.url):
            return httpx.Response(200, json=[{"id": 2}])
        return httpx.Response(200, json=[{"id": 1}], headers={"Link": '<https://api.example.test/page2>; rel="next"'})

    pages, _ = collect(runtime(pagination={"type": "next_link"}), header_handler)
    assert len(pages) == 2


def test_max_pages_caps_a_run():
    pages, _ = collect(
        runtime(pagination={"type": "page", "page_size": 1, "max_pages": 3}),
        lambda r: httpx.Response(200, json=[{"id": 1}]),
    )
    assert len(pages) == 3


# ── retries ───────────────────────────────────────────────────────────────────


def test_server_errors_and_throttling_are_retried():
    answers = iter([httpx.Response(503), httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(200, json=[{"id": 1}])])
    pages, requests = collect(runtime(), lambda r: next(answers))
    assert len(requests) == 3 and pages[0].records == [{"id": 1}]


def test_client_errors_are_not_retried():
    with pytest.raises(httpx.HTTPStatusError) as raised:
        collect(runtime(), lambda r: httpx.Response(404))
    assert not is_retryable(raised.value)
    assert is_retryable(httpx.ConnectError("boom"))


# ── the pull loop ─────────────────────────────────────────────────────────────


def pull_with(rt: ConnectionRuntime, handler, watermark: str | None = None):
    sent: list[dict] = []
    requests: list[httpx.Request] = []

    def record(request):
        requests.append(request)
        return handler(request)

    client = HttpPullClient(rt, transport=httpx.MockTransport(record))
    job = HttpSourceJob(connection_id="c1", run_id="run-1", watermark=watermark)
    result = run(pull(rt, job, client, sent.append))
    return result, sent, requests


def test_pull_emits_envelopes_and_advances_a_record_field_watermark():
    rt = runtime(
        request={"url": "https://api.example.test/items", "params": {"q": "updated>{{watermark}}"}},
        response={"record_key": "id", "version_field": "updated"},
        incremental={"mode": "record_field", "field": "updated", "param": "since", "format": "raw"},
        mapping={"table": "items", "columns": [{"name": "id", "type": "Int64"}]},
    )
    records = [{"id": 1, "updated": "2026-10-01T10:00:00Z"}, {"id": 2, "updated": "2026-10-02T08:00:00Z"}]
    result, sent, (request,) = pull_with(rt, lambda r: httpx.Response(200, json=records), "2026-09-30T00:00:00Z")

    assert request.url.params["since"] == "2026-09-30T00:00:00Z"
    assert request.url.params["q"] == "updated>2026-09-30T00:00:00Z"
    assert (result.records, result.pages, result.watermark) == (2, 1, "2026-10-02T08:00:00Z")
    assert [m["record_key"] for m in sent] == ["1", "2"]
    assert sent[0]["version"] == "2026-10-01T10:00:00Z"
    assert sent[0]["target"] == {"table": "data", "resource": "records", "fields": sent[0]["target"]["fields"]}
    assert sent[0]["connection_id"] == "c1" and sent[0]["organization"] == "moh" and sent[0]["run_id"] == "run-1"


def test_pull_keeps_the_watermark_when_nothing_new_came():
    rt = runtime(incremental={"mode": "record_field", "field": "n"})
    result, sent, _ = pull_with(rt, lambda r: httpx.Response(200, json=[]), "17")
    assert result.watermark == "17" and sent == []


def test_fetch_time_watermark_is_the_start_of_the_run():
    rt = runtime(incremental={"mode": "fetch_time", "param": "since"})
    result, sent, (request,) = pull_with(rt, lambda r: httpx.Response(200, json=[{"a": 1}]))
    assert "since" not in request.url.params  # first run, no initial value
    assert result.watermark == sent[0]["fetched_at"]
