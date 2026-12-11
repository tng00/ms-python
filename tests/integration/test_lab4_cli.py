import json
import os
import subprocess
import sys
from pathlib import Path

from school_lab.acceptance import AcceptanceService
from school_lab.analyzers import build_default_registry
from school_lab.jobs.service import JobService
from school_lab.models import JobStatus
from school_lab.repositories import load_assignments
from school_lab.sqlite_state import SQLiteStateRepository

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
SUBMISSIONS = DATA_DIR / "submissions.jsonl"
ASSIGNMENTS = DATA_DIR / "assignments.json"
PLUGINS = PROJECT_ROOT / "config" / "plugins-with-failure.json"


def _run_cli(*args: object, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "school_lab", *(str(arg) for arg in args)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=merged_env,
        timeout=60,
    )


def test_cli_demo_scenario_with_teacher_decision_history(tmp_path) -> None:
    db_path = tmp_path / "state.db"
    submitted = _run_cli("submit", SUBMISSIONS, "--assignments", ASSIGNMENTS, "--db", db_path)
    assert submitted.returncode == 0, submitted.stderr
    analyzed = _run_cli(
        "analyze",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--submission-id",
        "sub-001",
        "--analyzer",
        "length",
        "--idempotency-key",
        "demo-1",
    )
    assert analyzed.returncode == 0, analyzed.stderr
    job = json.loads(analyzed.stdout)["jobs"][0]
    assert job["status"] == "succeeded"

    reported = _run_cli(
        "report", "--db", db_path, "--assignments", ASSIGNMENTS, "--job-id", job["job_id"]
    )
    assert reported.returncode == 0, reported.stderr
    report = json.loads(reported.stdout)

    missing_rationale = _run_cli(
        "decision",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--report-id",
        report["report_id"],
        "--teacher-id",
        "teacher-1",
        "--outcome",
        "policy_violation",
    )
    assert missing_rationale.returncode == 2
    assert "rationale" in missing_rationale.stderr

    first = _run_cli(
        "decision",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--report-id",
        report["report_id"],
        "--teacher-id",
        "teacher-1",
        "--outcome",
        "policy_violation",
        "--rationale",
        "The code matches another submission.",
    )
    assert first.returncode == 0, first.stderr
    first_decision = json.loads(first.stdout)
    second = _run_cli(
        "decision",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--report-id",
        report["report_id"],
        "--teacher-id",
        "teacher-2",
        "--outcome",
        "needs_clarification",
        "--rationale",
        "Please provide an oral explanation.",
    )
    assert second.returncode == 0, second.stderr
    second_decision = json.loads(second.stdout)
    assert first_decision["decision_id"] != second_decision["decision_id"]

    history = _run_cli(
        "decision",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--report-id",
        report["report_id"],
        "--list",
    )
    assert history.returncode == 0, history.stderr
    decisions = json.loads(history.stdout)["decisions"]
    assert {item["teacher_id"] for item in decisions} == {"teacher-1", "teacher-2"}
    assert {item["outcome"] for item in decisions} == {
        "policy_violation",
        "needs_clarification",
    }
    fetched = _run_cli(
        "decision",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--decision-id",
        first_decision["decision_id"],
    )
    assert fetched.returncode == 0, fetched.stderr
    assert json.loads(fetched.stdout)["rationale"] == "The code matches another submission."

    after = _run_cli(
        "report", "--db", db_path, "--assignments", ASSIGNMENTS, "--job-id", job["job_id"]
    )
    assert after.returncode == 0
    assert json.loads(after.stdout) == report


def test_cli_failing_plugin_does_not_break_other_jobs(tmp_path) -> None:
    db_path = tmp_path / "state.db"
    result = _run_cli(
        "batch",
        SUBMISSIONS,
        "--assignments",
        ASSIGNMENTS,
        "--db",
        db_path,
        "--plugins",
        PLUGINS,
        "--analyzer",
        "length",
        "--analyzer",
        "word-count",
        "--analyzer",
        "failing-plugin",
        "--max-attempts",
        "2",
    )
    assert result.returncode == 1, result.stderr
    payload = json.loads(result.stdout)
    jobs = payload["jobs"]
    failing = [job for job in jobs if job["analyzer_id"] == "failing-plugin"]
    healthy = [job for job in jobs if job["analyzer_id"] != "failing-plugin"]
    assert len(failing) == 2
    assert all(job["status"] == "failed" for job in failing)
    assert all(job["error_code"] == "adapter_error" for job in failing)
    assert healthy and all(job["status"] == "succeeded" for job in healthy)
    repository = SQLiteStateRepository(db_path)
    try:
        for job in failing:
            assert repository.get_report(job["job_id"]) is None
        for job in healthy:
            assert repository.get_report(job["job_id"]) is not None
    finally:
        repository.close()


def test_cli_recovery_diagnostics_backup_and_restore(tmp_path) -> None:
    db_path = tmp_path / "state.db"
    repository = SQLiteStateRepository(db_path)
    catalog = load_assignments(ASSIGNMENTS)
    registry = build_default_registry()
    try:
        AcceptanceService(repository, catalog)
        from school_lab.models import Submission
        from school_lab.parser import parse_submission
        from school_lab.sources import JsonlSubmissionSource

        with JsonlSubmissionSource(SUBMISSIONS) as source:
            first = next(iter(source))
            assert first.payload is not None
            submission: Submission = parse_submission(first.payload)
            AcceptanceService(repository, catalog).accept(submission)
        service = JobService(repository, catalog, registry)
        job = service.enqueue_analysis(submission.submission_id, "length", "crash-key").job
        service.mark_running(job.job_id)
    finally:
        repository.close()

    recovered = _run_cli(
        "recover",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--retry",
    )
    assert recovered.returncode == 0, recovered.stderr
    recovery_payload = json.loads(recovered.stdout)
    assert recovery_payload["recovered"][0]["status"] == "failed"
    assert recovery_payload["recovered"][0]["error_code"] == "interrupted"

    executed = _run_cli(
        "analyze",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--all-queued",
    )
    assert executed.returncode == 0, executed.stderr
    executed_jobs = json.loads(executed.stdout)["jobs"]
    assert any(job["status"] == "succeeded" for job in executed_jobs)

    diagnostics_path = tmp_path / "diagnostics.json"
    diagnostics = _run_cli("diagnostics", "--db", db_path, "--output", diagnostics_path)
    assert diagnostics.returncode == 0, diagnostics.stderr
    summary = json.loads(diagnostics_path.read_text(encoding="utf-8"))
    assert summary["status_counts"]["succeeded"] == 1
    assert summary["status_counts"]["failed"] == 1
    assert summary["retry_count"] == 1
    assert summary["failed_jobs"][0]["manual_review_required"] is False

    backup_path = tmp_path / "backup.db"
    backup = _run_cli("backup", "--db", db_path, "--output", backup_path)
    assert backup.returncode == 0, backup.stderr
    restored_path = tmp_path / "restored.db"
    restore = _run_cli("restore", "--db", restored_path, "--input", backup_path)
    assert restore.returncode == 0, restore.stderr
    restored_repository = SQLiteStateRepository(restored_path)
    try:
        assert restored_repository.get(submission.submission_id) is not None
        assert restored_repository.count_jobs(JobStatus.SUCCEEDED) == 1
    finally:
        restored_repository.close()


def test_cli_json_logs_have_required_fields_and_no_code(tmp_path) -> None:
    db_path = tmp_path / "state.db"
    submitted = _run_cli("submit", SUBMISSIONS, "--assignments", ASSIGNMENTS, "--db", db_path)
    assert submitted.returncode == 0, submitted.stderr
    analyzed = _run_cli(
        "analyze",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--submission-id",
        "sub-001",
        "--analyzer",
        "length",
        "--idempotency-key",
        "log-key",
        env={"SCHOOL_LAB_LOG": "1"},
    )
    assert analyzed.returncode == 0, analyzed.stderr
    entries = [json.loads(line) for line in analyzed.stderr.splitlines() if line.strip()]
    completed = next(entry for entry in entries if entry["event"] == "job.completed")
    for field_name in (
        "correlation_id",
        "job_id",
        "attempt_no",
        "status",
        "duration_ms",
        "error_code",
        "analyzer_version",
    ):
        assert field_name in completed
    assert "def " not in analyzed.stderr
    assert "return 1" not in analyzed.stderr
