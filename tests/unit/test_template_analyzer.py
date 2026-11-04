from dataclasses import replace

from school_lab.analyzers import TemplateAnalyzer
from school_lab.models import AnalysisContext, Assignment, Evidence, Submission

TEMPLATE = "def solve():\n    return result\n"


def _context(template: str = TEMPLATE) -> AnalysisContext:
    return AnalysisContext(
        assignment=Assignment(
            assignment_id="lab-1",
            allowed_template=template,
            requirements=("Requirement",),
        )
    )


def test_template_analyzer_matches_exact_lines_only_in_code(submission: Submission) -> None:
    submission = replace(
        submission,
        text="def solve():\n    return result\n",
        code="def solve():\n    x = 1\n    return result\n",
    )

    report = TemplateAnalyzer().analyze(submission, _context())

    assert report.analyzer_id == "template"
    assert report.analyzer_version == "1.0.0"
    assert report.review_required is False
    assert len(report.findings) == 2
    similarity, feedback = report.findings
    assert similarity.kind == "similarity"
    assert similarity.score == 1.0
    assert similarity.evidence == (
        Evidence(submission_id=submission.submission_id, field="code", start_line=1, end_line=1),
        Evidence(submission_id=submission.submission_id, field="code", start_line=3, end_line=3),
    )
    assert feedback.kind == "rubric_feedback"
    assert feedback.score is None
    assert feedback.evidence == ()
    assert "permitted" in feedback.explanation


def test_template_analyzer_returns_zero_for_no_matches(submission: Submission) -> None:
    submission = replace(submission, text="def solve():\n    return result\n", code='print("no")\n')

    report = TemplateAnalyzer().analyze(submission, _context())

    similarity, feedback = report.findings
    assert similarity.score == 0.0
    assert similarity.evidence == ()
    assert feedback.kind == "rubric_feedback"
    assert "permitted" in feedback.explanation


def test_template_analyzer_returns_partial_similarity(submission: Submission) -> None:
    submission = replace(submission, code="def solve():\n    pass\n")

    report = TemplateAnalyzer().analyze(submission, _context())

    similarity = report.findings[0]
    assert similarity.kind == "similarity"
    assert similarity.score == 0.5
    assert similarity.evidence == (
        Evidence(submission_id=submission.submission_id, field="code", start_line=1, end_line=1),
    )


def test_template_analyzer_returns_zero_for_empty_template(submission: Submission) -> None:
    submission = replace(submission, code="def solve():\n    return result\n")

    report = TemplateAnalyzer().analyze(submission, _context(""))

    similarity = report.findings[0]
    assert similarity.score == 0.0
    assert similarity.evidence == ()


def test_template_analyzer_ignores_whitespace_only_template_lines(submission: Submission) -> None:
    submission = replace(submission, code="def solve():\n")

    report = TemplateAnalyzer().analyze(submission, _context("\n   \ndef solve():\n"))

    similarity = report.findings[0]
    assert similarity.score == 1.0
    assert len(similarity.evidence) == 1


def test_template_analyzer_does_not_strip_lines(submission: Submission) -> None:
    submission = replace(
        submission,
        code="return result\n    return result  \n    return result\n",
    )

    report = TemplateAnalyzer().analyze(submission, _context("    return result\n"))

    similarity = report.findings[0]
    assert similarity.score == 1.0
    assert similarity.evidence == (
        Evidence(submission_id=submission.submission_id, field="code", start_line=3, end_line=3),
    )


def test_template_analyzer_deduplicates_template_lines_but_keeps_all_evidence(
    submission: Submission,
) -> None:
    submission = replace(
        submission,
        code="def solve():\n    return result\n    return result\n",
    )

    report = TemplateAnalyzer().analyze(
        submission,
        _context("def solve():\n    return result\ndef solve():\n"),
    )

    similarity = report.findings[0]
    assert similarity.score == 1.0
    assert [item.start_line for item in similarity.evidence] == [1, 2, 3]
    assert all(item.start_line == item.end_line for item in similarity.evidence)
    assert all(item.field == "code" for item in similarity.evidence)


def test_template_analyzer_evidence_covers_first_and_last_line(submission: Submission) -> None:
    submission = replace(
        submission,
        code="def solve():\nprint(1)\n    return result",
    )

    report = TemplateAnalyzer().analyze(submission, _context())

    similarity = report.findings[0]
    assert similarity.score == 1.0
    assert [item.start_line for item in similarity.evidence] == [1, 3]
    assert len(submission.code.splitlines()) == 3


def test_template_analyzer_does_not_search_text_when_code_is_empty(
    submission: Submission,
) -> None:
    submission = replace(submission, text="def solve():\n    return result\n", code="")

    report = TemplateAnalyzer().analyze(submission, _context())

    similarity = report.findings[0]
    assert similarity.score == 0.0
    assert similarity.evidence == ()
