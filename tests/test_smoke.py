"""Phase 0 smoke test: app imports and /health works with SKIP_DB=1."""

import os
from fastapi.testclient import TestClient

os.environ["SKIP_DB"] = "1"
from app.main import app  # noqa: E402


def test_health_smoke() -> None:
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
