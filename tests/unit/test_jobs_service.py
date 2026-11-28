from dataclasses import replace

import pytest

from school_lab.analysis import AnalysisContext, AnalyzerRegistry
from school_lab.analyzers import LengthAnalyzer, build_default_registry
from school_lab.errors import (
    IdempotencyConflictError,
    JobNotFoundError,
    QueueFullError,
    ReportNotAvailableError,
    SubmissionNotFoundError,
)
from school_lab.hashing import sha256_hex, submission_hash
from school_lab.jobs.service import JobService
from school_lab.models import AIDeclaration, Assignment, JobStatus, Submission
from school_lab.repositories import InMemoryAssignmentCatalog, InMemorySubmissionRepository


def make_submission(
    submission_id: str = "sub-1",
    student_id: str = "student-1",
    assignment_id: str = "lab-1",
    code: str = "def solve():\n    return 1\n",
) -> Submission:
    return Submission(
        schema_version=1,
        submission_id=submission_id,
        student_id=student_id,
        assignment_id=assignment_id,
        submitted_at="2026-05-01T10:00:00+03:00",
        text="Explanation",
        code=code,
        template_id=None,
        ai_declaration=AIDeclaration(
            used=False,
            tool=None,
            purpose=None,
            verified_by_student=True,
        ),
    )


@pytest.fixture
def assignment() -> Assignment:
    return Assignment(
        assignment_id="lab-1",
        allowed_template="def solve():\n    return result\n",
        requirements=("Requirement",),
    )


@pytest.fixture
def repository(assignment: Assignment) -> InMemorySubmissionRepository:
    repo = InMemorySubmissionRepository()
    repo.add(make_submission())
    return repo


@pytest.fixture
def catalog(assignment: Assignment) -> InMemoryAssignmentCatalog:
    return InMemoryAssignmentCatalog([assignment])


@pytest.fixture
def service(
    repository: InMemorySubmissionRepository,
    catalog: InMemoryAssignmentCatalog,
) -> JobService:
    return JobService(repository, catalog, build_default_registry(), queue_limit=4)


def test_enqueue_is_idempotent_and_persists_hashes(
    service: JobService,
    repository: InMemorySubmissionRepository,
    catalog: InMemoryAssignmentCatalog,
) -> None:
    submission = repository.get("sub-1")
    assert submission is not None
    context = AnalysisContext(assignment=catalog.get("lab-1"))  # type: ignore[arg-type]

    first = service.enqueue_analysis("sub-1", "length", "key-1")
    second = service.enqueue_analysis("sub-1", "length", "key-1")

    assert first.created is True
    assert second.created is False
    assert second.job == first.job
    job = first.job
    assert job.status is JobStatus.QUEUED
    assert job.attempt_no == 1
    assert job.submission_hash == submission_hash(submission)
    assert job.config_hash == sha256_hex(context.config_payload())
    assert job.created_at
    assert job.started_at is None
    assert job.finished_at is None
    assert repository.get_job(job.job_id) == job


def test_idempotency_conflict_keeps_original_job(
    service: JobService,
    repository: InMemorySubmissionRepository,
) -> None:
    first = service.enqueue_analysis("sub-1", "length", "key-1")

    with pytest.raises(IdempotencyConflictError) as exc_info:
        service.enqueue_analysis("sub-1", "length", "key-1", config_version="2")

    assert exc_info.value.field == "idempotency_key"
    assert repository.get_job(first.job.job_id) == first.job
    assert len(repository.list_jobs()) == 1


def test_queue_limit_rejects_without_changing_submission(
    repository: InMemorySubmissionRepository,
    catalog: InMemoryAssignmentCatalog,
) -> None:
    service = JobService(repository, catalog, build_default_registry(), queue_limit=2)
    original = repository.get("sub-1")
    assert original is not None
    service.enqueue_analysis("sub-1", "length", "key-1")
    second = service.enqueue_analysis("sub-1", "length", "key-2")

    with pytest.raises(QueueFullError):
        service.enqueue_analysis("sub-1", "length", "key-3")

    assert repository.get("sub-1") is original
    assert len(repository.list_jobs()) == 2
    assert service.enqueue_analysis("sub-1", "length", "key-2").job == second.job
    service.cancel_job(second.job.job_id)
    third = service.enqueue_analysis("sub-1", "length", "key-3")
    assert third.created is True


def test_repeat_after_failed_uses_new_key_and_new_attempt(
    service: JobService,
    repository: InMemorySubmissionRepository,
) -> None:
    first = service.enqueue_analysis("sub-1", "length", "key-1")
    running = service.mark_running(first.job.job_id)
    assert running is not None
    failed = service.fail_job(first.job.job_id, "adapter_error", "controlled boom")
    assert failed is not None
    assert failed.status is JobStatus.FAILED

    same = service.enqueue_analysis("sub-1", "length", "key-1")
    retry = service.enqueue_analysis("sub-1", "length", "key-2")

    assert same.created is False
    assert same.job.status is JobStatus.FAILED
    assert retry.created is True
    assert retry.job.attempt_no == 2
    assert {job.job_id for job in repository.list_jobs()} == {
        first.job.job_id,
        retry.job.job_id,
    }


def test_cancellation_and_recovery_transitions(
    service: JobService,
) -> None:
    queued = service.enqueue_analysis("sub-1", "length", "key-1").job
    cancelled = service.cancel_job(queued.job_id)
    assert cancelled.status is JobStatus.CANCELLED
    assert cancelled.finished_at
    assert cancelled.error_code == "cancelled"
    assert service.cancel_job(queued.job_id) == cancelled

    second = service.enqueue_analysis("sub-1", "length", "key-2").job
    running = service.mark_running(second.job_id)
    assert running is not None
    recovered = service.recover_incomplete_jobs()
    assert len(recovered) == 1
    assert recovered[0].status is JobStatus.FAILED
    assert recovered[0].error_code == "interrupted"
    assert recovered[0].finished_at
    assert recovered[0].started_at == running.started_at
    assert service.recover_incomplete_jobs() == ()


def test_recovery_leaves_queued_jobs_pending(service: JobService) -> None:
    queued = service.enqueue_analysis("sub-1", "length", "key-1").job

    assert service.recover_incomplete_jobs() == ()
    assert service.get_job(queued.job_id).status is JobStatus.QUEUED


def test_successful_report_is_available_and_matches_job(
    service: JobService,
    repository: InMemorySubmissionRepository,
    catalog: InMemoryAssignmentCatalog,
) -> None:
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    service.mark_running(job.job_id)
    submission = repository.get("sub-1")
    context = AnalysisContext(assignment=catalog.get("lab-1"))  # type: ignore[arg-type]
    assert submission is not None
    report = LengthAnalyzer().analyze(submission, context)

    completed = service.complete_job(job.job_id, report)

    assert completed is not None
    assert completed.status is JobStatus.SUCCEEDED
    assert service.get_report(job.job_id) == report
    failed_job = service.enqueue_analysis("sub-1", "length", "key-2").job
    service.mark_running(failed_job.job_id)
    service.fail_job(failed_job.job_id, "adapter_error", "boom")
    with pytest.raises(ReportNotAvailableError):
        service.get_report(failed_job.job_id)


def test_get_job_and_missing_submission_errors(service: JobService) -> None:
    with pytest.raises(JobNotFoundError):
        service.get_job("missing")
    with pytest.raises(SubmissionNotFoundError):
        service.enqueue_analysis("missing", "length", "key-1")
    with pytest.raises(ValueError, match="idempotency_key"):
        service.enqueue_analysis("sub-1", "length", "   ")
    with pytest.raises(ValueError, match="mode"):
        service.enqueue_analysis("sub-1", "length", "key-1", mode="other")


def test_job_service_rejects_invalid_queue_limit(
    repository: InMemorySubmissionRepository,
    catalog: InMemoryAssignmentCatalog,
) -> None:
    registry: AnalyzerRegistry = build_default_registry()
    with pytest.raises(ValueError, match="queue_limit"):
        JobService(repository, catalog, registry, queue_limit=0)
    with pytest.raises(ValueError, match="queue_limit"):
        JobService(repository, catalog, registry, queue_limit=True)  # type: ignore[arg-type]


def test_job_attempt_series_is_scoped_by_config(
    service: JobService,
) -> None:
    first = service.enqueue_analysis("sub-1", "length", "key-1").job
    changed = service.enqueue_analysis("sub-1", "length", "key-2", config_version="2").job
    assert first.attempt_no == 1
    assert changed.attempt_no == 1
    same_config = service.enqueue_analysis("sub-1", "length", "key-3").job
    assert same_config.attempt_no == 2


def test_complete_job_refuses_terminal_job(
    service: JobService,
    repository: InMemorySubmissionRepository,
    catalog: InMemoryAssignmentCatalog,
) -> None:
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    service.cancel_job(job.job_id)
    submission = repository.get("sub-1")
    assert submission is not None
    report = LengthAnalyzer().analyze(
        submission,
        AnalysisContext(assignment=catalog.get("lab-1")),  # type: ignore[arg-type]
    )
    assert service.complete_job(job.job_id, report) is None
    assert service.get_job(job.job_id).status is JobStatus.CANCELLED


def test_analysis_job_input_is_validated() -> None:
    with pytest.raises(ValueError, match="attempt_no"):
        service_job = service_job_factory(attempt_no=0)
        _ = service_job
    with pytest.raises(ValueError, match="status"):
        service_job_factory(status="mystery")
    with pytest.raises(ValueError, match="job_id"):
        service_job_factory(job_id=" ")


def service_job_factory(**overrides: object) -> object:
    from school_lab.models import AnalysisJob

    payload: dict[str, object] = {
        "job_id": "job-1",
        "submission_id": "sub-1",
        "submission_hash": "a" * 64,
        "analyzer_id": "length",
        "config_hash": "b" * 64,
        "status": JobStatus.QUEUED,
        "attempt_no": 1,
        "created_at": "2026-05-01T10:00:00+00:00",
    }
    payload.update(overrides)
    return AnalysisJob(**payload)  # type: ignore[arg-type]


def test_cancel_running_job_records_time_and_message(service: JobService) -> None:
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    running = service.mark_running(job.job_id)
    assert running is not None

    cancelled = service.cancel_job(job.job_id)

    assert cancelled.status is JobStatus.CANCELLED
    assert cancelled.error_message == "Cancelled during execution"
    assert cancelled.started_at == running.started_at
    assert cancelled.finished_at


def test_mark_running_is_idempotent_for_terminal_state(service: JobService) -> None:
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    service.cancel_job(job.job_id)
    assert service.mark_running(job.job_id) is None
    assert service.fail_job(job.job_id, "adapter_error", "late") is None
    assert service.timeout_job(job.job_id, 1.0) is None


def test_repository_submission_hash_is_used_by_enqueue(service: JobService) -> None:
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    assert job.submission_hash == submission_hash(make_submission())
    assert job.mode == "baseline"
    assert job.config_version == "1"


def test_service_catalog_and_queue_limit_properties(service: JobService) -> None:
    assert service.queue_limit == 4
    assert service.catalog.get("lab-1") is not None


def test_replacing_job_keeps_immutable_fields(service: JobService) -> None:
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    with pytest.raises(ValueError, match="immutable"):
        service.repository.update_job(replace(job, analyzer_id="template"))
