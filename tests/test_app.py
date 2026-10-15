import pytest
from fastapi.testclient import TestClient

from smartai.app import app
from smartai.auth.utils import get_current_user

client = TestClient(app)


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.clear()


def test_get_account_returns_the_signed_in_user():
    user = {"id": "u1", "username": "test_user", "owner": "moh", "isAdmin": False}
    app.dependency_overrides[get_current_user] = lambda: user
    response = client.get("/auth/account")
    assert response.status_code == 200
    assert {key: response.json()[key] for key in user} == user


def test_get_account_without_a_token_is_unauthorised():
    response = client.get("/auth/account")
    assert response.status_code == 401


# ── MongoDB is optional ───────────────────────────────────────────────────────


def test_mongodb_section_is_optional():
    from smartai.core.settings import Settings

    assert Settings().database is None
    assert Settings(database={"url": "mongo.internal"}).database.url == "mongo.internal"


@pytest.mark.parametrize("configured, state", [(False, "off"), (True, "down")])
def test_probes_pass_without_mongodb(monkeypatch, configured, state):
    from smartai.connection.mongodb_manager import MongoDBManager

    monkeypatch.setattr(MongoDBManager, "configured", staticmethod(lambda: configured))
    monkeypatch.setattr(app, "db_client", None, raising=False)
    assert client.get("/health").json() == {"status": "ok", "mongodb": state}
    assert client.get("/ready").json() == {"ready": True, "mongodb": state}


def test_mongodb_routes_answer_503_without_it(monkeypatch):
    monkeypatch.setattr(app, "db_client", None, raising=False)
    user = {"id": "u1", "username": "test_user", "owner": "moh", "isAdmin": True}
    app.dependency_overrides[get_current_user] = lambda: user
    # A route with the Mongo dependency, and one using Beanie documents directly.
    assert client.get("/upload/0123456789abcdef01234567/download").status_code == 503
    response = client.get("/schemas/count")
    assert response.status_code == 503, response.text
