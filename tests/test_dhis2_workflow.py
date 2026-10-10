"""Tests for the DHIS2 connection workflows, their schedules and the source activity.

The workflows run against Temporal's in-process time-skipping test server, with
the activities replaced by fakes registered under the same names — and with the
Pydantic data converter the real client uses — so what is tested is the
orchestration: window maths, ordering, run records, and that a stream's watermark
only moves after a successful fetch.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Optional

import pytest
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from smartai.connectors.dhis2.models import (
    Dhis2BackfillRequest,
    Dhis2PullRequest,
    Dhis2PullState,
    Dhis2PullUpdate,
    Dhis2SourceJob,
    Dhis2SourceResult,
    calculate_since,
    month_chunks,
)
from smartai.orchestration.schedules import (
    ScheduledConnection,
    build_dhis2_schedule,
    connection_schedules,
    dhis2_schedule_id,
)
from smartai.orchestration.workflows import Dhis2BackfillWorkflow, Dhis2PullWorkflow

TASK_QUEUE = "test-dhis2"


def run(coro):
    return asyncio.run(coro)


# ── pure helpers ──────────────────────────────────────────────────────────────


def test_calculate_since_subtracts_the_overlap():
    assert calculate_since("2026-09-29T10:15:00.000", 300) == "2026-09-29T10:10:00.000"
    assert calculate_since("2026-09-29T10:15:00.000", 0) == "2026-09-29T10:15:00.000"
    assert calculate_since(None, 300) is None


def test_month_chunks():
    assert month_chunks("2025-12-15", "2026-02-03") == [
        ("2025-12-15", "2025-12-31"),
        ("2026-01-01", "2026-01-31"),
        ("2026-02-01", "2026-02-03"),
    ]
    with pytest.raises(ValueError):
        month_chunks("2026-02-01", "2026-01-01")


# ── schedules ─────────────────────────────────────────────────────────────────


def test_a_dhis2_connection_has_one_schedule_per_enabled_stream():
    connection = ScheduledConnection(
        id="c1", type="dhis2", interval_minutes=30, active=False, streams={"data": 30, "tracker": 0, "metadata": 360}
    )
    schedule = build_dhis2_schedule("q", connection, "data")
    assert schedule.action.id == dhis2_schedule_id("c1", "data") == "dhis2-c1-data"
    assert schedule.action.task_queue == "q"
    assert schedule.action.workflow == "Dhis2PullWorkflow"
    assert schedule.action.args[0] == Dhis2PullRequest(connection_id="c1", stream="data", trigger="schedule")
    assert schedule.spec.intervals[0].every.total_seconds() == 1800
    assert schedule.state.paused is True

    schedules = connection_schedules("q", connection)
    assert sorted(schedules) == ["dhis2-c1-data", "dhis2-c1-metadata", "dhis2-c1-tracker"]
    assert schedules["dhis2-c1-tracker"] is None  # interval 0: no schedule


# ── workflows ─────────────────────────────────────────────────────────────────


class FakeActivities:
    """In-memory stand-ins for the three activities."""

    def __init__(
        self,
        watermark: Optional[str] = None,
        fail_source: bool = False,
        state: Optional[Dhis2PullState] = None,
    ) -> None:
        self.watermark = watermark
        self.fail_source = fail_source
        self.state = state
        self.requests: list[Dhis2PullRequest] = []
        self.jobs: list[Dhis2SourceJob] = []
        self.updates: list[Dhis2PullUpdate] = []

    def all(self) -> list:
        @activity.defn(name="begin_dhis2_pull")
        async def begin_dhis2_pull(request: Dhis2PullRequest) -> Dhis2PullState:
            self.requests.append(request)
            return self.state or Dhis2PullState(
                watermark=self.watermark, overlap_seconds=300, run_record_id="r1", max_run_attempts=1
            )

        @activity.defn(name="run_dhis2_source")
        async def run_dhis2_source(job: Dhis2SourceJob) -> Dhis2SourceResult:
            self.jobs.append(job)
            if self.fail_source:
                raise ApplicationError("DHIS2 is down", non_retryable=True)
            return Dhis2SourceResult(server_time="2026-09-29T10:30:00.000", since=job.since, counts={"aggregate": 3})

        @activity.defn(name="finish_dhis2_pull")
        async def finish_dhis2_pull(update: Dhis2PullUpdate) -> None:
            self.updates.append(update)
            if update.watermark:
                self.watermark = update.watermark

        return [begin_dhis2_pull, run_dhis2_source, finish_dhis2_pull]


async def execute(workflow_run, request, fakes: FakeActivities):
    async with await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env:
        async with Worker(
            env.client,
            task_queue=TASK_QUEUE,
            workflows=[Dhis2PullWorkflow, Dhis2BackfillWorkflow],
            activities=fakes.all(),
        ):
            return await env.client.execute_workflow(
                workflow_run, request, id=f"test-{uuid.uuid4()}", task_queue=TASK_QUEUE
            )


def test_incremental_run_reads_from_the_watermark_and_advances_it():
    fakes = FakeActivities(watermark="2026-09-29T10:15:00.000")
    result = run(execute(Dhis2PullWorkflow.run, Dhis2PullRequest(connection_id="c1", stream="data"), fakes))

    (job,) = fakes.jobs
    assert (job.connection_id, job.mode, job.since) == ("c1", "incremental", "2026-09-29T10:10:00.000")
    assert uuid.UUID(job.run_id)
    (update,) = fakes.updates
    assert (update.status, update.stream, update.run_record_id) == ("succeeded", "data", "r1")
    assert (update.watermark, update.records) == ("2026-09-29T10:30:00.000", 3)
    assert result.watermark == "2026-09-29T10:30:00.000" and result.counts == {"aggregate": 3}


def test_first_run_has_no_lower_bound():
    fakes = FakeActivities(watermark=None)
    run(execute(Dhis2PullWorkflow.run, Dhis2PullRequest(connection_id="c1", stream="tracker"), fakes))
    assert fakes.jobs[0].since is None and fakes.jobs[0].stream == "tracker"


def test_a_stopped_or_missing_connection_is_skipped():
    for state in (Dhis2PullState(found=False, active=False), Dhis2PullState(active=False, watermark="w")):
        fakes = FakeActivities(state=state)
        result = run(execute(Dhis2PullWorkflow.run, Dhis2PullRequest(connection_id="c1"), fakes))
        assert result.status == "skipped" and fakes.jobs == [] and fakes.updates == []


def test_failed_fetch_records_the_error_and_keeps_the_watermark():
    fakes = FakeActivities(watermark="2026-09-29T10:15:00.000", fail_source=True)
    with pytest.raises(WorkflowFailureError):
        run(execute(Dhis2PullWorkflow.run, Dhis2PullRequest(connection_id="c1", trigger="manual"), fakes))
    (update,) = fakes.updates
    assert update.status == "failed" and "DHIS2 is down" in update.error and update.watermark is None
    assert fakes.watermark == "2026-09-29T10:15:00.000"
    assert fakes.requests[0].trigger == "manual"


def test_backfill_runs_month_by_month_without_touching_the_watermark():
    fakes = FakeActivities(watermark="2026-09-29T10:15:00.000")
    request = Dhis2BackfillRequest(connection_id="c1", stream="data", start="2026-01-10", end="2026-03-05")
    result = run(execute(Dhis2BackfillWorkflow.run, request, fakes))

    assert fakes.requests[0].trigger == "backfill"
    assert [(j.mode, j.start, j.end) for j in fakes.jobs] == [
        ("backfill", "2026-01-10", "2026-01-31"),
        ("backfill", "2026-02-01", "2026-02-28"),
        ("backfill", "2026-03-01", "2026-03-05"),
    ]
    assert result.counts == {"aggregate": 9}
    (update,) = fakes.updates
    assert (update.status, update.records, update.watermark) == ("succeeded", 9, None)
    assert fakes.watermark == "2026-09-29T10:15:00.000"


def test_metadata_backfill_is_one_full_read():
    fakes = FakeActivities()
    run(execute(Dhis2BackfillWorkflow.run, Dhis2BackfillRequest(connection_id="c1", stream="metadata"), fakes))
    assert [(j.stream, j.start, j.end) for j in fakes.jobs] == [("metadata", None, None)]


# ── the source activity (real process handling, fake source) ──────────────────


def _source_ok(source: dict, job: dict, result_path: str) -> None:
    """Spawned in place of the QuixStreams source app: reports success."""
    import json

    assert source["password"] == "pw"  # handed over directly, never through Temporal
    with open(result_path, "w") as handle:
        json.dump({"server_time": "2026-09-29T10:30:00.000", "since": job["since"], "counts": {"event": 1}}, handle)


def _source_crash(source: dict, job: dict, result_path: str) -> None:
    raise SystemExit(3)


class FakeStore:
    async def dhis2_source(self, connection_id: str) -> dict:
        if connection_id == "gone":
            raise LookupError("unknown DHIS2 connection gone")
        return {"id": "ug", "url": "https://ug", "username": "u", "password": "pw"}


def _run_source_activity(monkeypatch, target, connection_id: str = "c1") -> Dhis2SourceResult:
    from temporalio.testing import ActivityEnvironment

    from smartai.orchestration import activities

    monkeypatch.setattr(activities, "run_source_app", target)
    monkeypatch.setattr(activities, "_POLL_INTERVAL", 0.05)
    monkeypatch.setattr(activities, "get_connection_store", lambda: FakeStore())
    job = Dhis2SourceJob(
        connection_id=connection_id,
        stream="tracker",
        mode="incremental",
        run_id=str(uuid.uuid4()),
        since="2026-09-29T10:10:00.000",
    )
    return run(ActivityEnvironment().run(activities.run_dhis2_source, job))


def test_source_activity_returns_what_the_source_process_reported(monkeypatch):
    result = _run_source_activity(monkeypatch, _source_ok)
    assert result == Dhis2SourceResult(
        server_time="2026-09-29T10:30:00.000", since="2026-09-29T10:10:00.000", counts={"event": 1}
    )


def test_source_activity_fails_when_the_process_leaves_no_result(monkeypatch):
    with pytest.raises(ApplicationError, match="exit code 3"):
        _run_source_activity(monkeypatch, _source_crash)


def test_source_activity_of_a_deleted_connection_is_not_retried(monkeypatch):
    with pytest.raises(ApplicationError, match="unknown DHIS2 connection") as raised:
        _run_source_activity(monkeypatch, _source_ok, "gone")
    assert raised.value.non_retryable is True
