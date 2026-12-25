from datetime import datetime
from typing import Annotated, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Request, UploadFile
from sqlalchemy import func, select

from atlasrag.api.auth import CurrentUser
from atlasrag.api.common import AppSettings, Limit, Offset, OutputModel
from atlasrag.api.errors import ApiError
from atlasrag.audit import audit
from atlasrag.authorization import Permission, authorize, forbidden
from atlasrag.db.documents import HIDDEN, document_for
from atlasrag.db.models import (
    Chunk,
    Document,
    DocumentStatus,
    IngestionJob,
    Role,
    User,
)
from atlasrag.db.session import DbSession
from atlasrag.deletion import purge_original, stage_document_delete
from atlasrag.file_validation import check_content, identify_file
from atlasrag.security import consume_rate
from atlasrag.storage import FileStorage, FileTooLarge

router = APIRouter(prefix="/workspaces/{workspace_id}/documents", tags=["documents"])


def get_storage(request: Request) -> FileStorage:
    return cast(FileStorage, request.app.state.storage)


Storage = Annotated[FileStorage, Depends(get_storage)]


class DocumentResponse(OutputModel):
    id: UUID
    workspace_id: UUID
    uploaded_by_user_id: UUID
    original_filename: str
    mime_type: str
    file_size_bytes: int
    sha256: str
    status: DocumentStatus
    parser_name: str | None
    parser_version: str | None
    parser_warnings: list[str]
    page_count: int | None
    extracted_char_count: int
    error_code: str | None
    error_message_safe: str | None
    created_at: datetime
    updated_at: datetime
    indexed_at: datetime | None


class UploadResponse(OutputModel):
    document_id: UUID
    job_id: UUID
    status: DocumentStatus


class ChunkResponse(OutputModel):
    id: UUID
    chunk_index: int
    text: str
    token_count_estimate: int
    page_number: int | None
    section_title: str | None
    char_start: int
    char_end: int
    attributes: dict[str, str | int]
    embedding_model: str


@router.get("/{document_id}/chunks")
def list_chunks(
    workspace_id: UUID,
    document_id: UUID,
    db: DbSession,
    user: CurrentUser,
    limit: Limit = 20,
    offset: Offset = 0,
) -> list[ChunkResponse]:
    authorize(db, workspace_id, user.id, Permission.MANAGE)
    document_for(db, workspace_id, document_id)
    chunks = db.scalars(
        select(Chunk)
        .where(
            Chunk.workspace_id == workspace_id,
            Chunk.document_id == document_id,
        )
        .order_by(Chunk.chunk_index)
        .limit(limit)
        .offset(offset)
    )
    return [ChunkResponse.model_validate(chunk) for chunk in chunks]


@router.post("", status_code=202)
def upload_document(
    workspace_id: UUID,
    db: DbSession,
    user: CurrentUser,
    settings: AppSettings,
    storage: Storage,
    file: Annotated[UploadFile, File()],
) -> UploadResponse:
    authorize(db, workspace_id, user.id, Permission.UPLOAD)
    consume_rate(db, f"upload:{user.id}", settings.upload_rate_per_minute)
    identity = identify_file(file.filename, file.content_type)
    document_id = uuid4()
    key = f"{workspace_id.hex}/{document_id.hex}"
    stored = False
    commit_started = False
    try:
        saved = storage.save(file.file, key, limit=settings.max_upload_bytes)
        stored = True
        with storage.open(key) as stream:
            check_content(stream, identity.extension, saved.size)
        authorize(db, workspace_id, user.id, Permission.UPLOAD, lock_workspace=True)
        db.scalar(select(User.id).where(User.id == user.id).with_for_update())
        active = Document.status != DocumentStatus.DELETED
        duplicate = db.scalar(
            select(Document.id).where(
                Document.workspace_id == workspace_id, Document.sha256 == saved.sha256, active
            )
        )
        if duplicate is not None:
            raise ApiError(409, "duplicate_document", "This file already exists in the workspace.")
        for scope, quota in (
            (Document.workspace_id == workspace_id, settings.workspace_quota_bytes),
            (Document.uploaded_by_user_id == user.id, settings.user_quota_bytes),
        ):
            used = db.scalar(select(func.sum(Document.file_size_bytes)).where(scope, active)) or 0
            if used + saved.size > quota:
                raise ApiError(409, "upload_quota", "The upload storage quota would be exceeded.")
        document = Document(
            id=document_id,
            workspace_id=workspace_id,
            uploaded_by_user_id=user.id,
            original_filename=identity.original,
            safe_filename=identity.safe,
            file_extension=identity.extension,
            mime_type=identity.mime,
            sha256=saved.sha256,
            file_size_bytes=saved.size,
            storage_key=key,
            status=DocumentStatus.QUEUED,
        )
        job = IngestionJob(workspace_id=workspace_id, document_id=document_id)
        db.add(document)
        db.flush()
        db.add(job)
        audit(db, workspace_id, user.id, "document.uploaded", "document", document.id)
        db.flush()
        commit_started = True
        db.commit()
        return UploadResponse(document_id=document_id, job_id=job.id, status=DocumentStatus.QUEUED)
    except FileTooLarge as exc:
        raise ApiError(413, "upload_too_large", "File exceeds the upload size limit.") from exc
    except Exception:
        db.rollback()
        if stored and not commit_started:
            storage.delete(key)
        raise


@router.get("")
def list_documents(
    workspace_id: UUID, db: DbSession, user: CurrentUser, limit: Limit = 20, offset: Offset = 0
) -> list[DocumentResponse]:
    authorize(db, workspace_id, user.id)
    documents = db.scalars(
        select(Document)
        .where(Document.workspace_id == workspace_id, Document.status.not_in(HIDDEN))
        .order_by(Document.created_at.desc(), Document.id)
        .limit(limit)
        .offset(offset)
    )
    return [DocumentResponse.model_validate(document) for document in documents]


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document(
    workspace_id: UUID, document_id: UUID, db: DbSession, user: CurrentUser
) -> Document:
    authorize(db, workspace_id, user.id)
    return document_for(db, workspace_id, document_id)


@router.delete("/{document_id}", status_code=204)
def delete_document(
    workspace_id: UUID, document_id: UUID, db: DbSession, user: CurrentUser, storage: Storage
) -> None:
    access = authorize(db, workspace_id, user.id, Permission.UPLOAD, lock_workspace=True)
    document = document_for(db, workspace_id, document_id, lock=True, include_hidden=True)
    if access.role is Role.MEMBER and document.uploaded_by_user_id != user.id:
        raise forbidden()
    if document.status == DocumentStatus.DELETED:
        return
    if document.status != DocumentStatus.DELETING:
        stage_document_delete(db, document)
        audit(db, workspace_id, user.id, "document.deleted", "document", document.id)
        db.commit()
        document = document_for(db, workspace_id, document_id, lock=True, include_hidden=True)
    if document.status == DocumentStatus.DELETED:
        return
    try:
        purge_original(document, storage)
    except OSError:
        raise ApiError(
            503, "cleanup_pending", "Document hidden; repeat deletion to retry cleanup."
        ) from None
    db.commit()
