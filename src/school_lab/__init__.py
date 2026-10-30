"""Online school submission intake and extensible analysis."""

from school_lab.acceptance import (
    AcceptanceResult,
    AcceptanceService,
    AcceptanceStatus,
    ImportReport,
)
from school_lab.errors import DomainError, ErrorCode, ErrorInfo, SchemaError
from school_lab.hashing import submission_hash
from school_lab.models import AIDeclaration, Assignment, Submission
from school_lab.parser import parse_assignments, parse_submission

__all__ = [
    "AIDeclaration",
    "AcceptanceResult",
    "AcceptanceService",
    "AcceptanceStatus",
    "Assignment",
    "DomainError",
    "ErrorCode",
    "ErrorInfo",
    "ImportReport",
    "SchemaError",
    "Submission",
    "parse_assignments",
    "parse_submission",
    "submission_hash",
]
