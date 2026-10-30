from copy import deepcopy
from dataclasses import replace
from typing import Any

import pytest

from school_lab.acceptance import AcceptanceService, AcceptanceStatus
from school_lab.errors import ErrorCode, UnknownAssignmentError
from school_lab.models import Assignment, Submission
from school_lab.parser import parse_submission
from school_lab.ports import SourceRecord
from school_lab.repositories import InMemoryAssignmentCatalog, InMemorySubmissionRepository


@pytest.fixture
def catalog() -> InMemoryAssignmentCatalog:
    return InMemoryAssignmentCatalog(
        [
            Assignment(
                assignment_id="lab-1",
                allowed_template="def solve():\n    return result\n",
                requirements=("Requirement",),
            )
        ]
    )


@pytest.fixture
def repository() -> InMemorySubmissionRepository:
    return InMemorySubmissionRepository()


@pytest.fixture
def service(
    repository: InMemorySubmissionRepository,
    catalog: InMemoryAssignmentCatalog,
) -> AcceptanceService:
    return AcceptanceService(repository, catalog)


def _submission(raw_submission: dict[str, Any]) -> Submission:
    return parse_submission(raw_submission)


def test_accept_new_submission(
    service: AcceptanceService,
    raw_submission: dict[str, Any],
) -> None:
    submission = _submission(raw_submission)

    result = service.accept(submission)

    assert result.status is AcceptanceStatus.ACCEPTED
    assert result.submission is submission
    assert result.error is None


def test_accept_duplicate_returns_existing(
    service: AcceptanceService,
    raw_submission: dict[str, Any],
) -> None:
    submission = _submission(raw_submission)
    service.accept(submission)

    result = service.accept(_submission(raw_submission))

    assert result.status is AcceptanceStatus.DUPLICATE
    assert result.submission is submission
    assert result.error is None


def test_accept_duplicate_ignores_submitted_at_and_submission_id(
    service: AcceptanceService,
    raw_submission: dict[str, Any],
) -> None:
    original = _submission(raw_submission)
    service.accept(original)
    renamed = replace(original, submitted_at="2026-03-01T12:00:00Z")

    result = service.accept(renamed)

    assert result.status is AcceptanceStatus.DUPLICATE
    assert result.submission.submitted_at == "2026-02-01T10:00:00+03:00"


def test_accept_conflict_preserves_original(
    service: AcceptanceService,
    repository: InMemorySubmissionRepository,
    raw_submission: dict[str, Any],
) -> None:
    original = _submission(raw_submission)
    service.accept(original)
    original_snapshot = deepcopy(original)

    changed_raw = deepcopy(raw_submission)
    changed_raw["text"] = "Completely different explanation."
    result = service.accept(_submission(changed_raw))

    assert result.status is AcceptanceStatus.CONFLICT
    assert result.submission is original
    assert result.error is not None
    assert result.error.code is ErrorCode.CONFLICT
    assert result.error.field == "submission_id"
    assert repository.get(original.submission_id) is original
    assert original == original_snapshot


def test_accept_unknown_assignment(
    service: AcceptanceService,
    raw_submission: dict[str, Any],
) -> None:
    raw_submission["assignment_id"] = "lab-missing"

    with pytest.raises(UnknownAssignmentError) as exc_info:
        service.accept(_submission(raw_submission))

    assert exc_info.value.code is ErrorCode.UNKNOWN_ASSIGNMENT
    assert exc_info.value.field == "assignment_id"


def test_import_source_collects_all_outcomes(
    service: AcceptanceService,
    raw_submission: dict[str, Any],
) -> None:
    duplicate_raw = deepcopy(raw_submission)
    conflict_raw = deepcopy(raw_submission)
    conflict_raw["code"] = "print('different')\n"
    schema_error_raw = deepcopy(raw_submission)
    schema_error_raw["submission_id"] = "sub-schema"
    schema_error_raw["schema_version"] = "1"
    unknown_raw = deepcopy(raw_submission)
    unknown_raw["submission_id"] = "sub-unknown"
    unknown_raw["assignment_id"] = "lab-missing"
    records = [
        SourceRecord(line=1, payload=raw_submission),
        SourceRecord(line=2, payload=duplicate_raw),
        SourceRecord(line=3, payload=conflict_raw),
        SourceRecord(line=4, format_error="Invalid JSON"),
        SourceRecord(line=5, payload=schema_error_raw),
        SourceRecord(line=6, payload=unknown_raw),
    ]

    report = service.import_source(records)

    assert [(entry.line, entry.submission_id) for entry in report.accepted] == [(1, "sub-001")]
    assert [(entry.line, entry.submission_id) for entry in report.duplicate] == [(2, "sub-001")]
    assert [(entry.line, entry.code, entry.field) for entry in report.errors] == [
        (3, ErrorCode.CONFLICT, "submission_id"),
        (4, ErrorCode.FORMAT, "$"),
        (5, ErrorCode.SCHEMA, "schema_version"),
        (6, ErrorCode.UNKNOWN_ASSIGNMENT, "assignment_id"),
    ]


def test_import_source_does_not_store_conflicting_version(
    service: AcceptanceService,
    repository: InMemorySubmissionRepository,
    raw_submission: dict[str, Any],
) -> None:
    conflict_raw = deepcopy(raw_submission)
    conflict_raw["text"] = "Different text."
    records = [
        SourceRecord(line=1, payload=raw_submission),
        SourceRecord(line=2, payload=conflict_raw),
    ]

    service.import_source(records)

    stored = repository.get("sub-001")
    assert stored is not None
    assert stored.text == "Explanation of the solution."
