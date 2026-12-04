"""Immutable domain models shared by intake, storage, and analysis."""

from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal


@dataclass(frozen=True, slots=True)
class AIDeclaration:
    used: bool
    tool: str | None
    purpose: str | None
    verified_by_student: bool


@dataclass(frozen=True, slots=True)
class Submission:
    schema_version: int
    submission_id: str
    student_id: str
    assignment_id: str
    submitted_at: str
    text: str
    code: str
    template_id: str | None
    ai_declaration: AIDeclaration


@dataclass(frozen=True, slots=True)
class Assignment:
    assignment_id: str
    allowed_template: str
    requirements: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Evidence:
    submission_id: str
    field: Literal["text", "code"]
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class Finding:
    kind: Literal["similarity", "rubric_feedback", "processing_error"]
    score: float | None
    evidence: tuple[Evidence, ...]
    explanation: str


@dataclass(frozen=True, slots=True)
class AnalysisReport:
    report_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    findings: tuple[Finding, ...]
    created_at: str
    review_required: bool


TEACHER_OUTCOMES = frozenset({"no_issue", "needs_clarification", "policy_violation"})


@dataclass(frozen=True, slots=True)
class TeacherDecision:
    decision_id: str
    report_id: str
    teacher_id: str
    outcome: Literal["no_issue", "needs_clarification", "policy_violation"]
    rationale: str | None
    created_at: str

    def __post_init__(self) -> None:
        for field_name in ("decision_id", "report_id", "teacher_id", "created_at"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
        if self.outcome not in TEACHER_OUTCOMES:
            raise ValueError(f"Unknown teacher decision outcome {self.outcome!r}")
        if self.rationale is not None and not isinstance(self.rationale, str):
            raise ValueError("rationale must be a string or null")
        if self.outcome == "policy_violation" and (
            self.rationale is None or not self.rationale.strip()
        ):
            raise ValueError("rationale must be non-empty when outcome is policy_violation")
        try:
            parsed = datetime.fromisoformat(self.created_at)
        except ValueError as exc:
            raise ValueError("created_at must be an ISO 8601 timestamp") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("created_at must include a timezone offset")


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"


TERMINAL_JOB_STATUSES = frozenset(
    {
        JobStatus.SUCCEEDED,
        JobStatus.FAILED,
        JobStatus.CANCELLED,
        JobStatus.TIMED_OUT,
    }
)


@dataclass(frozen=True, slots=True)
class AnalysisJob:
    job_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    config_hash: str
    status: JobStatus
    attempt_no: int
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    max_attempts: int = 3
    correlation_id: str = ""
    error_type: Literal["permanent", "transient"] | None = None
    retry_of_job_id: str | None = None
    mode: Literal["baseline", "stub"] = "baseline"
    config_version: str = "1"

    def __post_init__(self) -> None:
        for field_name in (
            "job_id",
            "submission_id",
            "submission_hash",
            "analyzer_id",
            "config_hash",
            "created_at",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
        if isinstance(self.attempt_no, bool) or not isinstance(self.attempt_no, int):
            raise ValueError("attempt_no must be an integer")
        if self.attempt_no < 1:
            raise ValueError("attempt_no must be at least 1")
        if isinstance(self.max_attempts, bool) or not isinstance(self.max_attempts, int):
            raise ValueError("max_attempts must be an integer")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if not isinstance(self.correlation_id, str):
            raise ValueError("correlation_id must be a string")
        if self.error_type not in {None, "permanent", "transient"}:
            raise ValueError(f"Unknown error_type {self.error_type!r}")
        try:
            status = JobStatus(self.status)
        except ValueError as exc:
            raise ValueError(f"Unknown job status {self.status!r}") from exc
        object.__setattr__(self, "status", status)


@dataclass(frozen=True, slots=True)
class AnalysisContext:
    assignment: Assignment
    mode: Literal["baseline", "stub"] = "baseline"
    config_version: str = "1"

    def config_payload(self) -> dict[str, object]:
        return {
            "assignment": asdict(self.assignment),
            "mode": self.mode,
            "config_version": self.config_version,
        }
