from copy import deepcopy
from typing import Any

import pytest

from school_lab.errors import ErrorCode, SchemaError
from school_lab.models import AIDeclaration
from school_lab.parser import parse_assignments, parse_submission

SUBMISSION_FIELDS = (
    "schema_version",
    "submission_id",
    "student_id",
    "assignment_id",
    "submitted_at",
    "text",
    "code",
    "template_id",
    "ai_declaration",
)


def _schema_error(raw: object) -> SchemaError:
    with pytest.raises(SchemaError) as exc_info:
        parse_submission(raw)
    return exc_info.value


def test_parse_valid_submission(raw_submission: dict[str, Any]) -> None:
    submission = parse_submission(raw_submission)

    assert submission.schema_version == 1
    assert submission.submission_id == "sub-001"
    assert submission.student_id == "student-001"
    assert submission.assignment_id == "lab-1"
    assert submission.submitted_at == "2026-02-01T10:00:00+03:00"
    assert submission.text == "Explanation of the solution."
    assert submission.code == "def solve():\n    return 42\n"
    assert submission.template_id == "tpl-1"
    assert submission.ai_declaration == AIDeclaration(
        used=False,
        tool=None,
        purpose=None,
        verified_by_student=True,
    )


def test_parse_does_not_mutate_input(raw_submission: dict[str, Any]) -> None:
    original = deepcopy(raw_submission)

    parse_submission(raw_submission)

    assert raw_submission == original


def test_parse_invalid_input_does_not_mutate_input(raw_submission: dict[str, Any]) -> None:
    raw_submission["text"] = 123
    original = deepcopy(raw_submission)

    error = _schema_error(raw_submission)

    assert error.field == "text"
    assert raw_submission == original


@pytest.mark.parametrize("field", SUBMISSION_FIELDS)
def test_missing_required_field(raw_submission: dict[str, Any], field: str) -> None:
    del raw_submission[field]

    error = _schema_error(raw_submission)

    assert error.code is ErrorCode.SCHEMA
    assert error.field == field
    assert error.message


def test_unknown_top_level_field(raw_submission: dict[str, Any]) -> None:
    raw_submission["extra"] = True

    error = _schema_error(raw_submission)

    assert error.field == "extra"


@pytest.mark.parametrize("value", [True, False, "1", 2, 1.0, None])
def test_invalid_schema_version(raw_submission: dict[str, Any], value: object) -> None:
    raw_submission["schema_version"] = value

    error = _schema_error(raw_submission)

    assert error.field == "schema_version"


@pytest.mark.parametrize("field", ["submission_id", "student_id", "assignment_id"])
@pytest.mark.parametrize("value", ["", "   ", 123, None])
def test_invalid_identifiers(raw_submission: dict[str, Any], field: str, value: object) -> None:
    raw_submission[field] = value

    error = _schema_error(raw_submission)

    assert error.field == field


def test_identifiers_preserve_original_text(raw_submission: dict[str, Any]) -> None:
    raw_submission["submission_id"] = "  sub-001  "

    submission = parse_submission(raw_submission)

    assert submission.submission_id == "  sub-001  "


@pytest.mark.parametrize(
    "value",
    ["2026-02-01T10:00:00", "2026-02-01", "not-a-date", 1700000000],
)
def test_submitted_at_requires_timezone(raw_submission: dict[str, Any], value: object) -> None:
    raw_submission["submitted_at"] = value

    error = _schema_error(raw_submission)

    assert error.field == "submitted_at"


@pytest.mark.parametrize(
    "value",
    ["2026-02-01T10:00:00Z", "2026-02-01T10:00:00+03:00", "2026-02-01T10:00:00-05:00"],
)
def test_submitted_at_accepts_timezone_aware_values(
    raw_submission: dict[str, Any],
    value: str,
) -> None:
    raw_submission["submitted_at"] = value

    submission = parse_submission(raw_submission)

    assert submission.submitted_at == value


@pytest.mark.parametrize(
    ("text", "code"),
    [("", ""), ("   ", "\n\t"), ("\n", " ")],
)
def test_text_or_code_must_be_non_empty(
    raw_submission: dict[str, Any],
    text: str,
    code: str,
) -> None:
    raw_submission["text"] = text
    raw_submission["code"] = code

    error = _schema_error(raw_submission)

    assert error.field == "text"


@pytest.mark.parametrize("field", ["text", "code"])
def test_text_and_code_must_be_strings(raw_submission: dict[str, Any], field: str) -> None:
    raw_submission[field] = ["not", "a", "string"]

    error = _schema_error(raw_submission)

    assert error.field == field


@pytest.mark.parametrize("value", [None, "tpl-1", "  tpl-1  "])
def test_valid_template_id(raw_submission: dict[str, Any], value: str | None) -> None:
    raw_submission["template_id"] = value

    submission = parse_submission(raw_submission)

    assert submission.template_id == value


@pytest.mark.parametrize("value", ["", "   ", 123])
def test_invalid_template_id(raw_submission: dict[str, Any], value: object) -> None:
    raw_submission["template_id"] = value

    error = _schema_error(raw_submission)

    assert error.field == "template_id"


@pytest.mark.parametrize("value", [None, [], "declaration", 1])
def test_ai_declaration_must_be_object(raw_submission: dict[str, Any], value: object) -> None:
    raw_submission["ai_declaration"] = value

    error = _schema_error(raw_submission)

    assert error.field == "ai_declaration"


def test_ai_declaration_missing_field(raw_submission: dict[str, Any]) -> None:
    del raw_submission["ai_declaration"]["purpose"]

    error = _schema_error(raw_submission)

    assert error.field == "ai_declaration.purpose"


def test_ai_declaration_unknown_field(raw_submission: dict[str, Any]) -> None:
    raw_submission["ai_declaration"]["model"] = "some-model"

    error = _schema_error(raw_submission)

    assert error.field == "ai_declaration.model"


@pytest.mark.parametrize(
    ("field", "value"),
    [("used", "yes"), ("verified_by_student", 1), ("tool", 123), ("purpose", [])],
)
def test_ai_declaration_field_types(
    raw_submission: dict[str, Any],
    field: str,
    value: object,
) -> None:
    raw_submission["ai_declaration"][field] = value

    error = _schema_error(raw_submission)

    assert error.field == f"ai_declaration.{field}"


@pytest.mark.parametrize(
    ("tool", "purpose"),
    [(None, "Explain code"), ("ChatGPT", None), ("   ", "Explain code"), ("ChatGPT", "  ")],
)
def test_ai_declaration_used_true_requires_tool_and_purpose(
    raw_submission: dict[str, Any],
    tool: str | None,
    purpose: str | None,
) -> None:
    raw_submission["ai_declaration"] = {
        "used": True,
        "tool": tool,
        "purpose": purpose,
        "verified_by_student": True,
    }

    error = _schema_error(raw_submission)

    assert error.field in {"ai_declaration.tool", "ai_declaration.purpose"}


def test_ai_declaration_used_true_valid(raw_submission: dict[str, Any]) -> None:
    raw_submission["ai_declaration"] = {
        "used": True,
        "tool": "ChatGPT",
        "purpose": "Clarify syntax",
        "verified_by_student": True,
    }

    submission = parse_submission(raw_submission)

    assert submission.ai_declaration.used is True
    assert submission.ai_declaration.tool == "ChatGPT"
    assert submission.ai_declaration.purpose == "Clarify syntax"


def test_ai_declaration_used_false_allows_empty_strings(raw_submission: dict[str, Any]) -> None:
    raw_submission["ai_declaration"] = {
        "used": False,
        "tool": "",
        "purpose": "",
        "verified_by_student": True,
    }

    submission = parse_submission(raw_submission)

    assert submission.ai_declaration.used is False


@pytest.mark.parametrize("value", [None, [], "text", 42])
def test_submission_must_be_object(value: object) -> None:
    error = _schema_error(value)

    assert error.field == "$"


def test_parse_assignments_valid() -> None:
    raw = [
        {
            "assignment_id": "lab-1",
            "allowed_template": "def solve():\n    pass\n",
            "requirements": ["Requirement one", "Requirement two"],
        }
    ]

    assignments = parse_assignments(raw)

    assert len(assignments) == 1
    assert assignments[0].assignment_id == "lab-1"
    assert assignments[0].requirements == ("Requirement one", "Requirement two")


def test_parse_assignments_does_not_mutate_input() -> None:
    raw = [
        {
            "assignment_id": "lab-1",
            "allowed_template": "def solve():\n    pass\n",
            "requirements": ["Requirement one"],
        }
    ]
    original = deepcopy(raw)

    parse_assignments(raw)

    assert raw == original


@pytest.mark.parametrize(
    ("raw", "expected_field"),
    [
        ({}, "$"),
        ([{"assignment_id": "lab-1"}], "[0].allowed_template"),
        (
            [
                {
                    "assignment_id": "lab-1",
                    "allowed_template": "",
                    "requirements": [],
                },
                {
                    "assignment_id": "lab-1",
                    "allowed_template": "",
                    "requirements": [],
                },
            ],
            "[1].assignment_id",
        ),
        (
            [
                {
                    "assignment_id": "lab-1",
                    "allowed_template": "",
                    "requirements": "not-a-list",
                }
            ],
            "[0].requirements",
        ),
        (
            [
                {
                    "assignment_id": "lab-1",
                    "allowed_template": "",
                    "requirements": ["  "],
                }
            ],
            "[0].requirements[0]",
        ),
        (
            [
                {
                    "assignment_id": "lab-1",
                    "allowed_template": "",
                    "requirements": [],
                    "extra": 1,
                }
            ],
            "[0].extra",
        ),
    ],
)
def test_invalid_assignments(raw: object, expected_field: str) -> None:
    with pytest.raises(SchemaError) as exc_info:
        parse_assignments(raw)

    assert exc_info.value.field == expected_field
