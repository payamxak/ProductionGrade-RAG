from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasrag.db.models import Membership, Workspace


def membership_for(
    db: Session, workspace_id: UUID, user_id: UUID, *, refresh: bool = False
) -> Membership | None:
    statement = select(Membership).where(
        Membership.workspace_id == workspace_id, Membership.user_id == user_id
    )
    return db.scalar(statement.execution_options(populate_existing=True) if refresh else statement)


def workspaces_for(
    db: Session, user_id: UUID, *, limit: int, offset: int
) -> list[tuple[Workspace, str]]:
    rows = db.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == user_id, Workspace.archived_at.is_(None))
        .order_by(Workspace.created_at, Workspace.id)
        .limit(limit)
        .offset(offset)
    )
    return [(workspace, role) for workspace, role in rows]
