"""In-memory repositories and loading of the assignment catalog."""

import json
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from school_lab.models import (
    AnalysisJob,
    AnalysisReport,
    Assignment,
    JobStatus,
    Submission,
    TeacherDecision,
)
from school_lab.parser import parse_assignments


class InMemorySubmissionRepository:
    """Thread-safe in-memory storage for submissions, jobs, reports, and transactions."""

    def __init__(self) -> None:
        self._items: dict[str, Submission] = {}
        self._jobs: dict[str, AnalysisJob] = {}
        self._reports: dict[str, AnalysisReport] = {}
        self._idempotency: dict[str, tuple[str, str]] = {}
        self._decisions: dict[str, TeacherDecision] = {}
        self._lock = threading.RLock()

    def get(self, submission_id: str) -> Submission | None:
        with self._lock:
            return self._items.get(submission_id)

    def add(self, submission: Submission) -> None:
        with self._lock:
            if submission.submission_id in self._items:
                raise ValueError(f"Submission {submission.submission_id!r} already exists")
            self._items[submission.submission_id] = submission

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            snapshot = (
                dict(self._items),
                dict(self._jobs),
                dict(self._reports),
                dict(self._idempotency),
                dict(self._decisions),
            )
            try:
                yield
            except BaseException:
                (
                    self._items,
                    self._jobs,
                    self._reports,
                    self._idempotency,
                    self._decisions,
                ) = snapshot
                raise

    def get_job(self, job_id: str) -> AnalysisJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def get_job_by_idempotency_key(self, idempotency_key: str) -> AnalysisJob | None:
        with self._lock:
            entry = self._idempotency.get(idempotency_key)
            if entry is None:
                return None
            return self._jobs.get(entry[0])

    def add_job(
        self,
        job: AnalysisJob,
        *,
        idempotency_key: str,
        request_hash: str,
    ) -> None:
        with self._lock:
            if not idempotency_key.strip():
                raise ValueError("idempotency_key must be non-empty")
            if not request_hash.strip():
                raise ValueError("request_hash must be non-empty")
            if job.submission_id not in self._items:
                raise ValueError(f"Submission {job.submission_id!r} does not exist")
            if job.job_id in self._jobs:
                raise ValueError(f"Analysis job {job.job_id!r} already exists")
            if idempotency_key in self._idempotency:
                raise ValueError(f"Idempotency key {idempotency_key!r} already exists")
            for existing in self._jobs.values():
                if (
                    existing.submission_id == job.submission_id
                    and existing.analyzer_id == job.analyzer_id
                    and existing.config_hash == job.config_hash
                    and existing.attempt_no == job.attempt_no
                ):
                    raise ValueError(
                        f"Attempt {job.attempt_no} already exists for submission "
                        f"{job.submission_id!r} and analyzer {job.analyzer_id!r}"
                    )
            self._jobs[job.job_id] = job
            self._idempotency[idempotency_key] = (job.job_id, request_hash)

    def update_job(self, job: AnalysisJob) -> None:
        with self._lock:
            existing = self._jobs.get(job.job_id)
            if existing is None:
                raise ValueError(f"Analysis job {job.job_id!r} does not exist")
            immutable_existing = (
                existing.submission_id,
                existing.submission_hash,
                existing.analyzer_id,
                existing.config_hash,
                existing.attempt_no,
                existing.created_at,
                existing.max_attempts,
                existing.correlation_id,
                existing.retry_of_job_id,
                existing.mode,
                existing.config_version,
            )
            immutable_new = (
                job.submission_id,
                job.submission_hash,
                job.analyzer_id,
                job.config_hash,
                job.attempt_no,
                job.created_at,
                job.max_attempts,
                job.correlation_id,
                job.retry_of_job_id,
                job.mode,
                job.config_version,
            )
            if immutable_existing != immutable_new:
                raise ValueError("Cannot change immutable analysis job fields")
            self._jobs[job.job_id] = job

    def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        submission_id: str | None = None,
    ) -> tuple[AnalysisJob, ...]:
        with self._lock:
            jobs = [
                job
                for job in self._jobs.values()
                if (status is None or job.status == status)
                and (submission_id is None or job.submission_id == submission_id)
            ]
        jobs.sort(key=lambda job: (job.created_at, job.job_id))
        return tuple(jobs)

    def count_jobs(self, status: JobStatus) -> int:
        with self._lock:
            return sum(1 for job in self._jobs.values() if job.status == status)

    def next_attempt_no(
        self,
        submission_id: str,
        analyzer_id: str,
        config_hash: str,
    ) -> int:
        with self._lock:
            attempts = [
                job.attempt_no
                for job in self._jobs.values()
                if job.submission_id == submission_id
                and job.analyzer_id == analyzer_id
                and job.config_hash == config_hash
            ]
        return max(attempts, default=0) + 1

    def save_report(self, job_id: str, report: AnalysisReport) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise ValueError(f"Analysis job {job_id!r} does not exist")
            if job_id in self._reports:
                raise ValueError(f"Report for job {job_id!r} already exists")
            if any(item.report_id == report.report_id for item in self._reports.values()):
                raise ValueError(f"Report {report.report_id!r} already exists")
            self._validate_report_matches_job(job, report)
            self._reports[job_id] = report

    def get_report(self, job_id: str) -> AnalysisReport | None:
        with self._lock:
            return self._reports.get(job_id)

    def find_report(self, report_id: str) -> AnalysisReport | None:
        with self._lock:
            for report in self._reports.values():
                if report.report_id == report_id:
                    return report
        return None

    def save_teacher_decision(self, decision: TeacherDecision) -> None:
        with self._lock:
            if decision.decision_id in self._decisions:
                raise ValueError(f"Teacher decision {decision.decision_id!r} already exists")
            if self.find_report(decision.report_id) is None:
                raise ValueError(f"Report {decision.report_id!r} does not exist")
            self._decisions[decision.decision_id] = decision

    def get_teacher_decision(self, decision_id: str) -> TeacherDecision | None:
        with self._lock:
            return self._decisions.get(decision_id)

    def list_teacher_decisions_by_report(self, report_id: str) -> tuple[TeacherDecision, ...]:
        with self._lock:
            decisions = [
                decision for decision in self._decisions.values() if decision.report_id == report_id
            ]
        decisions.sort(key=lambda decision: (decision.created_at, decision.decision_id))
        return tuple(decisions)

    @staticmethod
    def _validate_report_matches_job(job: AnalysisJob, report: AnalysisReport) -> None:
        if (
            report.submission_id != job.submission_id
            or report.submission_hash != job.submission_hash
            or report.analyzer_id != job.analyzer_id
            or report.config_hash != job.config_hash
        ):
            raise ValueError("Report does not match its analysis job")

    def close(self) -> None:
        """In-memory storage has no external resources to close."""


class InMemoryAssignmentCatalog:
    def __init__(self, assignments: Iterable[Assignment] = ()) -> None:
        self._items = {assignment.assignment_id: assignment for assignment in assignments}

    def get(self, assignment_id: str) -> Assignment | None:
        return self._items.get(assignment_id)

    def values(self) -> tuple[Assignment, ...]:
        return tuple(self._items.values())


def load_assignments(path: Path) -> InMemoryAssignmentCatalog:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return InMemoryAssignmentCatalog(parse_assignments(raw))
