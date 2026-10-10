"""Tests for the /tasks router — Temporal is replaced by a fake client."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from temporalio.service import RPCError, RPCStatusCode

from smartai.auth.utils import get_current_user
from smartai.core.settings import Settings
from smartai.server.tasks.dependencies import get_task_service
from smartai.server.tasks.router import router
from smartai.server.tasks.service import TaskService


class FakeTemporal:
    def __init__(self) -> None:
        self.started: list[dict] = []

    def get_workflow_handle(self, task_id):
        async def describe():
            if task_id == "missing":
                raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")
            return SimpleNamespace(
                run_id="run-1",
                status=SimpleNamespace(name="RUNNING"),
                start_time=datetime(2026, 9, 30, 12, 0, tzinfo=timezone.utc),
                close_time=None,
            )

        return SimpleNamespace(describe=describe)


def make_client() -> tuple[TestClient, FakeTemporal]:
    settings = Settings(temporal={"task_queue": "q"})
    temporal = FakeTemporal()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_task_service] = lambda: TaskService(settings=settings, client=temporal)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(sub="ops")
    return TestClient(app), temporal


def test_tasks_need_a_signed_in_user():
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).get("/tasks/anything")
    assert response.status_code in (401, 403)


def test_dhis2_triggers_moved_to_connections():
    client, temporal = make_client()
    assert client.post("/tasks/dhis2/ug/sync").status_code in (404, 405)
    assert temporal.started == []


def test_status_is_read_by_workflow_id():
    client, _ = make_client()
    body = client.get("/tasks/dhis2-c1-data-manual-1").json()
    assert body["status"] == "RUNNING" and body["run_id"] == "run-1" and body["closed_at"] is None
    assert client.get("/tasks/missing").status_code == 404
