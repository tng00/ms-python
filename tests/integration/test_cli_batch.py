import json
from pathlib import Path

import pytest

from school_lab.cli import main

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"


def test_cli_batch_prints_final_job_statuses(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        [
            "batch",
            str(DATA_DIR / "submissions.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
            "--analyzer",
            "length",
            "--concurrency-limit",
            "2",
            "--queue-limit",
            "10",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    jobs = payload["jobs"]
    assert [job["submission_id"] for job in jobs] == ["sub-001", "sub-002"]
    assert all(job["status"] == "succeeded" for job in jobs)
    assert all(job["analyzer_id"] == "length" for job in jobs)
    assert all(job["started_at"] and job["finished_at"] for job in jobs)
    assert payload["rejected"] == []
    assert payload["errors"] == []


def test_cli_batch_reports_queue_overflow_and_invalid_executor(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "batch",
            str(DATA_DIR / "submissions.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
            "--analyzer",
            "length",
            "--queue-limit",
            "1",
            "--concurrency-limit",
            "3",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    payload = json.loads(captured.out)
    assert len(payload["jobs"]) == 1
    assert len(payload["rejected"]) == 1
    assert payload["rejected"][0]["submission_id"] == "sub-002"
    assert "queue" in payload["rejected"][0]["error"].lower()

    exit_code = main(
        [
            "batch",
            str(tmp_path / "unused.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
            "--concurrency-limit",
            "0",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "Invalid executor configuration" in captured.err


def test_cli_batch_reports_unknown_analyzer_and_source_errors(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "batch",
            str(DATA_DIR / "submissions.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
            "--analyzer",
            "unknown",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "Unknown analyzer" in captured.err

    exit_code = main(
        [
            "batch",
            str(tmp_path / "missing.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "Cannot read submissions" in captured.err


def test_cli_batch_imports_invalid_lines_without_stopping(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "state.db"
    exit_code = main(
        [
            "batch",
            str(DATA_DIR / "invalid_submissions.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
            "--analyzer",
            "length",
            "--db",
            str(db_path),
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 1
    payload = json.loads(captured.out)
    assert payload["errors"]
    assert any("format_error" in error for error in payload["errors"])
    assert any(job["submission_id"] == "sub-003" for job in payload["jobs"])
