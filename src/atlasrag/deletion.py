from datetime import UTC, datetime

from sqlalchemy import delete, func, update
from sqlalchemy.orm import Session

from atlasrag.db.models import (
    Chunk,
    Document,
    DocumentStatus,
    IngestionJob,
    JobStatus,
    ParsedSegment,
)
from atlasrag.storage import FileStorage


def stage_document_delete(db: Session, document: Document) -> None:
    document.status = DocumentStatus.DELETING
    for model in (Chunk, ParsedSegment):
        db.execute(
            delete(model).where(
                model.workspace_id == document.workspace_id,
                model.document_id == document.id,
            )
        )
    db.execute(
        update(IngestionJob)
        .where(
            IngestionJob.workspace_id == document.workspace_id,
            IngestionJob.document_id == document.id,
            IngestionJob.status.in_((JobStatus.PENDING, JobStatus.RUNNING, JobStatus.RETRYING)),
        )
        .values(
            status=JobStatus.CANCELLED, finished_at=func.now(), lease_token=None, lease_until=None
        )
    )


def purge_original(document: Document, storage: FileStorage) -> None:
    storage.delete(document.storage_key)
    document.status = DocumentStatus.DELETED
    document.deleted_at = datetime.now(UTC)
