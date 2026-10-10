from fastapi.testclient import TestClient

from smartai.app import app

client = TestClient(app)


def test_missing_headers():
    assert client.get("/auth/secure").status_code == 401


def test_a_stale_timestamp_is_refused_as_a_replay():
    headers = {"Authorization": "Bearer x", "X-Device-Signature": "c2ln", "X-Timestamp": "0"}
    response = client.get("/auth/secure", headers=headers)
    assert response.status_code == 401
    assert response.json()["detail"] == "Replay"
