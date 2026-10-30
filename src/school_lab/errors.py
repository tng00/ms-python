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
