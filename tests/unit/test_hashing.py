from dataclasses import replace
from typing import Any

from school_lab.hashing import canonical_json, submission_hash, submission_payload
from school_lab.models import AIDeclaration, Submission
from school_lab.parser import parse_submission


def _submission(raw_submission: dict[str, Any]) -> Submission:
    return parse_submission(raw_submission)


def test_canonical_json_sorts_keys_and_removes_spaces() -> None:
    first = canonical_json({"b": 1, "a": {"d": None, "c": "value"}})
    second = canonical_json({"a": {"c": "value", "d": None}, "b": 1})

    assert first == second
    assert first == b'{"a":{"c":"value","d":null},"b":1}'


def test_submission_hash_is_stable_sha256(raw_submission: dict[str, Any]) -> None:
    submission = _submission(raw_submission)

    first = submission_hash(submission)
    second = submission_hash(submission)

    assert first == second
    assert len(first) == 64
    assert first == submission_hash(submission)


def test_submission_hash_ignores_submission_id_and_submitted_at(
    raw_submission: dict[str, Any],
) -> None:
    submission = _submission(raw_submission)
    renamed = replace(
        submission,
        submission_id="sub-other",
        submitted_at="2026-03-01T12:00:00Z",
    )

    assert submission_hash(submission) == submission_hash(renamed)


def test_submission_hash_changes_with_content(raw_submission: dict[str, Any]) -> None:
    submission = _submission(raw_submission)

    changed_code = replace(submission, code="print('changed')\n")
    changed_declaration = replace(
        submission,
        ai_declaration=AIDeclaration(
            used=True,
            tool="ChatGPT",
            purpose="Clarify syntax",
            verified_by_student=True,
        ),
    )

    assert submission_hash(submission) != submission_hash(changed_code)
    assert submission_hash(submission) != submission_hash(changed_declaration)


def test_submission_payload_excludes_identifier_and_timestamp(
    raw_submission: dict[str, Any],
) -> None:
    submission = _submission(raw_submission)

    payload = submission_payload(submission)

    assert "submission_id" not in payload
    assert "submitted_at" not in payload
    assert payload["assignment_id"] == "lab-1"
