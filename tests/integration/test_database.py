from uuid import uuid4

import pytest
from alembic import command
from conftest import migration_config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from atlasrag.config import Settings
from atlasrag.db.models import Membership, Role, User, Workspace
from atlasrag.db.session import make_engine, make_sessions
from atlasrag.db.workspaces import membership_for, workspaces_for
from atlasrag.main import create_app

pytestmark = pytest.mark.integration


def test_migration_round_trip_and_schema_drift(postgres_url: str) -> None:
    config = migration_config(postgres_url)
    command.upgrade(config, "head")
    command.check(config)
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    command.check(config)
    engine = make_engine(postgres_url)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT '[1,0]'::vector <=> '[0,1]'::vector")) == 1
    finally:
        engine.dispose()


def test_workspace_repository_and_database_constraints(migrated_url: str) -> None:
    engine = make_engine(migrated_url)
    try:
        with make_sessions(engine)() as db:
            alice = User(email="alice@example.test", display_name="Alice", password_hash="unused")
            bob = User(email="bob@example.test", display_name="Bob", password_hash="unused")
            db.add_all([alice, bob])
            db.flush()
            workspace = Workspace(name="Alice's", slug="alice", created_by_user_id=alice.id)
            db.add(workspace)
            db.flush()
            db.add(Membership(workspace_id=workspace.id, user_id=alice.id, role=Role.OWNER))
            db.commit()
            assert workspaces_for(db, alice.id, limit=20, offset=0) == [(workspace, Role.OWNER)]
            assert not workspaces_for(db, bob.id, limit=20, offset=0)
            assert membership_for(db, workspace.id, bob.id) is None
            for invalid in (
                Membership(workspace_id=workspace.id, user_id=alice.id, role=Role.MEMBER),
                Membership(workspace_id=workspace.id, user_id=bob.id, role=Role.OWNER),
                Membership(workspace_id=workspace.id, user_id=bob.id, role="root"),
                Membership(workspace_id=uuid4(), user_id=bob.id, role=Role.MEMBER),
            ):
                with pytest.raises(IntegrityError), db.begin_nested():
                    db.add(invalid)
                    db.flush()
    finally:
        engine.dispose()


def test_database_readiness_requires_migration(postgres_url: str) -> None:
    with TestClient(create_app(Settings(database_url=postgres_url, app_env="test"))) as client:
        assert client.get("/health/ready").status_code == 503
        command.upgrade(migration_config(postgres_url), "head")
        assert client.get("/health/ready").json() == {"status": "ok"}
