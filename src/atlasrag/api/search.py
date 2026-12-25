from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import Field, StringConstraints
from sqlalchemy.exc import OperationalError

from atlasrag.api.auth import CurrentUser
from atlasrag.api.common import AppSettings, InputModel, OutputModel
from atlasrag.api.errors import ApiError
from atlasrag.authorization import authorize
from atlasrag.db.session import DbSession
from atlasrag.embeddings import EmbeddingFailure
from atlasrag.retrieval import Evidence, Retriever, Scope, SearchMode
from atlasrag.security import consume_rate

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["search"])
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class Filters(InputModel):
    document_ids: list[UUID] = Field(default_factory=list, max_length=50)
    page_number: int | None = Field(default=None, ge=1, le=4000)
    section_title: str | None = Field(default=None, min_length=1, max_length=240)
    extension: Literal["txt", "md", "markdown", "pdf", "docx"] | None = None

    def scope(self, workspace_id: UUID, user_id: UUID) -> Scope:
        return Scope(
            workspace_id,
            user_id,
            tuple(self.document_ids),
            self.page_number,
            self.section_title,
            self.extension,
        )


class SearchConfig(InputModel):
    mode: SearchMode = "hybrid"
    limit: int = Field(default=10, ge=1, le=50)
    rerank: bool = True


class SearchRequest(Filters):
    question: Question
    retrieval_config: SearchConfig = Field(default_factory=SearchConfig)


class SearchEvidence(OutputModel):
    chunk_id: UUID
    document_id: UUID
    document_name: str
    text: str
    page_number: int | None
    section_title: str | None
    lexical_rank: int | None
    vector_rank: int | None
    lexical_score: float | None
    distance: float | None
    fusion_score: float
    rerank_score: float | None


class RetrievalSummary(OutputModel):
    mode: SearchMode
    lexical_count: int
    vector_count: int
    reranker: Literal["disabled", "applied", "unavailable"]
    embedding_model: str
    context_chunk_ids: list[UUID] = Field(default_factory=list)


class SearchResponse(OutputModel):
    results: list[SearchEvidence]
    retrieval_summary: RetrievalSummary


def get_retriever(request: Request) -> Retriever:
    return cast(Retriever, request.app.state.retriever)


Retrieval = Annotated[Retriever, Depends(get_retriever)]


def retrieve(
    db: DbSession,
    retriever: Retriever,
    scope: Scope,
    data: SearchRequest,
) -> tuple[list[Evidence], RetrievalSummary]:
    config = data.retrieval_config
    try:
        result = retriever.search(db, scope, data.question, config.mode, rerank=config.rerank)
    except EmbeddingFailure:
        raise ApiError(
            503, "embedding_unavailable", "The configured embedding model is unavailable."
        ) from None
    except OperationalError:
        raise ApiError(503, "retrieval_unavailable", "Search is temporarily unavailable.") from None
    return result.results[: config.limit], RetrievalSummary(
        mode=config.mode,
        lexical_count=result.lexical_count,
        vector_count=result.vector_count,
        reranker=result.reranker,
        embedding_model=retriever.embedder.model,
    )


@router.post("/search")
def search(
    workspace_id: UUID,
    data: SearchRequest,
    db: DbSession,
    user: CurrentUser,
    retrieval: Retrieval,
    settings: AppSettings,
) -> SearchResponse:
    authorize(db, workspace_id, user.id)
    consume_rate(db, f"retrieval:{user.id}", settings.query_rate_per_minute)
    results, summary = retrieve(db, retrieval, data.scope(workspace_id, user.id), data)
    return SearchResponse(
        results=[SearchEvidence.model_validate(entry) for entry in results],
        retrieval_summary=summary,
    )
