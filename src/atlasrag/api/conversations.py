from collections import defaultdict
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import insert

from atlasrag.api.auth import CurrentUser
from atlasrag.api.common import AppSettings, InputModel, Limit, Offset, OutputModel, ShortName
from atlasrag.api.errors import ApiError
from atlasrag.api.query import (
    CitationResponse,
    Generation,
    QueryRequest,
    QueryResponse,
    citation_response,
    query,
)
from atlasrag.api.search import Retrieval, SearchRequest
from atlasrag.authorization import authorize, not_found
from atlasrag.db.conversations import scoped_conversation
from atlasrag.db.models import Citation, Conversation, Feedback, Membership, Message
from atlasrag.db.session import DbSession

router = APIRouter(tags=["conversations"])
ROOT = "/workspaces/{workspace_id}/conversations"


class ConversationCreate(InputModel):
    title: ShortName = "New conversation"


class ConversationResponse(OutputModel):
    id: UUID
    title: str
    workspace_id: UUID
    created_at: datetime
    updated_at: datetime


class MessageResponse(OutputModel):
    id: UUID
    position: int
    role: Literal["user", "assistant"]
    content: str
    model_name: str | None
    insufficient_evidence: bool | None
    token_usage: dict[str, int] | None
    latency_ms: int | None
    created_at: datetime
    citations: list[CitationResponse] = Field(default_factory=list)
    feedback_rating: Literal["positive", "negative"] | None = None


class ConversationDetail(ConversationResponse):
    messages: list[MessageResponse]


class FeedbackRequest(InputModel):
    rating: Literal["positive", "negative"]
    reason: str | None = Field(default=None, max_length=120)
    comment: str | None = Field(default=None, max_length=1000)


class FeedbackResponse(OutputModel):
    id: UUID
    message_id: UUID
    rating: Literal["positive", "negative"]
    reason: str | None
    comment: str | None
    created_at: datetime


@router.post(ROOT, response_model=ConversationResponse, status_code=201)
def create_conversation(
    workspace_id: UUID,
    data: ConversationCreate,
    db: DbSession,
    user: CurrentUser,
) -> Conversation:
    authorize(db, workspace_id, user.id, lock_workspace=True)
    conversation = Conversation(workspace_id=workspace_id, user_id=user.id, title=data.title)
    db.add(conversation)
    db.commit()
    return conversation


@router.get(ROOT)
def list_conversations(
    workspace_id: UUID,
    db: DbSession,
    user: CurrentUser,
    limit: Limit = 20,
    offset: Offset = 0,
) -> list[ConversationResponse]:
    authorize(db, workspace_id, user.id)
    rows = db.scalars(
        select(Conversation)
        .where(
            Conversation.workspace_id == workspace_id,
            Conversation.user_id == user.id,
        )
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(limit)
        .offset(offset)
    )
    return [ConversationResponse.model_validate(row) for row in rows]


@router.get(f"{ROOT}/{{conversation_id}}")
def get_conversation(
    workspace_id: UUID,
    conversation_id: UUID,
    db: DbSession,
    user: CurrentUser,
    limit: Limit = 20,
    offset: Offset = 0,
) -> ConversationDetail:
    authorize(db, workspace_id, user.id)
    conversation = scoped_conversation(db, workspace_id, user.id, conversation_id)
    messages = list(
        db.scalars(
            select(Message)
            .where(
                Message.workspace_id == workspace_id,
                Message.conversation_id == conversation_id,
            )
            .order_by(Message.position)
            .limit(limit)
            .offset(offset)
        )
    )
    ids = [message.id for message in messages]
    citations: dict[UUID, list[CitationResponse]] = defaultdict(list)
    ratings: dict[UUID, str] = {}
    if ids:
        for citation in db.scalars(
            select(Citation)
            .where(
                Citation.workspace_id == workspace_id,
                Citation.message_id.in_(ids),
            )
            .order_by(Citation.citation_index)
        ):
            citations[citation.message_id].append(citation_response(citation))
        ratings = {
            item.message_id: item.rating
            for item in db.scalars(
                select(Feedback).where(
                    Feedback.workspace_id == workspace_id,
                    Feedback.user_id == user.id,
                    Feedback.message_id.in_(ids),
                )
            )
        }
    return ConversationDetail(
        **ConversationResponse.model_validate(conversation).model_dump(),
        messages=[
            MessageResponse.model_validate(message).model_copy(
                update={
                    "citations": citations[message.id],
                    "feedback_rating": ratings.get(message.id),
                }
            )
            for message in messages
        ],
    )


@router.delete(f"{ROOT}/{{conversation_id}}", status_code=204)
def delete_conversation(
    workspace_id: UUID,
    conversation_id: UUID,
    db: DbSession,
    user: CurrentUser,
) -> None:
    authorize(db, workspace_id, user.id, lock_workspace=True)
    conversation = scoped_conversation(db, workspace_id, user.id, conversation_id, lock=True)
    db.delete(conversation)
    db.commit()


@router.post(f"{ROOT}/{{conversation_id}}/messages")
def append_message(
    workspace_id: UUID,
    conversation_id: UUID,
    data: SearchRequest,
    request: Request,
    db: DbSession,
    user: CurrentUser,
    retrieval: Retrieval,
    generation: Generation,
    settings: AppSettings,
) -> QueryResponse:
    return query(
        workspace_id,
        QueryRequest(**data.model_dump(), conversation_id=conversation_id),
        request,
        db,
        user,
        retrieval,
        generation,
        settings,
    )


@router.post("/messages/{message_id}/feedback", response_model=FeedbackResponse)
def submit_feedback(
    message_id: UUID,
    data: FeedbackRequest,
    db: DbSession,
    user: CurrentUser,
) -> Feedback:
    message = db.scalar(
        select(Message)
        .join(
            Conversation,
            and_(
                Conversation.id == Message.conversation_id,
                Conversation.workspace_id == Message.workspace_id,
            ),
        )
        .join(
            Membership,
            and_(
                Membership.workspace_id == Message.workspace_id,
                Membership.user_id == user.id,
            ),
        )
        .where(Message.id == message_id, Conversation.user_id == user.id)
    )
    if message is None:
        raise not_found()
    if message.role != "assistant":
        raise ApiError(409, "feedback_not_allowed", "Feedback requires an assistant message.")
    authorize(db, message.workspace_id, user.id, lock_workspace=True)
    scoped_conversation(db, message.workspace_id, user.id, message.conversation_id, lock=True)
    values = data.model_dump()
    statement = (
        insert(Feedback)
        .values(
            **values,
            message_id=message_id,
            workspace_id=message.workspace_id,
            user_id=user.id,
        )
        .on_conflict_do_update(
            index_elements=[Feedback.message_id, Feedback.user_id],
            set_=values,
        )
        .returning(Feedback)
    )
    result = db.scalars(statement).one()
    db.commit()
    return result
