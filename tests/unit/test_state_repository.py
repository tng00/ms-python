import sqlite3

import pytest

from school_lab.analysis import AnalyzerRegistry, build_report
from school_lab.analyzers import build_default_registry
from school_lab.hashing import sha256_hex, submission_hash
from school_lab.jobs.service import JobService
from school_lab.models import (
    AIDeclaration,
    AnalysisContext,
    AnalysisJob,
    AnalysisReport,
    Assignment,
    Evidence,
    Finding,
    JobStatus,
    Submission,
)
from school_lab.repositories import (
    InMemoryAssignmentCatalog,
    InMemorySubmissionRepository,
)
from school_lab.sqlite_state import SCHEMA_VERSION, SQLiteStateRepository


@pytest.fixture(params=["memory", "sqlite"])
def repository(
    request: pytest.FixtureRequest, tmp_path
) -> InMemorySubmissionRepository | SQLiteStateRepository:
    if request.param == "memory":
        repo: InMemorySubmissionRepository | SQLiteStateRepository = InMemorySubmissionRepository()
    else:
        repo = SQLiteStateRepository(tmp_path / "state.db")
    try:
        yield repo
    finally:
        repo.close()


def _submission(submission_id: str = "sub-001") -> Submission:
    return Submission(
        schema_version=1,
        submission_id=submission_id,
        student_id="student-001",
        assignment_id="lab-1",
        submitted_at="2026-05-01T10:00:00+00:00",
        text="Explanation of the solution.",
        code="def solve():\n    return 42\n",
        template_id="tpl-1",
        ai_declaration=AIDeclaration(
            used=False,
            tool=None,
            purpose=None,
            verified_by_student=True,
        ),
    )


def _context() -> AnalysisContext:
    return AnalysisContext(
        assignment=Assignment(
            assignment_id="lab-1",
            allowed_template="def solve():\n    return result\n",
            requirements=("Requirement",),
        )
    )


def _job(
    submission: Submission,
    context: AnalysisContext,
    *,
    job_id: str = "job-1",
    attempt_no: int = 1,
    status: JobStatus = JobStatus.QUEUED,
    created_at: str = "2026-05-01T10:01:00+00:00",
) -> AnalysisJob:
    return AnalysisJob(
        job_id=job_id,
        submission_id=submission.submission_id,
        submission_hash=submission_hash(submission),
        analyzer_id="length",
        config_hash=sha256_hex(context.config_payload()),
        status=status,
        attempt_no=attempt_no,
        created_at=created_at,
    )


def _report(
    submission: Submission,
    context: AnalysisContext,
) -> AnalysisReport:
    return build_report(
        submission=submission,
        context=context,
        analyzer_id="length",
        analyzer_version="1.0.0",
        findings=(
            Finding(
                kind="similarity",
                score=0.75,
                evidence=(
                    Evidence(
                        submission_id=submission.submission_id,
                        field="code",
                        start_line=1,
                        end_line=2,
                    ),
                ),
                explanation="Contract evidence round trip.",
            ),
        ),
        review_required=True,
    )


def test_submission_round_trip_and_immutable_version(
    repository: InMemorySubmissionRepository | SQLiteStateRepository,
) -> None:
    submission = _submission()

    repository.add(submission)

    assert repository.get(submission.submission_id) == submission
    assert repository.get("missing") is None
    with pytest.raises(ValueError, match="already exists"):
        repository.add(submission)
    assert repository.get(submission.submission_id) == submission


def test_job_history_idempotency_and_filters(
    repository: InMemorySubmissionRepository | SQLiteStateRepository,
) -> None:
    submission = _submission()
    context = _context()
    repository.add(submission)
    first = _job(submission, context)
    repository.add_job(first, idempotency_key="key-1", request_hash="a" * 64)

    assert repository.get_job(first.job_id) == first
    assert repository.get_job_by_idempotency_key("key-1") == first
    assert repository.get_job_by_idempotency_key("missing") is None
    assert (
        repository.next_attempt_no(
            submission.submission_id,
            first.analyzer_id,
            first.config_hash,
        )
        == 2
    )

    running = _job(
        submission,
        context,
        job_id="job-2",
        attempt_no=2,
        created_at="2026-05-01T10:02:00+00:00",
    )
    running = AnalysisJob(
        job_id=running.job_id,
        submission_id=running.submission_id,
        submission_hash=running.submission_hash,
        analyzer_id=running.analyzer_id,
        config_hash=running.config_hash,
        status=JobStatus.RUNNING,
        attempt_no=running.attempt_no,
        created_at=running.created_at,
        started_at="2026-05-01T10:02:01+00:00",
        mode=running.mode,
        config_version=running.config_version,
    )
    repository.add_job(running, idempotency_key="key-2", request_hash="b" * 64)

    assert repository.list_jobs(status=JobStatus.QUEUED) == (first,)
    assert repository.list_jobs(status=JobStatus.RUNNING) == (running,)
    assert repository.list_jobs(submission_id=submission.submission_id) == (first, running)
    assert repository.count_jobs(JobStatus.QUEUED) == 1
    assert repository.count_jobs(JobStatus.RUNNING) == 1
    assert repository.count_jobs(JobStatus.SUCCEEDED) == 0


def test_job_rejects_duplicate_attempt_and_missing_submission(
    repository: InMemorySubmissionRepository | SQLiteStateRepository,
) -> None:
    submission = _submission()
    context = _context()
    repository.add(submission)
    job = _job(submission, context)
    repository.add_job(job, idempotency_key="key-1", request_hash="a" * 64)

    with pytest.raises(ValueError, match="already exists"):
        repository.add_job(job, idempotency_key="key-2", request_hash="b" * 64)
    duplicate = _job(submission, context, job_id="job-2")
    with pytest.raises(ValueError, match="Attempt 1 already exists"):
        repository.add_job(duplicate, idempotency_key="key-3", request_hash="c" * 64)
    missing = _job(_submission("sub-missing"), context, job_id="job-3")
    with pytest.raises(ValueError, match="does not exist"):
        repository.add_job(missing, idempotency_key="key-4", request_hash="d" * 64)
    with pytest.raises(ValueError, match="idempotency_key"):
        repository.add_job(job, idempotency_key=" ", request_hash="e" * 64)


def test_job_update_preserves_immutable_fields(
    repository: InMemorySubmissionRepository | SQLiteStateRepository,
) -> None:
    submission = _submission()
    context = _context()
    repository.add(submission)
    job = _job(submission, context)
    repository.add_job(job, idempotency_key="key-1", request_hash="a" * 64)

    changed = AnalysisJob(
        job_id=job.job_id,
        submission_id=job.submission_id,
        submission_hash=job.submission_hash,
        analyzer_id="template",
        config_hash=job.config_hash,
        status=JobStatus.RUNNING,
        attempt_no=job.attempt_no,
        created_at=job.created_at,
        started_at="2026-05-01T10:02:00+00:00",
    )
    with pytest.raises(ValueError, match="immutable"):
        repository.update_job(changed)

    updated = AnalysisJob(
        job_id=job.job_id,
        submission_id=job.submission_id,
        submission_hash=job.submission_hash,
        analyzer_id=job.analyzer_id,
        config_hash=job.config_hash,
        status=JobStatus.RUNNING,
        attempt_no=job.attempt_no,
        created_at=job.created_at,
        started_at="2026-05-01T10:02:00+00:00",
    )
    repository.update_job(updated)
    assert repository.get_job(job.job_id) == updated


def test_report_round_trip_preserves_evidence(
    repository: InMemorySubmissionRepository | SQLiteStateRepository,
) -> None:
    submission = _submission()
    context = _context()
    repository.add(submission)
    job = _job(submission, context)
    repository.add_job(job, idempotency_key="key-1", request_hash="a" * 64)
    report = _report(submission, context)

    repository.save_report(job.job_id, report)

    assert repository.get_report(job.job_id) == report
    with pytest.raises(ValueError, match="already exists"):
        repository.save_report(job.job_id, report)
    with pytest.raises(ValueError, match="does not exist"):
        repository.save_report("missing", report)


def test_report_rejects_payload_that_does_not_match_job(
    repository: InMemorySubmissionRepository | SQLiteStateRepository,
) -> None:
    submission = _submission()
    context = _context()
    repository.add(submission)
    job = _job(submission, context)
    repository.add_job(job, idempotency_key="key-1", request_hash="a" * 64)
    mismatched = build_report(
        submission=_submission("sub-other"),
        context=context,
        analyzer_id="length",
        analyzer_version="1.0.0",
        findings=(
            Finding(
                kind="rubric_feedback",
                score=None,
                evidence=(),
                explanation="Mismatched report.",
            ),
        ),
    )

    with pytest.raises(ValueError, match="does not match"):
        repository.save_report(job.job_id, mismatched)
    assert repository.get_report(job.job_id) is None


def test_transaction_rolls_back_all_writes(
    repository: InMemorySubmissionRepository | SQLiteStateRepository,
) -> None:
    submission = _submission("sub-rollback")
    with pytest.raises(RuntimeError, match="boom"), repository.transaction():
        repository.add(submission)
        raise RuntimeError("boom")

    assert repository.get(submission.submission_id) is None


def test_sqlite_failed_begin_does_not_leak_transaction_depth(tmp_path) -> None:
    path = tmp_path / "state.db"
    repository = SQLiteStateRepository(path)
    blocker = sqlite3.connect(path)
    try:
        repository._connection.execute("PRAGMA busy_timeout = 20")
        blocker.execute("BEGIN EXCLUSIVE")
        with (
            pytest.raises(sqlite3.OperationalError, match="locked"),
            repository.transaction(),
        ):
            pass
        assert repository._depth == 0
        blocker.rollback()

        submission = _submission("sub-after-lock")
        with pytest.raises(RuntimeError, match="rollback"), repository.transaction():
            repository.add(submission)
            raise RuntimeError("rollback")
        assert repository.get(submission.submission_id) is None
        assert repository._depth == 0
    finally:
        blocker.close()
        repository.close()


def test_service_completion_rolls_back_when_report_save_fails(
    repository: InMemorySubmissionRepository | SQLiteStateRepository,
) -> None:
    submission = _submission()
    context = _context()
    repository.add(submission)
    catalog = InMemoryAssignmentCatalog([context.assignment])
    registry: AnalyzerRegistry = build_default_registry()
    service = JobService(repository, catalog, registry)
    job = service.enqueue_analysis(submission.submission_id, "length", "key-1").job
    running = service.mark_running(job.job_id)
    assert running is not None

    report = _report(submission, context)
    broken = AnalysisReport(
        report_id=report.report_id,
        submission_id=report.submission_id,
        submission_hash="0" * 64,
        analyzer_id=report.analyzer_id,
        analyzer_version=report.analyzer_version,
        config_hash=report.config_hash,
        findings=report.findings,
        created_at=report.created_at,
        review_required=report.review_required,
    )
    with pytest.raises(ValueError, match="does not match"):
        service.complete_job(job.job_id, broken)

    assert service.get_job(job.job_id).status is JobStatus.RUNNING
    assert repository.get_report(job.job_id) is None


def test_sqlite_persists_state_after_reopen(tmp_path) -> None:
    path = tmp_path / "state.db"
    submission = _submission()
    context = _context()
    first = SQLiteStateRepository(path)
    first.add(submission)
    job = _job(submission, context)
    first.add_job(job, idempotency_key="key-1", request_hash="a" * 64)
    report = _report(submission, context)
    first.save_report(job.job_id, report)
    first.close()

    second = SQLiteStateRepository(path)
    try:
        assert second.path == str(path)
        assert second.get(submission.submission_id) == submission
        assert second.get_job(job.job_id) == job
        assert second.get_job_by_idempotency_key("key-1") == job
        assert second.get_report(job.job_id) == report
        assert (
            second.next_attempt_no(
                submission.submission_id,
                job.analyzer_id,
                job.config_hash,
            )
            == 2
        )
    finally:
        second.close()


def test_sqlite_rejects_unknown_schema_version(tmp_path) -> None:
    path = tmp_path / "state.db"
    repository = SQLiteStateRepository(path)
    repository.close()
    import sqlite3

    connection = sqlite3.connect(path)
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    connection.close()

    with pytest.raises(RuntimeError, match="Unsupported state database schema"):
        SQLiteStateRepository(path)
