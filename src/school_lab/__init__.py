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
from school_lab.errors import (
    AnalyzerExecutionError,
    DependencyUnavailableError,
    DomainError,
    ErrorCode,
    ErrorInfo,
    PermanentAnalyzerError,
    SchemaError,
    TransientAnalyzerError,
)
from school_lab.hashing import sha256_hex, submission_hash
from school_lab.jobs import (
    AnalysisJobExecutor,
    CancellationToken,
    ControlledAnalyzer,
    JobEnqueueResult,
    JobService,
    RetryPolicy,
    build_diagnostics,
)
from school_lab.models import (
    TERMINAL_JOB_STATUSES,
    AIDeclaration,
    AnalysisContext,
    AnalysisJob,
    AnalysisReport,
    Assignment,
    Evidence,
    Finding,
    JobStatus,
    Submission,
    TeacherDecision,
)
from school_lab.parser import parse_assignments, parse_submission
from school_lab.sqlite_state import SQLiteStateRepository

__all__ = [
    "TERMINAL_JOB_STATUSES",
    "AIDeclaration",
    "AcceptanceResult",
    "AcceptanceService",
    "AcceptanceStatus",
    "AnalysisContext",
    "AnalysisJob",
    "AnalysisJobExecutor",
    "AnalysisReport",
    "AnalysisService",
    "AnalyzerExecutionError",
    "AnalyzerRegistry",
    "Assignment",
    "CancellationToken",
    "ControlledAnalyzer",
    "DependencyUnavailableError",
    "DomainError",
    "ErrorCode",
    "ErrorInfo",
    "Evidence",
    "Finding",
    "ImportReport",
    "JobEnqueueResult",
    "JobService",
    "JobStatus",
    "LengthAnalyzer",
    "PermanentAnalyzerError",
    "RetryPolicy",
    "SQLiteStateRepository",
    "SchemaError",
    "Submission",
    "TeacherDecision",
    "TemplateAnalyzer",
    "TransientAnalyzerError",
    "build_default_registry",
    "build_diagnostics",
    "build_report",
    "parse_assignments",
    "parse_submission",
    "sha256_hex",
    "submission_hash",
    "validate_report",
]
