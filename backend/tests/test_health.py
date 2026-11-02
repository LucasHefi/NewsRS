from fastapi.testclient import TestClient

from newsrs.main import app


def test_health_identifies_backend_and_rejects_unknown_hosts():
    client = TestClient(app)
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "newsrs-backend"}
    assert client.get("/api/v1/health", headers={"Host": "external.example"}).status_code == 400
