import json
from pathlib import Path

import pytest

from school_lab.cli import main

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"


def test_cli_analyze_runs_default_registry_on_data(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "analyze",
            str(DATA_DIR / "submissions.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    reports = json.loads(captured.out)
    assert [(report["submission_id"], report["analyzer_id"]) for report in reports] == [
        ("sub-001", "length"),
        ("sub-001", "template"),
        ("sub-002", "length"),
        ("sub-002", "template"),
    ]
    assert all(report["review_required"] is False for report in reports)

    by_key = {(report["submission_id"], report["analyzer_id"]): report for report in reports}

    length_report = by_key[("sub-001", "length")]
    assert "text=1, code=3" in length_report["findings"][0]["explanation"]

    template_report = by_key[("sub-001", "template")]
    similarity = template_report["findings"][0]
    assert similarity["kind"] == "similarity"
    assert similarity["score"] == 1.0
    assert [
        (item["field"], item["start_line"], item["end_line"]) for item in similarity["evidence"]
    ] == [("code", 1, 1), ("code", 2, 2)]
    assert template_report["findings"][1]["kind"] == "rubric_feedback"
    assert template_report["findings"][1]["score"] is None

    partial_report = by_key[("sub-002", "template")]
    assert partial_report["findings"][0]["score"] == 0.5
    assert [
        (item["field"], item["start_line"], item["end_line"])
        for item in partial_report["findings"][0]["evidence"]
    ] == [("code", 1, 1)]


def test_cli_analyze_can_select_one_analyzer(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "analyze",
            str(DATA_DIR / "submissions.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
            "--analyzer",
            "length",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    reports = json.loads(captured.out)
    assert len(reports) == 2
    assert all(report["analyzer_id"] == "length" for report in reports)


def test_cli_analyze_reports_line_errors_and_conflicts(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "analyze",
            str(DATA_DIR / "invalid_submissions.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    reports = json.loads(captured.out)
    assert [(report["submission_id"], report["analyzer_id"]) for report in reports] == [
        ("sub-003", "length"),
        ("sub-003", "template"),
    ]
    assert "line 2: conflict" in captured.err
    assert "line 3: format_error" in captured.err
    assert "line 4: schema_error: schema_version" in captured.err
    assert "line 9: unknown_assignment: assignment_id" in captured.err


def test_cli_analyze_rejects_unknown_analyzer(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "analyze",
            str(tmp_path / "unused.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
            "--analyzer",
            "missing",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "Unknown analyzer: missing" in captured.err


def test_cli_analyze_missing_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "analyze",
            str(tmp_path / "missing.jsonl"),
            "--assignments",
            str(DATA_DIR / "assignments.json"),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "Cannot read submissions" in captured.err
