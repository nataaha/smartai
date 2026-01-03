import pytest
from fastapi.testclient import TestClient
from smartai.app import app

def test_missing_headers():
    c = TestClient(app)
    r = c.get("/secure")
    assert r.status_code == 401