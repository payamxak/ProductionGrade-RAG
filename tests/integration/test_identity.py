from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from atlasrag.config import Settings
from atlasrag.db.models import AuthSession, User
from atlasrag.db.session import make_engine
from atlasrag.main import create_app

pytestmark = pytest.mark.integration
PASSWORD = "unique-long-test-pass"
AUTH = "/api/v1/auth"
WORKSPACES = "/api/v1/workspaces"


def account(client: TestClient, name: str) -> tuple[str, dict[str, str]]:
    email = f"{name}@example.com"
    response = client.post(
        f"{AUTH}/register",
        json={"email": email.upper(), "password": PASSWORD, "display_name": name},
    )
    assert response.status_code == 201, response.text
    identity = response.json()
    assert identity["email"] == email
    assert "password" not in response.text
    response = client.post(f"{AUTH}/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return identity["id"], {"Authorization": f"Bearer {response.json()['access_token']}"}


def create_workspace(client: TestClient, headers: dict[str, str], slug: str) -> str:
    response = client.post(WORKSPACES, headers=headers, json={"name": slug, "slug": slug})
    assert response.status_code == 201, response.text
    assert response.json()["role"] == "owner"
    return f"{WORKSPACES}/{response.json()['id']}"


def test_session_rotation_revocation_and_expiry(client: TestClient, migrated_url: str) -> None:
    _user, first = account(client, "alice")
    raw = first["Authorization"].split()[1]
    assert client.get(f"{AUTH}/me", headers=first).status_code == 200
    for invalid in ("broken", raw[:-1] + ("X" if raw[-1] != "X" else "Y")):
        response = client.get(f"{AUTH}/me", headers={"Authorization": f"Bearer {invalid}"})
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
    response = client.post(
        f"{AUTH}/login", json={"email": "alice@example.com", "password": PASSWORD}
    )
    pair = response.json()
    headers = {"Authorization": f"Bearer {pair['access_token']}"}
    refresh_data = {"refresh_token": pair["refresh_token"]}
    refreshed = client.post(f"{AUTH}/refresh", json=refresh_data)
    assert refreshed.status_code == 200, refreshed.text
    assert client.get(f"{AUTH}/me", headers=headers).status_code == 401
    assert client.post(f"{AUTH}/refresh", json=refresh_data).status_code == 401
    second = refreshed.json()
    headers = {"Authorization": f"Bearer {second['access_token']}"}
    assert client.post(f"{AUTH}/logout", headers=headers).status_code == 204
    assert client.get(f"{AUTH}/me", headers=headers).status_code == 401
    assert (
        client.post(f"{AUTH}/refresh", json={"refresh_token": second["refresh_token"]}).status_code
        == 401
    )
    engine = make_engine(migrated_url)
    try:
        with engine.begin() as connection:
            hashes = list(connection.scalars(select(AuthSession.access_digest)))
            assert len(hashes) == 2 and raw not in hashes
            assert connection.scalar(select(User.password_hash)).startswith("$argon2id$")
            connection.execute(
                update(AuthSession).values(
                    access_expires_at=datetime.now(UTC) - timedelta(seconds=10),
                    refresh_expires_at=datetime.now(UTC) - timedelta(seconds=1),
                )
            )
    finally:
        engine.dispose()
    assert client.get(f"{AUTH}/me", headers=first).status_code == 401


def test_invalid_credentials_are_generic_and_throttled(
    migrated_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("atlasrag.security.time", lambda: 1_800_000_001)
    settings = Settings(database_url=migrated_url, auth_rate_per_minute=2, app_env="test")
    with TestClient(create_app(settings)) as client:
        account(client, "alice")
        for email, expected in (("alice@example.com", 401), ("absent@example.com", 429)):
            response = client.post(f"{AUTH}/login", json={"email": email, "password": "wrong"})
            assert response.status_code == expected
            assert "wrong" not in response.text and email not in response.text
        assert int(response.headers["Retry-After"]) > 0


def test_role_hierarchy_and_workspace_isolation(client: TestClient) -> None:
    owner_id, owner = account(client, "owner")
    admin_id, admin = account(client, "admin")
    viewer_id, viewer = account(client, "viewer")
    path = create_workspace(client, owner, "isolated")
    assert client.get(WORKSPACES, headers=viewer).json() == []
    assert client.get(path, headers=viewer).status_code == 404
    assert (
        client.post(
            f"{path}/members", headers=owner, json={"user_id": admin_id, "role": "admin"}
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"{path}/members", headers=admin, json={"user_id": viewer_id, "role": "viewer"}
        ).status_code
        == 201
    )
    assert client.get(path, headers=viewer).json()["role"] == "viewer"
    assert client.patch(path, headers=viewer, json={"name": "forbidden"}).status_code == 403
    assert client.delete(f"{path}/members/{owner_id}", headers=admin).status_code == 403
    assert (
        client.patch(
            f"{path}/members/{viewer_id}", headers=admin, json={"role": "admin"}
        ).status_code
        == 403
    )
    assert (
        client.patch(path, headers=admin, json={"new_owner_user_id": viewer_id}).status_code == 403
    )
    assert (
        client.patch(path, headers=owner, json={"new_owner_user_id": str(uuid4())}).status_code
        == 404
    )
    transferred = client.patch(path, headers=owner, json={"new_owner_user_id": viewer_id})
    assert transferred.status_code == 200 and transferred.json()["role"] == "admin"
    assert client.get(path, headers=viewer).json()["role"] == "owner"
    assert client.delete(f"{path}/members/{admin_id}", headers=viewer).status_code == 204
    assert client.get(path, headers=admin).status_code == 404
