"""Unit tests for the DHIS2 API client — no DHIS2 needed.

Requests are answered by an `httpx.MockTransport`, so the tests assert on the
requests the client *makes* (paths, window parameters, paging) and on how it
reads the responses.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime

import httpx
import pytest

from smartai.connection.dhis2_httpx_manager import DHIS2ClientManager, ids, month_windows


def run(coro):
    """Drive a coroutine to completion (no pytest-asyncio in this project)."""
    return asyncio.run(coro)


async def collect(iterator) -> list:
    return [item async for item in iterator]


def make_client(handler, **kwargs) -> tuple[DHIS2ClientManager, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = DHIS2ClientManager(
        base_url="https://dhis.test/api/",
        username="user",
        password="secret",
        transport=httpx.MockTransport(record),
        retry_wait_min=0,
        retry_wait_max=0,
        **kwargs,
    )
    return client, requests


def test_explicit_connection_details_are_kept():
    client, _ = make_client(lambda r: httpx.Response(200, json={}))
    assert client.base_url == "https://dhis.test/api"
    assert client.auth == ("user", "secret")


def test_month_windows_split_on_calendar_months():
    assert month_windows("2026-01-15", "2026-03-10") == [
        (date(2026, 1, 15), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 2, 28)),
        (date(2026, 3, 1), date(2026, 3, 10)),
    ]
    assert month_windows("2026-05-01", "2026-05-01") == [(date(2026, 5, 1), date(2026, 5, 1))]


def test_ids_accepts_references_and_plain_ids():
    assert ids([{"id": "a"}, "b"]) == ["a", "b"]
    assert ids(None) == []


def test_incremental_data_values_filter_on_last_updated():
    client, requests = make_client(
        lambda r: httpx.Response(200, json={"dataValues": [{"dataElement": r.url.params["dataSet"]}]})
    )
    pages = run(
        collect(
            client.iter_data_values(
                ["ds1", "ds2"], ["ou1", "ou2"], last_updated=datetime(2026, 9, 29, 10, 0)
            )
        )
    )

    assert pages == [[{"dataElement": "ds1"}], [{"dataElement": "ds2"}]]
    assert [r.url.path for r in requests] == ["/api/dataValueSets"] * 2
    params = requests[0].url.params
    assert params["lastUpdated"] == "2026-09-29T10:00:00.000"
    assert params.get_list("orgUnit") == ["ou1", "ou2"]
    assert params["children"] == "true"
    assert params["includeDeleted"] == "true"
    assert "startDate" not in params and "page" not in params


def test_backfill_data_values_request_one_month_at_a_time():
    client, requests = make_client(lambda r: httpx.Response(200, json={}))
    pages = run(
        collect(client.iter_data_values(["ds1"], ["ou1"], start_date="2026-01-01", end_date="2026-02-10"))
    )

    assert pages == []  # empty responses yield nothing
    assert [(r.url.params["startDate"], r.url.params["endDate"]) for r in requests] == [
        ("2026-01-01", "2026-01-31"),
        ("2026-02-01", "2026-02-10"),
    ]
    assert "lastUpdated" not in requests[0].url.params


def test_data_values_need_a_window():
    client, _ = make_client(lambda r: httpx.Response(200, json={}))
    with pytest.raises(ValueError):
        run(collect(client.iter_data_values(["ds1"], ["ou1"])))


def test_tracker_pages_until_a_short_page():
    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        return httpx.Response(200, json={"events": [{"event": f"e{page}{i}"} for i in range(2 if page < 3 else 1)]})

    client, requests = make_client(handler)
    pages = run(
        collect(client.iter_tracker("events", ["p1"], ["ou1", "ou2"], updated_after="2026-09-29T10:00:00", page_size=2))
    )

    assert [len(p) for p in pages] == [2, 2, 1]
    assert [r.url.params["page"] for r in requests] == ["1", "2", "3"]
    params = requests[0].url.params
    assert requests[0].url.path == "/api/tracker/events"
    assert params["program"] == "p1"
    assert params["orgUnits"] == "ou1,ou2"
    assert params["orgUnitMode"] == "DESCENDANTS"
    assert params["updatedAfter"] == "2026-09-29T10:00:00"


def test_tracker_reads_legacy_instances_key_and_params():
    client, requests = make_client(
        lambda r: httpx.Response(200, json={"instances": [{"enrollment": "en1"}]}),
        tracker_legacy_params=True,
    )
    pages = run(collect(client.iter_tracker("enrollments", ["p1"], occurred_after="2026-01-01")))

    assert pages == [[{"enrollment": "en1"}]]
    params = requests[0].url.params
    assert params["ouMode"] == "ACCESSIBLE"
    assert params["enrolledAfter"] == "2026-01-01"
    assert "orgUnitMode" not in params


def test_metadata_follows_the_pager():
    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        pager = {"page": page, "nextPage": "next"} if page < 2 else {"page": page}
        return httpx.Response(200, json={"pager": pager, "dataElements": [{"id": f"de{page}"}]})

    client, requests = make_client(handler)
    pages = run(collect(client.iter_metadata("dataElements", fields="id,name", last_updated="2026-09-01T00:00:00")))

    assert pages == [[{"id": "de1"}], [{"id": "de2"}]]
    assert requests[0].url.params["filter"] == "lastUpdated:gt:2026-09-01T00:00:00"
    assert requests[0].url.params["fields"] == "id,name"


def test_server_errors_are_retried_but_client_errors_are_not():
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"serverDate": "2026-09-29T10:15:00.123"})

    client, _ = make_client(flaky)
    assert run(client.get_server_time()) == datetime(2026, 9, 29, 10, 15, 0, 123000)
    assert calls["n"] == 3

    client, requests = make_client(lambda r: httpx.Response(409, json={}))
    with pytest.raises(httpx.HTTPStatusError):
        run(client.get_server_time())
    assert len(requests) == 1
