from dataclasses import replace

import pytest

from school_lab.analysis import (
    AnalysisService,
    AnalyzerRegistry,
    build_report,
    validate_report,
)
from school_lab.analyzers import build_default_registry
from school_lab.errors import ErrorCode, UnknownAnalyzerError
from school_lab.hashing import sha256_hex
from school_lab.models import (
    AnalysisContext,
    AnalysisReport,
    Evidence,
    Finding,
    Submission,
)


class FailingAnalyzer:
    analyzer_id: str = "failing"
    analyzer_version: str = "0.1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        raise RuntimeError("boom")


class InvalidEvidenceAnalyzer:
    analyzer_id: str = "bad-evidence"
    analyzer_version: str = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=(
                Evidence(
                    submission_id=submission.submission_id,
                    field="code",
                    start_line=99,
                    end_line=99,
                ),
            ),
            explanation="Evidence is outside the source.",
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            findings=(finding,),
        )


class InvalidScoreAnalyzer:
    analyzer_id: str = "bad-score"
    analyzer_version: str = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        finding = Finding(
            kind="similarity",
            score=1.5,
            evidence=(),
            explanation="Score is out of range.",
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            findings=(finding,),
        )


class WrongIdentityAnalyzer:
    analyzer_id: str = "wrong-identity"
    analyzer_version: str = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=(),
            explanation="Identity mismatch.",
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id="another-analyzer",
            analyzer_version="9.9.9",
            findings=(finding,),
        )


class WrongVersionAnalyzer:
    analyzer_id: str = "wrong-version"
    analyzer_version: str = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=(),
            explanation="Version mismatch.",
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version="9.9.9",
            findings=(finding,),
        )


class WrongConfigAnalyzer:
    analyzer_id: str = "wrong-config"
    analyzer_version: str = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=(),
            explanation="Config hash mismatch.",
        )
        report = build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            findings=(finding,),
        )
        return replace(report, config_hash="0" * 64)


class EchoContextAnalyzer:
    analyzer_id: str = "echo-context"
    analyzer_version: str = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=(),
            explanation=f"mode={context.mode}; config_version={context.config_version}",
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            findings=(finding,),
        )


def test_failing_analyzer_returns_processing_error(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    registry = AnalyzerRegistry()
    registry.register(FailingAnalyzer.analyzer_id, FailingAnalyzer)
    service = AnalysisService(registry)

    report = service.analyze(submission, context, FailingAnalyzer.analyzer_id)

    assert report.analyzer_id == FailingAnalyzer.analyzer_id
    assert report.analyzer_version == FailingAnalyzer.analyzer_version
    assert report.submission_id == submission.submission_id
    assert report.config_hash == sha256_hex(context.config_payload())
    assert report.review_required is True
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.kind == "processing_error"
    assert finding.score is None
    assert finding.evidence == ()
    assert "RuntimeError" in finding.explanation
    assert "boom" in finding.explanation
    validate_report(report, submission)


@pytest.mark.parametrize(
    "analyzer_cls",
    [
        InvalidEvidenceAnalyzer,
        InvalidScoreAnalyzer,
        WrongIdentityAnalyzer,
        WrongVersionAnalyzer,
        WrongConfigAnalyzer,
    ],
)
def test_invalid_analyzer_report_becomes_processing_error(
    analyzer_cls: type[
        InvalidEvidenceAnalyzer
        | InvalidScoreAnalyzer
        | WrongIdentityAnalyzer
        | WrongVersionAnalyzer
        | WrongConfigAnalyzer
    ],
    submission: Submission,
    context: AnalysisContext,
) -> None:
    registry = AnalyzerRegistry()
    registry.register(analyzer_cls.analyzer_id, analyzer_cls)
    service = AnalysisService(registry)

    report = service.analyze(submission, context, analyzer_cls.analyzer_id)

    assert report.analyzer_id == analyzer_cls.analyzer_id
    assert report.analyzer_version == analyzer_cls.analyzer_version
    assert report.config_hash == sha256_hex(context.config_payload())
    assert report.review_required is True
    assert [finding.kind for finding in report.findings] == ["processing_error"]
    validate_report(report, submission)


def test_failing_analyzer_does_not_stop_other_analyzers(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    registry = build_default_registry()
    registry.register(FailingAnalyzer.analyzer_id, FailingAnalyzer)
    service = AnalysisService(registry)

    reports = service.analyze_all(submission, context)

    assert [report.analyzer_id for report in reports] == ["length", "template", "failing"]
    assert [report.review_required for report in reports] == [False, False, True]
    assert reports[-1].findings[0].kind == "processing_error"


def test_unknown_analyzer_raises_domain_error(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    service = AnalysisService(AnalyzerRegistry())

    with pytest.raises(UnknownAnalyzerError) as exc_info:
        service.analyze(submission, context, "missing")

    assert exc_info.value.code is ErrorCode.UNKNOWN_ANALYZER
    assert exc_info.value.field == "analyzer_id"


def test_registry_rejects_duplicate_and_empty_ids() -> None:
    registry = AnalyzerRegistry()
    registry.register(EchoContextAnalyzer.analyzer_id, EchoContextAnalyzer)

    with pytest.raises(ValueError, match="already registered"):
        registry.register(EchoContextAnalyzer.analyzer_id, EchoContextAnalyzer)
    with pytest.raises(ValueError, match="non-empty"):
        registry.register("   ", EchoContextAnalyzer)


def test_registry_preserves_registration_order() -> None:
    registry = build_default_registry()

    assert registry.ids() == ("length", "template")


def test_analyze_all_uses_default_registry_order(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    service = AnalysisService(build_default_registry())

    reports = service.analyze_all(submission, context)

    assert [report.analyzer_id for report in reports] == ["length", "template"]
    assert all(report.review_required is False for report in reports)
    for report in reports:
        validate_report(report, submission)


def test_context_is_passed_to_analyzer(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    registry = AnalyzerRegistry()
    registry.register(EchoContextAnalyzer.analyzer_id, EchoContextAnalyzer)
    service = AnalysisService(registry)

    baseline = service.analyze(submission, context, EchoContextAnalyzer.analyzer_id)
    stub_context = AnalysisContext(
        assignment=context.assignment,
        mode="stub",
        config_version="2",
    )
    stub = service.analyze(submission, stub_context, EchoContextAnalyzer.analyzer_id)

    assert baseline.findings[0].explanation == "mode=baseline; config_version=1"
    assert stub.findings[0].explanation == "mode=stub; config_version=2"
    assert baseline.config_hash != stub.config_hash
