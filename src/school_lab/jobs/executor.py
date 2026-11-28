"""Bounded job executor built on concurrent.futures with cancellation and timeouts."""

import asyncio
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import (
    CancelledError as FutureCancelledError,
)
from concurrent.futures import (
    Executor,
    Future,
    ProcessPoolExecutor,
    ThreadPoolExecutor,
)
from dataclasses import dataclass
from typing import Literal

from school_lab.analysis import AnalysisService, AnalyzerRegistry
from school_lab.hashing import sha256_hex
from school_lab.jobs.cancellation import CancellationToken
from school_lab.jobs.service import JobService
from school_lab.models import (
    AnalysisContext,
    AnalysisJob,
    AnalysisReport,
    JobStatus,
)
from school_lab.ports import Analyzer

Backend = Literal["thread", "process"]


class AdapterExecutionError(RuntimeError):
    """Raised when the Lab 1 analysis service produced a processing_error report."""


class _CancellableAnalyzerProxy:
    def __init__(self, analyzer: Analyzer, cancellation: CancellationToken) -> None:
        self._analyzer = analyzer
        self._cancellation = cancellation
        self.analyzer_id = analyzer.analyzer_id
        self.analyzer_version = analyzer.analyzer_version

    def analyze(self, submission: object, context: AnalysisContext) -> AnalysisReport:
        cancellable = getattr(self._analyzer, "analyze_cancellable", None)
        if callable(cancellable):
            return cancellable(submission, context, self._cancellation)
        return self._analyzer.analyze(submission, context)  # type: ignore[arg-type]


def _execute_analyzer(
    analyzer: Analyzer,
    submission: object,
    context: AnalysisContext,
    analyzer_id: str,
    cancellation: CancellationToken | None,
) -> AnalysisReport:
    target = (
        _CancellableAnalyzerProxy(analyzer, cancellation) if cancellation is not None else analyzer
    )
    registry = AnalyzerRegistry()
    registry.register(analyzer_id, lambda: target)
    report = AnalysisService(registry).analyze(submission, context, analyzer_id)  # type: ignore[arg-type]
    for finding in report.findings:
        if finding.kind == "processing_error":
            raise AdapterExecutionError(finding.explanation)
    return report


@dataclass(slots=True)
class _ActiveJob:
    future: Future[AnalysisReport]
    cancellation: CancellationToken
    deadline: float
    deadline_handled: bool = False
    completed_at: float | None = None


class AnalysisJobExecutor:
    """Runs queued jobs with bounded concurrency, timeouts, and cancellation."""

    def __init__(
        self,
        service: JobService,
        registry: AnalyzerRegistry,
        *,
        concurrency_limit: int = 2,
        timeout_seconds: float = 30.0,
        backend: Backend = "thread",
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            isinstance(concurrency_limit, bool)
            or not isinstance(concurrency_limit, int)
            or concurrency_limit < 1
        ):
            raise ValueError("concurrency_limit must be a positive integer")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int | float)
            or not timeout_seconds > 0
        ):
            raise ValueError("timeout_seconds must be a positive number")
        if backend not in {"thread", "process"}:
            raise ValueError("backend must be 'thread' or 'process'")
        self._service = service
        self._registry = registry
        self._concurrency_limit = concurrency_limit
        self._timeout_seconds = float(timeout_seconds)
        self._backend: Backend = backend
        self._monotonic = monotonic
        self._pool: Executor | None = None
        self._closed = False
        self._run_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._active: dict[str, _ActiveJob] = {}
        self._notifications: queue.Queue[tuple[str, str]] = queue.Queue()

    @property
    def concurrency_limit(self) -> int:
        return self._concurrency_limit

    @property
    def timeout_seconds(self) -> float:
        return self._timeout_seconds

    @property
    def backend(self) -> Backend:
        return self._backend

    def __enter__(self) -> "AnalysisJobExecutor":
        self._ensure_pool()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _ensure_pool(self) -> Executor:
        if self._closed:
            raise RuntimeError("AnalysisJobExecutor is closed")
        if self._pool is None:
            if self._backend == "thread":
                self._pool = ThreadPoolExecutor(
                    max_workers=self._concurrency_limit,
                    thread_name_prefix="school-lab-job",
                )
            else:
                self._pool = ProcessPoolExecutor(max_workers=self._concurrency_limit)
        return self._pool

    def close(self, *, wait: bool = True) -> None:
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
            active = list(self._active.values())
        for entry in active:
            entry.cancellation.cancel()
        pool = self._pool
        self._pool = None
        if pool is not None:
            pool.shutdown(wait=wait, cancel_futures=True)

    def cancel(self, job_id: str) -> AnalysisJob:
        job = self._service.cancel_job(job_id)
        if job.status is JobStatus.CANCELLED:
            with self._state_lock:
                entry = self._active.get(job_id)
            if entry is not None:
                entry.cancellation.cancel()
            self._notifications.put(("cancel", job_id))
        return job

    def run_queued(self, job_ids: Sequence[str] | None = None) -> tuple[AnalysisJob, ...]:
        if self._closed:
            raise RuntimeError("AnalysisJobExecutor is closed")
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("AnalysisJobExecutor is already running")
        try:
            return self._run_queued(job_ids)
        finally:
            self._run_lock.release()

    async def run_queued_async(
        self,
        job_ids: Sequence[str] | None = None,
    ) -> tuple[AnalysisJob, ...]:
        """Run the blocking executor loop off the event loop thread.

        CPU-bound analyzers run in the executor's worker pool, while the
        coordinator itself is moved to a helper thread so an async caller can
        keep serving other work.
        """
        return await asyncio.to_thread(self.run_queued, job_ids)

    def _run_queued(self, job_ids: Sequence[str] | None) -> tuple[AnalysisJob, ...]:
        pool = self._ensure_pool()
        tracked_ids, pending = self._load_pending(job_ids)
        with self._state_lock:
            self._active.clear()
        while pending or self._active:
            self._dispatch_ready(pool, pending)
            self._handle_deadlines()
            if not pending and not self._active:
                break
            timeout = self._next_wait_timeout()
            try:
                kind, job_id = self._notifications.get(timeout=timeout)
            except queue.Empty:
                continue
            if kind == "cancel":
                with self._state_lock:
                    entry = self._active.get(job_id)
                if entry is not None:
                    entry.cancellation.cancel()
                continue
            with self._state_lock:
                entry = self._active.pop(job_id, None)
            if entry is not None:
                if (
                    entry.completed_at is not None
                    and entry.completed_at > entry.deadline
                    and not entry.deadline_handled
                ):
                    self._timeout_active_job(job_id, entry)
                    continue
                self._finish_job(job_id, entry.future)
        return tuple(self._service.get_job(job_id) for job_id in tracked_ids)

    def _load_pending(
        self,
        job_ids: Sequence[str] | None,
    ) -> tuple[tuple[str, ...], deque[AnalysisJob]]:
        repository = self._service.repository
        if job_ids is None:
            jobs = repository.list_jobs(status=JobStatus.QUEUED)
            return tuple(job.job_id for job in jobs), deque(jobs)
        tracked_ids = tuple(dict.fromkeys(job_ids))
        jobs: list[AnalysisJob] = []
        for job_id in tracked_ids:
            job = repository.get_job(job_id)
            if job is None:
                from school_lab.errors import JobNotFoundError

                raise JobNotFoundError(job_id)
            jobs.append(job)
        return tracked_ids, deque(job for job in jobs if job.status is JobStatus.QUEUED)

    def _dispatch_ready(self, pool: Executor, pending: deque[AnalysisJob]) -> None:
        while pending and len(self._active) < self._concurrency_limit:
            job = pending.popleft()
            self._dispatch_job(pool, job.job_id)

    def _dispatch_job(self, pool: Executor, job_id: str) -> None:
        running = self._service.mark_running(job_id)
        if running is None:
            return
        submission = self._service.repository.get(running.submission_id)
        if submission is None:
            self._service.fail_job(
                job_id,
                "submission_missing",
                f"Submission {running.submission_id!r} is no longer available",
            )
            return
        assignment = self._service.catalog.get(submission.assignment_id)
        if assignment is None:
            self._service.fail_job(
                job_id,
                "unknown_assignment",
                f"Assignment {submission.assignment_id!r} is no longer available",
            )
            return
        context = AnalysisContext(
            assignment=assignment,
            mode=running.mode,
            config_version=running.config_version,
        )
        if sha256_hex(context.config_payload()) != running.config_hash:
            self._service.fail_job(
                job_id,
                "config_changed",
                "Assignment catalog changed after the job was enqueued",
            )
            return
        try:
            analyzer = self._registry.create(running.analyzer_id)
        except Exception as exc:
            self._service.fail_job(
                job_id,
                "analyzer_error",
                f"{type(exc).__name__}: {exc}",
            )
            return
        cancellation = CancellationToken()
        token = cancellation if self._backend == "thread" else None
        try:
            future = pool.submit(
                _execute_analyzer,
                analyzer,
                submission,
                context,
                running.analyzer_id,
                token,
            )
        except Exception as exc:
            self._service.fail_job(
                job_id,
                "executor_error",
                f"{type(exc).__name__}: {exc}",
            )
            return
        entry = _ActiveJob(
            future=future,
            cancellation=cancellation,
            deadline=self._monotonic() + self._timeout_seconds,
        )
        with self._state_lock:
            self._active[job_id] = entry

        def on_done(_future: Future[AnalysisReport], jid: str = job_id, item: _ActiveJob = entry):
            with self._state_lock:
                item.completed_at = self._monotonic()
            self._notifications.put(("done", jid))

        future.add_done_callback(on_done)

    def _handle_deadlines(self) -> None:
        now = self._monotonic()
        due: list[tuple[str, _ActiveJob]] = []
        with self._state_lock:
            for job_id, entry in self._active.items():
                if entry.deadline_handled:
                    continue
                if entry.completed_at is not None and entry.completed_at <= entry.deadline:
                    continue
                if now >= entry.deadline:
                    entry.deadline_handled = True
                    due.append((job_id, entry))
        for job_id, entry in due:
            self._timeout_active_job(job_id, entry)

    def _timeout_active_job(self, job_id: str, entry: _ActiveJob) -> None:
        entry.deadline_handled = True
        self._service.timeout_job(job_id, self._timeout_seconds)
        entry.cancellation.cancel()

    def _next_wait_timeout(self) -> float | None:
        with self._state_lock:
            deadlines = [
                entry.deadline for entry in self._active.values() if not entry.deadline_handled
            ]
        if not deadlines:
            return None
        return max(0.0, min(deadlines) - self._monotonic())

    def _finish_job(self, job_id: str, future: Future[AnalysisReport]) -> None:
        try:
            report = future.result()
        except (FutureCancelledError, asyncio.CancelledError) as exc:
            # Cancellation finalizes the job explicitly instead of being swallowed
            # by the generic processing_error path.
            self._service.cancel_job(job_id)
            _ = exc
            return
        except Exception as exc:
            code = "adapter_error" if isinstance(exc, AdapterExecutionError) else "execution_error"
            self._service.fail_job(job_id, code, f"{type(exc).__name__}: {exc}")
            return
        try:
            self._service.complete_job(job_id, report)
        except Exception as exc:
            self._service.fail_job(
                job_id,
                "persistence_error",
                f"{type(exc).__name__}: {exc}",
            )
