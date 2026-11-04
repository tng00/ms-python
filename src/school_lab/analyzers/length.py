"""LengthAnalyzer: counts non-empty lines in submission text and code."""

from school_lab.analysis import build_report
from school_lab.models import AnalysisContext, AnalysisReport, Finding, Submission


def _count_non_empty_lines(value: str) -> int:
    return sum(1 for line in value.splitlines() if line.strip())


class LengthAnalyzer:
    analyzer_id: str = "length"
    analyzer_version: str = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        text_lines = _count_non_empty_lines(submission.text)
        code_lines = _count_non_empty_lines(submission.code)
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=(),
            explanation=f"Non-empty lines: text={text_lines}, code={code_lines}.",
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            findings=(finding,),
            review_required=False,
        )
