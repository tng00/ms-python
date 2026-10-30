"""Submission intake: validation, duplicate detection, and conflict handling."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from school_lab.errors import ErrorCode, ErrorInfo, SchemaError, UnknownAssignmentError
from school_lab.hashing import submission_hash
from school_lab.models import Submission
from school_lab.parser import parse_submission
from school_lab.ports import AssignmentCatalog, SourceRecord, SubmissionRepository


class AcceptanceStatus(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class AcceptanceResult:
    status: AcceptanceStatus
    submission: Submission
    error: ErrorInfo | None = None


@dataclass(frozen=True, slots=True)
class AcceptedEntry:
    line: int
    submission_id: str


@dataclass(frozen=True, slots=True)
class DuplicateEntry:
    line: int
    submission_id: str


@dataclass(frozen=True, slots=True)
class ImportErrorEntry:
    line: int
    code: ErrorCode
    field: str
    message: str


@dataclass(frozen=True, slots=True)
class ImportReport:
    accepted: tuple[AcceptedEntry, ...]
    duplicate: tuple[DuplicateEntry, ...]
    errors: tuple[ImportErrorEntry, ...]


class AcceptanceService:
    def __init__(self, repository: SubmissionRepository, assignments: AssignmentCatalog) -> None:
        self._repository = repository
        self._assignments = assignments

    def accept(self, submission: Submission) -> AcceptanceResult:
        self._ensure_assignment(submission)
        existing = self._repository.get(submission.submission_id)
        if existing is None:
            self._repository.add(submission)
            return AcceptanceResult(AcceptanceStatus.ACCEPTED, submission)
        if submission_hash(existing) == submission_hash(submission):
            return AcceptanceResult(AcceptanceStatus.DUPLICATE, existing)
        error = ErrorInfo(
            code=ErrorCode.CONFLICT,
            field="submission_id",
            message=(
                f"Submission {submission.submission_id!r} was already accepted "
                "with different content"
            ),
        )
        return AcceptanceResult(AcceptanceStatus.CONFLICT, existing, error)

    def import_source(self, source: Iterable[SourceRecord]) -> ImportReport:
        accepted: list[AcceptedEntry] = []
        duplicate: list[DuplicateEntry] = []
        errors: list[ImportErrorEntry] = []
        for record in source:
            if record.format_error is not None:
                errors.append(
                    ImportErrorEntry(
                        line=record.line,
                        code=ErrorCode.FORMAT,
                        field="$",
                        message=record.format_error,
                    )
                )
                continue
            try:
                submission = parse_submission(record.payload)
            except SchemaError as exc:
                errors.append(
                    ImportErrorEntry(
                        line=record.line,
                        code=exc.code,
                        field=exc.field,
                        message=exc.message,
                    )
                )
                continue
            try:
                result = self.accept(submission)
            except UnknownAssignmentError as exc:
                errors.append(
                    ImportErrorEntry(
                        line=record.line,
                        code=exc.code,
                        field=exc.field,
                        message=exc.message,
                    )
                )
                continue
            if result.status is AcceptanceStatus.ACCEPTED:
                accepted.append(AcceptedEntry(record.line, submission.submission_id))
            elif result.status is AcceptanceStatus.DUPLICATE:
                duplicate.append(DuplicateEntry(record.line, submission.submission_id))
            else:
                error = result.error
                assert error is not None
                errors.append(
                    ImportErrorEntry(
                        line=record.line,
                        code=error.code,
                        field=error.field,
                        message=error.message,
                    )
                )
        return ImportReport(
            accepted=tuple(accepted),
            duplicate=tuple(duplicate),
            errors=tuple(errors),
        )

    def _ensure_assignment(self, submission: Submission) -> None:
        if self._assignments.get(submission.assignment_id) is None:
            raise UnknownAssignmentError(submission.assignment_id)
