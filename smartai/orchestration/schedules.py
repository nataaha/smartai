"""Temporal Schedules of the connections, kept in step with their Postgres rows.

An HTTP pull connection has one schedule (`http-<id>`); a DHIS2 connection has
one per stream it syncs (`dhis2-<id>-data|tracker|metadata`, a stream with an
interval of 0 has none). The `/connections` API keeps them in step through
:class:`ConnectionScheduler` as connections change; `ensure_connection_schedules`
repairs any drift (e.g. Temporal was down during an edit) when the worker starts,
and deletes the schedules of connections that are gone — including the
per-config-source `dhis2-<source>-<stream>` schedules of earlier versions.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any, Iterable, Optional

from pydantic import BaseModel, Field
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
    ScheduleUpdate,
)
from temporalio.service import RPCError, RPCStatusCode

from smartai.connectors.dhis2.models import STREAMS, Dhis2BackfillRequest, Dhis2PullRequest
from smartai.connectors.http.models import HttpPullRequest
from smartai.orchestration.workflows import (
    Dhis2BackfillWorkflow,
    Dhis2PullWorkflow,
    FhirPullWorkflow,
    HttpPullWorkflow,
)

logger = logging.getLogger(__name__)

HTTP_SCHEDULE_PREFIX = "http-"
DHIS2_SCHEDULE_PREFIX = "dhis2-"
FHIR_SCHEDULE_PREFIX = "fhir-"


class ScheduledConnection(BaseModel):
    """What a connection's schedules are built from."""

    id: str
    interval_minutes: int
    active: bool
    type: str = "http"
    #: DHIS2: minutes between runs per stream (0 = no schedule).
    streams: dict[str, int] = Field(default_factory=dict)


def http_schedule_id(connection_id: str) -> str:
    return f"{HTTP_SCHEDULE_PREFIX}{connection_id}"


def fhir_schedule_id(connection_id: str) -> str:
    return f"{FHIR_SCHEDULE_PREFIX}{connection_id}"


def dhis2_schedule_id(connection_id: str, stream: str) -> str:
    return f"{DHIS2_SCHEDULE_PREFIX}{connection_id}-{stream}"


def _schedule(workflow: Any, request: BaseModel, sid: str, task_queue: str, minutes: int, active: bool) -> Schedule:
    schedule = Schedule(
        action=ScheduleActionStartWorkflow(workflow, request, id=sid, task_queue=task_queue),
        spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=timedelta(minutes=max(1, minutes)))]),
        # A run still going when the next is due is left to finish; the skipped
        # tick's window is covered by the following run.
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
    )
    schedule.state.paused = not active
    return schedule


def build_http_schedule(task_queue: str, connection: ScheduledConnection) -> Schedule:
    return _schedule(
        HttpPullWorkflow.run,
        HttpPullRequest(connection_id=connection.id, trigger="schedule"),
        http_schedule_id(connection.id),
        task_queue,
        connection.interval_minutes,
        connection.active,
    )


def build_fhir_schedule(task_queue: str, connection: ScheduledConnection) -> Schedule:
    return _schedule(
        FhirPullWorkflow.run,
        HttpPullRequest(connection_id=connection.id, trigger="schedule"),
        fhir_schedule_id(connection.id),
        task_queue,
        connection.interval_minutes,
        connection.active,
    )


def build_dhis2_schedule(task_queue: str, connection: ScheduledConnection, stream: str) -> Schedule:
    return _schedule(
        Dhis2PullWorkflow.run,
        Dhis2PullRequest(connection_id=connection.id, stream=stream, trigger="schedule"),
        dhis2_schedule_id(connection.id, stream),
        task_queue,
        connection.streams.get(stream, 0),
        connection.active,
    )


def connection_schedules(task_queue: str, connection: ScheduledConnection) -> dict[str, Optional[Schedule]]:
    """Every schedule id the connection may have; `None`: that schedule must not exist."""
    if connection.type == "dhis2":
        return {
            dhis2_schedule_id(connection.id, stream): (
                build_dhis2_schedule(task_queue, connection, stream) if connection.streams.get(stream, 0) > 0 else None
            )
            for stream in STREAMS
        }
    if connection.type == "hl7v2":
        return {}  # pushed by the sender to the MLLP listener: nothing to schedule
    if connection.type == "fhir":
        return {fhir_schedule_id(connection.id): build_fhir_schedule(task_queue, connection)}
    return {http_schedule_id(connection.id): build_http_schedule(task_queue, connection)}


async def _ignore_missing(call) -> None:
    try:
        await call
    except RPCError as exc:
        if exc.status != RPCStatusCode.NOT_FOUND:
            raise


class ConnectionScheduler:
    """Keeps a connection's Temporal schedules and runs in step with its row."""

    def __init__(self, client: Client, task_queue: str) -> None:
        self._client = client
        self._task_queue = task_queue

    async def _put(self, sid: str, schedule: Schedule) -> None:
        try:
            await self._client.create_schedule(sid, schedule)
        except ScheduleAlreadyRunningError:
            await self._client.get_schedule_handle(sid).update(lambda _current: ScheduleUpdate(schedule=schedule))

    async def upsert(self, connection: ScheduledConnection) -> None:
        for sid, schedule in connection_schedules(self._task_queue, connection).items():
            if schedule is None:
                await _ignore_missing(self._client.get_schedule_handle(sid).delete())
            else:
                await self._put(sid, schedule)

    async def delete(self, connection_id: str) -> None:
        """Remove every schedule the connection may have, whatever its type."""
        sids = [
            http_schedule_id(connection_id),
            fhir_schedule_id(connection_id),
            *(dhis2_schedule_id(connection_id, s) for s in STREAMS),
        ]
        for sid in sids:
            await _ignore_missing(self._client.get_schedule_handle(sid).delete())

    async def start_run(self, connection_id: str) -> str:
        """Start an HTTP pull now, outside the schedule; returns the workflow id."""
        workflow_id = f"{http_schedule_id(connection_id)}-manual-{uuid.uuid4()}"
        await self._client.start_workflow(
            HttpPullWorkflow.run,
            HttpPullRequest(connection_id=connection_id, trigger="manual"),
            id=workflow_id,
            task_queue=self._task_queue,
        )
        return workflow_id

    async def start_fhir_run(self, connection_id: str) -> str:
        """Start a FHIR pull now, outside the schedule; returns the workflow id."""
        workflow_id = f"{fhir_schedule_id(connection_id)}-manual-{uuid.uuid4()}"
        await self._client.start_workflow(
            FhirPullWorkflow.run,
            HttpPullRequest(connection_id=connection_id, trigger="manual"),
            id=workflow_id,
            task_queue=self._task_queue,
        )
        return workflow_id

    async def start_dhis2_run(self, connection_id: str, stream: str) -> str:
        """Start an incremental sync of one DHIS2 stream now; returns the workflow id."""
        workflow_id = f"{dhis2_schedule_id(connection_id, stream)}-manual-{uuid.uuid4()}"
        await self._client.start_workflow(
            Dhis2PullWorkflow.run,
            Dhis2PullRequest(connection_id=connection_id, stream=stream, trigger="manual"),
            id=workflow_id,
            task_queue=self._task_queue,
        )
        return workflow_id

    async def start_dhis2_backfill(self, request: Dhis2BackfillRequest) -> str:
        """Reload a period range of one DHIS2 stream; returns the workflow id."""
        workflow_id = f"{dhis2_schedule_id(request.connection_id, request.stream)}-backfill-{uuid.uuid4()}"
        await self._client.start_workflow(
            Dhis2BackfillWorkflow.run, request, id=workflow_id, task_queue=self._task_queue
        )
        return workflow_id

    async def cancel(self, workflow_ids: Iterable[str]) -> None:
        for workflow_id in workflow_ids:
            await _ignore_missing(self._client.get_workflow_handle(workflow_id).cancel())


async def ensure_connection_schedules(
    client: Client, task_queue: str, connections: list[ScheduledConnection]
) -> list[str]:
    """Make the `http-*`, `fhir-*` and `dhis2-*` schedules match the stored connections. Returns the ids kept."""
    scheduler = ConnectionScheduler(client, task_queue)
    wanted = {
        sid
        for connection in connections
        for sid, schedule in connection_schedules(task_queue, connection).items()
        if schedule is not None
    }
    async for listed in await client.list_schedules():
        prefixes = (HTTP_SCHEDULE_PREFIX, DHIS2_SCHEDULE_PREFIX, FHIR_SCHEDULE_PREFIX)
        if listed.id.startswith(prefixes) and listed.id not in wanted:
            await _ignore_missing(client.get_schedule_handle(listed.id).delete())
            logger.info("deleted schedule %s (connection gone)", listed.id)
    for connection in connections:
        await scheduler.upsert(connection)
    return sorted(wanted)
