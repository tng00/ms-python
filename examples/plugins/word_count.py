"""Example plugin: count words in the textual explanation without changing the rubric."""

from school_lab.analysis import build_report
from school_lab.models import AnalysisContext, AnalysisReport, Finding, Submission


class WordCountAnalyzer:
    analyzer_id = "word-count"
    analyzer_version = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        words = len(submission.text.split())
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=(),
            explanation=f"Text word count: {words}.",
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            findings=(finding,),
        )


def register(registry) -> None:
    registry.register(WordCountAnalyzer.analyzer_id, WordCountAnalyzer)
