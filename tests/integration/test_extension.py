from dataclasses import replace

from school_lab.analysis import AnalysisService, build_report, validate_report
from school_lab.analyzers import build_default_registry
from school_lab.models import (
    AIDeclaration,
    AnalysisContext,
    AnalysisReport,
    Finding,
    Submission,
)


class AIUsageAnalyzer:
    analyzer_id: str = "ai-declaration"
    analyzer_version: str = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        declaration = submission.ai_declaration
        tool_ok = declaration.tool is not None and bool(declaration.tool.strip())
        purpose_ok = declaration.purpose is not None and bool(declaration.purpose.strip())
        if declaration.used and not (tool_ok and purpose_ok):
            explanation = "AI was used, but the declaration is incomplete."
        elif declaration.used:
            explanation = "AI declaration is complete."
        else:
            explanation = "AI was not used."
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=(),
            explanation=explanation,
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            findings=(finding,),
        )


def test_third_analyzer_plugs_in_without_changing_service(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    registry = build_default_registry()
    registry.register(AIUsageAnalyzer.analyzer_id, AIUsageAnalyzer)
    service = AnalysisService(registry)

    reports = service.analyze_all(submission, context)

    assert [report.analyzer_id for report in reports] == ["length", "template", "ai-declaration"]
    assert reports[-1].review_required is False
    assert reports[-1].findings[0].explanation == "AI was not used."
    for report in reports:
        validate_report(report, submission)


def test_third_analyzer_detects_incomplete_declaration_directly(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    registry = build_default_registry()
    registry.register(AIUsageAnalyzer.analyzer_id, AIUsageAnalyzer)
    service = AnalysisService(registry)
    incomplete = replace(
        submission,
        ai_declaration=AIDeclaration(
            used=True,
            tool=None,
            purpose="Explain syntax",
            verified_by_student=True,
        ),
    )

    report = service.analyze(incomplete, context, AIUsageAnalyzer.analyzer_id)

    assert report.review_required is False
    assert report.findings[0].kind == "rubric_feedback"
    assert report.findings[0].evidence == ()
    assert "incomplete" in report.findings[0].explanation
    validate_report(report, incomplete)


def test_third_analyzer_accepts_complete_declaration(
    submission: Submission,
    context: AnalysisContext,
) -> None:
    registry = build_default_registry()
    registry.register(AIUsageAnalyzer.analyzer_id, AIUsageAnalyzer)
    service = AnalysisService(registry)
    complete = replace(
        submission,
        ai_declaration=AIDeclaration(
            used=True,
            tool="ChatGPT",
            purpose="Clarify syntax",
            verified_by_student=True,
        ),
    )

    report = service.analyze(complete, context, AIUsageAnalyzer.analyzer_id)

    assert "complete" in report.findings[0].explanation
    validate_report(report, complete)
