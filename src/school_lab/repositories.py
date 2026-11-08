"""In-memory repositories and loading of the assignment catalog."""

import json
from collections.abc import Iterable
from pathlib import Path

from school_lab.models import Assignment, Submission
from school_lab.parser import parse_assignments


class InMemorySubmissionRepository:
    def __init__(self) -> None:
        self._items: dict[str, Submission] = {}

    def get(self, submission_id: str) -> Submission | None:
        return self._items.get(submission_id)

    def add(self, submission: Submission) -> None:
        if submission.submission_id in self._items:
            raise ValueError(f"Submission {submission.submission_id!r} already exists")
        self._items[submission.submission_id] = submission


class InMemoryAssignmentCatalog:
    def __init__(self, assignments: Iterable[Assignment] = ()) -> None:
        self._items = {assignment.assignment_id: assignment for assignment in assignments}

    def get(self, assignment_id: str) -> Assignment | None:
        return self._items.get(assignment_id)

    def values(self) -> tuple[Assignment, ...]:
        return tuple(self._items.values())


def load_assignments(path: Path) -> InMemoryAssignmentCatalog:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return InMemoryAssignmentCatalog(parse_assignments(raw))
