from pathlib import Path

from school_lab.analysis import AnalysisService, validate_report
from school_lab.analyzers import build_default_registry
from school_lab.models import AIDeclaration, AnalysisContext, Assignment, Submission
from school_lab.plugins import load_plugins_config

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_external_plugin_satisfies_analyzer_report_contract() -> None:
    registry = build_default_registry()
    load_plugins_config(PROJECT_ROOT / "config" / "plugins.json", registry)
    submission = Submission(
        schema_version=1,
        submission_id="sub-1",
        student_id="student-1",
        assignment_id="lab-1",
        submitted_at="2026-06-01T10:00:00+00:00",
        text="one two three",
        code="def solve():\n    return 1\n",
        template_id=None,
        ai_declaration=AIDeclaration(
            used=False,
            tool=None,
            purpose=None,
            verified_by_student=True,
        ),
    )
    context = AnalysisContext(
        assignment=Assignment(
            assignment_id="lab-1",
            allowed_template="",
            requirements=(),
        )
    )

    report = AnalysisService(registry).analyze(submission, context, "word-count")

    validate_report(report, submission)
    assert report.analyzer_id == "word-count"
    assert report.analyzer_version == "1.0.0"
    assert report.findings[0].explanation == "Text word count: 3."
