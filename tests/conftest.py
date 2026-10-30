from typing import Any

import pytest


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
