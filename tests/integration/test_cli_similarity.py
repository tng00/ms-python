import json
from pathlib import Path
from typing import Any

import pytest

from school_lab.cli import main

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
CORPUS_PATH = DATA_DIR / "similarity" / "corpus.jsonl"
ASSIGNMENTS_PATH = DATA_DIR / "assignments.json"


def _corpus_code_lines() -> dict[str, int]:
    lines: dict[str, int] = {}
    for line in CORPUS_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        lines[record["submission_id"]] = max(1, len(record["code"].splitlines()))
    return lines


def _submission_record(
    submission_id: str,
    student_id: str,
    assignment_id: str,
    code: str,
) -> dict[str, Any]:
    return {
        "submission_id": submission_id,
        "student_id": student_id,
        "assignment_id": assignment_id,
        "family_id": "fam-cli",
        "split": "tuning",
        "variant": "original",
        "derived_from": None,
        "provenance": "synthetic CLI fixture",
        "code": code,
    }


def test_cli_similarity_token_and_ast_reports(
    capsys: pytest.CaptureFixture[str],
) -> None:
    token_exit = main(
        [
            "similarity",
            str(CORPUS_PATH),
            "--assignments",
            str(ASSIGNMENTS_PATH),
            "--method",
            "token",
            "--top-k",
            "5",
        ]
    )
    token_output = capsys.readouterr()
    assert token_exit == 0
    assert token_output.err == ""
    token_report = json.loads(token_output.out)
    assert token_report["method"] == "token"
    assert token_report["submissions_processed"] == 47
    assert token_report["analyzer_version"] == "2.0.0"
    assert token_report["config_version"] == "lab2-v1"
    assert token_report["review_threshold"] == 0.5
    assert len(token_report["pairs"]) == 5
    scores = [pair["score"] for pair in token_report["pairs"]]
    assert scores == sorted(scores, reverse=True)
    line_counts = _corpus_code_lines()
    for pair in token_report["pairs"]:
        assert pair["left_submission_id"] != pair["right_submission_id"]
        assert pair["assignment_id"] in {"lab-1", "lab-2"}
        assert pair["method"] == "token"
        assert pair["status"] == "ok"
        assert 0.0 <= pair["score"] <= 1.0
        for evidence in pair["evidence"]:
            assert evidence["submission_id"] in {
                pair["left_submission_id"],
                pair["right_submission_id"],
            }
            assert evidence["field"] == "code"
            assert 1 <= evidence["start_line"] <= evidence["end_line"]
            assert evidence["end_line"] <= line_counts[evidence["submission_id"]]

    ast_exit = main(
        [
            "similarity",
            str(CORPUS_PATH),
            "--assignments",
            str(ASSIGNMENTS_PATH),
            "--method",
            "ast",
            "--top-k",
            "5",
            "--threshold",
            "0.8",
            "--config-version",
            "lab2-cli",
        ]
    )
    ast_output = capsys.readouterr()
    assert ast_exit == 0
    assert ast_output.err == ""
    ast_report = json.loads(ast_output.out)
    assert ast_report["method"] == "ast"
    assert ast_report["review_threshold"] == 0.8
    assert ast_report["config_version"] == "lab2-cli"
    assert ast_report["config_hash"] != token_report["config_hash"]
    assert len(ast_report["pairs"]) == 5
    assert all(pair["method"] == "ast" for pair in ast_report["pairs"])


def test_cli_similarity_returns_complete_eligible_pair_set(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "similarity",
            str(CORPUS_PATH),
            "--assignments",
            str(ASSIGNMENTS_PATH),
            "--method",
            "token",
            "--top-k",
            "1000",
        ]
    )
    output = capsys.readouterr()
    assert exit_code == 0
    assert output.err == ""
    report = json.loads(output.out)
    assert report["candidate_pairs_evaluated"] == 661
    assert len(report["pairs"]) == 661
    assert any(pair["status"] == "insufficient_data" for pair in report["pairs"])
    assert all(pair["score"] is None for pair in report["pairs"][-1:])


def test_cli_similarity_excludes_self_same_student_and_other_assignment(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    corpus_path = tmp_path / "corpus.jsonl"
    records = [
        _submission_record("s1", "student-a", "lab-1", "def solve():\n    return 1\n"),
        _submission_record("s2", "student-b", "lab-1", "def solve():\n    return 1\n"),
        _submission_record("s3", "student-a", "lab-1", "def solve():\n    return 1\n"),
        _submission_record("s4", "student-c", "lab-2", "def main():\n    pass\n"),
        _submission_record("s5", "student-d", "lab-2", "def main():\n    pass\n"),
    ]
    corpus_path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )
    exit_code = main(
        [
            "similarity",
            str(corpus_path),
            "--assignments",
            str(ASSIGNMENTS_PATH),
            "--top-k",
            "20",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["submissions_processed"] == 5
    assert report["skipped_same_student_pairs"] == 1
    assert report["revisions"] == [
        {
            "assignment_id": "lab-1",
            "student_id": "student-a",
            "submission_ids": ["s1", "s3"],
        }
    ]
    pairs = report["pairs"]
    assert pairs
    for pair in pairs:
        assert pair["left_submission_id"] != pair["right_submission_id"]
        assert {pair["left_submission_id"], pair["right_submission_id"]} != {"s1", "s3"}
        expected_assignment = (
            "lab-1" if pair["left_submission_id"] in {"s1", "s2", "s3"} else "lab-2"
        )
        assert pair["assignment_id"] == expected_assignment
    pair_ids = {
        frozenset((pair["left_submission_id"], pair["right_submission_id"])) for pair in pairs
    }
    assert pair_ids == {
        frozenset(("s1", "s2")),
        frozenset(("s2", "s3")),
        frozenset(("s4", "s5")),
    }


def test_cli_similarity_invalid_configuration(
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "similarity",
            str(CORPUS_PATH),
            "--assignments",
            str(ASSIGNMENTS_PATH),
            "--threshold",
            "1.5",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "Invalid similarity configuration" in captured.err

    exit_code = main(
        [
            "similarity",
            str(CORPUS_PATH),
            "--assignments",
            str(ASSIGNMENTS_PATH),
            "--top-k",
            "0",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "Invalid similarity configuration" in captured.err


def test_cli_similarity_missing_or_invalid_files(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = main(
        [
            "similarity",
            str(tmp_path / "missing.jsonl"),
            "--assignments",
            str(ASSIGNMENTS_PATH),
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "Cannot read corpus" in captured.err

    bad_corpus = tmp_path / "bad.jsonl"
    bad_corpus.write_text("not-json\n", encoding="utf-8")
    exit_code = main(
        [
            "similarity",
            str(bad_corpus),
            "--assignments",
            str(ASSIGNMENTS_PATH),
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "Invalid corpus" in captured.err

    unknown_corpus = tmp_path / "unknown.jsonl"
    record = _submission_record("s1", "student-a", "missing", "x = 1\n")
    unknown_corpus.write_text(json.dumps(record) + "\n", encoding="utf-8")
    exit_code = main(
        [
            "similarity",
            str(unknown_corpus),
            "--assignments",
            str(ASSIGNMENTS_PATH),
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "Invalid corpus" in captured.err

    exit_code = main(
        [
            "similarity",
            str(CORPUS_PATH),
            "--assignments",
            str(tmp_path / "missing-assignments.json"),
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "Cannot load assignments" in captured.err
