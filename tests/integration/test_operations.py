import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from test_identity import account

from atlasrag.db.models import User
from atlasrag.db.session import make_engine

pytestmark = pytest.mark.integration


def test_only_platform_admin_can_scrape_or_inspect_operations(
    client: TestClient, migrated_url: str
) -> None:
    _operator_id, headers = account(client, "operator")
    paths = (
        "/api/v1/admin/health/details",
        "/api/v1/admin/metrics/summary",
        "/api/v1/admin/jobs/failed",
        "/metrics",
    )
    for path in paths:
        assert client.get(path).status_code == 401
        assert client.get(path, headers=headers).status_code == 403
    engine = make_engine(migrated_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                update(User).where(User.email == "operator@example.com").values(is_superuser=True)
            )
    finally:
        engine.dispose()
    assert client.get(paths[0], headers=headers).json() == {"database": "ok", "pgvector": "ok"}
    assert client.get(paths[1], headers=headers).json()["chunks"] == 0
    assert client.get(paths[2], headers=headers).json() == []
    metrics = client.get("/metrics", headers=headers)
    assert metrics.status_code == 200
    assert "atlasrag_http_requests_total" in metrics.text
    assert "operator@example.com" not in metrics.text
