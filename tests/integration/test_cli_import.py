import json
from pathlib import Path
from typing import Any

import pytest

from school_lab.cli import main

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"


def _write_assignments(path: Path) -> Path:
    path.write_text(
        json.dumps(
            [
                {
                    "assignment_id": "lab-1",
                    "allowed_template": "def solve():\n    return result\n",
                    "requirements": ["Requirement"],
                }
            ]
        ),
        encoding="utf-8",
    )
    return path


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> Path:
    lines = [json.dumps(record) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_cli_import_reports_accepted_duplicate_and_errors(
    tmp_path: Path,
    raw_submission: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assignments = _write_assignments(tmp_path / "assignments.json")
    duplicate = dict(raw_submission)
    schema_bad = dict(raw_submission, submission_id="  ")
    unknown_assignment = dict(raw_submission, submission_id="sub-unknown", assignment_id="lab-404")
    submissions = tmp_path / "submissions.jsonl"
    lines = [
        json.dumps(raw_submission),
        json.dumps(duplicate),
        json.dumps(raw_submission)[:-1],
        json.dumps(schema_bad),
        json.dumps(unknown_assignment),
    ]
    submissions.write_text("\n".join(lines) + "\n", encoding="utf-8")

    exit_code = main(["import", str(submissions), "--assignments", str(assignments)])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert set(payload) == {"accepted", "duplicate", "errors"}
    assert payload["accepted"] == [{"line": 1, "submission_id": "sub-001"}]
    assert payload["duplicate"] == [{"line": 2, "submission_id": "sub-001"}]
    assert [(item["line"], item["code"], item["field"]) for item in payload["errors"]] == [
        (3, "format_error", "$"),
        (4, "schema_error", "submission_id"),
        (5, "unknown_assignment", "assignment_id"),
    ]


def test_cli_import_processes_valid_data_file(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        [
            "import",
            str(DATA_DIR / "submissions.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    payload = json.loads(captured.out)
    assert payload["accepted"] == [
        {"line": 1, "submission_id": "sub-001"},
        {"line": 3, "submission_id": "sub-002"},
    ]
    assert payload["duplicate"] == [{"line": 2, "submission_id": "sub-001"}]
    assert payload["errors"] == []


def test_cli_import_processes_invalid_data_file(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(
        [
            "import",
            str(DATA_DIR / "invalid_submissions.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    payload = json.loads(captured.out)
    assert payload["accepted"] == [{"line": 1, "submission_id": "sub-003"}]
    assert payload["duplicate"] == []
    assert [(item["line"], item["code"], item["field"]) for item in payload["errors"]] == [
        (2, "conflict", "submission_id"),
        (3, "format_error", "$"),
        (4, "schema_error", "schema_version"),
        (5, "schema_error", "submission_id"),
        (6, "schema_error", "submitted_at"),
        (7, "schema_error", "text"),
        (8, "schema_error", "ai_declaration.tool"),
        (9, "unknown_assignment", "assignment_id"),
        (10, "schema_error", "extra"),
    ]


def test_cli_import_missing_assignments_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    submissions = _write_jsonl(tmp_path / "submissions.jsonl", [])

    exit_code = main(
        [
            "import",
            str(submissions),
            "--assignments",
            str(tmp_path / "missing-assignments.json"),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "Cannot load assignments" in captured.err


def test_cli_import_missing_submission_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assignments = _write_assignments(tmp_path / "assignments.json")

    exit_code = main(
        [
            "import",
            str(tmp_path / "missing-submissions.jsonl"),
            "--assignments",
            str(assignments),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "Cannot read submissions" in captured.err
