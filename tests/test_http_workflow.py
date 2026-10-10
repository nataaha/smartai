"""Tests for the HTTP pull workflow, its schedules and the source activity.

As for DHIS2 connections, the workflow runs on Temporal's time-skipping test server with the
activities replaced by fakes registered under the same names — and with the
Pydantic data converter the real client uses.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Optional

import pytest
from temporalio import activity
from temporalio.client import ScheduleAlreadyRunningError, WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from smartai.connectors.http.models import (
    HttpPullRequest,
    HttpPullState,
    HttpPullUpdate,
    HttpSourceJob,
    HttpSourceResult,
)
from smartai.orchestration.schedules import (
    ScheduledConnection,
    build_http_schedule,
    ensure_connection_schedules,
    http_schedule_id,
)
from smartai.orchestration.workflows import HttpPullWorkflow

TASK_QUEUE = "test-http"


def run(coro):
    return asyncio.run(coro)


# ── schedules ─────────────────────────────────────────────────────────────────


def test_schedule_is_built_from_the_connection():
    schedule = build_http_schedule("q", ScheduledConnection(id="c1", interval_minutes=60, active=False))
    assert schedule.action.id == http_schedule_id("c1") == "http-c1"
    assert schedule.action.workflow == "HttpPullWorkflow"
    assert schedule.action.args[0] == HttpPullRequest(connection_id="c1", trigger="schedule")
    assert schedule.action.task_queue == "q"
    assert schedule.spec.intervals[0].every.total_seconds() == 3600
    assert schedule.state.paused is True


class FakeScheduleClient:
    def __init__(self, existing: list[str]) -> None:
        self.existing = set(existing)
        self.created: list[str] = []
        self.updated: list[str] = []
        self.deleted: list[str] = []

    async def list_schedules(self):
        async def listing():
            for sid in sorted(self.existing):
                yield SimpleNamespace(id=sid)

        return listing()

    async def create_schedule(self, sid, schedule):
        if sid in self.existing:
            raise ScheduleAlreadyRunningError()
        self.existing.add(sid)
        self.created.append(sid)

    def get_schedule_handle(self, sid):
        async def update(fn):
            self.updated.append(sid)

        async def delete():
            self.existing.discard(sid)
            self.deleted.append(sid)

        return SimpleNamespace(update=update, delete=delete)


def test_reconciliation_creates_updates_and_removes_orphans():
    # `dhis2-ug-data` is a per-config-source schedule of an earlier version.
    client = FakeScheduleClient(["http-old", "http-c1", "dhis2-ug-data", "dhis2-d1-tracker", "other"])
    kept = run(
        ensure_connection_schedules(
            client,
            "q",
            [
                ScheduledConnection(id="c1", interval_minutes=60, active=True),
                ScheduledConnection(id="c2", interval_minutes=30, active=False),
                ScheduledConnection(
                    id="d1", type="dhis2", interval_minutes=15, active=True,
                    streams={"data": 15, "tracker": 0, "metadata": 360},
                ),
            ],
        )
    )
    assert kept == ["dhis2-d1-data", "dhis2-d1-metadata", "http-c1", "http-c2"]
    assert client.deleted[:3] == ["dhis2-d1-tracker", "dhis2-ug-data", "http-old"]
    assert "other" in client.existing  # not ours
    assert client.created == ["http-c2", "dhis2-d1-data", "dhis2-d1-metadata"] and client.updated == ["http-c1"]


# ── the workflow ──────────────────────────────────────────────────────────────


class FakeActivities:
    def __init__(self, state: Optional[HttpPullState] = None, fail: bool = False) -> None:
        self.state = state or HttpPullState(watermark="w1", run_record_id="r1", max_run_attempts=2)
        self.fail = fail
        self.jobs: list[HttpSourceJob] = []
        self.updates: list[HttpPullUpdate] = []
        self.requests: list[HttpPullRequest] = []

    def all(self) -> list:
        @activity.defn(name="begin_http_pull")
        async def begin_http_pull(request: HttpPullRequest) -> HttpPullState:
            self.requests.append(request)
            return self.state

        @activity.defn(name="run_http_source")
        async def run_http_source(job: HttpSourceJob) -> HttpSourceResult:
            self.jobs.append(job)
            if self.fail:
                raise ApplicationError("HTTP 401 from https://api", non_retryable=True)
            return HttpSourceResult(watermark="w2", records=5, pages=2)

        @activity.defn(name="finish_http_pull")
        async def finish_http_pull(update: HttpPullUpdate) -> None:
            self.updates.append(update)

        return [begin_http_pull, run_http_source, finish_http_pull]


async def execute(request: HttpPullRequest, fakes: FakeActivities):
    async with await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env:
        async with Worker(env.client, task_queue=TASK_QUEUE, workflows=[HttpPullWorkflow], activities=fakes.all()):
            return await env.client.execute_workflow(
                HttpPullWorkflow.run, request, id=f"http-test-{uuid.uuid4()}", task_queue=TASK_QUEUE
            )


def test_a_run_reads_from_the_watermark_and_records_success():
    fakes = FakeActivities()
    result = run(execute(HttpPullRequest(connection_id="c1"), fakes))

    (job,) = fakes.jobs
    assert (job.connection_id, job.watermark) == ("c1", "w1") and uuid.UUID(job.run_id)
    (update,) = fakes.updates
    assert (update.status, update.run_record_id, update.watermark, update.records, update.pages) == (
        "succeeded", "r1", "w2", 5, 2)
    assert (result.status, result.records, result.watermark) == ("succeeded", 5, "w2")


def test_a_stopped_or_missing_connection_is_skipped():
    for state in (HttpPullState(found=False, active=False), HttpPullState(active=False, watermark="w")):
        fakes = FakeActivities(state)
        result = run(execute(HttpPullRequest(connection_id="c1"), fakes))
        assert result.status == "skipped" and fakes.jobs == [] and fakes.updates == []


def test_a_failed_run_records_the_error_and_keeps_the_watermark():
    fakes = FakeActivities(fail=True)
    with pytest.raises(WorkflowFailureError):
        run(execute(HttpPullRequest(connection_id="c1", trigger="manual"), fakes))
    (update,) = fakes.updates
    assert update.status == "failed" and "HTTP 401" in update.error and update.watermark is None
    assert fakes.requests[0].trigger == "manual"


# ── the source activity (real process handling, fake source) ──────────────────


def _source_ok(runtime: dict, job: dict, result_path: str) -> None:
    with open(result_path, "w") as handle:
        handle.write(HttpSourceResult(watermark=job["watermark"] + "+", records=3, pages=1).model_dump_json())


def _source_unauthorised(runtime: dict, job: dict, result_path: str) -> None:
    import json

    with open(f"{result_path}.error", "w") as handle:
        json.dump({"error": "HTTP 401 from https://api", "retryable": False}, handle)
    raise SystemExit(1)


class FakeStore:
    async def runtime(self, connection_id: str):
        from smartai.connectors.http.models import ConnectionRuntime, ConnectionSpec

        if connection_id == "gone":
            raise LookupError("unknown connection gone")
        return ConnectionRuntime(
            id=connection_id, spec=ConnectionSpec(request={"url": "https://api.example.test"}), secret="tok"
        )


def _run_activity(monkeypatch, target, connection_id: str = "c1") -> HttpSourceResult:
    from temporalio.testing import ActivityEnvironment

    from smartai.orchestration import activities

    monkeypatch.setattr(activities, "run_http_source_app", target)
    monkeypatch.setattr(activities, "_POLL_INTERVAL", 0.05)
    monkeypatch.setattr(activities, "get_connection_store", lambda: FakeStore())
    job = HttpSourceJob(connection_id=connection_id, run_id=str(uuid.uuid4()), watermark="w1")
    return run(ActivityEnvironment().run(activities.run_http_source, job))


def test_source_activity_returns_what_the_process_reported(monkeypatch):
    assert _run_activity(monkeypatch, _source_ok) == HttpSourceResult(watermark="w1+", records=3, pages=1)


def test_source_activity_surfaces_the_error_and_whether_to_retry(monkeypatch):
    with pytest.raises(ApplicationError, match="HTTP 401") as raised:
        _run_activity(monkeypatch, _source_unauthorised)
    assert raised.value.non_retryable is True

    with pytest.raises(ApplicationError, match="unknown connection") as raised:
        _run_activity(monkeypatch, _source_ok, "gone")
    assert raised.value.non_retryable is True
