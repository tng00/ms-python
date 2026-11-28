import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from school_lab.acceptance import AcceptanceService
from school_lab.analyzers import build_default_registry
from school_lab.jobs.service import JobService
from school_lab.models import Submission
from school_lab.parser import parse_submission
from school_lab.repositories import load_assignments
from school_lab.sqlite_state import SQLiteStateRepository

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
ASSIGNMENTS = DATA_DIR / "assignments.json"
SUBMISSIONS = DATA_DIR / "submissions.jsonl"


def _run_cli(*args: str | Path) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    source_path = str(PROJECT_ROOT / "src")
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = source_path if not existing else source_path + os.pathsep + existing
    return subprocess.run(
        [sys.executable, "-m", "school_lab", *(str(argument) for argument in args)],
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


def _first_submission() -> Submission:
    first_line = SUBMISSIONS.read_text(encoding="utf-8").splitlines()[0]
    return parse_submission(json.loads(first_line))


def _open_service(db_path: Path) -> tuple[SQLiteStateRepository, JobService]:
    repository = SQLiteStateRepository(db_path)
    catalog = load_assignments(ASSIGNMENTS)
    return repository, JobService(repository, catalog, build_default_registry())


def test_persistent_cli_survives_process_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "state.db"

    submitted = _run_cli(
        "submit",
        SUBMISSIONS,
        "--assignments",
        ASSIGNMENTS,
        "--db",
        db_path,
    )
    assert submitted.returncode == 0, submitted.stderr
    accepted = json.loads(submitted.stdout)["accepted"]
    assert [entry["submission_id"] for entry in accepted] == ["sub-001", "sub-002"]

    empty_status = _run_cli(
        "status",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
    )
    assert empty_status.returncode == 0, empty_status.stderr
    assert json.loads(empty_status.stdout)["jobs"] == []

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
        "restart-key-1",
    )
    assert analyzed.returncode == 0, analyzed.stderr
    job = json.loads(analyzed.stdout)["jobs"][0]
    assert job["status"] == "succeeded"
    assert job["attempt_no"] == 1

    status = _run_cli(
        "status",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
    )
    assert status.returncode == 0, status.stderr
    jobs = json.loads(status.stdout)["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["job_id"] == job["job_id"]
    assert jobs[0]["status"] == "succeeded"

    report = _run_cli(
        "report",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--job-id",
        job["job_id"],
    )
    assert report.returncode == 0, report.stderr
    payload = json.loads(report.stdout)
    assert payload["submission_id"] == "sub-001"
    assert payload["analyzer_id"] == "length"
    assert payload["submission_hash"] == job["submission_hash"]
    assert payload["findings"]


def test_persistent_cli_idempotency_and_conflict(tmp_path: Path) -> None:
    db_path = tmp_path / "state.db"
    assert (
        _run_cli(
            "submit",
            SUBMISSIONS,
            "--assignments",
            ASSIGNMENTS,
            "--db",
            db_path,
        ).returncode
        == 0
    )
    arguments = (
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
        "same-key",
    )
    first = _run_cli(*arguments)
    assert first.returncode == 0, first.stderr
    first_job = json.loads(first.stdout)["jobs"][0]

    repeated = _run_cli(*arguments)
    assert repeated.returncode == 0, repeated.stderr
    repeated_job = json.loads(repeated.stdout)["jobs"][0]
    assert repeated_job["job_id"] == first_job["job_id"]

    conflicting = _run_cli(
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
        "same-key",
        "--config-version",
        "2",
    )
    assert conflicting.returncode == 2
    assert "idempotency" in conflicting.stderr.lower()

    status = _run_cli(
        "status",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
    )
    jobs = json.loads(status.stdout)["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["job_id"] == first_job["job_id"]
    assert jobs[0]["config_version"] == "1"


def test_cli_status_is_read_only_and_analyze_recovers_interrupted_job_after_restart(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "state.db"
    repository, service = _open_service(db_path)
    try:
        submission = _first_submission()
        catalog = load_assignments(ASSIGNMENTS)
        AcceptanceService(repository, catalog).accept(submission)
        job = service.enqueue_analysis(
            submission.submission_id,
            "length",
            "interrupted-key",
        ).job
        running = service.mark_running(job.job_id)
        assert running is not None
    finally:
        repository.close()

    status = _run_cli(
        "status",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
    )
    assert status.returncode == 0, status.stderr
    jobs = json.loads(status.stdout)["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["job_id"] == job.job_id
    assert jobs[0]["status"] == "running"
    assert jobs[0]["started_at"] == running.started_at

    analyzed = _run_cli(
        "analyze",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--all-queued",
    )
    assert analyzed.returncode == 0, analyzed.stderr
    recovered = json.loads(analyzed.stdout)["recovered"]
    assert len(recovered) == 1
    assert recovered[0]["job_id"] == job.job_id
    assert recovered[0]["status"] == "failed"
    assert recovered[0]["error_code"] == "interrupted"
    assert recovered[0]["started_at"] == running.started_at
    assert recovered[0]["finished_at"]

    after = _run_cli(
        "status",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
    )
    assert json.loads(after.stdout)["jobs"][0]["status"] == "failed"


def test_cli_runs_all_queued_jobs_left_by_previous_process(tmp_path: Path) -> None:
    db_path = tmp_path / "state.db"
    repository, service = _open_service(db_path)
    try:
        submission = _first_submission()
        catalog = load_assignments(ASSIGNMENTS)
        AcceptanceService(repository, catalog).accept(submission)
        job = service.enqueue_analysis(
            submission.submission_id,
            "length",
            "queued-key",
        ).job
    finally:
        repository.close()

    analyzed = _run_cli(
        "analyze",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--all-queued",
    )
    assert analyzed.returncode == 0, analyzed.stderr
    jobs = json.loads(analyzed.stdout)["jobs"]
    assert [item["job_id"] for item in jobs] == [job.job_id]
    assert jobs[0]["status"] == "succeeded"


def test_cli_report_is_unavailable_for_failed_job(tmp_path: Path) -> None:
    db_path = tmp_path / "state.db"
    repository, service = _open_service(db_path)
    try:
        submission = _first_submission()
        catalog = load_assignments(ASSIGNMENTS)
        AcceptanceService(repository, catalog).accept(submission)
        job = service.enqueue_analysis(
            submission.submission_id,
            "length",
            "failed-key",
        ).job
        service.mark_running(job.job_id)
        service.fail_job(job.job_id, "adapter_error", "controlled failure")
    finally:
        repository.close()

    report = _run_cli(
        "report",
        "--db",
        db_path,
        "--assignments",
        ASSIGNMENTS,
        "--job-id",
        job.job_id,
    )
    assert report.returncode == 2
    assert "not available" in report.stderr


def test_cli_rejects_ambiguous_persistent_analyze(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "state.db"
    from school_lab.cli import main

    assert (
        main(
            [
                "analyze",
                "--db",
                str(db_path),
                "--assignments",
                str(ASSIGNMENTS),
                "--submission-id",
                "sub-001",
                "--job-id",
                "job-1",
            ]
        )
        == 2
    )
    captured = capsys.readouterr()
    assert "exactly one" in captured.err


def test_cli_persistent_mode_requires_db(capsys: pytest.CaptureFixture[str]) -> None:
    from school_lab.cli import main

    exit_code = main(
        [
            "analyze",
            "--assignments",
            str(ASSIGNMENTS),
            "--submission-id",
            "sub-001",
        ]
    )
    assert exit_code == 2
    assert "requires --db" in capsys.readouterr().err


def test_cli_persistent_error_paths(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from school_lab.cli import main

    db_path = tmp_path / "state.db"
    common = ("--db", str(db_path), "--assignments", str(ASSIGNMENTS))
    assert main(["submit", str(SUBMISSIONS), *common]) == 0
    capsys.readouterr()

    assert main(["submit", str(tmp_path / "missing.jsonl"), *common]) == 2
    assert "Cannot read submissions" in capsys.readouterr().err

    assert main(["status", *common, "--job-id", "missing"]) == 2
    assert "not found" in capsys.readouterr().err
    assert main(["report", *common, "--job-id", "missing"]) == 2
    assert "not found" in capsys.readouterr().err

    assert (
        main(
            [
                "analyze",
                str(SUBMISSIONS),
                *common,
                "--submission-id",
                "sub-001",
            ]
        )
        == 2
    )
    assert "cannot be combined" in capsys.readouterr().err

    assert (
        main(
            [
                "analyze",
                *common,
                "--submission-id",
                "sub-001",
                "--analyzer",
                "unknown",
            ]
        )
        == 2
    )
    assert "Unknown analyzer" in capsys.readouterr().err

    assert (
        main(
            [
                "analyze",
                *common,
                "--submission-id",
                "sub-001",
                "--idempotency-key",
                "key",
            ]
        )
        == 2
    )
    assert "exactly one" in capsys.readouterr().err

    assert (
        main(
            [
                "analyze",
                *common,
                "--submission-id",
                "missing",
                "--analyzer",
                "length",
                "--idempotency-key",
                "key",
            ]
        )
        == 2
    )
    assert "Cannot execute jobs" in capsys.readouterr().err


def test_cli_open_and_legacy_errors(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from school_lab.cli import main

    directory = tmp_path / "not-a-database"
    directory.mkdir()
    assert (
        main(
            [
                "status",
                "--db",
                str(directory),
                "--assignments",
                str(ASSIGNMENTS),
            ]
        )
        == 2
    )
    assert "Cannot open state database" in capsys.readouterr().err

    assert main(["analyze", "--assignments", str(ASSIGNMENTS)]) == 2
    assert "JSONL path" in capsys.readouterr().err


def test_persistent_commands_in_process(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from school_lab.cli import main

    db_path = tmp_path / "state.db"
    common = ("--db", str(db_path), "--assignments", str(ASSIGNMENTS))

    assert main(["submit", str(SUBMISSIONS), *common]) == 0
    submitted = json.loads(capsys.readouterr().out)
    assert len(submitted["accepted"]) == 2

    assert main(["status", *common]) == 0
    assert json.loads(capsys.readouterr().out)["jobs"] == []

    assert (
        main(
            [
                "analyze",
                *common,
                "--submission-id",
                "sub-001",
                "--analyzer",
                "length",
                "--idempotency-key",
                "in-process-key",
            ]
        )
        == 0
    )
    analyzed = json.loads(capsys.readouterr().out)
    job = analyzed["jobs"][0]
    assert job["status"] == "succeeded"

    assert main(["status", *common, "--job-id", job["job_id"]]) == 0
    filtered = json.loads(capsys.readouterr().out)
    assert [item["job_id"] for item in filtered["jobs"]] == [job["job_id"]]

    assert main(["status", *common, "--status", "succeeded"]) == 0
    assert len(json.loads(capsys.readouterr().out)["jobs"]) == 1

    assert main(["report", *common, "--job-id", job["job_id"]]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["submission_id"] == "sub-001"

    assert main(["analyze", *common, "--job-id", job["job_id"]]) == 0
    repeated = json.loads(capsys.readouterr().out)
    assert repeated["jobs"][0]["job_id"] == job["job_id"]

    assert main(["analyze", *common, "--all-queued"]) == 0
    assert json.loads(capsys.readouterr().out)["jobs"] == []

    assert main(["status", *common, "--status", "failed"]) == 0
    assert json.loads(capsys.readouterr().out)["jobs"] == []
