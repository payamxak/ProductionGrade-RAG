from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import StringConstraints, model_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from atlasrag.api.auth import CurrentUser
from atlasrag.api.common import InputModel, Limit, Offset, OutputModel, ShortName
from atlasrag.api.errors import ApiError
from atlasrag.audit import audit
from atlasrag.authorization import Permission, authorize, not_found
from atlasrag.db.models import (
    AuditEvent,
    Conversation,
    Document,
    DocumentStatus,
    Membership,
    Role,
    User,
    Workspace,
)
from atlasrag.db.session import DbSession
from atlasrag.db.workspaces import membership_for, workspaces_for
from atlasrag.deletion import stage_document_delete

router = APIRouter(prefix="/workspaces", tags=["workspaces"])
Slug = Annotated[
    str, StringConstraints(min_length=2, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
]
Assignable = Literal[Role.ADMIN, Role.MEMBER, Role.VIEWER]


class WorkspaceCreate(InputModel):
    name: ShortName
    slug: Slug


class WorkspacePatch(InputModel):
    name: ShortName | None = None
    new_owner_user_id: UUID | None = None

    @model_validator(mode="after")
    def require_change(self) -> "WorkspacePatch":
        if self.name is None and self.new_owner_user_id is None:
            raise ValueError("Supply a name or an existing member to transfer ownership")
        return self


class WorkspaceResponse(OutputModel):
    id: UUID
    name: str
    slug: str
    created_by_user_id: UUID
    created_at: datetime
    updated_at: datetime
    role: Role


class RoleChange(InputModel):
    role: Assignable


class MemberCreate(RoleChange):
    user_id: UUID


class MemberResponse(OutputModel):
    user_id: UUID
    role: Role
    created_at: datetime


class AuditResponse(OutputModel):
    actor_user_id: UUID | None
    action: str
    resource_type: str
    resource_id: UUID
    created_at: datetime


def workspace_response(workspace: Workspace, role: str) -> WorkspaceResponse:
    return WorkspaceResponse(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        created_by_user_id=workspace.created_by_user_id,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
        role=Role(role),
    )


@router.post("", status_code=201)
def create_workspace(data: WorkspaceCreate, db: DbSession, user: CurrentUser) -> WorkspaceResponse:
    workspace = Workspace(name=data.name, slug=data.slug, created_by_user_id=user.id)
    try:
        db.add(workspace)
        db.flush()
        db.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.OWNER))
        audit(db, workspace.id, user.id, "workspace.created", "workspace", workspace.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(409, "workspace_conflict", "Workspace slug is unavailable.") from None
    return workspace_response(workspace, Role.OWNER)


@router.get("")
def list_workspaces(
    db: DbSession, user: CurrentUser, limit: Limit = 20, offset: Offset = 0
) -> list[WorkspaceResponse]:
    return [
        workspace_response(workspace, role)
        for workspace, role in workspaces_for(db, user.id, limit=limit, offset=offset)
    ]


@router.get("/{workspace_id}")
def get_workspace(workspace_id: UUID, db: DbSession, user: CurrentUser) -> WorkspaceResponse:
    access = authorize(db, workspace_id, user.id)
    return workspace_response(access.workspace, access.role)


@router.patch("/{workspace_id}")
def patch_workspace(
    workspace_id: UUID, data: WorkspacePatch, db: DbSession, user: CurrentUser
) -> WorkspaceResponse:
    access = authorize(db, workspace_id, user.id, Permission.MANAGE, lock_workspace=True)
    role = access.role
    if data.new_owner_user_id is not None:
        access.require(Permission.OWN)
        target = membership_for(db, workspace_id, data.new_owner_user_id)
        owner = membership_for(db, workspace_id, user.id)
        if target is None or owner is None:
            raise not_found()
        active = db.scalar(select(User.is_active).where(User.id == target.user_id))
        if not active:
            raise not_found()
        if target.user_id != owner.user_id:
            owner.role = Role.ADMIN
            db.flush()
            target.role = Role.OWNER
            role = Role.ADMIN
    if data.name is not None:
        access.workspace.name = data.name
    audit(db, workspace_id, user.id, "workspace.updated", "workspace", workspace_id)
    db.commit()
    db.refresh(access.workspace)
    return workspace_response(access.workspace, role)


@router.delete("/{workspace_id}", status_code=204)
def archive_workspace(workspace_id: UUID, db: DbSession, user: CurrentUser) -> None:
    access = authorize(db, workspace_id, user.id, Permission.OWN, lock_workspace=True)
    documents = db.scalars(
        select(Document)
        .where(
            Document.workspace_id == workspace_id,
            Document.status.not_in((DocumentStatus.DELETED, DocumentStatus.DELETING)),
        )
        .order_by(Document.id)
        .with_for_update()
    )
    for document in documents:
        stage_document_delete(db, document)
    db.execute(delete(Conversation).where(Conversation.workspace_id == workspace_id))
    access.workspace.archived_at = datetime.now(UTC)
    audit(db, workspace_id, user.id, "workspace.archived", "workspace", workspace_id)
    db.commit()


@router.get("/{workspace_id}/audit")
def audit_history(
    workspace_id: UUID,
    db: DbSession,
    user: CurrentUser,
    limit: Limit = 20,
    offset: Offset = 0,
) -> list[AuditResponse]:
    authorize(db, workspace_id, user.id, Permission.MANAGE)
    rows = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.workspace_id == workspace_id,
        )
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id)
        .limit(limit)
        .offset(offset)
    )
    return [AuditResponse.model_validate(row) for row in rows]


@router.get("/{workspace_id}/members")
def list_members(
    workspace_id: UUID, db: DbSession, user: CurrentUser, limit: Limit = 20, offset: Offset = 0
) -> list[MemberResponse]:
    authorize(db, workspace_id, user.id, Permission.MANAGE)
    members = db.scalars(
        select(Membership)
        .where(Membership.workspace_id == workspace_id)
        .order_by(Membership.created_at, Membership.id)
        .limit(limit)
        .offset(offset)
    )
    return [MemberResponse.model_validate(member) for member in members]


@router.post("/{workspace_id}/members", status_code=201, response_model=MemberResponse)
def add_member(
    workspace_id: UUID, data: MemberCreate, db: DbSession, user: CurrentUser
) -> Membership:
    access = authorize(db, workspace_id, user.id, Permission.MANAGE, lock_workspace=True)
    access.manage_role(data.role)
    if not db.scalar(select(User.is_active).where(User.id == data.user_id)):
        raise not_found()
    if membership_for(db, workspace_id, data.user_id) is not None:
        raise ApiError(409, "member_exists", "This user is already a member.")
    member = Membership(workspace_id=workspace_id, user_id=data.user_id, role=data.role)
    db.add(member)
    audit(db, workspace_id, user.id, "member.added", "user", data.user_id)
    db.commit()
    return member


@router.patch("/{workspace_id}/members/{user_id}", response_model=MemberResponse)
def patch_member(
    workspace_id: UUID, user_id: UUID, data: RoleChange, db: DbSession, user: CurrentUser
) -> Membership:
    access = authorize(db, workspace_id, user.id, Permission.MANAGE, lock_workspace=True)
    member = membership_for(db, workspace_id, user_id)
    if member is None:
        raise not_found()
    access.manage_role(Role(member.role))
    access.manage_role(data.role)
    member.role = data.role
    audit(db, workspace_id, user.id, "member.updated", "user", user_id)
    db.commit()
    return member


@router.delete("/{workspace_id}/members/{user_id}", status_code=204)
def remove_member(workspace_id: UUID, user_id: UUID, db: DbSession, user: CurrentUser) -> None:
    access = authorize(db, workspace_id, user.id, Permission.MANAGE, lock_workspace=True)
    member = membership_for(db, workspace_id, user_id)
    if member is None:
        raise not_found()
    access.manage_role(Role(member.role))
    db.delete(member)
    audit(db, workspace_id, user.id, "member.removed", "user", user_id)
    db.commit()
