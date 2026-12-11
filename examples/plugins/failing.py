"""Example plugin that always fails, used to verify failure isolation."""

from school_lab.models import AnalysisContext, AnalysisReport, Submission


class FailingAnalyzer:
    analyzer_id = "failing-plugin"
    analyzer_version = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        raise RuntimeError("simulated failing plugin")


def register(registry) -> None:
    registry.register(FailingAnalyzer.analyzer_id, FailingAnalyzer)
