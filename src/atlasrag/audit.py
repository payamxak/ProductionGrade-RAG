from uuid import UUID

from sqlalchemy.orm import Session

from atlasrag.db.models import AuditEvent


def audit(
    db: Session,
    workspace_id: UUID,
    actor: UUID,
    action: str,
    resource_type: str,
    resource_id: UUID,
) -> None:
    db.add(
        AuditEvent(
            workspace_id=workspace_id,
            actor_user_id=actor,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
        )
    )
