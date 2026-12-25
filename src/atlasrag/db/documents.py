from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasrag.authorization import not_found
from atlasrag.db.models import Document, DocumentStatus

HIDDEN = (DocumentStatus.DELETING, DocumentStatus.DELETED)


def document_for(
    db: Session,
    workspace_id: UUID,
    document_id: UUID,
    *,
    lock: bool = False,
    include_hidden: bool = False,
) -> Document:
    statement = select(Document).where(
        Document.workspace_id == workspace_id, Document.id == document_id
    )
    if not include_hidden:
        statement = statement.where(Document.status.not_in(HIDDEN))
    document = db.scalar(
        statement.with_for_update().execution_options(populate_existing=True) if lock else statement
    )
    if document is None:
        raise not_found()
    return document
