import math
import uuid
from dataclasses import replace
from typing import Literal

import pytest

from school_lab.analysis import (
    ReportValidationError,
    build_report,
    validate_report,
)
from school_lab.analyzers import LengthAnalyzer
from school_lab.hashing import sha256_hex, submission_hash
from school_lab.models import (
    AnalysisContext,
    AnalysisReport,
    Evidence,
    Finding,
    Submission,
)


def _valid_report(submission: Submission, context: AnalysisContext) -> AnalysisReport:
    return LengthAnalyzer().analyze(submission, context)


def _report_with_finding(
    finding: Finding,
    submission: Submission,
    context: AnalysisContext,
) -> AnalysisReport:
    return build_report(
        submission=submission,
        context=context,
        analyzer_id="test-analyzer",
        analyzer_version="1.0.0",
        findings=(finding,),
    )


def test_build_report_populates_contract_fields(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    report = _valid_report(submission, context)

    uuid.UUID(report.report_id)
    assert report.submission_id == submission.submission_id
    assert report.submission_hash == submission_hash(submission)
    assert report.analyzer_id == "length"
    assert report.analyzer_version == "1.0.0"
    assert report.config_hash == sha256_hex(context.config_payload())
    assert report.review_required is False


def test_valid_report_passes_validation(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    validate_report(_valid_report(submission, context), submission)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"report_id": "  "}, "identifier"),
        ({"submission_id": "other"}, "submission_id"),
        ({"submission_hash": "0" * 64}, "submission_hash"),
        ({"analyzer_id": ""}, "identity"),
        ({"analyzer_version": "  "}, "identity"),
        ({"created_at": "not-a-date"}, "created_at"),
        ({"created_at": "2026-01-01T00:00:00"}, "timezone"),
        ({"review_required": 1}, "review_required"),
        ({"findings": ()}, "at least one finding"),
    ],
)
def test_invalid_report_fields_are_rejected(
    submission: Submission,
    context: AnalysisContext,
    changes: dict[str, object],
    message: str,
) -> None:
    report = replace(_valid_report(submission, context), **changes)

    with pytest.raises(ReportValidationError, match=message):
        validate_report(report, submission)


def test_unknown_finding_kind_is_rejected(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    finding = Finding(
        kind="unknown",  # type: ignore[arg-type]
        score=None,
        evidence=(),
        explanation="Unknown kind.",
    )

    with pytest.raises(ReportValidationError, match="finding kind"):
        validate_report(_report_with_finding(finding, submission, context), submission)


def test_empty_explanation_is_rejected(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    finding = Finding(kind="rubric_feedback", score=None, evidence=(), explanation="  ")

    with pytest.raises(ReportValidationError, match="explanation"):
        validate_report(_report_with_finding(finding, submission, context), submission)


@pytest.mark.parametrize("score", [-0.1, 1.1, None, math.nan, math.inf])
def test_similarity_score_must_be_finite_and_in_range(
    submission: Submission,
    context: AnalysisContext,
    score: float | None,
) -> None:
    finding = Finding(
        kind="similarity",
        score=score,
        evidence=(),
        explanation="Similarity.",
    )

    with pytest.raises(ReportValidationError, match="Similarity score"):
        validate_report(_report_with_finding(finding, submission, context), submission)


@pytest.mark.parametrize("score", [0.0, 0.5, 1.0])
def test_similarity_score_boundaries_are_valid(
    submission: Submission,
    context: AnalysisContext,
    score: float,
) -> None:
    finding = Finding(
        kind="similarity",
        score=score,
        evidence=(),
        explanation="Similarity.",
    )

    validate_report(_report_with_finding(finding, submission, context), submission)


def test_processing_error_must_have_null_score(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    finding = Finding(
        kind="processing_error",
        score=0.5,
        evidence=(),
        explanation="Processing failed.",
    )

    with pytest.raises(ReportValidationError, match="score=None"):
        validate_report(_report_with_finding(finding, submission, context), submission)


@pytest.mark.parametrize(
    "evidence",
    [
        Evidence(submission_id="other", field="code", start_line=1, end_line=1),
        Evidence(submission_id="sub-001", field="code", start_line=0, end_line=1),
        Evidence(submission_id="sub-001", field="code", start_line=2, end_line=1),
        Evidence(submission_id="sub-001", field="code", start_line=1, end_line=3),
        Evidence(submission_id="sub-001", field="text", start_line=1, end_line=2),
        Evidence(
            submission_id="sub-001",
            field="other",  # type: ignore[arg-type]
            start_line=1,
            end_line=1,
        ),
    ],
)
def test_invalid_evidence_is_rejected(
    submission: Submission,
    context: AnalysisContext,
    evidence: Evidence,
) -> None:
    finding = Finding(
        kind="rubric_feedback",
        score=None,
        evidence=(evidence,),
        explanation="Evidence.",
    )

    with pytest.raises(ReportValidationError, match=r"(?i)evidence"):
        validate_report(_report_with_finding(finding, submission, context), submission)


def test_valid_evidence_boundaries_pass(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    evidence = (
        Evidence(submission_id="sub-001", field="text", start_line=1, end_line=1),
        Evidence(submission_id="sub-001", field="code", start_line=1, end_line=2),
    )
    finding = Finding(
        kind="rubric_feedback",
        score=None,
        evidence=evidence,
        explanation="Evidence.",
    )

    validate_report(_report_with_finding(finding, submission, context), submission)


def test_evidence_field_type_is_literal_code_or_text(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    field_name: Literal["text", "code"] = "code"
    evidence = Evidence(
        submission_id=submission.submission_id,
        field=field_name,
        start_line=1,
        end_line=1,
    )

    assert evidence.field == "code"
