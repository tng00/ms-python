"""Diagnostic summary over the durable job journal."""

from datetime import datetime
from typing import Any

from school_lab.models import JobStatus
from school_lab.ports import StateRepository


def _duration_ms(started_at: str | None, finished_at: str | None) -> int | None:
    if started_at is None or finished_at is None:
        return None
    try:
        started = datetime.fromisoformat(started_at)
        finished = datetime.fromisoformat(finished_at)
    except ValueError:
        return None
    return max(0, int((finished - started).total_seconds() * 1000))


def build_diagnostics(repository: StateRepository) -> dict[str, Any]:
    """Summarize statuses, timings, retries, and failures from stored jobs."""
    jobs = repository.list_jobs()
    retried_job_ids = {job.retry_of_job_id for job in jobs if job.retry_of_job_id is not None}
    status_counts = {status.value: 0 for status in JobStatus}
    errors: dict[str, int] = {}
    failed_jobs: list[dict[str, object]] = []
    durations: list[int] = []
    for job in jobs:
        status_counts[job.status.value] = status_counts.get(job.status.value, 0) + 1
        duration = _duration_ms(job.started_at, job.finished_at)
        if duration is not None:
            durations.append(duration)
        if job.error_code:
            errors[job.error_code] = errors.get(job.error_code, 0) + 1
        if job.status is JobStatus.FAILED:
            failed_jobs.append(
                {
                    "job_id": job.job_id,
                    "correlation_id": job.correlation_id,
                    "attempt_no": job.attempt_no,
                    "error_code": job.error_code,
                    "error_message": job.error_message,
                    "manual_review_required": job.job_id not in retried_job_ids,
                }
            )
    return {
        "total_jobs": len(jobs),
        "status_counts": status_counts,
        "error_counts": errors,
        "retry_count": sum(1 for job in jobs if job.retry_of_job_id is not None),
        "processing_time_ms": {
            "total": sum(durations),
            "max": max(durations, default=0),
            "samples": len(durations),
        },
        "failed_jobs": failed_jobs,
        "completed_job_ids": [job.job_id for job in jobs if job.status is JobStatus.SUCCEEDED],
    }
