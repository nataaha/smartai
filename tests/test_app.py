import pytest
from fastapi.testclient import TestClient
from smartai.app import app 
from smartai.auth.utils import get_current_user

client = TestClient(app)

def test_get_account_success():
    # Mock a valid user
    user = {"id": 1, "username": "test_user"}
    # Mock the get_current_user dependency
    def mock_get_current_user():
        return user
    app.dependency_overrides[get_current_user] = mock_get_current_user
    # Make the request
    response = client.get("/auth/account")
    # Assert the response
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "data": user}

def test_get_account_invalid_user():
    # Mock an invalid user
    user = None
    # Mock the get_current_user dependency
    def mock_get_current_user():
        return user
    app.dependency_overrides[get_current_user] = mock_get_current_user
    # Make the request
    response = client.get("/auth/account")
    # Assert the response
    assert response.status_code == 401  # or the expected error code

def test_get_account_missing_user():
    # Mock a missing user
    user = None
    # Make the request
    response = client.get("/auth/account")
    # Assert the response
    assert response.status_code == 401  # or the expected error code

def test_get_account_response_format():
    # Mock a valid user
    user = {"id": 1, "username": "test_user"}
    # Mock the get_current_user dependency
    def mock_get_current_user():
        return user
    app.dependency_overrides[get_current_user] = mock_get_current_user
    # Make the request
    response = client.get("/auth/account")
    # Assert the response format
    assert isinstance(response.json(), dict)
    assert "status" in response.json()
    assert "data" in response.json()