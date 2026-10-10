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
