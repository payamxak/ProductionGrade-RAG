from datetime import UTC, datetime
from time import perf_counter
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from atlasrag.api.auth import CurrentUser
from atlasrag.api.common import AppSettings, OutputModel
from atlasrag.api.errors import ApiError
from atlasrag.api.search import Retrieval, RetrievalSummary, SearchRequest, retrieve
from atlasrag.authorization import authorize
from atlasrag.db.conversations import recent_questions, scoped_conversation
from atlasrag.db.models import Chunk, Citation, Conversation, Document, DocumentStatus, Message
from atlasrag.db.session import DbSession
from atlasrag.generation import (
    PROMPT_VERSION,
    Generator,
    GroundedAnswer,
    HistoryItem,
    ProviderUnavailable,
    Usage,
    abstain,
    validate_answer,
)
from atlasrag.metrics import GENERATION_SECONDS, GENERATION_TOKENS, QUERY_OUTCOMES
from atlasrag.retrieval import Evidence, context_for
from atlasrag.security import consume_rate

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["answers"])


class QueryRequest(SearchRequest):
    conversation_id: UUID | None = None


class CitationResponse(OutputModel):
    citation_id: UUID
    citation_index: int
    document_id: UUID
    document_name: str
    chunk_id: UUID
    page_number: int | None
    section_title: str | None
    quote: str


def citation_response(citation: Citation) -> CitationResponse:
    return CitationResponse(
        citation_id=citation.id,
        citation_index=citation.citation_index,
        document_id=citation.document_id,
        document_name=citation.document_name,
        chunk_id=citation.chunk_id,
        page_number=citation.page_number,
        section_title=citation.section_title,
        quote=citation.quoted_text,
    )


class QueryResponse(OutputModel):
    answer: str
    conversation_id: UUID
    message_id: UUID
    citations: list[CitationResponse]
    insufficient_evidence: bool
    retrieval_summary: RetrievalSummary
    model: str
    latency_ms: int
    usage: Usage | None
    request_id: str


def get_generator(request: Request) -> Generator:
    return cast(Generator, request.app.state.generator)


Generation = Annotated[Generator, Depends(get_generator)]


def validate_current_evidence(db: DbSession, workspace_id: UUID, evidence: list[Evidence]) -> None:
    if not evidence:
        return
    ids = {item.chunk_id for item in evidence}
    doc_ids = {item.document_id for item in evidence}
    locked = set(
        db.scalars(
            select(Document.id)
            .where(
                Document.workspace_id == workspace_id,
                Document.id.in_(doc_ids),
                Document.status == DocumentStatus.INDEXED,
            )
            .order_by(Document.id)
            .with_for_update(read=True)
        )
    )
    current = set(
        db.scalars(
            select(Chunk.id).where(
                Chunk.workspace_id == workspace_id,
                Chunk.id.in_(ids),
            )
        )
    )
    if locked != doc_ids or current != ids:
        raise ApiError(
            409, "evidence_changed", "Sources changed during the request. Retry the query."
        )


def persist_exchange(
    db: DbSession,
    conversation: Conversation,
    question: str,
    answer: GroundedAnswer,
    model: str,
    latency: int,
) -> tuple[Message, list[Citation]]:
    position = (
        db.scalar(
            select(func.max(Message.position)).where(
                Message.workspace_id == conversation.workspace_id,
                Message.conversation_id == conversation.id,
            )
        )
        or 0
    )
    conversation.updated_at = datetime.now(UTC)
    user_message = Message(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        position=position + 1,
        role="user",
        content=question,
    )
    reply = Message(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        position=position + 2,
        role="assistant",
        content=answer.text,
        model_name=model,
        token_usage=answer.usage.model_dump() if answer.usage else None,
        latency_ms=latency,
        insufficient_evidence=answer.insufficient_evidence,
        prompt_version=PROMPT_VERSION,
    )
    db.add_all([user_message, reply])
    db.flush()
    citations = [
        Citation(
            workspace_id=conversation.workspace_id,
            message_id=reply.id,
            document_id=item.evidence.document_id,
            chunk_id=item.evidence.chunk_id,
            citation_index=item.index,
            document_name=item.evidence.document_name,
            quoted_text=item.quote,
            page_number=item.evidence.page_number,
            section_title=item.evidence.section_title,
        )
        for item in answer.citations
    ]
    db.add_all(citations)
    db.flush()
    return reply, citations


@router.post("/query")
def query(
    workspace_id: UUID,
    data: QueryRequest,
    request: Request,
    db: DbSession,
    user: CurrentUser,
    retrieval: Retrieval,
    generation: Generation,
    settings: AppSettings,
) -> QueryResponse:
    start = perf_counter()
    user_id = user.id
    authorize(db, workspace_id, user_id)
    consume_rate(db, f"retrieval:{user_id}", settings.query_rate_per_minute)
    history: list[HistoryItem] = []
    if data.conversation_id is not None:
        scoped_conversation(db, workspace_id, user_id, data.conversation_id)
        history = recent_questions(
            db,
            workspace_id,
            data.conversation_id,
            max_questions=settings.history_questions,
            char_budget=settings.history_char_budget,
        )
    results, summary = retrieve(db, retrieval, data.scope(workspace_id, user_id), data)
    context = context_for(results, settings)
    summary.context_chunk_ids = [item.chunk_id for item in context]
    authorize(db, workspace_id, user_id)
    validate_current_evidence(db, workspace_id, context)
    db.rollback()
    try:
        if context:
            with GENERATION_SECONDS.time():
                answer = validate_answer(
                    generation.generate(data.question, context, history), context
                )
        else:
            answer = abstain()
    except ProviderUnavailable:
        QUERY_OUTCOMES.labels("provider_error").inc()
        raise ApiError(
            503, "generation_unavailable", "The answer provider is unavailable."
        ) from None
    latency = int((perf_counter() - start) * 1000)
    authorize(db, workspace_id, user_id, lock_workspace=True)
    validate_current_evidence(db, workspace_id, context)
    if data.conversation_id is not None:
        conversation = scoped_conversation(
            db, workspace_id, user_id, data.conversation_id, lock=True
        )
    else:
        conversation = Conversation(
            workspace_id=workspace_id, user_id=user_id, title=data.question[:120]
        )
        db.add(conversation)
        db.flush()
    reply, citations = persist_exchange(
        db, conversation, data.question, answer, generation.model, latency
    )
    db.commit()
    QUERY_OUTCOMES.labels("abstained" if answer.insufficient_evidence else "answered").inc()
    if answer.usage is not None:
        GENERATION_TOKENS.labels("prompt").inc(answer.usage.prompt_tokens)
        GENERATION_TOKENS.labels("completion").inc(answer.usage.completion_tokens)
    return QueryResponse(
        answer=answer.text,
        conversation_id=conversation.id,
        message_id=reply.id,
        citations=[citation_response(item) for item in citations],
        insufficient_evidence=answer.insufficient_evidence,
        retrieval_summary=summary,
        model=generation.model,
        latency_ms=latency,
        usage=answer.usage,
        request_id=request.state.request_id,
    )
