import pytest

from school_lab.analysis import AnalysisService, AnalyzerRegistry, validate_report
from school_lab.analyzers import build_default_registry
from school_lab.backup import backup_database, restore_database
from school_lab.jobs.service import JobService
from school_lab.models import (
    AIDeclaration,
    AnalysisContext,
    Assignment,
    Submission,
    TeacherDecision,
)
from school_lab.plugins import PluginLoadError, load_plugin_file, load_plugins_config
from school_lab.repositories import (
    InMemoryAssignmentCatalog,
    InMemorySubmissionRepository,
)
from school_lab.sqlite_state import SQLiteStateRepository

PROJECT_ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]


def _submission() -> Submission:
    return Submission(
        schema_version=1,
        submission_id="sub-1",
        student_id="student-1",
        assignment_id="lab-1",
        submitted_at="2026-06-01T10:00:00+00:00",
        text="Explanation",
        code="def solve():\n    return 1\n",
        template_id=None,
        ai_declaration=AIDeclaration(
            used=False,
            tool=None,
            purpose=None,
            verified_by_student=True,
        ),
    )


def _assignment() -> Assignment:
    return Assignment(
        assignment_id="lab-1",
        allowed_template="def solve():\n    return result\n",
        requirements=("Requirement",),
    )


@pytest.fixture(params=["memory", "sqlite"])
def repository(request, tmp_path):
    if request.param == "memory":
        repo = InMemorySubmissionRepository()
    else:
        repo = SQLiteStateRepository(tmp_path / "state.db")
    try:
        yield repo
    finally:
        repo.close()


def _completed_report(repository, registry: AnalyzerRegistry):
    submission = _submission()
    assignment = _assignment()
    if repository.get(submission.submission_id) is None:
        repository.add(submission)
    service = JobService(repository, InMemoryAssignmentCatalog([assignment]), registry)
    job = service.enqueue_analysis(submission.submission_id, "length", "key-1").job
    service.mark_running(job.job_id)
    report = AnalysisService(registry).analyze(
        submission,
        AnalysisContext(assignment=assignment),
        "length",
    )
    service.complete_job(job.job_id, report)
    return service, report


def test_teacher_decisions_are_separate_history(repository) -> None:
    registry = build_default_registry()
    service, report = _completed_report(repository, registry)
    before_report = repository.get_report(service.list_jobs()[0].job_id)

    first = service.create_teacher_decision(
        "decision-1",
        report.report_id,
        "teacher-1",
        "needs_clarification",
        "Please explain the solution.",
    )
    second = service.create_teacher_decision(
        "decision-2",
        report.report_id,
        "teacher-2",
        "policy_violation",
        "Submitted code matches another student's work.",
    )

    history = service.list_teacher_decisions_by_report(report.report_id)
    assert history == (first, second)
    assert service.get_teacher_decision("decision-1") == first
    assert repository.get_report(service.list_jobs()[0].job_id) == before_report
    assert service.list_teacher_decisions_by_report("missing") == ()


def test_policy_violation_requires_non_blank_rationale(repository) -> None:
    registry = build_default_registry()
    service, report = _completed_report(repository, registry)

    for rationale in (None, "", "   "):
        with pytest.raises(ValueError, match="rationale"):
            service.create_teacher_decision(
                f"decision-{rationale!r}",
                report.report_id,
                "teacher-1",
                "policy_violation",
                rationale,
            )
    assert service.list_teacher_decisions_by_report(report.report_id) == ()


def test_teacher_decision_rejects_bad_outcome_and_missing_report(repository) -> None:
    registry = build_default_registry()
    service, report = _completed_report(repository, registry)

    with pytest.raises(ValueError, match="outcome"):
        service.create_teacher_decision(
            "decision-1",
            report.report_id,
            "teacher-1",
            "automatic_verdict",
        )
    with pytest.raises(ValueError, match="does not exist"):
        service.create_teacher_decision(
            "decision-2",
            "missing-report",
            "teacher-1",
            "no_issue",
        )
    service.create_teacher_decision("decision-3", report.report_id, "teacher-1", "no_issue")
    with pytest.raises(ValueError, match="already exists"):
        service.create_teacher_decision("decision-3", report.report_id, "teacher-2", "no_issue")


def test_teacher_decision_validates_timestamp_and_fields() -> None:
    base = {
        "decision_id": "d-1",
        "report_id": "r-1",
        "teacher_id": "t-1",
        "outcome": "no_issue",
        "rationale": None,
        "created_at": "2026-06-01T10:00:00+00:00",
    }
    decision = TeacherDecision(**base)
    assert decision.created_at.endswith("+00:00")
    with pytest.raises(ValueError, match="timezone"):
        TeacherDecision(**{**base, "created_at": "2026-06-01T10:00:00"})
    with pytest.raises(ValueError, match="teacher_id"):
        TeacherDecision(**{**base, "teacher_id": " "})


def test_analyzer_does_not_create_teacher_decision(repository) -> None:
    registry = build_default_registry()
    _service, report = _completed_report(repository, registry)

    assert repository.list_teacher_decisions_by_report(report.report_id) == ()


def test_plugin_config_loads_example_analyzer_and_validates_report() -> None:
    registry = build_default_registry()
    loaded = load_plugins_config(PROJECT_ROOT / "config" / "plugins.json", registry)

    assert loaded == ("word-count",)
    assert "word-count" in registry.ids()
    submission = _submission()
    report = AnalysisService(registry).analyze(
        submission,
        AnalysisContext(assignment=_assignment()),
        "word-count",
    )
    validate_report(report, submission)
    assert report.findings[0].kind == "rubric_feedback"


def test_plugin_config_reports_invalid_files(tmp_path) -> None:
    config = tmp_path / "plugins.json"
    config.write_text('["missing.py"]', encoding="utf-8")
    with pytest.raises(PluginLoadError, match="does not exist"):
        load_plugins_config(config, build_default_registry())
    bad = tmp_path / "bad.json"
    bad.write_text('{"not": "a list"}', encoding="utf-8")
    with pytest.raises(PluginLoadError, match="JSON array"):
        load_plugins_config(bad, build_default_registry())


def test_plugin_registration_failure_rolls_back_partial_analyzers(tmp_path) -> None:
    plugin = tmp_path / "partial.py"
    plugin.write_text(
        "def register(registry):\n"
        "    registry.register('partial-plugin', lambda: None)\n"
        "    raise RuntimeError('registration failed')\n",
        encoding="utf-8",
    )
    registry = build_default_registry()
    before = registry.ids()
    with pytest.raises(PluginLoadError, match="failed to register"):
        load_plugin_file(plugin, registry)
    assert registry.ids() == before
    assert "partial-plugin" not in registry.ids()


def test_sqlite_backup_and_restore_round_trip(tmp_path) -> None:
    source = tmp_path / "state.db"
    backup = tmp_path / "backup.db"
    repository = SQLiteStateRepository(source)
    try:
        service, report = _completed_report(repository, build_default_registry())
        decision = service.create_teacher_decision(
            "decision-1",
            report.report_id,
            "teacher-1",
            "no_issue",
        )
    finally:
        repository.close()

    assert backup_database(source, backup) == backup
    restored_path = tmp_path / "restored.db"
    assert restore_database(backup, restored_path) == restored_path

    restored = SQLiteStateRepository(restored_path)
    try:
        assert restored.get("sub-1") == _submission()
        assert restored.find_report(report.report_id) == report
        assert restored.get_teacher_decision(decision.decision_id) == decision
    finally:
        restored.close()
    with pytest.raises(ValueError, match="must differ"):
        backup_database(source, source)


def test_example_plugin_preserves_report_contract() -> None:
    registry = build_default_registry()
    load_plugins_config(PROJECT_ROOT / "config" / "plugins-with-failure.json", registry)
    assert {"word-count", "failing-plugin"} <= set(registry.ids())
    assert "length" in registry.ids()
