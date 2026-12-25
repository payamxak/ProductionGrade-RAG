import argparse
import logging
import signal
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import Event
from time import perf_counter
from uuid import UUID, uuid4, uuid5

from prometheus_client import start_http_server
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from atlasrag.chunking import CHUNKER_VERSION, ChunkText, chunk_document
from atlasrag.config import Settings
from atlasrag.db.models import (
    Chunk,
    Document,
    DocumentStatus,
    IngestionJob,
    JobStatus,
    ParsedSegment,
)
from atlasrag.db.session import make_engine, make_sessions
from atlasrag.deletion import purge_original
from atlasrag.embeddings import Embedder, EmbeddingFailure, make_embedder, validate_vector
from atlasrag.jobs import fail_job, transition
from atlasrag.metrics import (
    CHUNKS_INDEXED,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_SECONDS,
    INGESTION_JOBS,
    INGESTION_SECONDS,
)
from atlasrag.parser_process import parse_original
from atlasrag.parsing import ParsedDocument, ParseFailure
from atlasrag.storage import FileStorage, LocalStorage
from atlasrag.telemetry import configure_logging

logger = logging.getLogger("atlasrag")
PAIR = and_(
    IngestionJob.workspace_id == Document.workspace_id, IngestionJob.document_id == Document.id
)


@dataclass(frozen=True)
class Claim:
    id: UUID
    workspace_id: UUID
    document_id: UUID
    lease_token: UUID
    storage_key: str
    extension: str


@dataclass(frozen=True)
class IndexResult:
    parsed: ParsedDocument
    chunks: list[ChunkText]
    vectors: list[list[float]]


def database_time(db: Session) -> datetime:
    value = db.scalar(select(func.now()))
    if not isinstance(value, datetime):
        raise RuntimeError("Database did not return a timestamp")
    return value


class Worker:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        storage: FileStorage,
        settings: Settings,
        embedder: Embedder | None = None,
    ) -> None:
        self.sessions = sessions
        self.storage = storage
        self.settings = settings
        self.embedder = embedder or make_embedder(settings)

    def claim(self) -> Claim | None:
        with self.sessions.begin() as db:
            now = database_time(db)
            row = db.execute(
                select(Document, IngestionJob)
                .join(IngestionJob, PAIR)
                .where(
                    Document.status.in_((DocumentStatus.QUEUED, DocumentStatus.PROCESSING)),
                    or_(
                        and_(
                            IngestionJob.status.in_((JobStatus.PENDING, JobStatus.RETRYING)),
                            IngestionJob.available_at <= now,
                        ),
                        and_(
                            IngestionJob.status == JobStatus.RUNNING,
                            IngestionJob.lease_until <= now,
                        ),
                    ),
                )
                .order_by(IngestionJob.available_at, IngestionJob.created_at, IngestionJob.id)
                .limit(1)
                .with_for_update(of=Document, skip_locked=True)
            ).one_or_none()
            if row is None:
                return None
            document, job = row
            db.refresh(job)
            if job.status == JobStatus.RUNNING:
                status = fail_job(
                    job,
                    retryable=True,
                    code="lease_expired",
                    message="Ingestion was interrupted.",
                    now=now,
                )
                self._fail_document(document, job, status)
                INGESTION_JOBS.labels(status.value).inc()
                return None
            if job.status not in (JobStatus.PENDING, JobStatus.RETRYING) or job.available_at > now:
                return None
            transition(job, JobStatus.RUNNING)
            lease = uuid4()
            job.lease_token = lease
            job.lease_until = now + timedelta(seconds=self.settings.job_lease_seconds)
            job.started_at = now
            job.attempt_count += 1
            document.status = DocumentStatus.PROCESSING
            return Claim(
                job.id,
                document.workspace_id,
                document.id,
                lease,
                document.storage_key,
                document.file_extension,
            )

    @staticmethod
    def _fail_document(document: Document, job: IngestionJob, status: JobStatus) -> None:
        document.status = (
            DocumentStatus.QUEUED if status == JobStatus.RETRYING else DocumentStatus.FAILED
        )
        document.error_code, document.error_message_safe = job.last_error_code, job.last_error_safe

    def finish(
        self,
        claim: Claim,
        result: IndexResult | None,
        failure: tuple[bool, str, str] | None = None,
    ) -> bool:
        with self.sessions.begin() as db:
            document = db.scalar(
                select(Document)
                .where(
                    Document.workspace_id == claim.workspace_id,
                    Document.id == claim.document_id,
                    Document.status == DocumentStatus.PROCESSING,
                )
                .with_for_update()
            )
            if document is None:
                return False
            job = db.scalar(
                select(IngestionJob)
                .where(
                    IngestionJob.id == claim.id,
                    IngestionJob.workspace_id == claim.workspace_id,
                    IngestionJob.document_id == claim.document_id,
                    IngestionJob.status == JobStatus.RUNNING,
                    IngestionJob.lease_token == claim.lease_token,
                    IngestionJob.lease_until > func.now(),
                )
                .with_for_update()
            )
            if job is None:
                return False
            now = database_time(db)
            if failure is not None:
                retryable, code, message = failure
                status = fail_job(job, retryable=retryable, code=code, message=message, now=now)
                self._fail_document(document, job, status)
                INGESTION_JOBS.labels(status.value).inc()
                return True
            if result is None:
                raise ValueError("Expected document index")
            self._persist_extraction(db, document, result.parsed)
            self._persist_chunks(db, document, result)
            document.status = DocumentStatus.INDEXED
            document.indexed_at = now
            transition(job, JobStatus.SUCCEEDED)
            job.finished_at = now
            job.lease_token, job.lease_until = None, None
            job.last_error_code, job.last_error_safe = None, None
            return True

    @staticmethod
    def _persist_extraction(db: Session, document: Document, parsed: ParsedDocument) -> None:
        db.execute(
            delete(ParsedSegment).where(
                ParsedSegment.workspace_id == document.workspace_id,
                ParsedSegment.document_id == document.id,
            )
        )
        db.add_all(
            ParsedSegment(
                workspace_id=document.workspace_id,
                document_id=document.id,
                segment_index=index,
                text=segment.text,
                page_number=segment.page,
                section_title=segment.section,
            )
            for index, segment in enumerate(parsed.segments)
        )
        document.parser_name, document.parser_version = parsed.parser_name, parsed.parser_version
        document.extracted_char_count, document.page_count = parsed.char_count, parsed.page_count
        document.parser_warnings = list(parsed.warnings)
        document.error_code, document.error_message_safe = None, None

    def _persist_chunks(self, db: Session, document: Document, result: IndexResult) -> None:
        db.execute(
            delete(Chunk).where(
                Chunk.workspace_id == document.workspace_id, Chunk.document_id == document.id
            )
        )
        db.add_all(
            Chunk(
                id=uuid5(document.id, f"{CHUNKER_VERSION}:{index}:{chunk.digest}"),
                workspace_id=document.workspace_id,
                document_id=document.id,
                chunk_index=index,
                text=chunk.text,
                token_count_estimate=chunk.tokens,
                page_number=chunk.page,
                section_title=chunk.section,
                char_start=chunk.start,
                char_end=chunk.end,
                content_hash=chunk.digest,
                embedding_model=self.embedder.model,
                embedding=vector,
                attributes={
                    "chunker": self.settings.chunk_strategy,
                    "version": CHUNKER_VERSION,
                    "segment_index": chunk.segment,
                },
            )
            for index, (chunk, vector) in enumerate(zip(result.chunks, result.vectors, strict=True))
        )

    def index(self, parsed: ParsedDocument) -> IndexResult:
        chunks = chunk_document(
            parsed.segments,
            size=self.settings.chunk_tokens,
            overlap=self.settings.chunk_overlap,
            strategy=self.settings.chunk_strategy,
        )
        vectors: list[list[float]] = []
        size = self.settings.embedding_batch_size
        for offset in range(0, len(chunks), size):
            batch = [chunk.text for chunk in chunks[offset : offset + size]]
            EMBEDDING_BATCH_SIZE.observe(len(batch))
            with EMBEDDING_SECONDS.labels("document").time():
                values = self.embedder.embed_documents(batch)
            if len(values) != len(batch):
                raise EmbeddingFailure("Embedding provider returned an incorrect batch size")
            vectors.extend(validate_vector(vector) for vector in values)
        return IndexResult(parsed, chunks, vectors)

    def step(self) -> bool:
        self.cleanup_step()
        claim = self.claim()
        if claim is None:
            return False
        start = perf_counter()
        try:
            parsed = parse_original(self.storage, claim.storage_key, claim.extension, self.settings)
            result = self.index(parsed)
        except ParseFailure as exc:
            self.finish(claim, None, (False, exc.code, exc.safe_message))
        except EmbeddingFailure:
            self.finish(
                claim, None, (True, "embedding_error", "The embedding model is unavailable.")
            )
        except OSError:
            self.finish(claim, None, (True, "storage_error", "Original file is unavailable."))
        except Exception as exc:
            logger.error("extraction_error", extra={"exception_type": type(exc).__name__})
            self.finish(claim, None, (False, "parser_error", "Document could not be parsed."))
        else:
            if self.finish(claim, result):
                CHUNKS_INDEXED.inc(len(result.chunks))
                INGESTION_JOBS.labels("succeeded").inc()
        finally:
            INGESTION_SECONDS.observe(perf_counter() - start)
        return True

    def cleanup_step(self) -> None:
        with self.sessions.begin() as db:
            now = database_time(db)
            document = db.scalar(
                select(Document)
                .where(
                    Document.status == DocumentStatus.DELETING,
                    Document.updated_at <= now - timedelta(seconds=2),
                )
                .order_by(Document.updated_at, Document.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if document is not None:
                try:
                    purge_original(document, self.storage)
                except (OSError, ValueError):
                    document.updated_at = now
                    logger.warning("document_cleanup_pending")


def main() -> None:
    parser = argparse.ArgumentParser(description="AtlasRAG ingestion worker")
    parser.add_argument("--once", action="store_true", help="Process at most one available job.")
    args = parser.parse_args()
    settings = Settings()
    configure_logging(settings.log_level)
    if settings.worker_metrics_port:
        start_http_server(settings.worker_metrics_port, addr="127.0.0.1")
    engine = make_engine(settings.database_url)
    stop = Event()

    def request_stop(_signal: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    try:
        worker = Worker(make_sessions(engine), LocalStorage(settings.local_storage_path), settings)
        if args.once:
            worker.step()
            return
        while not stop.is_set():
            try:
                if worker.step():
                    continue
            except SQLAlchemyError as exc:
                logger.error("worker_database_error", extra={"exception_type": type(exc).__name__})
            stop.wait(settings.worker_poll_seconds)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
