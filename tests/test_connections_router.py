"""Tests for the /connections router — SQLite instead of Postgres, a fake Temporal
scheduler and `httpx.MockTransport` instead of the remote API."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.core.security.secrets import SecretBox
from smartai.core.settings import Settings
from smartai.orchestration.schedules import ScheduledConnection
from smartai.server.connections.dependencies import get_connection_service, get_lookup_service
from smartai.server.connections.lookup import LookupService
from smartai.server.connections.models import DataConnection, DataConnectionRun
from smartai.server.connections.router import router
from smartai.server.connections.service import ConnectionService
from smartai.server.forms.dependencies import get_form_user
from smartai.server.forms.schemas import UserContext

ALL = ["workflow:view", "workflow:create", "workflow:update", "workflow:delete", "workflow:run"]
USERS = {
    "admin": UserContext(id="admin", roles=["admin"], is_admin=True),
    "moh-ops": UserContext(id="moh-ops", organization="moh", permissions=ALL),
    "moh-lead": UserContext(id="moh-lead", organization="moh", roles=["workflow-admin"]),
    "moh-viewer": UserContext(id="moh-viewer", organization="moh", permissions=["workflow:view"]),
    "moh-nurse": UserContext(id="moh-nurse", organization="moh"),
    "ngo-ops": UserContext(id="ngo-ops", organization="ngo", permissions=["workflow:*"]),
}

KEY = "pZ0n1pXc8f6Jt0Hn4mI4w2Zz7Z3m2y9u8yq6yQyq2bU="

SPEC: dict[str, Any] = {
    "request": {"url": "https://api.example.test/v1/patients", "params": {"since": "{{watermark}}"}},
    "auth": {"type": "bearer"},
    "response": {"records_path": "data", "record_key": "id"},
    "pagination": {"type": "page", "page_size": 2},
    "incremental": {"mode": "fetch_time"},
}


class FakeScheduler:
    def __init__(self) -> None:
        self.upserts: list[ScheduledConnection] = []
        self.deleted: list[str] = []
        self.started: list[str] = []
        self.cancelled: list[str] = []
        self.backfills: list = []
        self.down = False

    async def upsert(self, connection: ScheduledConnection) -> None:
        self.upserts.append(connection)

    async def delete(self, connection_id: str) -> None:
        self.deleted.append(connection_id)

    async def start_run(self, connection_id: str) -> str:
        workflow_id = f"http-{connection_id}-manual-1"
        self.started.append(workflow_id)
        return workflow_id

    async def start_fhir_run(self, connection_id: str) -> str:
        workflow_id = f"fhir-{connection_id}-manual-1"
        self.started.append(workflow_id)
        return workflow_id

    async def start_dhis2_run(self, connection_id: str, stream: str) -> str:
        workflow_id = f"dhis2-{connection_id}-{stream}-manual-1"
        self.started.append(workflow_id)
        return workflow_id

    async def start_dhis2_backfill(self, request) -> str:
        self.backfills.append(request)
        return f"dhis2-{request.connection_id}-{request.stream}-backfill-1"

    async def cancel(self, workflow_ids) -> None:
        self.cancelled.extend(workflow_ids)


class FakeWarehouse:
    """Stands in for ClickHouse: records the mirror and views, answers metadata searches."""

    def __init__(self) -> None:
        self.mirrored: list[dict[str, Any]] = []
        self.views: list[tuple[str, Any, Any]] = []
        self.searches: list[dict[str, Any]] = []
        self.metadata = [
            {"id": "F1", "name": "Gulu Hospital", "code": "GH", "parent_id": "D1", "path": "", "level": 0},
            {"id": "F2", "name": "Lira Clinic", "code": "LC", "parent_id": "D2", "path": "", "level": 0},
        ]

    def mirror(self, rows: list[dict[str, Any]]) -> None:
        self.mirrored.extend(rows)

    def apply_view(self, connection_id: str, spec: Any, previous: Any = None) -> None:
        self.views.append((connection_id, spec.mapping.table if spec is not None and spec.mapping else None, previous))

    def search_metadata(self, connection_id, resource, q="", limit=20, *, ids=None, parent_id=None):
        self.searches.append({"connection_id": connection_id, "resource": resource, "q": q, "ids": ids})
        rows = [r for r in self.metadata if not q or q.lower() in r["name"].lower()]
        if ids:
            rows = [r for r in rows if r["id"] in ids]
        if parent_id:
            rows = [r for r in rows if r["parent_id"] == parent_id]
        return rows[:limit]


FHIR_ORGS = [
    {"resourceType": "Organization", "id": "o1", "name": "Gulu Regional Hospital", "identifier": [{"value": "GRH"}],
     "partOf": {"reference": "Organization/north"}},
    {"resourceType": "Organization", "id": "o2", "name": "Lira Clinic"},
]


def fhir_server(request: httpx.Request) -> httpx.Response:
    """A FHIR R4 server behind a bearer token."""
    if request.headers.get("Authorization") != "Bearer fh1r":
        return httpx.Response(401, json={"resourceType": "OperationOutcome", "issue": [{"code": "login"}]})
    path = request.url.path.removeprefix("/fhir/")
    if path == "metadata":
        return httpx.Response(200, json={
            "resourceType": "CapabilityStatement", "fhirVersion": "4.0.1",
            "software": {"name": "HAPI FHIR", "version": "7.4"},
            "rest": [{"resource": [{"type": "Organization"}, {"type": "Patient"}]}],
        }, headers={"Date": "Wed, 08 Oct 2026 10:00:00 GMT"})
    if path == "ValueSet/$expand":
        codes = [{"system": "http://snomed.info/sct", "code": "38341003", "display": "Hypertension"},
                 {"system": "http://snomed.info/sct", "code": "73211009", "display": "Diabetes"}]
        text = request.url.params.get("filter", "").lower()
        return httpx.Response(200, json={"resourceType": "ValueSet", "expansion": {
            "contains": [c for c in codes if text in c["display"].lower()]}})
    found = FHIR_ORGS if path == "Organization" else []
    params = request.url.params
    if "_id" in params:
        found = [r for r in found if r["id"] in params["_id"].split(",")]
    if "name:contains" in params:
        found = [r for r in found if params["name:contains"].lower() in r["name"].lower()]
    return httpx.Response(200, json={"resourceType": "Bundle", "type": "searchset",
                                     "entry": [{"resource": r} for r in found]})


def remote(request: httpx.Request) -> httpx.Response:
    """A paged API that wants a bearer token — and a DHIS2 server on `dhis.example.test`."""
    if request.url.host == "dhis.example.test":
        if request.headers.get("Authorization") != "Basic " + base64.b64encode(b"admin:district").decode():
            return httpx.Response(401, json={"httpStatus": "Unauthorized"})
        if request.url.path == "/api/system/info":
            return httpx.Response(200, json={"version": "2.41.1", "serverDate": "2026-10-03T09:00:00.000"})
        if request.url.path == "/api/me":
            return httpx.Response(200, json={"username": "admin", "organisationUnits": [{"id": "ImspTQPwCqd"}]})
        if request.url.path == "/api/organisationUnits":
            units = [
                {"id": "ou1", "name": "Kampala", "code": "KLA", "parent": {"id": "ug"}},
                {"id": "ou2", "name": "Gulu", "code": "GLU", "parent": {"id": "ug"}},
            ]
            filters = request.url.params.get_list("filter")
            if any(f.startswith("id:in:") for f in filters):
                wanted = next(f for f in filters if f.startswith("id:in:"))[len("id:in:[") : -1].split(",")
                units = [u for u in units if u["id"] in wanted]
            return httpx.Response(200, json={"organisationUnits": units})
        return httpx.Response(404)
    if request.url.host == "fhir.example.test":
        return fhir_server(request)
    if request.url.path == "/v1/facilities":
        if request.headers.get("Authorization") != "Bearer s3cret":
            return httpx.Response(401)
        facilities = [{"uid": "F1", "title": "Gulu Hospital"}, {"uid": "F2", "title": "Lira Clinic"}]
        if "uid" in request.url.params:
            facilities = [f for f in facilities if f["uid"] == request.url.params["uid"]]
        else:
            term = request.url.params.get("search", "").lower()
            facilities = [f for f in facilities if term in f["title"].lower()]
        return httpx.Response(200, json={"results": facilities})
    if request.headers.get("Authorization") != "Bearer s3cret":
        return httpx.Response(401, json={"error": "unauthorised"})
    page = int(request.url.params.get("page", "1"))
    data = [{"id": 1, "name": "Ada", "age": "36"}, {"id": 2, "name": "Ben", "age": "x"}] if page == 1 else []
    return httpx.Response(200, json={"data": data})


class Api:
    def __init__(
        self, client: TestClient, pg: PostgreSQLManager, scheduler: FakeScheduler, warehouse: FakeWarehouse
    ) -> None:
        self.client = client
        self.pg = pg
        self.scheduler = scheduler
        self.warehouse = warehouse

    def call(self, method: str, url: str, user: str, **kwargs: Any):
        return self.client.request(method, url, headers={"X-User": user}, **kwargs)

    def get(self, url: str, user: str = "moh-ops", **kwargs: Any):
        return self.call("GET", url, user, **kwargs)

    def post(self, url: str, user: str = "moh-ops", **kwargs: Any):
        return self.call("POST", url, user, **kwargs)

    def patch(self, url: str, user: str = "moh-ops", **kwargs: Any):
        return self.call("PATCH", url, user, **kwargs)

    def delete(self, url: str, user: str = "moh-ops", **kwargs: Any):
        return self.call("DELETE", url, user, **kwargs)

    def create(self, user: str = "moh-ops", **overrides: Any) -> dict[str, Any]:
        body = {"name": "Patients", "spec": SPEC, "secret": "s3cret", "interval_minutes": 60, **overrides}
        response = self.post("/connections", user, json=body)
        assert response.status_code == 201, response.text
        return response.json()

    def row(self, connection_id: str) -> DataConnection:
        import uuid

        async def load():
            async with self.pg.session() as session:
                return await session.get(DataConnection, uuid.UUID(connection_id))

        return asyncio.run(load())


def fake_dns(host, *args, **kwargs):
    """No network in tests: `*.test` names resolve to a public address, IP literals to themselves."""
    import ipaddress
    import socket

    try:
        address = str(ipaddress.ip_address(host))
    except ValueError:
        address = "93.184.216.34"
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))]


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr("smartai.connectors.http.client.socket.getaddrinfo", fake_dns)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'connections.db'}", poolclass=NullPool)
    pg = PostgreSQLManager(engine=engine)
    asyncio.run(pg.init_db())
    scheduler = FakeScheduler()
    warehouse = FakeWarehouse()
    settings = Settings(http_connectors={"secret_key": KEY, "min_interval_minutes": 5})

    async def service():
        async def factory():
            if scheduler.down:
                raise ConnectionRefusedError("temporal down")
            return scheduler

        async with pg.session() as session:
            yield ConnectionService(
                session, settings, SecretBox(KEY), factory, warehouse=warehouse, transport=httpx.MockTransport(remote)
            )

    async def lookups():
        async with pg.session() as session:
            yield LookupService(session, settings, SecretBox(KEY), warehouse, transport=httpx.MockTransport(remote))

    def caller(request: Request) -> UserContext:
        return USERS[request.headers["X-User"]]

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_connection_service] = service
    app.dependency_overrides[get_lookup_service] = lookups
    app.dependency_overrides[get_form_user] = caller
    yield Api(TestClient(app), pg, scheduler, warehouse)
    asyncio.run(pg.close())


# ── capabilities ──────────────────────────────────────────────────────────────


def test_me_reports_the_workflow_capabilities(api):
    assert api.get("/connections/me", "moh-nurse").json()["capabilities"] == {
        "view": False, "create": False, "update": False, "delete": False, "run": False,
        "manage_all_organizations": False,
    }
    viewer = api.get("/connections/me", "moh-viewer").json()["capabilities"]
    assert viewer["view"] and not viewer["create"] and not viewer["run"]
    for user in ("moh-ops", "moh-lead", "ngo-ops", "admin"):
        caps = api.get("/connections/me", user).json()["capabilities"]
        assert all(caps[k] for k in ("view", "create", "update", "delete", "run")), user
    assert api.get("/connections/me", "admin").json()["capabilities"]["manage_all_organizations"]


def test_permissions_are_enforced(api):
    created = api.create()
    cid = created["id"]
    assert api.get("/connections", "moh-nurse").status_code == 403
    assert api.post("/connections", "moh-viewer", json={"name": "x", "spec": SPEC, "secret": "s"}).status_code == 403
    assert api.get(f"/connections/{cid}", "moh-viewer").status_code == 200
    assert api.patch(f"/connections/{cid}", "moh-viewer", json={"name": "y"}).status_code == 403
    assert api.post(f"/connections/{cid}/run", "moh-viewer").status_code == 403
    assert api.post(f"/connections/{cid}/stop", "moh-viewer").status_code == 403
    assert api.delete(f"/connections/{cid}", "moh-viewer").status_code == 403
    assert api.post(f"/connections/{cid}/test", "moh-viewer", json={}).status_code == 403


def test_connections_belong_to_an_organisation(api):
    moh = api.create()
    ngo = api.create("ngo-ops", name="NGO feed")
    assert moh["organization"] == "moh" and ngo["organization"] == "ngo"
    assert [c["name"] for c in api.get("/connections").json()] == ["Patients"]
    assert [c["name"] for c in api.get("/connections", "ngo-ops").json()] == ["NGO feed"]
    assert api.get(f"/connections/{moh['id']}", "ngo-ops").status_code == 404
    assert api.post(f"/connections/{moh['id']}/run", "ngo-ops").status_code == 404
    assert len(api.get("/connections", "admin").json()) == 2


# ── storing ───────────────────────────────────────────────────────────────────


def test_secrets_are_encrypted_and_never_returned(api):
    created = api.create()
    assert created["has_secret"] is True
    assert "s3cret" not in str(created)
    row = api.row(created["id"])
    assert row.secret_encrypted and "s3cret" not in row.secret_encrypted
    assert SecretBox(KEY).decrypt(row.secret_encrypted) == "s3cret"

    # An omitted secret is kept; clear_secret drops it (which bearer auth refuses).
    assert api.patch(f"/connections/{created['id']}", json={"name": "Renamed"}).json()["has_secret"] is True
    assert api.patch(f"/connections/{created['id']}", json={"clear_secret": True}).status_code == 422
    plain = {**SPEC, "auth": {"type": "none"}}
    cleared = api.patch(f"/connections/{created['id']}", json={"spec": plain}).json()
    assert cleared["has_secret"] is False


def test_create_schedules_the_connection(api):
    created = api.create(interval_minutes=30)
    assert created["status"] == "active" and created["schedule_warning"] is None
    (scheduled,) = api.scheduler.upserts
    assert scheduled == ScheduledConnection(id=created["id"], interval_minutes=30, active=True)

    stopped = api.create(name="Later", active=False)
    assert stopped["status"] == "stopped"
    assert api.scheduler.upserts[-1].active is False


def test_invalid_connections_are_refused(api):
    assert api.post("/connections", json={"name": "x", "spec": SPEC}).status_code == 422  # bearer without token
    assert api.post("/connections", json={"name": "x", "spec": SPEC, "secret": "s", "interval_minutes": 1}).status_code == 422
    bad_url = {**SPEC, "request": {"url": "ftp://files.example.test"}}
    assert api.post("/connections", json={"name": "x", "spec": bad_url, "secret": "s"}).status_code == 422
    metadata = {**SPEC, "request": {"url": "http://169.254.169.254/latest/meta-data"}}
    assert api.post("/connections", json={"name": "x", "spec": metadata, "secret": "s"}).status_code == 422
    bad_column = {**SPEC, "mapping": {"table": "patients", "columns": [{"name": "a b"}]}}
    assert api.post("/connections", json={"name": "x", "spec": bad_column, "secret": "s"}).status_code == 422


def test_a_mapped_table_is_a_view_of_one_connection(api):
    mapped = {**SPEC, "mapping": {"table": "patients", "columns": [{"name": "name", "type": "String"}]}}
    created = api.create(spec=mapped)
    assert api.warehouse.views[-1] == (created["id"], "patients", None)
    assert api.post("/connections", json={"name": "x", "spec": mapped, "secret": "s"}).status_code == 409
    assert api.post("/connections", "ngo-ops", json={"name": "x", "spec": mapped, "secret": "s"}).status_code == 409
    for reserved in ("connection_data", "connection_metadata", "connections", "dhis2_data_enriched"):
        body = {**SPEC, "mapping": {"table": reserved, "columns": [{"name": "name"}]}}
        assert api.post("/connections", json={"name": "x", "spec": body, "secret": "s"}).status_code == 409

    renamed = {**SPEC, "mapping": {"table": "people", "columns": [{"name": "name"}]}}
    api.patch(f"/connections/{created['id']}", json={"spec": renamed})
    assert api.warehouse.views[-1] == (created["id"], "people", "patients")
    api.delete(f"/connections/{created['id']}")
    assert api.warehouse.views[-1] == (created["id"], None, "people")


def test_changing_the_incremental_filter_resets_the_watermark(api):
    created = api.create()

    async def set_watermark():
        async with api.pg.session() as session:
            row = await session.get(DataConnection, __import__("uuid").UUID(created["id"]))
            row.watermark = "2026-10-01T00:00:00.000+00:00"
            session.add(row)
            await session.commit()

    asyncio.run(set_watermark())
    assert api.patch(f"/connections/{created['id']}", json={"name": "x"}).json()["watermark"]
    changed = {**SPEC, "incremental": {"mode": "fetch_time", "param": "updated_since"}}
    assert api.patch(f"/connections/{created['id']}", json={"spec": changed}).json()["watermark"] is None


# ── running ───────────────────────────────────────────────────────────────────


def test_start_stop_and_run_now(api):
    created = api.create()
    cid = created["id"]

    async def running_row():
        async with api.pg.session() as session:
            session.add(DataConnectionRun(connection_id=__import__("uuid").UUID(cid), workflow_id="http-wf-1"))
            await session.commit()

    asyncio.run(running_row())
    stopped = api.post(f"/connections/{cid}/stop")
    assert stopped.json()["status"] == "stopped"
    assert api.scheduler.upserts[-1].active is False
    assert api.scheduler.cancelled == ["http-wf-1"]

    assert api.post(f"/connections/{cid}/start").json()["status"] == "active"
    assert api.scheduler.upserts[-1].active is True

    run = api.post(f"/connections/{cid}/run")
    assert run.status_code == 202 and run.json()["workflow_id"] == f"http-{cid}-manual-1"

    (listed,) = api.get(f"/connections/{cid}/runs").json()
    assert listed["workflow_id"] == "http-wf-1" and listed["status"] == "running"


def test_temporal_outage_saves_with_a_warning_but_cannot_run(api):
    api.scheduler.down = True
    created = api.create()
    assert "schedule could not be updated" in created["schedule_warning"]
    assert api.post(f"/connections/{created['id']}/run").status_code == 503


def test_delete_removes_the_schedule_and_history(api):
    created = api.create()
    assert api.delete(f"/connections/{created['id']}").status_code == 204
    assert api.scheduler.deleted == [created["id"]]
    assert api.get(f"/connections/{created['id']}").status_code == 404


# ── testing a connection ──────────────────────────────────────────────────────


def test_test_endpoint_fetches_the_first_page(api):
    mapped = {
        **SPEC,
        "mapping": {
            "table": "patients",
            "columns": [{"name": "name", "type": "String"}, {"name": "age", "type": "Nullable(Int64)"}],
        },
    }
    result = api.post("/connections/test", json={"spec": mapped, "secret": "s3cret"}).json()
    assert result["ok"] and result["status_code"] == 200 and result["records"] == 2
    assert result["url"] == "https://api.example.test/v1/patients"
    assert [r["name"] for r in result["sample"]] == ["Ada", "Ben"]
    assert result["mapped"][0]["row"]["age"] == "36"
    assert "age" in result["mapped"][1]["error"]

    wrong = api.post("/connections/test", json={"spec": SPEC, "secret": "nope"}).json()
    assert wrong["ok"] is False and "HTTP 401" in wrong["error"] and "nope" not in wrong["error"]

    # A saved connection is tested with its stored secret.
    created = api.create()
    assert api.post(f"/connections/{created['id']}/test", json={}).json()["ok"] is True


# ── DHIS2 connections ─────────────────────────────────────────────────────────

DHIS2_SPEC: dict[str, Any] = {
    "url": "https://dhis.example.test/api/",
    "username": "admin",
    "source_id": "sierra-leone",
    "streams": {"data": 30, "tracker": 0, "metadata": 360},
}


def create_dhis2(api, user: str = "moh-ops", **overrides: Any) -> dict[str, Any]:
    body = {"type": "dhis2", "name": "DHIS2 connection", "spec": DHIS2_SPEC, "secret": "district", **overrides}
    response = api.post("/connections", user, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_an_http_connection_is_the_default_type(api):
    assert api.create()["type"] == "http"


def test_create_a_dhis2_connection(api):
    created = create_dhis2(api)
    assert created["type"] == "dhis2" and created["has_secret"] and "secret" not in created
    assert created["spec"]["url"] == "https://dhis.example.test"  # `/api` is implied
    assert created["spec"]["metadata_resources"]  # defaults filled in
    assert created["interval_minutes"] == 30  # shortest enabled stream
    assert created["watermarks"] == {}
    (scheduled,) = api.scheduler.upserts
    assert scheduled.type == "dhis2" and scheduled.streams == {"data": 30, "tracker": 0, "metadata": 360}
    row = api.row(created["id"])
    assert row.type == "dhis2" and "district" not in row.secret_encrypted


def test_invalid_dhis2_connections_are_refused(api):
    no_password = api.post("/connections", json={"type": "dhis2", "name": "x", "spec": DHIS2_SPEC})
    assert no_password.status_code == 422 and "password" in no_password.json()["detail"]
    too_often = {**DHIS2_SPEC, "streams": {"data": 1}}
    response = api.post("/connections", json={"type": "dhis2", "name": "x", "spec": too_often, "secret": "s"})
    assert response.status_code == 422
    bad_id = {**DHIS2_SPEC, "source_id": "has space"}
    assert api.post("/connections", json={"type": "dhis2", "name": "x", "spec": bad_id, "secret": "s"}).status_code == 422
    # An HTTP spec is not a DHIS2 spec.
    assert api.post("/connections", json={"type": "dhis2", "name": "x", "spec": SPEC, "secret": "s"}).status_code == 422


def test_a_dhis2_source_id_is_unique(api):
    create_dhis2(api)
    clash = api.post("/connections", "ngo-ops", json={"type": "dhis2", "name": "x", "spec": DHIS2_SPEC, "secret": "s"})
    assert clash.status_code == 409


def test_dhis2_streams_are_run_and_backfilled_one_at_a_time(api):
    created = create_dhis2(api)
    cid = created["id"]
    assert api.post(f"/connections/{cid}/run").json()["workflow_id"] == f"dhis2-{cid}-data-manual-1"
    assert api.post(f"/connections/{cid}/run", params={"stream": "tracker"}).status_code == 202
    assert api.scheduler.started[-1] == f"dhis2-{cid}-tracker-manual-1"
    assert api.post(f"/connections/{cid}/run", params={"stream": "nope"}).status_code == 422

    assert api.post(f"/connections/{cid}/backfill", json={"stream": "data"}).status_code == 422
    bad = {"stream": "data", "start": "2026-02-01", "end": "2026-01-01"}
    assert api.post(f"/connections/{cid}/backfill", json=bad).status_code == 422
    ok = api.post(f"/connections/{cid}/backfill", json={"stream": "data", "start": "2026-01-01", "end": "2026-03-31"})
    assert ok.status_code == 202
    (request,) = api.scheduler.backfills
    assert (request.connection_id, request.start, request.end) == (cid, "2026-01-01", "2026-03-31")
    assert api.post(f"/connections/{cid}/backfill", "moh-viewer", json={"stream": "metadata"}).status_code == 403

    http = api.create()
    assert api.post(f"/connections/{http['id']}/backfill", json={"stream": "metadata"}).status_code == 422
    assert api.post(f"/connections/{http['id']}/run", params={"stream": "data"}).status_code == 422


def test_updating_a_dhis2_connection(api):
    created = create_dhis2(api)
    cid = created["id"]

    async def set_watermarks():
        async with api.pg.session() as session:
            row = await session.get(DataConnection, __import__("uuid").UUID(cid))
            row.watermarks = {"data": "2026-10-01T00:00:00.000"}
            session.add(row)
            await session.commit()

    asyncio.run(set_watermarks())
    streams = {**DHIS2_SPEC, "streams": {"data": 60, "tracker": 15, "metadata": 0}}
    updated = api.patch(f"/connections/{cid}", json={"spec": streams}).json()
    assert updated["interval_minutes"] == 15 and updated["has_secret"]
    assert updated["watermarks"] == {"data": "2026-10-01T00:00:00.000"}  # same server: kept
    assert api.scheduler.upserts[-1].streams == {"data": 60, "tracker": 15, "metadata": 0}

    other_server = {**DHIS2_SPEC, "url": "https://play.dhis.example.test"}
    assert api.patch(f"/connections/{cid}", json={"spec": other_server}).json()["watermarks"] == {}
    assert api.patch(f"/connections/{cid}", json={"spec": SPEC}).status_code == 422


def test_test_endpoint_signs_in_to_dhis2(api):
    result = api.post("/connections/test", json={"type": "dhis2", "spec": DHIS2_SPEC, "secret": "district"}).json()
    assert result["ok"] and result["records"] == 1
    assert result["sample"][0]["version"] == "2.41.1"
    assert result["sample"][1]["organisationUnits"] == ["ImspTQPwCqd"]

    created = create_dhis2(api)
    assert api.post(f"/connections/{created['id']}/test", json={}).json()["ok"]  # stored password
    wrong = api.post(f"/connections/{created['id']}/test", json={"secret": "nope"}).json()
    assert not wrong["ok"] and "401" in wrong["error"]


def test_runs_report_their_stream(api):
    created = create_dhis2(api)

    async def add_run():
        import uuid

        async with api.pg.session() as session:
            session.add(
                DataConnectionRun(
                    connection_id=uuid.UUID(created["id"]), workflow_id="w", trigger="backfill", stream="tracker"
                )
            )
            await session.commit()

    asyncio.run(add_run())
    (run,) = api.get(f"/connections/{created['id']}/runs").json()
    assert (run["trigger"], run["stream"]) == ("backfill", "tracker")


# ── registry, usage and the ClickHouse mirror ─────────────────────────────────


FORMS_SPEC: dict[str, Any] = {
    **SPEC,
    "request": {"url": "https://api.example.test/v1/facilities"},
    "pagination": {"type": "none"},
    "incremental": {"mode": "none"},
    "target": {"table": "metadata", "resource": "facilities", "fields": {"name": "title"}},
    "response": {"records_path": "results", "record_key": "uid"},
    "lookup": {"search_param": "search", "id_param": "uid", "value_field": "uid", "label_field": "title"},
}

def test_a_connection_says_what_it_is_and_is_mirrored(api):
    created = api.create()
    assert created["usage"] == "pull" and created["source"] == "https://api.example.test/v1/patients"
    assert created["source_id"] == created["id"]
    assert created["capabilities"] == ["pull", "data"] and created["resources"] == ["records"]
    mirrored = api.warehouse.mirrored[-1]
    assert mirrored["id"] == created["id"] and mirrored["usage"] == "pull" and not mirrored["deleted"]
    assert "secret" not in str(mirrored["spec"])

    api.delete(f"/connections/{created['id']}")
    assert api.warehouse.mirrored[-1]["id"] == created["id"] and api.warehouse.mirrored[-1]["deleted"]

    dhis2 = api.create(type="dhis2", spec=DHIS2_SPEC, secret="district", usage="both")
    assert dhis2["source_id"] == "sierra-leone" and dhis2["source"] == "https://dhis.example.test"
    assert {"pull", "forms", "data", "metadata", "live_query"} <= set(dhis2["capabilities"])


def test_usage_decides_scheduling(api):
    created = api.create(spec=FORMS_SPEC, usage="forms")
    assert created["capabilities"] == ["forms", "metadata", "live_query"]
    assert api.scheduler.upserts[-1].active is False  # forms only: never pulled
    assert api.post(f"/connections/{created['id']}/run").status_code == 422

    both = api.patch(f"/connections/{created['id']}", json={"usage": "both"}).json()
    assert both["usage"] == "both" and api.scheduler.upserts[-1].active is True

    no_lookup = {**SPEC, "target": {"table": "metadata"}}
    assert api.post("/connections", json={"name": "x", "spec": no_lookup, "secret": "s", "usage": "forms"}).status_code == 422
    # Only pulled metadata can be indexed.
    assert api.post("/connections", json={"name": "x", "spec": SPEC, "secret": "s", "search_index": True}).status_code == 422
    indexed = api.create(name="Indexed", spec=FORMS_SPEC, usage="both", search_index=True)
    assert "search_index" in indexed["capabilities"]


def test_form_lookups_list_only_connections_enabled_for_forms(api):
    api.create(name="Pull only")
    facilities = api.create(name="Facilities", spec=FORMS_SPEC, usage="both")
    listed = api.get("/connections/lookups", "moh-nurse").json()
    assert [c["name"] for c in listed] == ["Facilities"]
    assert listed[0]["resources"] == ["facilities"] and listed[0]["modes"] == ["live", "cache"]
    assert api.get("/connections/lookups", "ngo-ops").json() == []  # another organisation
    assert api.get(f"/connections/{facilities['id']}/lookup", "ngo-ops").status_code == 404


def test_lookups_live_and_from_clickhouse(api):
    created = api.create(spec=FORMS_SPEC, usage="both")
    cid = created["id"]

    live = api.get(f"/connections/{cid}/lookup", "moh-nurse", params={"mode": "live", "q": "gulu"}).json()
    assert live["options"] == [{"value": "F1", "label": "Gulu Hospital", "code": None, "parent": None}]
    by_id = api.get(f"/connections/{cid}/lookup", params={"mode": "live", "ids": ["F2"]}).json()
    assert [o["value"] for o in by_id["options"]] == ["F2"]

    cached = api.get(f"/connections/{cid}/lookup", params={"mode": "cache", "q": "lira"}).json()
    assert [(o["value"], o["label"], o["parent"]) for o in cached["options"]] == [("F2", "Lira Clinic", "D2")]
    assert api.warehouse.searches[-1]["resource"] == "facilities"

    assert api.get(f"/connections/{cid}/lookup", params={"mode": "index"}).status_code == 422  # not indexed
    assert api.get(f"/connections/{cid}/lookup", params={"resource": "other"}).status_code == 422
    pull_only = api.create(name="Pull only")
    assert api.get(f"/connections/{pull_only['id']}/lookup").status_code == 422


def test_dhis2_live_lookup_reads_the_metadata_api(api):
    created = api.create(type="dhis2", spec=DHIS2_SPEC, secret="district", usage="forms")
    cid = created["id"]
    found = api.get(
        f"/connections/{cid}/lookup", params={"mode": "live", "resource": "organisationUnits", "q": "gu"}
    ).json()
    assert [(o["value"], o["parent"]) for o in found["options"]] == [("ou1", "ug"), ("ou2", "ug")]
    checked = api.get(
        f"/connections/{cid}/lookup", params={"mode": "live", "resource": "organisationUnits", "ids": ["ou2"]}
    ).json()
    assert [o["label"] for o in checked["options"]] == ["Gulu"]
    # Only the configured metadata resources can be queried.
    assert api.get(f"/connections/{cid}/lookup", params={"mode": "live", "resource": "users"}).status_code == 422
    # Forms only: nothing is pulled, so there is nothing cached.
    assert api.get(f"/connections/{cid}/lookup", params={"mode": "cache"}).status_code == 422


def test_reindex_needs_indexing_and_typesense(api):
    created = api.create(spec=FORMS_SPEC, usage="both")
    assert api.post(f"/connections/{created['id']}/reindex").status_code == 422


# ── FHIR connections ──────────────────────────────────────────────────────────

FHIR_SPEC: dict[str, Any] = {
    "url": "https://fhir.example.test/fhir",
    "auth": {"type": "bearer"},
    "resources": [{"type": "Organization"}, {"type": "Patient"}, {"type": "Observation", "params": {"category": "vital-signs"}}],
    "value_sets": ["http://example.org/vs/conditions"],
}


def create_fhir(api, **overrides: Any) -> dict[str, Any]:
    body = {"type": "fhir", "name": "Hospital FHIR", "spec": FHIR_SPEC, "secret": "fh1r", "interval_minutes": 30, **overrides}
    response = api.post("/connections", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_test_and_run_a_fhir_connection(api):
    created = create_fhir(api)
    assert created["type"] == "fhir" and created["source"] == "https://fhir.example.test/fhir"
    assert created["capabilities"] == ["pull", "data", "metadata", "live_query"]
    assert created["resources"] == ["Organization", "Patient", "ValueSet:http://example.org/vs/conditions"]
    assert api.scheduler.upserts[-1].type == "fhir" and api.scheduler.upserts[-1].interval_minutes == 30
    # A secret is required for bearer authentication.
    body = {"type": "fhir", "name": "x", "spec": FHIR_SPEC}
    assert api.post("/connections", json=body).status_code == 422

    tested = api.post(f"/connections/{created['id']}/test", json={}).json()
    assert tested["ok"], tested
    summary, *orgs = tested["sample"]
    assert summary == {"fhirVersion": "4.0.1", "software": "HAPI FHIR 7.4",
                       "serverTime": "2026-10-08T10:00:00.000Z", "unsupported": ["Observation"]}
    assert [o["id"] for o in orgs] == ["o1", "o2"]
    wrong = api.post("/connections/test", json={"type": "fhir", "spec": FHIR_SPEC, "secret": "nope"}).json()
    assert not wrong["ok"] and "401" in wrong["error"]

    assert api.post(f"/connections/{created['id']}/run").json()["workflow_id"].startswith(f"fhir-{created['id']}")
    assert api.post(f"/connections/{created['id']}/run", params={"stream": "data"}).status_code == 422


def test_fhir_lookups_search_resources_and_expand_value_sets(api):
    cid = create_fhir(api, usage="both")["id"]
    found = api.get(f"/connections/{cid}/lookup", "moh-nurse",
                    params={"mode": "live", "resource": "Organization", "q": "gulu"}).json()
    assert found["options"] == [{"value": "o1", "label": "Gulu Regional Hospital", "code": "GRH", "parent": "north"}]
    by_id = api.get(f"/connections/{cid}/lookup", params={"mode": "live", "resource": "Organization", "ids": ["o2"]}).json()
    assert [o["label"] for o in by_id["options"]] == ["Lira Clinic"]

    vs = "ValueSet:http://example.org/vs/conditions"
    codes = api.get(f"/connections/{cid}/lookup", params={"mode": "live", "resource": vs, "q": "diab"}).json()
    assert codes["options"] == [{"value": "73211009", "label": "Diabetes", "code": "http://snomed.info/sct", "parent": None}]
    checked = api.get(f"/connections/{cid}/lookup", params={"mode": "live", "resource": vs, "ids": ["38341003", "x"]}).json()
    assert [o["value"] for o in checked["options"]] == ["38341003"]

    # Stored copies only hold metadata resources.
    assert api.get(f"/connections/{cid}/lookup", params={"mode": "cache", "resource": "Organization"}).status_code == 200
    assert api.get(f"/connections/{cid}/lookup", params={"mode": "cache", "resource": "Patient"}).status_code == 422
    assert api.get(f"/connections/{cid}/lookup", params={"mode": "live", "resource": "Observation"}).status_code == 422


# ── HL7 v2 connections ────────────────────────────────────────────────────────

HL7_SPEC: dict[str, Any] = {"sending_application": "LABSYS", "sending_facility": "GULU-RRH", "message_types": ["ORU"]}
ORU_SAMPLE = "\r".join(
    [
        "MSH|^~\\&|LABSYS|GULU-RRH|SMARTAI|MOH|20261008103000||ORU^R01|MSG0001|P|2.5.1",
        "PID|1||P123||Okello^Ada||19900501|F",
        "OBX|1|NM|718-7^Hemoglobin^LN||13.2|g/dL",
    ]
)


def test_an_hl7_connection_is_a_sender_with_no_schedule(api):
    response = api.post("/connections", json={"type": "hl7v2", "name": "Lab results", "spec": HL7_SPEC, "secret": "ignored"})
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["source"] == "hl7v2://LABSYS@GULU-RRH" and not created["has_secret"]
    assert created["capabilities"] == ["pull", "data", "metadata"] and created["resources"] == ["Patient"]
    cid = created["id"]

    # Two connections cannot claim one sender; a forms-only sender makes no sense.
    duplicate = {"type": "hl7v2", "name": "Again", "spec": {**HL7_SPEC, "sending_application": "labsys"}}
    assert api.post("/connections", json=duplicate).status_code == 409
    forms_only = {"type": "hl7v2", "name": "x", "spec": {"sending_facility": "X"}, "usage": "forms"}
    assert api.post("/connections", json=forms_only).status_code == 422
    assert api.post(f"/connections/{cid}/run").status_code == 422

    tested = api.post(f"/connections/{cid}/test", json={"sample_message": ORU_SAMPLE}).json()
    assert tested["ok"] and tested["records"] == 3
    summary, message, observation, patient = tested["sample"]
    assert summary["type"] == "ORU^R01" and message["record_key"] == "MSG0001"
    assert (observation["item_id"], observation["value"]) == ("718-7", "13.2")
    assert (patient["table"], patient["name"]) == ("connection_metadata", "Ada Okello")

    other = api.post(f"/connections/{cid}/test", json={"sample_message": ORU_SAMPLE.replace("GULU-RRH", "LIRA")}).json()
    assert not other["ok"] and "the listener would reject it" in other["error"]
    adt = ORU_SAMPLE.replace("ORU^R01", "ADT^A01")
    assert "not accepted" in api.post(f"/connections/{cid}/test", json={"sample_message": adt}).json()["error"]
    assert not api.post(f"/connections/{cid}/test", json={}).json()["ok"]


def test_an_hl7_connection_may_receive_from_any_sender(api):
    anyone = {"type": "hl7v2", "name": "Any device", "spec": {"sending_application": "", "sending_facility": ""}}
    response = api.post("/connections", json=anyone)
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["source"] == "hl7v2://*@*"
    tested = api.post(f"/connections/{created['id']}/test", json={"sample_message": ORU_SAMPLE.replace("GULU-RRH", "LIRA")})
    assert tested.json()["ok"]
    # One catch-all per set of addresses.
    assert api.post("/connections", json={**anyone, "name": "Again"}).status_code == 409
    fenced = {**anyone, "name": "Ward devices", "spec": {"allowed_peers": ["10.9.0.0/16"]}}
    assert api.post("/connections", json=fenced).status_code == 201

    endpoint = api.get("/connections/me").json()["hl7_endpoint"]
    assert endpoint["port"] == 2575 and endpoint["tls"] is False and "MLLP" in endpoint["framing"]
