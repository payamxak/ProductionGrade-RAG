from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import select

from atlasrag.api.auth import CurrentUser
from atlasrag.api.common import OutputModel
from atlasrag.api.documents import UploadResponse
from atlasrag.api.errors import ApiError
from atlasrag.authorization import Permission, authorize, forbidden, not_found
from atlasrag.db.documents import HIDDEN, document_for
from atlasrag.db.models import Document, DocumentStatus, IngestionJob, JobStatus, Role
from atlasrag.db.session import DbSession
from atlasrag.jobs import reset_failed, transition

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["ingestion jobs"])
ACTIVE = (JobStatus.PENDING, JobStatus.RUNNING, JobStatus.RETRYING)


class JobResponse(OutputModel):
    id: UUID
    workspace_id: UUID
    document_id: UUID
    status: JobStatus
    attempt_count: int
    max_attempts: int
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    last_error_code: str | None
    last_error_safe: str | None


def scoped_job(db: DbSession, workspace_id: UUID, job_id: UUID) -> IngestionJob:
    job = db.scalar(
        select(IngestionJob)
        .join(
            Document,
            (Document.workspace_id == IngestionJob.workspace_id)
            & (Document.id == IngestionJob.document_id),
        )
        .where(
            IngestionJob.workspace_id == workspace_id,
            IngestionJob.id == job_id,
            Document.status.not_in(HIDDEN),
        )
    )
    if job is None:
        raise not_found()
    return job


def lock_job_document(
    db: DbSession, user: CurrentUser, workspace_id: UUID, job_id: UUID
) -> tuple[Document, IngestionJob]:
    access = authorize(db, workspace_id, user.id, Permission.UPLOAD, lock_workspace=True)
    job = scoped_job(db, workspace_id, job_id)
    document = document_for(db, workspace_id, job.document_id, lock=True)
    if access.role is Role.MEMBER and document.uploaded_by_user_id != user.id:
        raise forbidden()
    db.refresh(job)
    return document, job


@router.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(workspace_id: UUID, job_id: UUID, db: DbSession, user: CurrentUser) -> IngestionJob:
    authorize(db, workspace_id, user.id)
    return scoped_job(db, workspace_id, job_id)


@router.post("/jobs/{job_id}/retry", status_code=202, response_model=JobResponse)
def retry_job(workspace_id: UUID, job_id: UUID, db: DbSession, user: CurrentUser) -> IngestionJob:
    document, job = lock_job_document(db, user, workspace_id, job_id)
    if (
        job.status != JobStatus.FAILED
        or document.status != DocumentStatus.FAILED
        or db.scalar(
            select(IngestionJob.id).where(
                IngestionJob.document_id == document.id,
                IngestionJob.workspace_id == workspace_id,
                IngestionJob.status.in_(ACTIVE),
            )
        )
    ):
        raise ApiError(
            409, "job_not_retryable", "Only a failed job without active work can be retried."
        )
    reset_failed(job)
    document.status = DocumentStatus.QUEUED
    document.error_code, document.error_message_safe = None, None
    db.commit()
    return job


@router.post("/jobs/{job_id}/cancel", response_model=JobResponse)
def cancel_job(workspace_id: UUID, job_id: UUID, db: DbSession, user: CurrentUser) -> IngestionJob:
    document, job = lock_job_document(db, user, workspace_id, job_id)
    if job.status != JobStatus.PENDING:
        raise ApiError(409, "job_not_cancellable", "Only a pending ingestion job can be cancelled.")
    transition(job, JobStatus.CANCELLED)
    job.finished_at = datetime.now(UTC)
    document.status = DocumentStatus.FAILED
    document.error_code, document.error_message_safe = "cancelled", "Ingestion was cancelled."
    db.commit()
    return job


@router.post("/documents/{document_id}/reprocess", status_code=202)
def reprocess(
    workspace_id: UUID, document_id: UUID, db: DbSession, user: CurrentUser
) -> UploadResponse:
    access = authorize(db, workspace_id, user.id, Permission.UPLOAD, lock_workspace=True)
    document = document_for(db, workspace_id, document_id, lock=True)
    if access.role is Role.MEMBER and document.uploaded_by_user_id != user.id:
        raise forbidden()
    if db.scalar(
        select(IngestionJob.id).where(
            IngestionJob.workspace_id == workspace_id,
            IngestionJob.document_id == document_id,
            IngestionJob.status.in_(ACTIVE),
        )
    ):
        raise ApiError(409, "job_active", "A job for this document is already active.")
    job = IngestionJob(workspace_id=workspace_id, document_id=document_id)
    document.status = DocumentStatus.QUEUED
    document.error_code, document.error_message_safe = None, None
    db.add(job)
    db.commit()
    return UploadResponse(document_id=document_id, job_id=job.id, status=DocumentStatus.QUEUED)
