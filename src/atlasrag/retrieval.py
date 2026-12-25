import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from threading import Lock
from typing import Any, Literal, Protocol
from uuid import UUID

from sqlalchemy import Select, and_, func, literal_column, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnClause

from atlasrag.authorization import not_found
from atlasrag.chunking import estimate_tokens
from atlasrag.config import Settings
from atlasrag.db.documents import HIDDEN
from atlasrag.db.models import Chunk, Document, DocumentStatus, Membership
from atlasrag.embeddings import Embedder, model_slot, validate_vector
from atlasrag.metrics import EMBEDDING_SECONDS, RETRIEVAL_SECONDS

SearchMode = Literal["lexical", "vector", "hybrid"]
logger = logging.getLogger("atlasrag")


@dataclass(frozen=True)
class Scope:
    workspace_id: UUID
    user_id: UUID
    document_ids: tuple[UUID, ...] = ()
    page_number: int | None = None
    section_title: str | None = None
    extension: str | None = None


@dataclass(frozen=True)
class Evidence:
    chunk_id: UUID
    document_id: UUID
    document_name: str
    text: str
    page_number: int | None
    section_title: str | None
    chunk_index: int
    token_count: int
    lexical_rank: int | None = None
    vector_rank: int | None = None
    lexical_score: float | None = None
    distance: float | None = None
    fusion_score: float = 0
    rerank_score: float | None = None


def normalize_query(question: str) -> str:
    return " ".join(question.split())


def verify_allowlist(db: Session, scope: Scope) -> None:
    if not scope.document_ids:
        return
    permitted = set(
        db.scalars(
            select(Document.id)
            .join(
                Membership,
                and_(
                    Membership.workspace_id == Document.workspace_id,
                    Membership.user_id == scope.user_id,
                ),
            )
            .where(
                Document.workspace_id == scope.workspace_id,
                Document.id.in_(scope.document_ids),
                Document.status.not_in(HIDDEN),
            )
        )
    )
    if permitted != set(scope.document_ids):
        raise not_found()


def _candidate_query(scope: Scope, score: Any) -> Select[Any]:
    statement = (
        select(
            Chunk.id,
            Chunk.document_id,
            Document.original_filename,
            Chunk.text,
            Chunk.page_number,
            Chunk.section_title,
            Chunk.chunk_index,
            Chunk.token_count_estimate,
            score,
        )
        .join(
            Document,
            and_(
                Document.id == Chunk.document_id,
                Document.workspace_id == Chunk.workspace_id,
            ),
        )
        .join(
            Membership,
            and_(
                Membership.workspace_id == Chunk.workspace_id,
                Membership.user_id == scope.user_id,
            ),
        )
        .where(Chunk.workspace_id == scope.workspace_id, Document.status == DocumentStatus.INDEXED)
    )
    if scope.document_ids:
        statement = statement.where(Chunk.document_id.in_(scope.document_ids))
    if scope.page_number is not None:
        statement = statement.where(Chunk.page_number == scope.page_number)
    if scope.section_title is not None:
        statement = statement.where(Chunk.section_title == scope.section_title)
    if scope.extension is not None:
        statement = statement.where(Document.file_extension == scope.extension)
    return statement


def _collect(db: Session, query: Select[Any], mode: Literal["lexical", "vector"]) -> list[Evidence]:
    return [
        Evidence(
            row[0],
            row[1],
            row[2],
            row[3],
            row[4],
            row[5],
            row[6],
            row[7],
            lexical_rank=rank if mode == "lexical" else None,
            lexical_score=float(row[8]) if mode == "lexical" else None,
            vector_rank=rank if mode == "vector" else None,
            distance=float(row[8]) if mode == "vector" else None,
        )
        for rank, row in enumerate(db.execute(query), start=1)
    ]


def lexical_search(db: Session, scope: Scope, question: str, settings: Settings) -> list[Evidence]:
    config: ColumnClause[str] = (
        literal_column("'pg_catalog.english'::regconfig")
        if settings.lexical_search_language == "english"
        else literal_column("'pg_catalog.simple'::regconfig")
    )
    document = func.to_tsvector(config, Chunk.text)
    query = func.websearch_to_tsquery(config, question)
    score = func.ts_rank_cd(document, query)
    statement = (
        _candidate_query(scope, score)
        .where(document.bool_op("@@")(query))
        .order_by(score.desc(), Chunk.id)
        .limit(settings.lexical_top_k)
    )
    return _collect(db, statement, "lexical")


class VectorSearch(Protocol):
    def search(
        self, db: Session, scope: Scope, query_vector: list[float], model: str, settings: Settings
    ) -> list[Evidence]: ...


class PgvectorSearch:
    def search(
        self, db: Session, scope: Scope, query_vector: list[float], model: str, settings: Settings
    ) -> list[Evidence]:
        distance = (
            Chunk.embedding.cosine_distance(query_vector)
            if settings.vector_metric == "cosine"
            else Chunk.embedding.l2_distance(query_vector)
        )
        statement = (
            _candidate_query(scope, distance)
            .where(Chunk.embedding_model == model)
            .order_by(distance, Chunk.id)
            .limit(settings.vector_top_k)
        )
        return _collect(db, statement, "vector")


def reciprocal_rank_fusion(
    lexical: Sequence[Evidence], vector: Sequence[Evidence], constant: int
) -> list[Evidence]:
    merged: dict[UUID, Evidence] = {}
    seen: set[UUID] = set()
    for rank, candidate in enumerate(lexical, start=1):
        if candidate.chunk_id not in merged:
            merged[candidate.chunk_id] = replace(
                candidate, lexical_rank=rank, fusion_score=1 / (constant + rank)
            )
    for rank, candidate in enumerate(vector, start=1):
        if candidate.chunk_id in seen:
            continue
        seen.add(candidate.chunk_id)
        previous = merged.get(candidate.chunk_id, candidate)
        merged[candidate.chunk_id] = replace(
            previous,
            vector_rank=rank,
            distance=candidate.distance,
            fusion_score=previous.fusion_score + 1 / (constant + rank),
        )
    return sorted(merged.values(), key=lambda entry: (-entry.fusion_score, entry.chunk_id))


class Reranker(Protocol):
    def rerank(self, query: str, candidates: list[Evidence]) -> list[Evidence]: ...


class PassthroughReranker:
    def rerank(self, query: str, candidates: list[Evidence]) -> list[Evidence]:
        return candidates


class CrossEncoderReranker:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._encoder: Any = None
        self._lock = Lock()

    def rerank(self, query: str, candidates: list[Evidence]) -> list[Evidence]:
        with model_slot(self._lock, self.settings.model_lock_timeout_seconds):
            if self._encoder is None:
                from sentence_transformers import CrossEncoder

                self._encoder = CrossEncoder(
                    self.settings.reranker_model_id,
                    revision=self.settings.reranker_revision,
                    device="cpu",
                    local_files_only=True,
                    trust_remote_code=False,
                    max_length=512,
                    model_kwargs={"use_safetensors": True},
                )
            scores = self._encoder.predict(
                [(query, candidate.text) for candidate in candidates],
                batch_size=8,
                show_progress_bar=False,
            )
        ranked = [
            replace(candidate, rerank_score=float(score))
            for candidate, score in zip(candidates, scores, strict=True)
        ]
        if not all(math.isfinite(entry.rerank_score or 0) for entry in ranked):
            raise ValueError("Reranker returned an invalid score")
        return sorted(
            ranked,
            key=lambda entry: (-(entry.rerank_score or 0), -entry.fusion_score, entry.chunk_id),
        )


def context_for(candidates: Sequence[Evidence], settings: Settings) -> list[Evidence]:
    remaining = settings.max_context_tokens
    selected: list[Evidence] = []
    texts: set[str] = set()
    for candidate in candidates:
        cost = candidate.token_count + estimate_tokens(candidate.document_name) + 20
        cost += estimate_tokens(candidate.section_title or "")
        if cost > remaining or candidate.text in texts:
            continue
        if any(
            other.document_id == candidate.document_id
            and abs(other.chunk_index - candidate.chunk_index) == 1
            and (candidate.text in other.text or other.text in candidate.text)
            for other in selected
        ):
            continue
        selected.append(candidate)
        texts.add(candidate.text)
        remaining -= cost
        if len(selected) == settings.final_context_top_k:
            break
    return selected


@dataclass(frozen=True)
class SearchResult:
    results: list[Evidence]
    lexical_count: int
    vector_count: int
    reranker: Literal["disabled", "applied", "unavailable"]


class Retriever:
    def __init__(
        self,
        settings: Settings,
        embedder: Embedder,
        vector: VectorSearch | None = None,
        reranker: Reranker | None = None,
    ) -> None:
        self.settings = settings
        self.embedder = embedder
        self.vector = vector or PgvectorSearch()
        self.reranker = reranker or (
            CrossEncoderReranker(settings) if settings.reranker_enabled else PassthroughReranker()
        )

    def search(
        self,
        db: Session,
        scope: Scope,
        question: str,
        mode: SearchMode,
        *,
        rerank: bool = True,
    ) -> SearchResult:
        db.execute(
            select(
                func.set_config(
                    "statement_timeout", f"{self.settings.retrieval_timeout_ms}ms", True
                )
            )
        )
        verify_allowlist(db, scope)
        query = normalize_query(question)
        lexical, vector = [], []
        if mode != "vector":
            with RETRIEVAL_SECONDS.labels("lexical").time():
                lexical = lexical_search(db, scope, query, self.settings)
        if mode != "lexical":
            with EMBEDDING_SECONDS.labels("query").time():
                embedding = validate_vector(self.embedder.embed_query(query))
            with RETRIEVAL_SECONDS.labels("vector").time():
                vector = self.vector.search(
                    db, scope, embedding, self.embedder.model, self.settings
                )
        with RETRIEVAL_SECONDS.labels("fusion").time():
            fused = reciprocal_rank_fusion(lexical, vector, self.settings.fusion_k)
        status: Literal["disabled", "applied", "unavailable"] = "disabled"
        if fused and rerank and self.settings.reranker_enabled:
            prefix = fused[: self.settings.rerank_top_k]
            try:
                with RETRIEVAL_SECONDS.labels("rerank").time():
                    fused = self.reranker.rerank(query, prefix) + fused[len(prefix) :]
                status = "applied"
            except Exception as exc:
                logger.warning("reranker_unavailable", extra={"exception_type": type(exc).__name__})
                status = "unavailable"
        return SearchResult(fused, len(lexical), len(vector), status)
