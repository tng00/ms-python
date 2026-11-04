from dataclasses import FrozenInstanceError, replace
from typing import Any

import pytest

from school_lab.models import AIDeclaration, AnalysisContext, Assignment, Submission
from school_lab.parser import parse_submission


def _submission(raw_submission: dict[str, Any]) -> Submission:
    return parse_submission(raw_submission)


def test_submission_is_frozen(raw_submission: dict[str, Any]) -> None:
    submission = _submission(raw_submission)

    with pytest.raises(FrozenInstanceError):
        submission.text = "changed"  # type: ignore[misc]


def test_nested_ai_declaration_is_frozen(raw_submission: dict[str, Any]) -> None:
    submission = _submission(raw_submission)

    with pytest.raises(FrozenInstanceError):
        submission.ai_declaration.used = True  # type: ignore[misc]


def test_slots_prevent_new_attributes(raw_submission: dict[str, Any]) -> None:
    submission = _submission(raw_submission)

    with pytest.raises(AttributeError):
        submission.extra = "value"  # type: ignore[attr-defined]


def test_assignment_requirements_are_immutable_tuple() -> None:
    assignment = Assignment(
        assignment_id="lab-1",
        allowed_template="def solve():\n    pass\n",
        requirements=("one", "two"),
    )

    assert isinstance(assignment.requirements, tuple)


def test_frozen_models_are_hashable(raw_submission: dict[str, Any]) -> None:
    submission = _submission(raw_submission)

    assert isinstance(hash(submission), int)
    assert isinstance(hash(submission.ai_declaration), int)


def test_dataclass_constructor_does_not_validate_runtime_types(
    raw_submission: dict[str, Any],
) -> None:
    submission = _submission(raw_submission)
    broken = replace(submission, schema_version="1")  # type: ignore[arg-type]

    assert broken.schema_version == "1"


def test_ai_declaration_equality() -> None:
    first = AIDeclaration(used=False, tool=None, purpose=None, verified_by_student=True)
    second = AIDeclaration(used=False, tool=None, purpose=None, verified_by_student=True)

    assert first == second


def test_analysis_context_config_payload(context: AnalysisContext) -> None:
    payload = context.config_payload()

    assert payload == {
        "assignment": {
            "assignment_id": "lab-1",
            "allowed_template": "def solve():\n    return result\n",
            "requirements": ("Requirement",),
        },
        "mode": "baseline",
        "config_version": "1",
    }


def test_analysis_context_config_payload_returns_new_dict(context: AnalysisContext) -> None:
    first = context.config_payload()
    second = context.config_payload()

    assert first == second
    assert first is not second


def test_analysis_context_is_frozen(context: AnalysisContext) -> None:
    with pytest.raises(FrozenInstanceError):
        context.mode = "stub"  # type: ignore[misc]
