from fastapi.testclient import TestClient

from app.main import app


def test_health_endpoint_reports_all_services_healthy():
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "healthy"
    assert body["services"]["postgres"]["ok"] is True
    assert body["services"]["postgres"]["pgvector_enabled"] is True
    assert body["services"]["redis"]["ok"] is True
    assert body["services"]["object_storage"]["ok"] is True
