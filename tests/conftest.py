import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from atlasrag.config import Settings
from atlasrag.main import create_app

ROOT = Path(__file__).resolve().parents[1]


def migration_config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = url
    return config


@pytest.fixture
def postgres_url() -> Iterator[str]:
    configured = os.environ.get("ATLASRAG_TEST_DATABASE_URL")
    if not configured:
        pytest.skip("Set ATLASRAG_TEST_DATABASE_URL for real PostgreSQL tests")
    url = make_url(configured)
    if not url.database or not url.database.endswith("_integration"):
        pytest.fail("Use a disposable database with a name ending in _integration")
    schema = f"test_{uuid4().hex}"
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))
    scoped = url.update_query_dict({"options": f"-csearch_path={schema},public"})
    try:
        yield scoped.render_as_string(hide_password=False)
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        engine.dispose()


@pytest.fixture
def migrated_url(postgres_url: str) -> str:
    command.upgrade(migration_config(postgres_url), "head")
    return postgres_url


@pytest.fixture
def client(migrated_url: str, tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(
        create_app(
            Settings(
                database_url=migrated_url,
                app_env="test",
                auth_rate_per_minute=60,
                local_storage_path=tmp_path,
                embedding_provider="hashing",
            )
        )
    ) as test_client:
        yield test_client
