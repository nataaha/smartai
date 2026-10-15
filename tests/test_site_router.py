"""Tests for the /site router — SQLite instead of Postgres."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.server.forms.dependencies import get_form_user
from smartai.server.forms.schemas import UserContext
from smartai.server.site.dependencies import get_site_service
from smartai.server.site.models import SiteSetting
from smartai.server.site.router import router
from smartai.server.site.service import KEY, SiteService

USERS = {
    "root": UserContext(id="root", username="root", organization="built-in", roles=["admin"], is_admin=True),
    "moh-admin": UserContext(id="moh-admin", username="moh-admin", organization="moh", is_admin=True),
    "moh-nurse": UserContext(id="moh-nurse", username="moh-nurse", organization="moh"),
    "moh-settings-role": UserContext(id="r", username="r", organization="moh", roles=["settings-admin"]),
    "moh-settings-permission": UserContext(id="p", username="p", organization="moh", permissions=["settings-admin"]),
    "moh-settings-grant": UserContext(id="g", username="g", organization="moh", grants=["moh:smartai:settings:update"]),
    "moh-settings-denied": UserContext(
        id="d", username="d", organization="moh", grants=["moh:smartai:settings:manage", "!moh:smartai:*:update"]
    ),
    "moh-org-admin": UserContext(id="o", username="o", organization="moh", grants=["moh:smartai:*:manage"]),
}

SETTINGS = {
    "landing_page": "login",
    "platform_name": "Health Atlas",
    "tagline": "Ministry of Health",
    "hero_title": "",
    "hero_highlight": "",
    "hero_text": "",
    "login_headline": "Welcome back",
    "login_message": "Use your ministry account.\nNeed help? Call the desk.",
    "login_notice": "",
}


@pytest.fixture
def api(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'site.db'}", poolclass=NullPool)
    pg = PostgreSQLManager(engine=engine)
    asyncio.run(pg.init_db())

    async def service():
        async with pg.session() as session:
            yield SiteService(session)

    def caller(request: Request) -> UserContext:
        user = request.headers.get("X-User")
        if user is None:
            raise HTTPException(401, detail="Not signed in")
        return USERS[user]

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_site_service] = service
    app.dependency_overrides[get_form_user] = caller
    yield TestClient(app), pg
    asyncio.run(pg.close())


def _put(client: TestClient, body: dict[str, Any], user: str = "root"):
    return client.put("/site/settings", json=body, headers={"X-User": user})


def test_defaults_are_public(api):
    client, _ = api
    response = client.get("/site/settings")
    assert response.status_code == 200
    assert response.json()["landing_page"] == "landing"
    assert response.json()["platform_name"] == "SmartAI"


def test_platform_admin_changes_them(api):
    client, _ = api
    assert _put(client, SETTINGS).status_code == 200
    public = client.get("/site/settings").json()
    assert public == SETTINGS
    # Who changed them is not public.
    assert "updated_by" not in public
    me = client.get("/site/me", headers={"X-User": "root"}).json()
    assert me["can_edit"] and me["updated_by"] == "root"


def test_only_platform_admins_change_them(api):
    client, _ = api
    assert client.put("/site/settings", json=SETTINGS).status_code == 401
    assert _put(client, SETTINGS, "moh-nurse").status_code == 403
    # A tenant's administrator cannot rebrand every organisation's sign-in page.
    assert _put(client, SETTINGS, "moh-admin").status_code == 403
    me = client.get("/site/me", headers={"X-User": "moh-admin"}).json()
    assert me == {"can_edit": False, "updated_by": None, "updated_at": None}
    assert client.get("/site/settings").json()["platform_name"] == "SmartAI"


@pytest.mark.parametrize("user", ["moh-settings-role", "moh-settings-permission", "moh-settings-grant"])
def test_admin_settings_all_changes_them(api, user):
    client, _ = api
    assert _put(client, SETTINGS, user).status_code == 200
    assert client.get("/site/settings").json()["landing_page"] == "login"
    assert client.get("/site/me", headers={"X-User": user}).json()["can_edit"]


@pytest.mark.parametrize("user", ["moh-org-admin", "moh-settings-denied"])
def test_wildcard_or_denied_grants_do_not(api, user):
    client, _ = api
    assert _put(client, SETTINGS, user).status_code == 403


@pytest.mark.parametrize(
    "change",
    [
        {"landing_page": "https://evil.example"},
        {"platform_name": ""},
        {"platform_name": "x" * 61},
        {"platform_name": "Smart‮IA"},  # right-to-left override
        {"platform_name": "Two\nlines"},
        {"login_notice": "zero​width"},
        {"login_message": "y" * 301},
        {"logo_url": "https://evil.example/logo.png"},
    ],
)
def test_refuses_anything_but_bounded_plain_text(api, change):
    client, _ = api
    assert _put(client, {**SETTINGS, **change}).status_code == 422


def test_texts_are_normalised(api):
    client, _ = api
    body = _put(client, {**SETTINGS, "platform_name": "  Atlas  ", "login_message": "a\r\n\r\n\r\n\r\nb"}).json()
    assert body["platform_name"] == "Atlas"
    assert body["login_message"] == "a\n\nb"


def test_invalid_stored_settings_fall_back_to_defaults(api):
    client, pg = api

    async def store():
        async with pg.session() as session:
            session.add(SiteSetting(key=KEY, value={"platform_name": "<b>‮</b>"}))
            await session.commit()

    asyncio.run(store())
    assert client.get("/site/settings").json()["platform_name"] == "SmartAI"
