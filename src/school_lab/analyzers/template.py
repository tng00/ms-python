"""TemplateAnalyzer: finds exact lines of the allowed template in submission code."""

from school_lab.analysis import build_report
from school_lab.models import (
    AnalysisContext,
    AnalysisReport,
    Evidence,
    Finding,
    Submission,
)


def _unique_template_lines(template: str) -> tuple[str, ...]:
    lines = (line for line in template.splitlines() if line.strip())
    return tuple(dict.fromkeys(lines))


class TemplateAnalyzer:
    analyzer_id: str = "template"
    analyzer_version: str = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        template_lines = _unique_template_lines(context.assignment.allowed_template)
        allowed = set(template_lines)
        matched_lines: set[str] = set()
        evidence: list[Evidence] = []
        if allowed:
            for line_number, line in enumerate(submission.code.splitlines(), start=1):
                if line in allowed:
                    matched_lines.add(line)
                    evidence.append(
                        Evidence(
                            submission_id=submission.submission_id,
                            field="code",
                            start_line=line_number,
                            end_line=line_number,
                        )
                    )
        similarity = len(matched_lines) / len(template_lines) if template_lines else 0.0
        findings = (
            Finding(
                kind="similarity",
                score=similarity,
                evidence=tuple(evidence),
                explanation=(
                    f"Exact matches with the allowed template: {len(matched_lines)} of "
                    f"{len(template_lines)} template lines (similarity={similarity:.2f})."
                ),
            ),
            Finding(
                kind="rubric_feedback",
                score=None,
                evidence=(),
                explanation=(
                    "Exact matches with the allowed template are permitted and do not "
                    "count as a violation."
                ),
            ),
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            findings=findings,
            review_required=False,
        )
