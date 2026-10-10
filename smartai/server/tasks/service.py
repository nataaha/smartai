"""Inspect background tasks — the Temporal workflows behind the connections.

Runs and DHIS2 backfills are started from `/connections`; this reads the status of
any workflow by id.
"""

from __future__ import annotations

from typing import Optional

from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from smartai.core.settings import Settings, get_base_settings
from smartai.orchestration.client import get_temporal_client
from smartai.server.tasks.exceptions import OrchestratorUnavailableError, TaskNotFoundError
from smartai.server.tasks.schemas import TaskStatus


class TaskService:
    """:param client: a connected Temporal client; by default the process-wide one,
    connected on first use so the API boots while Temporal is down."""

    def __init__(self, settings: Optional[Settings] = None, client: Optional[Client] = None) -> None:
        self._settings = settings or get_base_settings()
        self._client = client

    async def _get_client(self) -> Client:
        if self._client is None:
            try:
                self._client = await get_temporal_client()
            except Exception as exc:
                raise OrchestratorUnavailableError(f"Temporal is not reachable: {exc}") from exc
        return self._client

    async def get_status(self, task_id: str) -> TaskStatus:
        """Status of a workflow by id — started from `/connections` or by a schedule."""
        client = await self._get_client()
        try:
            description = await client.get_workflow_handle(task_id).describe()
        except RPCError as exc:
            if exc.status == RPCStatusCode.NOT_FOUND:
                raise TaskNotFoundError("Task not found") from exc
            raise OrchestratorUnavailableError(f"Temporal error: {exc}") from exc
        return TaskStatus(
            task_id=task_id,
            run_id=description.run_id,
            status=description.status.name if description.status else None,
            started_at=description.start_time,
            closed_at=description.close_time,
        )
