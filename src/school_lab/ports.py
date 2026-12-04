"""Application ports expressed as structural protocols."""

from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from types import TracebackType
from typing import Protocol, Self

from school_lab.models import (
    AnalysisContext,
    AnalysisJob,
    AnalysisReport,
    Assignment,
    JobStatus,
    Submission,
    TeacherDecision,
)


class SubmissionRepository(Protocol):
    def get(self, submission_id: str) -> Submission | None: ...

    def add(self, submission: Submission) -> None: ...


class StateRepository(SubmissionRepository, Protocol):
    def transaction(self) -> AbstractContextManager[None]: ...

    def get_job(self, job_id: str) -> AnalysisJob | None: ...

    def get_job_by_idempotency_key(self, idempotency_key: str) -> AnalysisJob | None: ...

    def add_job(
        self,
        job: AnalysisJob,
        *,
        idempotency_key: str,
        request_hash: str,
    ) -> None: ...

    def update_job(self, job: AnalysisJob) -> None: ...

    def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        submission_id: str | None = None,
    ) -> tuple[AnalysisJob, ...]: ...

    def count_jobs(self, status: JobStatus) -> int: ...

    def next_attempt_no(
        self,
        submission_id: str,
        analyzer_id: str,
        config_hash: str,
    ) -> int: ...

    def save_report(self, job_id: str, report: AnalysisReport) -> None: ...

    def get_report(self, job_id: str) -> AnalysisReport | None: ...

    def find_report(self, report_id: str) -> AnalysisReport | None: ...

    def save_teacher_decision(self, decision: TeacherDecision) -> None: ...

    def get_teacher_decision(self, decision_id: str) -> TeacherDecision | None: ...

    def list_teacher_decisions_by_report(self, report_id: str) -> tuple[TeacherDecision, ...]: ...

    def close(self) -> None: ...


class AssignmentCatalog(Protocol):
    def get(self, assignment_id: str) -> Assignment | None: ...


@dataclass(frozen=True, slots=True)
class SourceRecord:
    line: int
    payload: object | None = None
    format_error: str | None = None


class SubmissionSource(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    def __iter__(self) -> Iterator[SourceRecord]: ...


class Analyzer(Protocol):
    analyzer_id: str
    analyzer_version: str

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport: ...
