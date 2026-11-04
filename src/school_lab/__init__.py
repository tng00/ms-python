"""Online school submission intake and extensible analysis."""

from school_lab.acceptance import (
    AcceptanceResult,
    AcceptanceService,
    AcceptanceStatus,
    ImportReport,
)
from school_lab.analysis import (
    AnalysisService,
    AnalyzerRegistry,
    build_report,
    validate_report,
)
from school_lab.analyzers import LengthAnalyzer, TemplateAnalyzer, build_default_registry
from school_lab.errors import DomainError, ErrorCode, ErrorInfo, SchemaError
from school_lab.hashing import sha256_hex, submission_hash
from school_lab.models import (
    AIDeclaration,
    AnalysisContext,
    AnalysisReport,
    Assignment,
    Evidence,
    Finding,
    Submission,
)
from school_lab.parser import parse_assignments, parse_submission

__all__ = [
    "AIDeclaration",
    "AcceptanceResult",
    "AcceptanceService",
    "AcceptanceStatus",
    "AnalysisContext",
    "AnalysisReport",
    "AnalysisService",
    "AnalyzerRegistry",
    "Assignment",
    "DomainError",
    "ErrorCode",
    "ErrorInfo",
    "Evidence",
    "Finding",
    "ImportReport",
    "LengthAnalyzer",
    "SchemaError",
    "Submission",
    "TemplateAnalyzer",
    "build_default_registry",
    "build_report",
    "parse_assignments",
    "parse_submission",
    "sha256_hex",
    "submission_hash",
    "validate_report",
]
