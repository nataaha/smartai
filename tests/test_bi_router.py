"""Tests for the /bi router — SQLite instead of Postgres, an in-memory state store
and `httpx.MockTransport` standing in for Superset."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.core.settings import SupersetSettings
from smartai.core.state import MemoryStateStore
from smartai.server.bi.client import SupersetClient
from smartai.server.bi.dependencies import get_bi_service
from smartai.server.bi.models import BiDashboard  # noqa: F401  (creates the table)
from smartai.server.bi.router import router, sso_router
from smartai.server.bi.service import BiService
from smartai.server.forms.dependencies import get_form_user
from smartai.server.forms.schemas import UserContext


def _user(id: str, organization: Optional[str] = "moh", *grants: str, **extra: Any) -> UserContext:
    return UserContext(id=id, username=id, name=f"{id.title()} User", organization=organization, grants=list(grants), **extra)


USERS = {
    "admin": UserContext(id="admin", username="admin", organization="built-in", roles=["admin"], is_admin=True),
    "moh-designer": _user("moh-designer", "moh", "moh:smartai:dashboards:design"),
    "moh-all": _user("moh-all", "moh", "moh:smartai:dashboards:read"),
    "moh-cases": _user("moh-cases", "moh", "moh:smartai:dashboards:cases:read"),
    "moh-editor": _user(
        "moh-editor", "moh", "moh:smartai:dashboards:cases:read", "moh:smartai:dashboards:cases:update"
    ),
    "moh-denied": _user(
        "moh-denied", "moh", "moh:smartai:dashboards:read", "!moh:smartai:dashboards:stock-levels:read"
    ),
    "moh-manager": _user("moh-manager", "moh", "moh:smartai:dashboards:manage"),
    "moh-nurse": _user("moh-nurse", "moh"),
    "ngo-all": _user("ngo-all", "ngo", "ngo:smartai:dashboards:read"),
}

SUPERSET_DASHBOARDS = [
    {"id": 1, "dashboard_title": "Cases", "slug": "cases", "published": True},
    {"id": 2, "dashboard_title": "Stock levels", "slug": None, "published": True},
]


class FakeSuperset:
    """Just enough of Superset's API: sign-in, CSRF, dashboards, embedding, guest tokens."""

    def __init__(self) -> None:
        self.dashboards = list(SUPERSET_DASHBOARDS)
        self.guest_requests: list[dict[str, Any]] = []
        self.embedded: dict[int, str] = {}
        self.allowed: dict[int, list[str]] = {}
        self.embed_calls = 0
        self.logins = 0
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("superset down")
        path = request.url.path
        if path == "/api/v1/security/login":
            self.logins += 1
            body = json.loads(request.content)
            if body["password"] != "pw":
                return httpx.Response(401, json={"message": "Not authorized"})
            return httpx.Response(200, json={"access_token": f"tok{self.logins}"})
        if request.headers.get("Authorization") != f"Bearer tok{self.logins}":
            return httpx.Response(401, json={"msg": "Token has expired"})
        if path == "/api/v1/security/csrf_token/":
            # Bound to the session cookie; `Secure` like behind TLS, while the API calls
            # Superset over plain HTTP (a cookie jar would not send it back).
            return httpx.Response(
                200,
                json={"result": "csrf"},
                headers={"Set-Cookie": f"session=s{self.logins}; Secure; HttpOnly; Path=/; SameSite=Lax"},
            )
        if path == "/api/v1/dashboard/":
            return httpx.Response(200, json={"result": self.dashboards, "count": len(self.dashboards)})
        if path.endswith("/embedded"):
            assert request.headers["X-CSRFToken"] == "csrf"
            if f"session=s{self.logins}" not in request.headers.get("Cookie", ""):
                return httpx.Response(400, json={"errors": [{"message": "400 Bad Request: The CSRF session token is missing."}]})
            dashboard_id = int(path.split("/")[4])
            self.embed_calls += 1
            self.allowed[dashboard_id] = json.loads(request.content)["allowed_domains"]
            uuid = self.embedded.setdefault(dashboard_id, f"emb-{dashboard_id}")
            return httpx.Response(200, json={"result": {"uuid": uuid, "dashboard_id": str(dashboard_id)}})
        if path == "/api/v1/security/guest_token/":
            self.guest_requests.append(json.loads(request.content))
            return httpx.Response(200, json={"token": "guest-jwt"})
        return httpx.Response(404)


class Api:
    def __init__(self, client: TestClient, superset: FakeSuperset, provisioned: list[dict[str, Any]], state) -> None:
        self.client = client
        self.superset = superset
        self.provisioned = provisioned
        self.state = state

    def get(self, path: str, user: str, **kwargs: Any) -> httpx.Response:
        return self.client.get(path, headers={"X-User": user}, **kwargs)

    def post(self, path: str, user: Optional[str] = None, **kwargs: Any) -> httpx.Response:
        return self.client.post(path, headers={"X-User": user} if user else {}, **kwargs)

    def patch(self, path: str, user: str, **kwargs: Any) -> httpx.Response:
        return self.client.patch(path, headers={"X-User": user}, **kwargs)

    def delete(self, path: str, user: str) -> httpx.Response:
        return self.client.delete(path, headers={"X-User": user})

    def sync(self, user: str = "moh-designer") -> dict[str, Any]:
        response = self.post("/bi/dashboards/sync", user)
        assert response.status_code == 200, response.text
        return response.json()

    def slugs(self, user: str) -> list[str]:
        return [item["slug"] for item in self.get("/bi/dashboards", user).json()]


SETTINGS = SupersetSettings(
    url="https://bi.example.test/",
    internal_url="http://superset:8088",
    username="svc",
    password="pw",
    sso_client_id="superset",
    sso_client_secret="s3cret",
    allowed_domains=["https://app.example.test"],
    rls={"*": ["organization = '{organization}'"]},
)


def _app(tmp_path, monkeypatch, settings: Optional[SupersetSettings] = SETTINGS) -> tuple[Api, PostgreSQLManager]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'bi.db'}", poolclass=NullPool)
    pg = PostgreSQLManager(engine=engine)
    asyncio.run(pg.init_db())
    superset = FakeSuperset()
    client = SupersetClient(settings, transport=httpx.MockTransport(superset)) if settings else None
    state = MemoryStateStore()
    provisioned: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "smartai.server.bi.router.schedule_default_access",
        lambda request, background, **kwargs: provisioned.append(kwargs),
    )

    async def service():
        async with pg.session() as session:
            yield BiService(session, settings, client, state)

    def caller(request: Request) -> UserContext:
        return USERS[request.headers["X-User"]]

    async def claims(request: Request):
        return type("Claims", (), {"email": f"{request.headers['X-User']}@example.test"})()

    from smartai.auth.utils import get_current_user

    app = FastAPI()
    app.include_router(router)
    app.include_router(sso_router)
    app.dependency_overrides[get_bi_service] = service
    app.dependency_overrides[get_form_user] = caller
    app.dependency_overrides[get_current_user] = claims
    return Api(TestClient(app), superset, provisioned, state), pg


@pytest.fixture
def api(tmp_path, monkeypatch):
    api, pg = _app(tmp_path, monkeypatch)
    yield api
    asyncio.run(pg.close())


# ── registry ──────────────────────────────────────────────────────────────────


def test_sync_registers_dashboards_and_provisions_access(api):
    result = api.sync()
    assert (result["added"], result["updated"]) == (2, 0)
    assert [d["slug"] for d in result["dashboards"]] == ["cases", "stock-levels"]
    assert all(d["embeddable"] for d in result["dashboards"])
    assert {p["sub"] for p in api.provisioned} == {"cases", "stock-levels"}
    assert all(p["kind"] == "dashboard" and p["organization"] == "moh" for p in api.provisioned)

    api.superset.dashboards = api.superset.dashboards[:1]
    again = api.sync()
    assert (again["added"], again["updated"], again["deactivated"]) == (0, 1, 1)
    assert len(api.provisioned) == 2
    assert api.slugs("moh-all") == ["cases"]


def test_sync_needs_design(api):
    assert api.post("/bi/dashboards/sync", "moh-all").status_code == 403
    assert api.post("/bi/dashboards/sync", "moh-editor").status_code == 403


def test_dashboards_follow_the_grants(api):
    api.sync()
    assert api.slugs("moh-all") == ["cases", "stock-levels"]
    assert api.slugs("moh-cases") == ["cases"]
    assert api.slugs("moh-denied") == ["cases"]
    assert api.slugs("moh-nurse") == []
    assert api.slugs("admin") == ["cases", "stock-levels"]
    # Another organisation's dashboards stay invisible, whatever its grants.
    assert api.slugs("ngo-all") == []
    listed = api.get("/bi/dashboards", "moh-editor").json()
    assert listed[0]["can_edit"] and listed[0]["superset_id"] is None
    assert not api.get("/bi/dashboards", "moh-cases").json()[0]["can_edit"]


def test_me_reports_capabilities(api):
    assert api.get("/bi/me", "moh-cases").json()["capabilities"]["view"] is False  # nothing registered yet
    api.sync()
    caps = {user: api.get("/bi/me", user).json()["capabilities"] for user in USERS}
    assert caps["moh-cases"] == {"view": True, "design": False, "manage": False, "superset": False}
    assert caps["moh-editor"]["superset"] and not caps["moh-editor"]["design"]
    assert caps["moh-designer"] == {"view": True, "design": True, "manage": False, "superset": True}
    assert caps["moh-manager"]["manage"] and caps["moh-manager"]["superset"]
    assert caps["moh-nurse"] == {"view": False, "design": False, "manage": False, "superset": False}


def test_update_and_delete_need_manage(api):
    stock = api.sync()["dashboards"][1]
    assert api.patch(f"/bi/dashboards/{stock['id']}", "moh-designer", json={"active": False}).status_code == 403
    response = api.patch(f"/bi/dashboards/{stock['id']}", "moh-manager", json={"active": False, "position": 9})
    assert response.status_code == 200 and response.json()["active"] is False
    assert api.slugs("moh-all") == ["cases"]
    assert [d["slug"] for d in api.get("/bi/dashboards?all=true", "moh-designer").json()] == ["cases", "stock-levels"]
    assert api.delete(f"/bi/dashboards/{stock['id']}", "moh-all").status_code == 403
    assert api.delete(f"/bi/dashboards/{stock['id']}", "moh-manager").status_code == 204
    assert api.patch(f"/bi/dashboards/{stock['id']}", "moh-manager", json={"title": "x"}).status_code == 404


# ── embedding ─────────────────────────────────────────────────────────────────


def test_embed_mints_a_guest_token_for_that_dashboard_only(api):
    api.sync()
    response = api.post("/bi/dashboards/cases/embed", "moh-cases")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["superset_domain"] == "https://bi.example.test"
    assert (body["embedded_id"], body["guest_token"]) == ("emb-1", "guest-jwt")
    sent = api.superset.guest_requests[-1]
    assert sent["resources"] == [{"type": "dashboard", "id": "emb-1"}]
    assert sent["rls"] == [{"clause": "organization = 'moh'"}]
    assert sent["user"]["username"] == "moh/moh-cases"


def test_embed_names_an_origin_superset_would_refuse(api):
    api.sync()
    ok = api.client.post(
        "/bi/dashboards/cases/embed", headers={"X-User": "moh-cases", "Origin": "https://APP.example.test:443"}
    )
    assert ok.status_code == 200, ok.text
    refused = api.client.post(
        "/bi/dashboards/cases/embed", headers={"X-User": "moh-cases", "Origin": "http://localhost:5000"}
    )
    assert refused.status_code == 403
    assert "http://localhost:5000" in refused.json()["detail"]


def test_sync_keeps_allowed_domains_in_step(api):
    api.sync()
    api.sync()
    assert api.superset.allowed == {1: ["https://app.example.test"], 2: ["https://app.example.test"]}
    assert api.superset.embed_calls == 4


def test_embed_refuses_without_read(api):
    api.sync()
    assert api.post("/bi/dashboards/stock-levels/embed", "moh-cases").status_code == 404
    assert api.post("/bi/dashboards/stock-levels/embed", "moh-denied").status_code == 404
    assert api.post("/bi/dashboards/cases/embed", "ngo-all").status_code == 404
    assert api.superset.guest_requests == []


def test_an_expired_service_token_signs_in_again(api):
    api.sync()
    api.superset.logins += 1  # Superset forgets the token the client holds
    assert api.post("/bi/dashboards/cases/embed", "moh-cases").status_code == 200


def test_superset_down_is_503(api):
    api.superset.down = True
    assert api.post("/bi/dashboards/sync", "moh-designer").status_code == 503


def test_not_configured(tmp_path, monkeypatch):
    api, pg = _app(tmp_path, monkeypatch, settings=None)
    try:
        assert api.get("/bi/me", "moh-all").json() == {
            "organization": "moh", "configured": False,
            "capabilities": {"view": False, "design": False, "manage": False, "superset": False},
        }
        assert api.get("/bi/dashboards", "moh-all").status_code == 503
    finally:
        asyncio.run(pg.close())


# ── single sign-on ────────────────────────────────────────────────────────────


def _code(url: str) -> str:
    assert url.startswith("https://bi.example.test/smartai/sso?code=")
    return url.split("code=", 1)[1]


def _redeem(api: Api, code: str, secret: str = "s3cret") -> httpx.Response:
    return api.post("/bi/sso/token", json={"client_id": "superset", "client_secret": secret, "code": code})


def test_sso_code_works_once(api):
    api.sync()
    response = api.post("/bi/sso", "moh-designer", json={"next": "/sqllab/"})
    assert response.status_code == 200, response.text
    code = _code(response.json()["url"])
    assert _redeem(api, code, secret="wrong").status_code == 401
    ticket = _redeem(api, code)
    assert ticket.status_code == 200
    assert ticket.json() == {
        "username": "moh/moh-designer",
        "email": "moh-designer@example.test",
        "first_name": "Moh-Designer",
        "last_name": "User",
        "organization": "moh",
        "roles": ["Alpha", "sql_lab"],
        "owned_dashboards": [],
        "next": "/sqllab/",
    }
    assert _redeem(api, code).status_code == 401
    assert _redeem(api, "made-up").status_code == 401


def test_sso_roles_follow_the_grants(api):
    api.sync()

    def ticket(user: str, **body: Any) -> dict[str, Any]:
        response = api.post("/bi/sso", user, json=body)
        assert response.status_code == 200, response.text
        return _redeem(api, _code(response.json()["url"])).json()

    assert ticket("admin")["roles"] == ["Admin"]
    assert ticket("moh-manager")["roles"] == ["Admin"]
    editor = ticket("moh-editor", dashboard="cases")
    assert editor["roles"] == ["Gamma", "smartai_dashboard_editor"]
    assert editor["owned_dashboards"] == [1]
    assert editor["next"] == "/superset/dashboard/1/"
    # Only paths inside Superset.
    assert ticket("moh-designer", next="https://evil.example/")["next"] == "/superset/welcome/"
    assert ticket("moh-designer", next="//evil.example/")["next"] == "/superset/welcome/"
    for user in ("moh-cases", "moh-all", "moh-nurse"):
        assert api.post("/bi/sso", user, json={}).status_code == 403, user


def test_sso_without_a_client_secret_never_redeems(tmp_path, monkeypatch):
    api, pg = _app(tmp_path, monkeypatch, settings=SETTINGS.model_copy(update={"sso_client_secret": ""}))
    try:
        code = _code(api.post("/bi/sso", "moh-designer", json={}).json()["url"])
        assert _redeem(api, code, secret="").status_code == 401
    finally:
        asyncio.run(pg.close())
