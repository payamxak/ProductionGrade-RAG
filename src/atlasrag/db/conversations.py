from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasrag.authorization import not_found
from atlasrag.db.models import Conversation, Message
from atlasrag.generation import HistoryItem


def scoped_conversation(
    db: Session,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    *,
    lock: bool = False,
) -> Conversation:
    statement = select(Conversation).where(
        Conversation.workspace_id == workspace_id,
        Conversation.user_id == user_id,
        Conversation.id == conversation_id,
    )
    conversation = db.scalar(statement.with_for_update() if lock else statement)
    if conversation is None:
        raise not_found()
    return conversation


def recent_questions(
    db: Session,
    workspace_id: UUID,
    conversation_id: UUID,
    *,
    max_questions: int,
    char_budget: int,
) -> list[HistoryItem]:
    if not max_questions or not char_budget:
        return []
    entries = db.scalars(
        select(Message.content)
        .where(
            Message.workspace_id == workspace_id,
            Message.conversation_id == conversation_id,
            Message.role == "user",
        )
        .order_by(Message.position.desc())
        .limit(max_questions)
    )
    history = []
    for content in entries:
        if len(content) > char_budget:
            break
        history.append(HistoryItem("user", content))
        char_budget -= len(content)
    return list(reversed(history))
