import asyncio
import threading
import time
from concurrent.futures import Future

import pytest

from school_lab.analysis import AnalyzerRegistry, build_report
from school_lab.analyzers import LengthAnalyzer
from school_lab.jobs.adapters import ControlledAnalyzer
from school_lab.jobs.cancellation import CancellationToken
from school_lab.jobs.executor import AnalysisJobExecutor, _ActiveJob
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
from school_lab.repositories import InMemoryAssignmentCatalog, InMemorySubmissionRepository


def make_submission(submission_id: str = "sub-1") -> Submission:
    return Submission(
        schema_version=1,
        submission_id=submission_id,
        student_id="student-1",
        assignment_id="lab-1",
        submitted_at="2026-05-01T10:00:00+03:00",
        text="Explanation",
        code="def solve():\n    return 1\n",
        template_id=None,
        ai_declaration=AIDeclaration(
            used=False,
            tool=None,
            purpose=None,
            verified_by_student=True,
        ),
    )


class Tracker:
    def __init__(self) -> None:
        self._condition = threading.Condition()
        self.active = 0
        self.max_active = 0
        self.started = 0
        self.started_submissions: list[str] = []

    def enter(self, submission_id: str) -> None:
        with self._condition:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.started += 1
            self.started_submissions.append(submission_id)
            self._condition.notify_all()

    def leave(self) -> None:
        with self._condition:
            self.active -= 1
            self._condition.notify_all()

    def wait_started(self, count: int, timeout: float = 5.0) -> bool:
        with self._condition:
            return self._condition.wait_for(lambda: self.started >= count, timeout)


class GatedAnalyzer:
    analyzer_id = "gated"
    analyzer_version = "1.0.0"

    def __init__(self, tracker: Tracker, release: threading.Event) -> None:
        self._tracker = tracker
        self._release = release

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        self._tracker.enter(submission.submission_id)
        try:
            if not self._release.wait(timeout=5.0):
                raise RuntimeError("test release event was not set")
            finding = Finding(
                kind="rubric_feedback",
                score=None,
                evidence=(),
                explanation="tracked completion",
            )
            return build_report(
                submission=submission,
                context=context,
                analyzer_id=self.analyzer_id,
                analyzer_version=self.analyzer_version,
                findings=(finding,),
            )
        finally:
            self._tracker.leave()


def make_service(
    repository: InMemorySubmissionRepository,
    registry: AnalyzerRegistry,
    *,
    queue_limit: int = 64,
) -> JobService:
    catalog = InMemoryAssignmentCatalog(
        [
            Assignment(
                assignment_id="lab-1",
                allowed_template="def solve():\n    return result\n",
                requirements=("Requirement",),
            )
        ]
    )
    return JobService(repository, catalog, registry, queue_limit=queue_limit)


def test_twenty_jobs_respect_concurrency_limit_of_three() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(make_submission())
    tracker = Tracker()
    release = threading.Event()
    registry = AnalyzerRegistry()
    registry.register("gated", lambda: GatedAnalyzer(tracker, release))
    service = make_service(repository, registry, queue_limit=20)
    jobs = [service.enqueue_analysis("sub-1", "gated", f"key-{index}").job for index in range(20)]
    executor = AnalysisJobExecutor(
        service,
        registry,
        concurrency_limit=3,
        timeout_seconds=30.0,
    )
    result_jobs: list[object] = []
    result_thread = threading.Thread(
        target=lambda: result_jobs.extend(executor.run_queued([job.job_id for job in jobs]))
    )
    with executor:
        result_thread.start()
        assert tracker.wait_started(3)
        assert repository.count_jobs(JobStatus.RUNNING) == 3
        assert repository.count_jobs(JobStatus.QUEUED) == 17
        assert tracker.active == 3
        release.set()
        result_thread.join(timeout=10)

    assert not result_thread.is_alive()
    assert tracker.max_active == 3
    final_jobs = repository.list_jobs()
    assert len(final_jobs) == 20
    assert all(job.status is JobStatus.SUCCEEDED for job in final_jobs)
    assert all(repository.get_report(job.job_id) is not None for job in final_jobs)
    assert [job.attempt_no for job in final_jobs] == list(range(1, 21))


def test_cancel_queued_job_prevents_it_from_starting() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(make_submission("sub-1"))
    repository.add(make_submission("sub-2"))
    tracker = Tracker()
    release = threading.Event()
    registry = AnalyzerRegistry()
    registry.register("gated", lambda: GatedAnalyzer(tracker, release))
    service = make_service(repository, registry, queue_limit=2)
    first = service.enqueue_analysis("sub-1", "gated", "key-1").job
    second = service.enqueue_analysis("sub-2", "gated", "key-2").job
    executor = AnalysisJobExecutor(service, registry, concurrency_limit=1, timeout_seconds=30)

    with executor:
        run_thread = threading.Thread(
            target=executor.run_queued,
            args=([first.job_id, second.job_id],),
        )
        run_thread.start()
        assert tracker.wait_started(1)
        cancelled = executor.cancel(second.job_id)
        assert cancelled.status is JobStatus.CANCELLED
        assert cancelled.error_message == "Cancelled before execution"
        release.set()
        run_thread.join(timeout=10)

    assert not run_thread.is_alive()
    assert tracker.started_submissions == ["sub-1"]
    assert service.get_job(first.job_id).status is JobStatus.SUCCEEDED
    assert service.get_job(second.job_id).status is JobStatus.CANCELLED


def test_cancel_running_job_wakes_cooperative_adapter() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(make_submission())
    started = threading.Event()
    adapter = ControlledAnalyzer(behavior="hang", started=started)
    registry = AnalyzerRegistry()
    registry.register("controlled", lambda: adapter)
    service = make_service(repository, registry)
    job = service.enqueue_analysis("sub-1", "controlled", "key-1").job
    executor = AnalysisJobExecutor(service, registry, concurrency_limit=1, timeout_seconds=30)

    with executor:
        run_thread = threading.Thread(target=executor.run_queued, args=([job.job_id],))
        run_thread.start()
        assert started.wait(5)
        cancelled = executor.cancel(job.job_id)
        assert cancelled.status is JobStatus.CANCELLED
        run_thread.join(timeout=10)

    assert not run_thread.is_alive()
    final = service.get_job(job.job_id)
    assert final.status is JobStatus.CANCELLED
    assert repository.get_report(job.job_id) is None


def test_timeout_marks_job_timed_out_and_discards_late_result() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(make_submission())
    started = threading.Event()
    adapter = ControlledAnalyzer(behavior="hang", started=started)
    registry = AnalyzerRegistry()
    registry.register("controlled", lambda: adapter)
    service = make_service(repository, registry)
    job = service.enqueue_analysis("sub-1", "controlled", "key-1").job
    executor = AnalysisJobExecutor(service, registry, concurrency_limit=1, timeout_seconds=0.05)

    with executor:
        start = time.monotonic()
        run_thread = threading.Thread(target=executor.run_queued, args=([job.job_id],))
        run_thread.start()
        assert started.wait(5)
        run_thread.join(timeout=10)
        elapsed = time.monotonic() - start

    assert not run_thread.is_alive()
    assert elapsed < 5.0
    final = service.get_job(job.job_id)
    assert final.status is JobStatus.TIMED_OUT
    assert final.error_code == "timeout"
    assert final.finished_at
    assert repository.get_report(job.job_id) is None


def test_late_result_after_timeout_is_discarded() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(make_submission())

    class LateAnalyzer:
        analyzer_id = "late"
        analyzer_version = "1.0.0"

        def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
            time.sleep(0.15)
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
                        explanation="Late completion",
                    ),
                ),
            )

    registry = AnalyzerRegistry()
    registry.register("late", LateAnalyzer)
    service = make_service(repository, registry)
    job = service.enqueue_analysis("sub-1", "late", "key-1").job

    with AnalysisJobExecutor(
        service, registry, concurrency_limit=1, timeout_seconds=0.02
    ) as executor:
        jobs = executor.run_queued([job.job_id])

    assert jobs[0].status is JobStatus.TIMED_OUT
    assert repository.get_report(job.job_id) is None
    assert service.get_job(job.job_id).status is JobStatus.TIMED_OUT


def test_completed_future_before_deadline_is_not_marked_timed_out() -> None:
    repository = InMemorySubmissionRepository()
    submission = make_submission()
    repository.add(submission)
    registry = AnalyzerRegistry()
    registry.register(LengthAnalyzer.analyzer_id, LengthAnalyzer)
    service = make_service(repository, registry)
    job = service.enqueue_analysis("sub-1", "length", "key-1").job
    running = service.mark_running(job.job_id)
    assert running is not None
    context = AnalysisContext(
        assignment=Assignment(
            assignment_id="lab-1",
            allowed_template="",
            requirements=(),
        )
    )
    report = build_report(
        submission=submission,
        context=context,
        analyzer_id="length",
        analyzer_version="1.0.0",
        findings=(Finding(kind="rubric_feedback", score=None, evidence=(), explanation="ok"),),
    )
    future: Future[AnalysisReport] = Future()
    future.set_result(report)
    clock = [10.0]
    executor = AnalysisJobExecutor(
        service,
        registry,
        timeout_seconds=1.0,
        monotonic=lambda: clock[0],
    )

    executor._active[job.job_id] = _ActiveJob(
        future=future,
        cancellation=CancellationToken(),
        deadline=5.0,
        completed_at=4.0,
    )
    executor._handle_deadlines()
    assert service.get_job(job.job_id).status is JobStatus.RUNNING

    executor._active[job.job_id] = _ActiveJob(
        future=future,
        cancellation=CancellationToken(),
        deadline=5.0,
        completed_at=6.0,
    )
    executor._handle_deadlines()
    assert service.get_job(job.job_id).status is JobStatus.TIMED_OUT


def test_adapter_error_becomes_failed_job_without_report() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(make_submission())
    adapter = ControlledAnalyzer(behavior="error", error_message="controlled boom")
    registry = AnalyzerRegistry()
    registry.register("controlled", lambda: adapter)
    service = make_service(repository, registry)
    job = service.enqueue_analysis("sub-1", "controlled", "key-1").job

    with AnalysisJobExecutor(service, registry, concurrency_limit=1) as executor:
        results = executor.run_queued([job.job_id])

    assert results[0].status is JobStatus.FAILED
    assert results[0].error_code == "adapter_error"
    assert "controlled boom" in (results[0].error_message or "")
    assert repository.get_report(job.job_id) is None


def test_executor_process_backend_runs_picklable_analyzer() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(make_submission())
    registry = AnalyzerRegistry()
    registry.register(LengthAnalyzer.analyzer_id, LengthAnalyzer)
    service = make_service(repository, registry)
    job = service.enqueue_analysis("sub-1", LengthAnalyzer.analyzer_id, "key-1").job

    with AnalysisJobExecutor(
        service,
        registry,
        concurrency_limit=1,
        backend="process",
    ) as executor:
        results = executor.run_queued([job.job_id])

    assert results[0].status is JobStatus.SUCCEEDED
    assert repository.get_report(job.job_id) is not None


def test_executor_lifecycle_and_validation() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(make_submission())
    registry = AnalyzerRegistry()
    registry.register(LengthAnalyzer.analyzer_id, LengthAnalyzer)
    service = make_service(repository, registry)
    with pytest.raises(ValueError, match="concurrency_limit"):
        AnalysisJobExecutor(service, registry, concurrency_limit=0)
    with pytest.raises(ValueError, match="timeout_seconds"):
        AnalysisJobExecutor(service, registry, timeout_seconds=0)
    with pytest.raises(ValueError, match="backend"):
        AnalysisJobExecutor(service, registry, backend="magic")  # type: ignore[arg-type]

    executor = AnalysisJobExecutor(service, registry)
    executor.close()
    executor.close()
    with pytest.raises(RuntimeError, match="closed"):
        executor.run_queued()


def test_run_queued_unknown_job_raises() -> None:
    repository = InMemorySubmissionRepository()
    registry = AnalyzerRegistry()
    service = make_service(repository, registry)
    with (
        AnalysisJobExecutor(service, registry) as executor,
        pytest.raises(Exception, match="not found"),
    ):
        executor.run_queued(["missing"])


def test_async_entrypoint_keeps_event_loop_responsive_under_cpu_work() -> None:
    repository = InMemorySubmissionRepository()
    repository.add(make_submission())
    started = threading.Event()
    release = threading.Event()

    class BusyAnalyzer:
        analyzer_id = "busy"
        analyzer_version = "1.0.0"

        def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
            started.set()
            deadline = time.monotonic() + 5.0
            while not release.is_set() and time.monotonic() < deadline:
                pass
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
                        explanation="CPU-bound completion",
                    ),
                ),
            )

    registry = AnalyzerRegistry()
    registry.register("busy", BusyAnalyzer)
    service = make_service(repository, registry)
    job = service.enqueue_analysis("sub-1", "busy", "key-1").job

    async def scenario() -> tuple[object, ...]:
        ticks = 0
        stop = asyncio.Event()

        async def heartbeat() -> None:
            nonlocal ticks
            while not stop.is_set():
                ticks += 1
                await asyncio.sleep(0.002)

        heartbeat_task = asyncio.create_task(heartbeat())
        await asyncio.sleep(0.02)
        run_task = asyncio.create_task(executor.run_queued_async([job.job_id]))
        try:
            for _ in range(200):
                if started.is_set():
                    break
                await asyncio.sleep(0.005)
            assert started.is_set()
            assert not run_task.done()
            ticks_before = ticks
            await asyncio.sleep(0.25)
            ticks_during = ticks - ticks_before
            assert ticks_during >= 2
            release.set()
            jobs = await asyncio.wait_for(run_task, timeout=10)
        finally:
            release.set()
            stop.set()
            await heartbeat_task
        return jobs

    with AnalysisJobExecutor(service, registry, concurrency_limit=1) as executor:
        jobs = asyncio.run(scenario())

    assert jobs[0].status is JobStatus.SUCCEEDED
    assert repository.get_report(job.job_id) is not None
