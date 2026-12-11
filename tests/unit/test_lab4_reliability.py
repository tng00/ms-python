import io
import json
import random
import sqlite3
import threading
import time

from school_lab.analysis import AnalysisService, AnalyzerRegistry, build_report
from school_lab.analyzers import LengthAnalyzer
from school_lab.errors import (
    DependencyUnavailableError,
    PermanentAnalyzerError,
    TransientAnalyzerError,
)
from school_lab.jobs.diagnostics import build_diagnostics
from school_lab.jobs.executor import AnalysisJobExecutor
from school_lab.jobs.retry import RetryPolicy
from school_lab.jobs.service import JobService
from school_lab.models import (
    AIDeclaration,
    AnalysisContext,
    AnalysisReport,
    Assignment,
    Finding,
    JobStatus,
    Submission,
)
from school_lab.observability import configure_logging
from school_lab.repositories import (
    InMemoryAssignmentCatalog,
    InMemorySubmissionRepository,
)
from school_lab.sqlite_state import SCHEMA_VERSION, SQLiteStateRepository


def _submission(
    submission_id: str = "sub-1", code: str = "def solve():\n    return 1\n"
) -> Submission:
    return Submission(
        schema_version=1,
        submission_id=submission_id,
        student_id="student-1",
        assignment_id="lab-1",
        submitted_at="2026-06-01T10:00:00+00:00",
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


def _catalog() -> InMemoryAssignmentCatalog:
    return InMemoryAssignmentCatalog(
        [
            Assignment(
                assignment_id="lab-1",
                allowed_template="def solve():\n    return result\n",
                requirements=("Requirement",),
            )
        ]
    )


def _report(submission: Submission, assignment: Assignment) -> AnalysisReport:
    return build_report(
        submission=submission,
        context=AnalysisContext(assignment=assignment),
        analyzer_id="length",
        analyzer_version="1.0.0",
        findings=(
            Finding(
                kind="rubric_feedback",
                score=None,
                evidence=(),
                explanation="ok",
            ),
        ),
    )


def test_retry_policy_backoff_and_jitter_are_deterministic() -> None:
    policy = RetryPolicy(base_delay=0.5, factor=2.0, jitter=0.1)
    first = policy.delay(1, random.Random(7))
    assert first == policy.delay(1, random.Random(7))
    assert 0.5 <= first <= 0.55
    second = policy.delay(2, random.Random(7))
    assert 1.0 <= second <= 1.1


class RecordingRetryPolicy:
    def __init__(self) -> None:
        self.attempts: list[int] = []

    def delay(self, attempt_no: int, rng: random.Random) -> float:
        self.attempts.append(attempt_no)
        return 0.0


def test_transient_failure_retries_with_limit_and_preserves_history() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(_submission())
    calls = 0

    class FlakyAnalyzer:
        analyzer_id = "flaky"
        analyzer_version = "1.0.0"

        def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise TransientAnalyzerError("temporary dependency outage")
            return build_report(
                submission=submission,
                context=context,
                analyzer_id=self.analyzer_id,
                analyzer_version=self.analyzer_version,
                findings=(
                    Finding(
                        kind="rubric_feedback",
                        score=None,
                        evidence=(),
                        explanation="recovered",
                    ),
                ),
            )

    registry = AnalyzerRegistry()
    registry.register("flaky", FlakyAnalyzer)
    service = JobService(repository, _catalog(), registry, max_attempts=3)
    job = service.enqueue_analysis("sub-1", "flaky", "key-1", correlation_id="corr-1").job
    policy = RecordingRetryPolicy()
    with AnalysisJobExecutor(
        service,
        registry,
        retry_policy=policy,  # type: ignore[arg-type]
        rng=random.Random(1),
    ) as executor:
        results = executor.run_queued([job.job_id])

    jobs = repository.list_jobs()
    assert [item.status for item in jobs] == [
        JobStatus.FAILED,
        JobStatus.FAILED,
        JobStatus.SUCCEEDED,
    ]
    assert [item.error_code for item in jobs] == [
        "transient_error",
        "transient_error",
        None,
    ]
    assert [item.retry_of_job_id for item in jobs] == [None, jobs[0].job_id, jobs[1].job_id]
    assert all(item.correlation_id == "corr-1" for item in jobs)
    assert len(results) == 3
    assert policy.attempts == [1, 2]
    assert repository.get_report(jobs[0].job_id) is None
    assert repository.get_report(jobs[1].job_id) is None
    assert repository.get_report(jobs[2].job_id) is not None
    diagnostics = build_diagnostics(repository)
    assert all(item["manual_review_required"] is False for item in diagnostics["failed_jobs"])


def test_exhausted_transient_retries_end_with_failed_job() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(_submission())

    class UnavailableAnalyzer:
        analyzer_id = "unavailable"
        analyzer_version = "2.0.0"

        def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
            raise DependencyUnavailableError("model endpoint is unavailable")

    registry = AnalyzerRegistry()
    registry.register("unavailable", UnavailableAnalyzer)
    service = JobService(repository, _catalog(), registry, max_attempts=2)
    job = service.enqueue_analysis("sub-1", "unavailable", "key-1").job
    with AnalysisJobExecutor(
        service,
        registry,
        retry_policy=RetryPolicy(base_delay=0.0, jitter=0.0),
    ) as executor:
        executor.run_queued([job.job_id])

    jobs = repository.list_jobs()
    assert len(jobs) == 2
    assert all(item.status is JobStatus.FAILED for item in jobs)
    assert all(item.error_type == "transient" for item in jobs)
    assert all(repository.get_report(item.job_id) is None for item in jobs)
    diagnostics = build_diagnostics(repository)
    assert diagnostics["retry_count"] == 1
    assert diagnostics["status_counts"]["failed"] == 2
    assert [item["manual_review_required"] for item in diagnostics["failed_jobs"]] == [
        False,
        True,
    ]


def test_analyzer_timeout_error_is_retried_as_transient() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(_submission())
    calls = 0

    class TimeoutThenSuccess:
        analyzer_id = "timeout-once"
        analyzer_version = "1.0.0"

        def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise TimeoutError("temporary timeout")
            return build_report(
                submission=submission,
                context=context,
                analyzer_id=self.analyzer_id,
                analyzer_version=self.analyzer_version,
                findings=(
                    Finding(
                        kind="rubric_feedback",
                        score=None,
                        evidence=(),
                        explanation="recovered after timeout",
                    ),
                ),
            )

    registry = AnalyzerRegistry()
    registry.register("timeout-once", TimeoutThenSuccess)
    service = JobService(repository, _catalog(), registry, max_attempts=2)
    job = service.enqueue_analysis("sub-1", "timeout-once", "key-timeout").job
    with AnalysisJobExecutor(
        service,
        registry,
        retry_policy=RetryPolicy(base_delay=0.0, jitter=0.0),
    ) as executor:
        results = executor.run_queued([job.job_id])

    jobs = repository.list_jobs()
    assert [item.status for item in jobs] == [JobStatus.FAILED, JobStatus.SUCCEEDED]
    assert jobs[0].error_code == "transient_error"
    assert jobs[0].error_type == "transient"
    assert jobs[1].retry_of_job_id == jobs[0].job_id
    assert results[-1].status is JobStatus.SUCCEEDED


def test_retry_respects_queue_limit_when_other_jobs_wait() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(_submission("sub-1"))
    repository.add(_submission("sub-2"))
    started = threading.Event()
    release = threading.Event()

    class GatedTransient:
        analyzer_id = "gated-transient"
        analyzer_version = "1.0.0"

        def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
            started.set()
            if not release.wait(timeout=5.0):
                raise RuntimeError("test release was not set")
            raise DependencyUnavailableError("temporary outage")

    registry = AnalyzerRegistry()
    registry.register("gated-transient", GatedTransient)
    service = JobService(repository, _catalog(), registry, queue_limit=1, max_attempts=2)
    first = service.enqueue_analysis("sub-1", "gated-transient", "key-1").job
    executor = AnalysisJobExecutor(
        service,
        registry,
        retry_policy=RetryPolicy(base_delay=0.0, jitter=0.0),
    )
    with executor:
        run_thread = threading.Thread(target=executor.run_queued, args=([first.job_id],))
        run_thread.start()
        assert started.wait(timeout=5.0)
        second = service.enqueue_analysis("sub-2", "gated-transient", "key-2").job
        assert repository.count_jobs(JobStatus.QUEUED) == 1
        release.set()
        run_thread.join(timeout=10.0)

    assert not run_thread.is_alive()
    jobs = repository.list_jobs()
    assert len(jobs) == 2
    assert repository.get_job(first.job_id).status is JobStatus.FAILED
    assert repository.get_job(second.job_id).status is JobStatus.QUEUED
    assert repository.count_jobs(JobStatus.QUEUED) == 1


def test_backoff_does_not_block_other_queued_jobs() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(_submission("sub-1"))
    repository.add(_submission("sub-2"))
    attempts = 0
    completed_at: dict[str, list[float]] = {"sub-1": [], "sub-2": []}

    class MixedAnalyzer:
        analyzer_id = "mixed-backoff"
        analyzer_version = "1.0.0"

        def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
            nonlocal attempts
            completed_at[submission.submission_id].append(time.monotonic())
            if submission.submission_id == "sub-1":
                attempts += 1
                if attempts == 1:
                    raise DependencyUnavailableError("temporary outage")
            return build_report(
                submission=submission,
                context=context,
                analyzer_id=self.analyzer_id,
                analyzer_version=self.analyzer_version,
                findings=(
                    Finding(
                        kind="rubric_feedback",
                        score=None,
                        evidence=(),
                        explanation="finished",
                    ),
                ),
            )

    registry = AnalyzerRegistry()
    registry.register("mixed-backoff", MixedAnalyzer)
    service = JobService(repository, _catalog(), registry, queue_limit=10, max_attempts=2)
    first = service.enqueue_analysis("sub-1", "mixed-backoff", "key-1").job
    second = service.enqueue_analysis("sub-2", "mixed-backoff", "key-2").job
    delay = 0.5
    with AnalysisJobExecutor(
        service,
        registry,
        concurrency_limit=1,
        retry_policy=RetryPolicy(base_delay=delay, jitter=0.0),
    ) as executor:
        started = time.monotonic()
        results = executor.run_queued([first.job_id, second.job_id])

    assert [item.status for item in results] == [
        JobStatus.FAILED,
        JobStatus.SUCCEEDED,
        JobStatus.SUCCEEDED,
    ]
    second_elapsed = completed_at["sub-2"][0] - started
    retry_elapsed = completed_at["sub-1"][1] - started
    assert second_elapsed < delay / 2
    assert retry_elapsed >= delay * 0.8
    assert completed_at["sub-2"][0] < completed_at["sub-1"][1]


def test_queued_retry_can_be_cancelled_during_backoff() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(_submission())
    calls = 0

    class FirstFailure:
        analyzer_id = "first-failure"
        analyzer_version = "1.0.0"

        def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise DependencyUnavailableError("temporary outage")
            return build_report(
                submission=submission,
                context=context,
                analyzer_id=self.analyzer_id,
                analyzer_version=self.analyzer_version,
                findings=(
                    Finding(
                        kind="rubric_feedback",
                        score=None,
                        evidence=(),
                        explanation="should not run after cancellation",
                    ),
                ),
            )

    registry = AnalyzerRegistry()
    registry.register("first-failure", FirstFailure)
    service = JobService(repository, _catalog(), registry, max_attempts=2)
    job = service.enqueue_analysis("sub-1", "first-failure", "key-1").job
    delay = 1.0
    executor = AnalysisJobExecutor(
        service,
        registry,
        retry_policy=RetryPolicy(base_delay=delay, jitter=0.0),
    )
    with executor:
        started = time.monotonic()
        run_thread = threading.Thread(target=executor.run_queued, args=([job.job_id],))
        run_thread.start()
        retry = None
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            retries = [
                item for item in repository.list_jobs() if item.retry_of_job_id == job.job_id
            ]
            if retries:
                retry = retries[0]
                break
            time.sleep(0.01)
        assert retry is not None
        assert retry.status is JobStatus.QUEUED
        executor.cancel(retry.job_id)
        run_thread.join(timeout=0.5)
        elapsed = time.monotonic() - started

    assert not run_thread.is_alive()
    assert repository.get_job(retry.job_id).status is JobStatus.CANCELLED
    assert calls == 1
    assert elapsed < delay


def test_permanent_error_is_not_retried() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(_submission())

    class InvalidCodeAnalyzer:
        analyzer_id = "permanent"
        analyzer_version = "1.0.0"

        def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
            raise PermanentAnalyzerError("invalid schema")

    registry = AnalyzerRegistry()
    registry.register("permanent", InvalidCodeAnalyzer)
    service = JobService(repository, _catalog(), registry, max_attempts=5)
    job = service.enqueue_analysis("sub-1", "permanent", "key-1").job
    with AnalysisJobExecutor(
        service,
        registry,
        retry_policy=RetryPolicy(),
    ) as executor:
        executor.run_queued([job.job_id])

    jobs = repository.list_jobs()
    assert len(jobs) == 1
    assert jobs[0].status is JobStatus.FAILED
    assert jobs[0].error_code == "permanent_error"
    assert jobs[0].error_type == "permanent"
    assert repository.get_report(jobs[0].job_id) is None


def test_repeated_result_write_is_idempotent() -> None:
    repository = InMemorySubmissionRepository()
    submission = _submission()
    repository.add(submission)
    assignment = _catalog().get("lab-1")
    assert assignment is not None
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    service = JobService(repository, _catalog(), registry)
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    service.mark_running(job.job_id)
    report = AnalysisService(registry).analyze(
        submission,
        AnalysisContext(assignment=assignment),
        "length",
    )

    first = service.complete_job(job.job_id, report)
    second = service.complete_job(job.job_id, report)

    assert first is not None
    assert second == first
    assert repository.get_report(job.job_id) == report
    assert len(repository.list_jobs()) == 1


def test_recovery_after_compute_before_save_requeues_new_attempt() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(_submission())
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    service = JobService(repository, _catalog(), registry, max_attempts=2)
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    service.mark_running(job.job_id)

    recovered = service.recover_incomplete_jobs(retry_transient=True)

    jobs = repository.list_jobs()
    assert len(recovered) == 1
    assert recovered[0].status is JobStatus.FAILED
    assert recovered[0].error_code == "interrupted"
    assert len(jobs) == 2
    retry = jobs[1]
    assert retry.status is JobStatus.QUEUED
    assert retry.attempt_no == 2
    assert retry.retry_of_job_id == job.job_id
    with AnalysisJobExecutor(service, registry) as executor:
        executor.run_queued([retry.job_id])
    assert repository.get_job(job.job_id).status is JobStatus.FAILED
    assert repository.get_report(job.job_id) is None
    assert repository.get_job(retry.job_id).status is JobStatus.SUCCEEDED
    assert repository.get_report(retry.job_id) is not None


def test_recovery_retry_respects_queue_limit() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(_submission("sub-1"))
    repository.add(_submission("sub-2"))
    registry = AnalyzerRegistry()
    registry.register(LengthAnalyzer.analyzer_id, LengthAnalyzer)
    service = JobService(repository, _catalog(), registry, queue_limit=1, max_attempts=2)
    first = service.enqueue_analysis("sub-1", "length", "key-1").job
    assert service.mark_running(first.job_id) is not None
    second = service.enqueue_analysis("sub-2", "length", "key-2").job
    assert repository.count_jobs(JobStatus.QUEUED) == 1

    recovered = service.recover_incomplete_jobs(retry_transient=True)

    assert [job.job_id for job in recovered] == [first.job_id]
    assert repository.get_job(first.job_id).status is JobStatus.FAILED
    assert repository.get_job(second.job_id).status is JobStatus.QUEUED
    assert len(repository.list_jobs()) == 2
    assert repository.count_jobs(JobStatus.QUEUED) == 1


def test_recovery_after_save_before_confirmation_reconciles_without_duplicate() -> None:
    repository = InMemorySubmissionRepository()
    submission = _submission()
    repository.add(submission)
    assignment = _catalog().get("lab-1")
    assert assignment is not None
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    service = JobService(repository, _catalog(), registry)
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    service.mark_running(job.job_id)
    report = _report(submission, assignment)
    repository.save_report(job.job_id, report)

    recovered = service.recover_incomplete_jobs(retry_transient=True)

    assert len(recovered) == 1
    assert recovered[0].status is JobStatus.SUCCEEDED
    assert recovered[0].error_code is None
    assert len(repository.list_jobs()) == 1
    assert repository.get_report(job.job_id) == report
    assert service.recover_incomplete_jobs() == ()


def test_structured_logs_include_required_fields_and_no_submission_code() -> None:
    stream = io.StringIO()
    configure_logging(stream)
    secret_code = "def solve():\n    token = 'TOP-SECRET-TOKEN'\n    return 1\n"
    repository = InMemorySubmissionRepository()
    repository.add(_submission(code=secret_code))
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    service = JobService(repository, _catalog(), registry)
    job = service.enqueue_analysis("sub-1", "length", "key-1", correlation_id="corr-log").job
    with AnalysisJobExecutor(service, registry) as executor:
        executor.run_queued([job.job_id])

    lines = [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]
    completed = next(line for line in lines if line["event"] == "job.completed")
    for field_name in (
        "correlation_id",
        "job_id",
        "attempt_no",
        "status",
        "duration_ms",
        "error_code",
        "analyzer_version",
    ):
        assert field_name in completed
    assert completed["correlation_id"] == "corr-log"
    assert completed["status"] == "succeeded"
    assert completed["error_code"] is None
    output = stream.getvalue()
    assert "TOP-SECRET-TOKEN" not in output
    assert "def solve" not in output


def test_sqlite_v1_database_is_migrated_to_current_schema(tmp_path) -> None:
    path = tmp_path / "legacy.db"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE submissions (
            submission_id TEXT PRIMARY KEY, schema_version INTEGER NOT NULL,
            student_id TEXT NOT NULL, assignment_id TEXT NOT NULL,
            submitted_at TEXT NOT NULL, text TEXT NOT NULL, code TEXT NOT NULL,
            template_id TEXT, ai_declaration_json TEXT NOT NULL
        );
        CREATE TABLE jobs (
            job_id TEXT PRIMARY KEY, submission_id TEXT NOT NULL,
            submission_hash TEXT NOT NULL, analyzer_id TEXT NOT NULL,
            config_hash TEXT NOT NULL, status TEXT NOT NULL,
            attempt_no INTEGER NOT NULL, created_at TEXT NOT NULL,
            started_at TEXT, finished_at TEXT, error_code TEXT, error_message TEXT,
            mode TEXT NOT NULL, config_version TEXT NOT NULL
        );
        CREATE TABLE job_idempotency (
            idempotency_key TEXT PRIMARY KEY, job_id TEXT NOT NULL UNIQUE,
            request_hash TEXT NOT NULL
        );
        CREATE TABLE reports (
            job_id TEXT PRIMARY KEY, report_id TEXT NOT NULL UNIQUE,
            submission_id TEXT NOT NULL, submission_hash TEXT NOT NULL,
            analyzer_id TEXT NOT NULL, analyzer_version TEXT NOT NULL,
            config_hash TEXT NOT NULL, findings_json TEXT NOT NULL,
            created_at TEXT NOT NULL, review_required INTEGER NOT NULL
        );
        INSERT INTO submissions VALUES (
            'sub-1', 1, 'student-1', 'lab-1', '2026-06-01T10:00:00+00:00',
            'Explanation', 'def solve():\\n    return 1\\n', NULL,
            '{"used": false, "tool": null, "purpose": null, "verified_by_student": true}'
        );
        INSERT INTO jobs VALUES (
            'job-1', 'sub-1', 'hash', 'length', 'config', 'queued', 1,
            '2026-06-01T10:01:00+00:00', NULL, NULL, NULL, NULL, 'baseline', '1'
        );
        PRAGMA user_version = 1;
        """
    )
    connection.close()

    assert SCHEMA_VERSION == 2
    repository = SQLiteStateRepository(path)
    try:
        job = repository.get_job("job-1")
        assert job is not None
        assert job.max_attempts == 3
        assert job.correlation_id == ""
        assert job.error_type is None
        assert repository.find_report("missing") is None
    finally:
        repository.close()

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        columns = {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}
        assert {"max_attempts", "correlation_id", "error_type", "retry_of_job_id"} <= columns
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "teacher_decisions" in tables
    finally:
        connection.close()
