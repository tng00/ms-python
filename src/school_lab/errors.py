"""Domain errors carrying a stable code, affected field, and message."""

from dataclasses import dataclass
from enum import StrEnum


class ErrorCode(StrEnum):
    FORMAT = "format_error"
    SCHEMA = "schema_error"
    CONFLICT = "conflict"
    UNKNOWN_ASSIGNMENT = "unknown_assignment"
    UNKNOWN_ANALYZER = "unknown_analyzer"
    PROCESSING = "processing_error"
    QUEUE_FULL = "queue_full"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    JOB_NOT_FOUND = "job_not_found"
    SUBMISSION_NOT_FOUND = "submission_not_found"
    REPORT_NOT_AVAILABLE = "report_not_available"


@dataclass(frozen=True, slots=True)
class ErrorInfo:
    code: ErrorCode
    field: str
    message: str


class DomainError(Exception):
    def __init__(self, code: ErrorCode, field: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.field = field
        self.message = message

    def to_info(self) -> ErrorInfo:
        return ErrorInfo(code=self.code, field=self.field, message=self.message)


class SchemaError(DomainError):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(ErrorCode.SCHEMA, field, message)


class UnknownAssignmentError(DomainError):
    def __init__(self, assignment_id: str) -> None:
        super().__init__(
            ErrorCode.UNKNOWN_ASSIGNMENT,
            "assignment_id",
            f"Assignment {assignment_id!r} is not defined in assignments.json",
        )


class UnknownAnalyzerError(DomainError):
    def __init__(self, analyzer_id: str) -> None:
        super().__init__(
            ErrorCode.UNKNOWN_ANALYZER,
            "analyzer_id",
            f"Analyzer {analyzer_id!r} is not registered",
        )


class QueueFullError(DomainError):
    def __init__(self, queue_limit: int) -> None:
        super().__init__(
            ErrorCode.QUEUE_FULL,
            "queue_limit",
            f"Analysis job queue is full (limit={queue_limit})",
        )


class IdempotencyConflictError(DomainError):
    def __init__(self, idempotency_key: str, existing_job_id: str) -> None:
        super().__init__(
            ErrorCode.IDEMPOTENCY_CONFLICT,
            "idempotency_key",
            (
                f"Idempotency key {idempotency_key!r} is already bound to job "
                f"{existing_job_id!r} with a different request payload"
            ),
        )


class JobNotFoundError(DomainError):
    def __init__(self, job_id: str) -> None:
        super().__init__(
            ErrorCode.JOB_NOT_FOUND,
            "job_id",
            f"Analysis job {job_id!r} was not found",
        )


class SubmissionNotFoundError(DomainError):
    def __init__(self, submission_id: str) -> None:
        super().__init__(
            ErrorCode.SUBMISSION_NOT_FOUND,
            "submission_id",
            f"Submission {submission_id!r} was not found",
        )


class ReportNotAvailableError(DomainError):
    def __init__(self, job_id: str, status: str) -> None:
        super().__init__(
            ErrorCode.REPORT_NOT_AVAILABLE,
            "job_id",
            f"Report for job {job_id!r} is not available (status={status})",
        )


class AnalyzerExecutionError(RuntimeError):
    """Base class for analyzer failures whose retry semantics are explicit."""


class PermanentAnalyzerError(AnalyzerExecutionError):
    """Analyzer failure caused by invalid input or configuration; never retried."""


class TransientAnalyzerError(AnalyzerExecutionError):
    """Analyzer failure caused by temporary unavailability; retried with a limit."""


class DependencyUnavailableError(TransientAnalyzerError):
    """External dependency (for example a model service) is temporarily unavailable."""
