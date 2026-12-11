"""Job request service: idempotent enqueueing, state transitions, and history."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from school_lab.analysis import AnalyzerRegistry, utc_now
from school_lab.errors import (
    IdempotencyConflictError,
    JobNotFoundError,
    QueueFullError,
    ReportNotAvailableError,
    SubmissionNotFoundError,
    UnknownAnalyzerError,
    UnknownAssignmentError,
)
from school_lab.hashing import sha256_hex, submission_hash
from school_lab.models import (
    TERMINAL_JOB_STATUSES,
    AnalysisContext,
    AnalysisJob,
    AnalysisReport,
    JobStatus,
    TeacherDecision,
)
from school_lab.ports import AssignmentCatalog, StateRepository

Clock = Callable[[], str]


@dataclass(frozen=True, slots=True)
class JobEnqueueResult:
    job: AnalysisJob
    created: bool


class JobService:
    """Owns the durable job state machine; execution itself lives in the executor."""

    def __init__(
        self,
        repository: StateRepository,
        catalog: AssignmentCatalog,
        registry: AnalyzerRegistry,
        *,
        queue_limit: int = 64,
        max_attempts: int = 3,
        clock: Clock = utc_now,
    ) -> None:
        if isinstance(queue_limit, bool) or not isinstance(queue_limit, int) or queue_limit < 1:
            raise ValueError("queue_limit must be a positive integer")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer")
        self._repository = repository
        self._catalog = catalog
        self._registry = registry
        self._queue_limit = queue_limit
        self._max_attempts = max_attempts
        self._clock = clock

    @property
    def repository(self) -> StateRepository:
        return self._repository

    @property
    def catalog(self) -> AssignmentCatalog:
        return self._catalog

    @property
    def queue_limit(self) -> int:
        return self._queue_limit

    @property
    def max_attempts(self) -> int:
        return self._max_attempts

    def enqueue_analysis(
        self,
        submission_id: str,
        analyzer_id: str,
        idempotency_key: str,
        *,
        mode: str = "baseline",
        config_version: str = "1",
        correlation_id: str | None = None,
    ) -> JobEnqueueResult:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("idempotency_key must be a non-empty string")
        if mode not in {"baseline", "stub"}:
            raise ValueError("mode must be 'baseline' or 'stub'")
        if not isinstance(config_version, str) or not config_version.strip():
            raise ValueError("config_version must be a non-empty string")
        if analyzer_id not in self._registry.ids():
            raise UnknownAnalyzerError(analyzer_id)
        submission = self._repository.get(submission_id)
        if submission is None:
            raise SubmissionNotFoundError(submission_id)
        assignment = self._catalog.get(submission.assignment_id)
        if assignment is None:
            raise UnknownAssignmentError(submission.assignment_id)
        context = AnalysisContext(
            assignment=assignment,
            mode=mode,  # type: ignore[arg-type]
            config_version=config_version,
        )
        job_submission_hash = submission_hash(submission)
        job_config_hash = sha256_hex(context.config_payload())
        request_hash = sha256_hex(
            {
                "submission_id": submission_id,
                "submission_hash": job_submission_hash,
                "analyzer_id": analyzer_id,
                "config_hash": job_config_hash,
            }
        )
        with self._repository.transaction():
            existing = self._repository.get_job_by_idempotency_key(idempotency_key)
            if existing is not None:
                if not self._same_request(
                    existing,
                    submission_id=submission_id,
                    submission_hash=job_submission_hash,
                    analyzer_id=analyzer_id,
                    config_hash=job_config_hash,
                ):
                    raise IdempotencyConflictError(idempotency_key, existing.job_id)
                return JobEnqueueResult(job=existing, created=False)
            if self._repository.count_jobs(JobStatus.QUEUED) >= self._queue_limit:
                raise QueueFullError(self._queue_limit)
            attempt_no = self._repository.next_attempt_no(
                submission_id,
                analyzer_id,
                job_config_hash,
            )
            job = AnalysisJob(
                job_id=str(uuid.uuid4()),
                submission_id=submission_id,
                submission_hash=job_submission_hash,
                analyzer_id=analyzer_id,
                config_hash=job_config_hash,
                status=JobStatus.QUEUED,
                attempt_no=attempt_no,
                created_at=self._clock(),
                max_attempts=self._max_attempts,
                correlation_id=correlation_id or str(uuid.uuid4()),
                mode=mode,  # type: ignore[arg-type]
                config_version=config_version,
            )
            self._repository.add_job(
                job,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
        return JobEnqueueResult(job=job, created=True)

    @staticmethod
    def _same_request(
        job: AnalysisJob,
        *,
        submission_id: str,
        submission_hash: str,
        analyzer_id: str,
        config_hash: str,
    ) -> bool:
        return (
            job.submission_id == submission_id
            and job.submission_hash == submission_hash
            and job.analyzer_id == analyzer_id
            and job.config_hash == config_hash
        )

    def get_job(self, job_id: str) -> AnalysisJob:
        job = self._repository.get_job(job_id)
        if job is None:
            raise JobNotFoundError(job_id)
        return job

    def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        submission_id: str | None = None,
    ) -> tuple[AnalysisJob, ...]:
        return self._repository.list_jobs(status=status, submission_id=submission_id)

    def get_report(self, job_id: str) -> AnalysisReport:
        job = self.get_job(job_id)
        report = self._repository.get_report(job_id)
        if report is None:
            raise ReportNotAvailableError(job_id, job.status.value)
        return report

    def cancel_job(self, job_id: str) -> AnalysisJob:
        with self._repository.transaction():
            job = self.get_job(job_id)
            if job.status in TERMINAL_JOB_STATUSES:
                return job
            message = (
                "Cancelled before execution"
                if job.status is JobStatus.QUEUED
                else "Cancelled during execution"
            )
            cancelled = replace(
                job,
                status=JobStatus.CANCELLED,
                finished_at=self._clock(),
                error_code="cancelled",
                error_message=message,
                error_type=None,
            )
            self._repository.update_job(cancelled)
            return cancelled

    def recover_incomplete_jobs(
        self,
        *,
        retry_transient: bool = False,
    ) -> tuple[AnalysisJob, ...]:
        """Reconcile or fail jobs left in ``running`` by an interrupted process."""
        recovered: list[AnalysisJob] = []
        with self._repository.transaction():
            for job in self._repository.list_jobs():
                if job.status is not JobStatus.RUNNING:
                    continue
                report = self._repository.get_report(job.job_id)
                if report is not None:
                    succeeded = replace(
                        job,
                        status=JobStatus.SUCCEEDED,
                        finished_at=self._clock(),
                        error_code=None,
                        error_message=None,
                        error_type=None,
                    )
                    self._repository.update_job(succeeded)
                    recovered.append(succeeded)
                    continue
                failed = replace(
                    job,
                    status=JobStatus.FAILED,
                    finished_at=self._clock(),
                    error_code="interrupted",
                    error_message="Job did not finish before the process restarted",
                    error_type="transient",
                )
                self._repository.update_job(failed)
                recovered.append(failed)
                if retry_transient:
                    self.create_retry_job(failed.job_id)
        return tuple(recovered)

    def retry_chain_length(self, job: AnalysisJob) -> int:
        length = 1
        current = job
        seen = {job.job_id}
        while current.retry_of_job_id is not None:
            previous = self._repository.get_job(current.retry_of_job_id)
            if previous is None or previous.job_id in seen:
                break
            seen.add(previous.job_id)
            length += 1
            current = previous
        return length

    def create_retry_job(self, failed_job_id: str) -> AnalysisJob | None:
        """Create the next queued attempt for a failed transient job."""
        with self._repository.transaction():
            job = self.get_job(failed_job_id)
            if job.status is not JobStatus.FAILED or job.error_type != "transient":
                return None
            idempotency_key = f"retry:{job.job_id}"
            existing = self._repository.get_job_by_idempotency_key(idempotency_key)
            if existing is not None:
                return existing
            if self.retry_chain_length(job) >= job.max_attempts:
                return None
            if self._repository.count_jobs(JobStatus.QUEUED) >= self._queue_limit:
                return None
            attempt_no = self._repository.next_attempt_no(
                job.submission_id,
                job.analyzer_id,
                job.config_hash,
            )
            retry = AnalysisJob(
                job_id=str(uuid.uuid4()),
                submission_id=job.submission_id,
                submission_hash=job.submission_hash,
                analyzer_id=job.analyzer_id,
                config_hash=job.config_hash,
                status=JobStatus.QUEUED,
                attempt_no=attempt_no,
                created_at=self._clock(),
                max_attempts=job.max_attempts,
                correlation_id=job.correlation_id or str(uuid.uuid4()),
                retry_of_job_id=job.job_id,
                mode=job.mode,
                config_version=job.config_version,
            )
            request_hash = sha256_hex({"retry_of_job_id": job.job_id})
            self._repository.add_job(
                retry,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
            return retry

    def mark_running(self, job_id: str) -> AnalysisJob | None:
        with self._repository.transaction():
            job = self.get_job(job_id)
            if job.status is not JobStatus.QUEUED:
                return None
            running = replace(
                job,
                status=JobStatus.RUNNING,
                started_at=self._clock(),
                finished_at=None,
                error_code=None,
                error_message=None,
                error_type=None,
            )
            self._repository.update_job(running)
            return running

    def complete_job(self, job_id: str, report: AnalysisReport) -> AnalysisJob | None:
        with self._repository.transaction():
            job = self.get_job(job_id)
            if job.status is JobStatus.SUCCEEDED:
                existing = self._repository.get_report(job_id)
                if existing is not None and existing.report_id == report.report_id:
                    return job
                return None
            if job.status is not JobStatus.RUNNING:
                return None
            succeeded = replace(
                job,
                status=JobStatus.SUCCEEDED,
                finished_at=self._clock(),
                error_code=None,
                error_message=None,
                error_type=None,
            )
            self._repository.update_job(succeeded)
            self._repository.save_report(job_id, report)
            return succeeded

    def fail_job(
        self,
        job_id: str,
        error_code: str,
        error_message: str,
        *,
        error_type: Literal["permanent", "transient"] | None = None,
    ) -> AnalysisJob | None:
        with self._repository.transaction():
            job = self.get_job(job_id)
            if job.status is not JobStatus.RUNNING:
                return None
            failed = replace(
                job,
                status=JobStatus.FAILED,
                finished_at=self._clock(),
                error_code=error_code,
                error_message=error_message,
                error_type=error_type,
            )
            self._repository.update_job(failed)
            return failed

    def timeout_job(self, job_id: str, timeout_seconds: float) -> AnalysisJob | None:
        with self._repository.transaction():
            job = self.get_job(job_id)
            if job.status is not JobStatus.RUNNING:
                return None
            timed_out = replace(
                job,
                status=JobStatus.TIMED_OUT,
                finished_at=self._clock(),
                error_code="timeout",
                error_message=f"Job exceeded timeout of {timeout_seconds:g} seconds",
                error_type="transient",
            )
            self._repository.update_job(timed_out)
            return timed_out

    def create_teacher_decision(
        self,
        decision_id: str,
        report_id: str,
        teacher_id: str,
        outcome: str,
        rationale: str | None = None,
        *,
        created_at: str | None = None,
    ) -> TeacherDecision:
        if self._repository.find_report(report_id) is None:
            raise ValueError(f"Report {report_id!r} does not exist")
        decision = TeacherDecision(
            decision_id=decision_id,
            report_id=report_id,
            teacher_id=teacher_id,
            outcome=outcome,  # type: ignore[arg-type]
            rationale=rationale,
            created_at=created_at or self._clock(),
        )
        self._repository.save_teacher_decision(decision)
        return decision

    def get_teacher_decision(self, decision_id: str) -> TeacherDecision | None:
        return self._repository.get_teacher_decision(decision_id)

    def list_teacher_decisions_by_report(self, report_id: str) -> tuple[TeacherDecision, ...]:
        return self._repository.list_teacher_decisions_by_report(report_id)
