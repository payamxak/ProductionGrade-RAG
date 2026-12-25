from typing import Annotated

from fastapi import APIRouter, Depends
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select, text
from starlette.responses import Response

from atlasrag.api.auth import CurrentUser
from atlasrag.api.common import Limit, Offset, OutputModel
from atlasrag.api.jobs import JobResponse
from atlasrag.authorization import forbidden
from atlasrag.db.models import Chunk, Document, IngestionJob, JobStatus, Message, User
from atlasrag.db.session import DbSession

router = APIRouter(prefix="/admin", tags=["operations"])
metrics_router = APIRouter()


def require_admin(user: CurrentUser) -> User:
    if not user.is_superuser:
        raise forbidden()
    return user


Superuser = Annotated[User, Depends(require_admin)]


class HealthDetail(OutputModel):
    database: str
    pgvector: str


class UsageSummary(OutputModel):
    documents: int
    chunks: int
    answers: int
    ingestion_jobs: dict[str, int]


@router.get("/health/details")
def health_details(db: DbSession, _admin: Superuser) -> HealthDetail:
    is_vector = db.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector')"))
    return HealthDetail(database="ok", pgvector="ok" if is_vector else "unavailable")


@router.get("/metrics/summary")
def operational_summary(db: DbSession, _admin: Superuser) -> UsageSummary:
    return UsageSummary(
        documents=db.scalar(select(func.count()).select_from(Document)) or 0,
        chunks=db.scalar(select(func.count()).select_from(Chunk)) or 0,
        answers=db.scalar(
            select(func.count()).select_from(Message).where(Message.role == "assistant")
        )
        or 0,
        ingestion_jobs={
            status: count
            for status, count in db.execute(
                select(IngestionJob.status, func.count()).group_by(IngestionJob.status)
            )
        },
    )


@router.get("/jobs/failed")
def failed_jobs(
    db: DbSession, _admin: Superuser, limit: Limit = 20, offset: Offset = 0
) -> list[JobResponse]:
    jobs = db.scalars(
        select(IngestionJob)
        .where(IngestionJob.status == JobStatus.FAILED)
        .order_by(IngestionJob.finished_at.desc(), IngestionJob.id)
        .limit(limit)
        .offset(offset)
    )
    return [JobResponse.model_validate(job) for job in jobs]


@metrics_router.get("/metrics", include_in_schema=False)
def scrape_metrics(_admin: Superuser) -> Response:
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})
