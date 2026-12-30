from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from atlasrag.config import Settings
from atlasrag.main import create_app


def test_health_and_error_contract() -> None:
    with TestClient(create_app(Settings(app_env="test"))) as client:
        for path in ("/health/live",):
            response = client.get(path)
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}
            UUID(response.headers["X-Request-ID"])
            assert response.headers["X-Content-Type-Options"] == "nosniff"
        missing = client.get("/path-with-secret")
        assert missing.status_code == 404
        assert "path-with-secret" not in missing.text
        assert missing.json()["request_id"] == missing.headers["X-Request-ID"]


def test_readiness_does_not_disclose_database_url() -> None:
    settings = Settings(
        app_env="test",
        database_url="postgresql+psycopg://atlas:secret@127.0.0.1:1/atlas",
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "not_ready"
        assert "secret" not in response.text


def test_unhandled_error_is_redacted() -> None:
    app = create_app(Settings(app_env="test"))

    @app.get("/private-error")
    async def private_error() -> None:
        raise RuntimeError("secret exception detail")

    with TestClient(app) as client:
        response = client.get("/private-error")
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "internal_error"
        assert "secret exception detail" not in response.text


@pytest.mark.parametrize("origin", ["*", "null", "https://site.test/path", "http://user@site.test"])
def test_rejects_unsafe_cors_origins(origin: str) -> None:
    with pytest.raises(ValidationError):
        Settings(cors_origins=[origin])


def test_production_disables_api_documentation() -> None:
    with TestClient(create_app(Settings(app_env="production"))) as client:
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/docs").status_code == 404


def test_chat_interface_serves_local_assets_and_configured_api_prefix() -> None:
    with TestClient(create_app(Settings(app_env="test", api_v1_prefix="/custom/v2"))) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert 'content="/custom/v2"' in page.text
        assert "default-src 'self'" in page.headers["Content-Security-Policy"]
        assert client.get("/ui/index.html", follow_redirects=False).headers["location"] == "/"
        for asset in ("app.js", "chat.css", "atlas.svg"):
            assert client.get(f"/ui/{asset}").status_code == 200
