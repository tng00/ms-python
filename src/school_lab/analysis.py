"""Analyzer registry, report validation, and the central analysis service."""

import math
import uuid
from asyncio import CancelledError as AsyncCancelledError
from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError as FutureCancelledError
from datetime import UTC, datetime

from school_lab.errors import (
    AnalyzerExecutionError,
    TransientAnalyzerError,
    UnknownAnalyzerError,
)
from school_lab.hashing import sha256_hex, submission_hash
from school_lab.models import (
    AnalysisContext,
    AnalysisReport,
    Evidence,
    Finding,
    Submission,
)
from school_lab.ports import Analyzer

AnalyzerFactory = Callable[[], Analyzer]


class ReportValidationError(Exception):
    """Raised when an analyzer returns a report that breaks the contract."""


def new_report_id() -> str:
    return str(uuid.uuid4())


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def build_report(
    *,
    submission: Submission,
    context: AnalysisContext,
    analyzer_id: str,
    analyzer_version: str,
    findings: tuple[Finding, ...],
    review_required: bool = False,
) -> AnalysisReport:
    return AnalysisReport(
        report_id=new_report_id(),
        submission_id=submission.submission_id,
        submission_hash=submission_hash(submission),
        analyzer_id=analyzer_id,
        analyzer_version=analyzer_version,
        config_hash=sha256_hex(context.config_payload()),
        findings=findings,
        created_at=utc_now(),
        review_required=review_required,
    )


def _line_count(value: str) -> int:
    return len(value.splitlines())


def _validate_evidence(
    evidence: Evidence, submission: Submission, line_counts: Mapping[str, int]
) -> None:
    if evidence.submission_id != submission.submission_id:
        raise ReportValidationError("Evidence submission_id does not match the submission")
    if evidence.field not in line_counts:
        raise ReportValidationError(f"Unknown evidence field {evidence.field!r}")
    max_line = line_counts[evidence.field]
    if (
        evidence.start_line < 1
        or evidence.end_line < evidence.start_line
        or evidence.end_line > max_line
    ):
        raise ReportValidationError(
            f"Evidence lines {evidence.start_line}-{evidence.end_line} are outside "
            f"1..{max_line} for field {evidence.field!r}"
        )


def validate_report(report: AnalysisReport, submission: Submission) -> None:
    if not report.report_id.strip():
        raise ReportValidationError("Report identifier must be non-empty")
    if not report.analyzer_id.strip() or not report.analyzer_version.strip():
        raise ReportValidationError("Analyzer identity must be non-empty")
    if not report.created_at.strip():
        raise ReportValidationError("Report created_at must be non-empty")
    try:
        created_at = datetime.fromisoformat(report.created_at)
    except (TypeError, ValueError) as exc:
        raise ReportValidationError("Report created_at must be ISO 8601") from exc
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        raise ReportValidationError("Report created_at must include a timezone offset")
    if not isinstance(report.review_required, bool):
        raise ReportValidationError("Report review_required must be a boolean")
    if report.submission_id != submission.submission_id:
        raise ReportValidationError("Report submission_id does not match the submission")
    if report.submission_hash != submission_hash(submission):
        raise ReportValidationError("Report submission_hash does not match the submission")
    if not report.findings:
        raise ReportValidationError("Report must contain at least one finding")
    line_counts = {
        "text": _line_count(submission.text),
        "code": _line_count(submission.code),
    }
    for finding in report.findings:
        if finding.kind not in {"similarity", "rubric_feedback", "processing_error"}:
            raise ReportValidationError(f"Unknown finding kind {finding.kind!r}")
        if not finding.explanation.strip():
            raise ReportValidationError("Finding explanation must be non-empty")
        if finding.kind == "similarity":
            if (
                finding.score is None
                or not math.isfinite(finding.score)
                or not 0.0 <= finding.score <= 1.0
            ):
                raise ReportValidationError("Similarity score must be a finite number in [0, 1]")
        elif finding.kind == "processing_error" and finding.score is not None:
            raise ReportValidationError("Processing error finding must have score=None")
        for evidence in finding.evidence:
            _validate_evidence(evidence, submission, line_counts)


class AnalyzerRegistry:
    def __init__(self, factories: Mapping[str, AnalyzerFactory] | None = None) -> None:
        self._factories: dict[str, AnalyzerFactory] = dict(factories or {})

    def register(self, analyzer_id: str, factory: AnalyzerFactory) -> None:
        if not analyzer_id.strip():
            raise ValueError("analyzer_id must be non-empty")
        if analyzer_id in self._factories:
            raise ValueError(f"Analyzer {analyzer_id!r} is already registered")
        self._factories[analyzer_id] = factory

    def create(self, analyzer_id: str) -> Analyzer:
        try:
            factory = self._factories[analyzer_id]
        except KeyError as exc:
            raise UnknownAnalyzerError(analyzer_id) from exc
        return factory()

    def ids(self) -> tuple[str, ...]:
        return tuple(self._factories)

    def unregister(self, analyzer_id: str) -> None:
        if analyzer_id not in self._factories:
            raise UnknownAnalyzerError(analyzer_id)
        del self._factories[analyzer_id]


class AnalysisService:
    """Selects analyzers from the registry and validates every returned report."""

    def __init__(self, registry: AnalyzerRegistry) -> None:
        self._registry = registry

    def analyze(
        self,
        submission: Submission,
        context: AnalysisContext,
        analyzer_id: str,
    ) -> AnalysisReport:
        analyzer = self._registry.create(analyzer_id)
        try:
            report = analyzer.analyze(submission, context)
            validate_report(report, submission)
            self._validate_identity(report, analyzer, context)
        except (
            AsyncCancelledError,
            FutureCancelledError,
            AnalyzerExecutionError,
        ):
            raise
        except TimeoutError as exc:
            raise TransientAnalyzerError(f"{type(exc).__name__}: {exc}") from exc
        except Exception as exc:
            return self._failure_report(submission, context, analyzer, analyzer_id, exc)
        return report

    def analyze_all(
        self,
        submission: Submission,
        context: AnalysisContext,
    ) -> tuple[AnalysisReport, ...]:
        return tuple(
            self.analyze(submission, context, analyzer_id) for analyzer_id in self._registry.ids()
        )

    def _validate_identity(
        self,
        report: AnalysisReport,
        analyzer: Analyzer,
        context: AnalysisContext,
    ) -> None:
        if report.analyzer_id != analyzer.analyzer_id:
            raise ReportValidationError("Report analyzer_id does not match the analyzer")
        if report.analyzer_version != analyzer.analyzer_version:
            raise ReportValidationError("Report analyzer_version does not match the analyzer")
        expected_config_hash = sha256_hex(context.config_payload())
        if report.config_hash != expected_config_hash:
            raise ReportValidationError("Report config_hash does not match the context")

    def _failure_report(
        self,
        submission: Submission,
        context: AnalysisContext,
        analyzer: Analyzer,
        requested_id: str,
        exc: Exception,
    ) -> AnalysisReport:
        analyzer_id = getattr(analyzer, "analyzer_id", requested_id)
        analyzer_version = getattr(analyzer, "analyzer_version", "unknown")
        finding = Finding(
            kind="processing_error",
            score=None,
            evidence=(),
            explanation=f"Analyzer failed: {type(exc).__name__}: {exc}",
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=analyzer_id,
            analyzer_version=analyzer_version,
            findings=(finding,),
            review_required=True,
        )
