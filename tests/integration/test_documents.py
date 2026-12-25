from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from test_identity import account, create_workspace

from atlasrag.config import Settings
from atlasrag.db.models import Document, IngestionJob
from atlasrag.db.session import make_engine, make_sessions
from atlasrag.file_validation import DOCX
from atlasrag.main import create_app

pytestmark = pytest.mark.integration


def upload(
    client: TestClient,
    path: str,
    headers: dict[str, str],
    name: str = "source.txt",
    content: bytes = b"Atlas data.",
    mime: str = "text/plain",
):
    return client.post(f"{path}/documents", headers=headers, files={"file": (name, content, mime)})


def test_upload_persists_document_and_job_with_tenant_boundaries(
    client: TestClient, migrated_url: str, tmp_path: Path
) -> None:
    _alice_id, alice = account(client, "alice")
    bob_id, bob = account(client, "bob")
    alice_path = create_workspace(client, alice, "alice")
    bob_path = create_workspace(client, bob, "bob")
    response = upload(client, alice_path, alice)
    assert response.status_code == 202, response.text
    key = response.json()
    document_path = f"{alice_path}/documents/{key['document_id']}"
    visible = client.get(document_path, headers=alice)
    assert visible.json()["status"] == "queued"
    assert "storage_key" not in visible.json()
    assert upload(client, alice_path, alice).status_code == 409
    assert upload(client, bob_path, bob).status_code == 202
    assert client.get(f"{alice_path}/documents", headers=bob).status_code == 404
    assert client.get(document_path, headers=bob).status_code == 404
    assert client.get(f"{bob_path}/documents/{key['document_id']}", headers=bob).status_code == 404
    engine = make_engine(migrated_url)
    try:
        with make_sessions(engine)() as db:
            documents = list(db.scalars(select(Document)))
            assert len(documents) == 2
            jobs = list(db.scalars(select(IngestionJob)))
            assert len(jobs) == 2 and all(job.status == "pending" for job in jobs)
            assert {job.workspace_id for job in jobs} == {doc.workspace_id for doc in documents}
            assert all(
                (tmp_path / doc.storage_key).read_bytes() == b"Atlas data." for doc in documents
            )
            with pytest.raises(IntegrityError), db.begin_nested():
                db.add(
                    IngestionJob(
                        workspace_id=documents[0].workspace_id, document_id=documents[1].id
                    )
                )
                db.flush()
    finally:
        engine.dispose()
    assert (
        client.post(
            f"{alice_path}/members", headers=alice, json={"user_id": bob_id, "role": "viewer"}
        ).status_code
        == 201
    )
    assert upload(client, alice_path, bob).status_code == 403
    assert client.delete(document_path, headers=bob).status_code == 403
    assert client.delete(document_path, headers=alice).status_code == 204
    assert client.delete(document_path, headers=alice).status_code == 204
    assert client.get(document_path, headers=bob).status_code == 404
    assert len([path for path in tmp_path.rglob("*") if path.is_file()]) == 1


def test_file_formats_and_limits(migrated_url: str, tmp_path: Path) -> None:
    settings = Settings(
        database_url=migrated_url,
        app_env="test",
        local_storage_path=tmp_path,
        max_upload_bytes=1024,
        workspace_quota_bytes=1024,
        user_quota_bytes=1800,
    )
    with TestClient(create_app(settings)) as client:
        _owner, headers = account(client, "owner")
        path = create_workspace(client, headers, "limits")
        assert (
            upload(client, path, headers, "readme.md", b"# Example", "text/markdown").status_code
            == 202
        )
        assert (
            upload(client, path, headers, "file.pdf", b"%PDF-1.7\n", "application/pdf").status_code
            == 202
        )
        document = BytesIO()
        with ZipFile(document, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("word/document.xml", "<document/>")
        assert (
            upload(client, path, headers, "file.docx", document.getvalue(), DOCX).status_code == 202
        )
        for name, body, mime, status in (
            ("program.exe", b"MZ", "application/octet-stream", 415),
            ("program.pdf", b"MZ", "application/pdf", 422),
            ("report.docx", b"PK\x03\x04broken", DOCX, 422),
            ("note.txt", b"note", "application/pdf", 415),
            ("large.txt", b"x" * 1025, "text/plain", 413),
            ("oversize.txt", b"x" * 70_000, "text/plain", 413),
            ("quota.txt", b"y" * 850, "text/plain", 409),
        ):
            response = upload(client, path, headers, name, body, mime)
            assert response.status_code == status, response.text
        assert len([item for item in tmp_path.rglob("*") if item.is_file()]) == 3
