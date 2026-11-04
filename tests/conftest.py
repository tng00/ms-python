from typing import Any

import pytest

from school_lab.models import AnalysisContext, Assignment, Submission
from school_lab.parser import parse_submission


@pytest.fixture
def raw_submission() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "submission_id": "sub-001",
        "student_id": "student-001",
        "assignment_id": "lab-1",
        "submitted_at": "2026-02-01T10:00:00+03:00",
        "text": "Explanation of the solution.",
        "code": "def solve():\n    return 42\n",
        "template_id": "tpl-1",
        "ai_declaration": {
            "used": False,
            "tool": None,
            "purpose": None,
            "verified_by_student": True,
        },
    }


@pytest.fixture
def submission(raw_submission: dict[str, Any]) -> Submission:
    return parse_submission(raw_submission)


@pytest.fixture
def context() -> AnalysisContext:
    return AnalysisContext(
        assignment=Assignment(
            assignment_id="lab-1",
            allowed_template="def solve():\n    return result\n",
            requirements=("Requirement",),
        )
    )
