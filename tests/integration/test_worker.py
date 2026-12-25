from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from test_documents import upload
from test_identity import account, create_workspace

from atlasrag.config import Settings
from atlasrag.db.models import Chunk, IngestionJob, ParsedSegment
from atlasrag.db.session import make_engine, make_sessions
from atlasrag.parsing import ParsedDocument, Segment
from atlasrag.storage import LocalStorage
from atlasrag.worker import IndexResult, Worker

pytestmark = pytest.mark.integration


def test_worker_persists_segments_and_fences_lost_lease(
    client: TestClient, migrated_url: str, tmp_path: Path
) -> None:
    _user_id, headers = account(client, "owner")
    _outsider_id, outsider = account(client, "outsider")
    path = create_workspace(client, headers, "worker")
    outside = create_workspace(client, outsider, "outside")
    response = upload(
        client, path, headers, "notes.md", b"# Section\nDurable note.", "text/markdown"
    )
    job_id = UUID(response.json()["job_id"])
    job_path = f"{path}/jobs/{job_id}"
    assert client.get(job_path, headers=outsider).status_code == 404
    assert client.get(f"{outside}/jobs/{job_id}", headers=outsider).status_code == 404
    engine = make_engine(migrated_url)
    settings = Settings(
        database_url=migrated_url,
        local_storage_path=tmp_path,
        app_env="test",
        embedding_provider="hashing",
    )
    worker = Worker(make_sessions(engine), LocalStorage(tmp_path), settings)
    try:
        initial = worker.claim()
        assert initial is not None
        assert worker.claim() is None
        assert not worker.finish(replace(initial, workspace_id=uuid4()), None)
        with engine.begin() as connection:
            connection.execute(
                update(IngestionJob).where(IngestionJob.id == job_id).values(lease_until=func.now())
            )
        assert worker.claim() is None
        assert client.get(job_path, headers=headers).json()["status"] == "retrying"
        parsed = ParsedDocument((Segment("stale content"),), "test", "1", None, 13)
        assert not worker.finish(initial, IndexResult(parsed, [], []))
        with engine.begin() as connection:
            connection.execute(
                update(IngestionJob)
                .where(IngestionJob.id == job_id)
                .values(available_at=func.now())
            )
        assert worker.step()
        assert not worker.step()
        assert not worker.finish(initial, IndexResult(parsed, [], []))
        job = client.get(job_path, headers=headers).json()
        assert (job["status"], job["attempt_count"]) == ("succeeded", 2)
        with make_sessions(engine)() as db:
            segment = db.scalars(select(ParsedSegment)).one()
            assert segment.workspace_id == initial.workspace_id
            assert segment.section_title == "Section"
            assert segment.text.endswith("Durable note.")
            chunk = db.scalars(select(Chunk)).one()
            assert chunk.workspace_id == initial.workspace_id
            assert chunk.embedding_model == "atlasrag/term-hash:v1"
            assert len(chunk.embedding) == 384
            old_id = chunk.id
        document_path = f"{path}/documents/{response.json()['document_id']}"
        assert client.get(document_path, headers=headers).json()["status"] == "indexed"
        assert client.get(f"{document_path}/chunks", headers=headers).json()[0]["id"] == str(old_id)
        assert client.get(f"{document_path}/chunks", headers=outsider).status_code == 404
        reprocessed = client.post(
            f"{path}/documents/{response.json()['document_id']}/reprocess", headers=headers
        )
        assert reprocessed.status_code == 202 and worker.step()
        with engine.connect() as connection:
            assert connection.scalar(select(func.count()).select_from(ParsedSegment)) == 1
            assert connection.scalars(select(Chunk.id)).one() == old_id
    finally:
        engine.dispose()


def test_permanent_parse_failure_and_explicit_retry(
    client: TestClient, migrated_url: str, tmp_path: Path
) -> None:
    _user_id, headers = account(client, "owner")
    path = create_workspace(client, headers, "errors")
    response = upload(client, path, headers, "broken.pdf", b"%PDF-1.7\n", "application/pdf")
    job_path = f"{path}/jobs/{response.json()['job_id']}"
    engine = make_engine(migrated_url)
    try:
        worker = Worker(make_sessions(engine), LocalStorage(tmp_path), Settings(app_env="test"))
        assert worker.step()
        failed = client.get(job_path, headers=headers).json()
        assert failed["status"] == "failed" and failed["last_error_code"] == "invalid_pdf"
        assert not worker.step()
        pending = client.post(f"{job_path}/retry", headers=headers)
        assert pending.status_code == 202 and pending.json()["attempt_count"] == 0
        assert client.post(f"{job_path}/cancel", headers=headers).json()["status"] == "cancelled"
        assert not worker.step()
    finally:
        engine.dispose()
