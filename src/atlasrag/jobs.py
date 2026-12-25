from datetime import UTC, datetime, timedelta
from random import uniform

from atlasrag.db.models import IngestionJob, JobStatus

TRANSITIONS = {
    JobStatus.PENDING: {JobStatus.RUNNING, JobStatus.CANCELLED},
    JobStatus.RUNNING: {JobStatus.SUCCEEDED, JobStatus.RETRYING, JobStatus.FAILED},
    JobStatus.RETRYING: {JobStatus.RUNNING, JobStatus.FAILED},
    JobStatus.FAILED: {JobStatus.PENDING},
    JobStatus.SUCCEEDED: set(),
    JobStatus.CANCELLED: set(),
}


def transition(job: IngestionJob, target: JobStatus) -> None:
    if target not in TRANSITIONS[JobStatus(job.status)]:
        raise ValueError("Invalid ingestion job transition")
    job.status = target


def fail_job(
    job: IngestionJob, *, retryable: bool, code: str, message: str, now: datetime
) -> JobStatus:
    job.last_error_code, job.last_error_safe = code, message
    job.lease_token, job.lease_until = None, None
    if retryable and job.attempt_count < job.max_attempts:
        transition(job, JobStatus.RETRYING)
        delay = min(120, 2 ** min(7, job.attempt_count)) + uniform(0, 1)
        job.available_at = now + timedelta(seconds=delay)
        return JobStatus.RETRYING
    transition(job, JobStatus.FAILED)
    job.finished_at = now
    return JobStatus.FAILED


def reset_failed(job: IngestionJob) -> None:
    transition(job, JobStatus.PENDING)
    job.attempt_count = 0
    job.started_at, job.finished_at = None, None
    job.available_at = datetime.now(UTC)
