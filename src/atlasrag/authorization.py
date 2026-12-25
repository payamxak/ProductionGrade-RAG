from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasrag.api.errors import ApiError
from atlasrag.db.models import Role, Workspace
from atlasrag.db.workspaces import membership_for


class Permission(StrEnum):
    READ = "read"
    UPLOAD = "upload"
    MANAGE = "manage"
    OWN = "own"


GRANTS: dict[Role, frozenset[Permission]] = {
    Role.OWNER: frozenset(Permission),
    Role.ADMIN: frozenset({Permission.READ, Permission.UPLOAD, Permission.MANAGE}),
    Role.MEMBER: frozenset({Permission.READ, Permission.UPLOAD}),
    Role.VIEWER: frozenset({Permission.READ}),
}


def not_found() -> ApiError:
    return ApiError(404, "not_found", "Resource not found.")


def forbidden() -> ApiError:
    return ApiError(403, "forbidden", "Your workspace role does not permit this operation.")


@dataclass(frozen=True)
class WorkspaceAccess:
    workspace: Workspace
    user_id: UUID
    role: Role

    def require(self, permission: Permission) -> None:
        if permission not in GRANTS[self.role]:
            raise forbidden()

    def manage_role(self, role: Role) -> None:
        self.require(Permission.MANAGE)
        if role is Role.OWNER or (role is Role.ADMIN and self.role is not Role.OWNER):
            raise forbidden()


def authorize(
    db: Session,
    workspace_id: UUID,
    user_id: UUID,
    permission: Permission = Permission.READ,
    *,
    lock_workspace: bool = False,
) -> WorkspaceAccess:
    membership = membership_for(db, workspace_id, user_id)
    if membership is None:
        raise not_found()
    statement = select(Workspace).where(
        Workspace.id == workspace_id, Workspace.archived_at.is_(None)
    )
    workspace = db.scalar(statement.with_for_update() if lock_workspace else statement)
    if workspace is None:
        raise not_found()
    if lock_workspace:
        membership = membership_for(db, workspace_id, user_id, refresh=True)
        if membership is None:
            raise not_found()
    access = WorkspaceAccess(workspace, user_id, Role(membership.role))
    access.require(permission)
    return access
