from dataclasses import replace

from school_lab.analyzers import LengthAnalyzer
from school_lab.models import AnalysisContext, Submission


def test_length_analyzer_counts_non_empty_lines(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    submission = replace(
        submission,
        text="one\n\n  \ntwo\n",
        code="a\n\nb\nc\n",
    )

    report = LengthAnalyzer().analyze(submission, context)

    assert report.analyzer_id == "length"
    assert report.analyzer_version == "1.0.0"
    assert report.review_required is False
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.kind == "rubric_feedback"
    assert finding.score is None
    assert finding.evidence == ()
    assert "text=2" in finding.explanation
    assert "code=3" in finding.explanation


def test_length_analyzer_handles_empty_and_whitespace_only_content(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    submission = replace(submission, text="  \n\t\n", code="")

    report = LengthAnalyzer().analyze(submission, context)

    finding = report.findings[0]
    assert finding.score is None
    assert "text=0" in finding.explanation
    assert "code=0" in finding.explanation


def test_length_analyzer_handles_crlf_lines(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    submission = replace(submission, text="", code="one\r\n\r\ntwo\r\n")

    report = LengthAnalyzer().analyze(submission, context)

    assert "code=2" in report.findings[0].explanation
