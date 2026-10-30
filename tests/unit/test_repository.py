import json
from pathlib import Path
from typing import Any

import pytest

from school_lab.errors import SchemaError
from school_lab.models import Assignment, Submission
from school_lab.parser import parse_submission
from school_lab.repositories import (
    InMemoryAssignmentCatalog,
    InMemorySubmissionRepository,
    load_assignments,
)


def _submission(raw_submission: dict[str, Any]) -> Submission:
    return parse_submission(raw_submission)


def test_repository_add_and_get(raw_submission: dict[str, Any]) -> None:
    repository = InMemorySubmissionRepository()
    submission = _submission(raw_submission)

    repository.add(submission)

    assert repository.get("sub-001") is submission
    assert repository.get("missing") is None


def test_repository_refuses_to_overwrite(raw_submission: dict[str, Any]) -> None:
    repository = InMemorySubmissionRepository()
    submission = _submission(raw_submission)
    repository.add(submission)

    with pytest.raises(ValueError, match="already exists"):
        repository.add(submission)


def test_assignment_catalog_returns_assignments() -> None:
    assignment = Assignment(
        assignment_id="lab-1",
        allowed_template="def solve():\n    pass\n",
        requirements=("Requirement",),
    )
    catalog = InMemoryAssignmentCatalog([assignment])

    assert catalog.get("lab-1") is assignment
    assert catalog.get("missing") is None


def test_load_assignments(tmp_path: Path) -> None:
    path = tmp_path / "assignments.json"
    path.write_text(
        json.dumps(
            [
                {
                    "assignment_id": "lab-1",
                    "allowed_template": "def solve():\n    pass\n",
                    "requirements": ["Requirement"],
                }
            ]
        ),
        encoding="utf-8",
    )

    catalog = load_assignments(path)

    assignment = catalog.get("lab-1")
    assert assignment is not None
    assert assignment.requirements == ("Requirement",)


def test_load_assignments_rejects_invalid_schema(tmp_path: Path) -> None:
    path = tmp_path / "assignments.json"
    path.write_text("{}", encoding="utf-8")

    with pytest.raises(SchemaError):
        load_assignments(path)
