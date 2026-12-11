"""Bounded job executor built on concurrent.futures with retries and recovery hooks."""

import asyncio
import heapq
import logging
import queue
import random
import threading
import time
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
from school_lab.errors import (
    JobNotFoundError,
    PermanentAnalyzerError,
    TransientAnalyzerError,
)
from school_lab.hashing import sha256_hex
from school_lab.jobs.cancellation import CancellationToken
from school_lab.jobs.retry import RetryPolicy
from school_lab.jobs.service import JobService
from school_lab.models import (
    AnalysisContext,
    AnalysisJob,
    AnalysisReport,
    JobStatus,
)
from school_lab.ports import Analyzer

logger = logging.getLogger("school-lab.executor")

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


@dataclass(frozen=True, slots=True)
class _RetryPlan:
    job: AnalysisJob
    delay: float


class AnalysisJobExecutor:
    """Runs queued jobs with bounded concurrency, timeouts, retries, and cancellation."""

    def __init__(
        self,
        service: JobService,
        registry: AnalyzerRegistry,
        *,
        concurrency_limit: int = 2,
        timeout_seconds: float = 30.0,
        backend: Backend = "thread",
        monotonic: Callable[[], float] = time.monotonic,
        retry_policy: RetryPolicy | None = None,
        rng: random.Random | None = None,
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
        self._retry_policy = retry_policy or RetryPolicy()
        self._rng = rng or random.Random()
        self._pool: Executor | None = None
        self._closed = False
        self._run_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._active: dict[str, _ActiveJob] = {}
        self._job_meta: dict[str, dict[str, object]] = {}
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

    @property
    def retry_policy(self) -> RetryPolicy:
        return self._retry_policy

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
        return await asyncio.to_thread(self.run_queued, job_ids)

    def _run_queued(self, job_ids: Sequence[str] | None) -> tuple[AnalysisJob, ...]:
        pool = self._ensure_pool()
        tracked_ids, ready_jobs = self._load_pending(job_ids)
        tracked = list(tracked_ids)
        with self._state_lock:
            self._active.clear()
            self._job_meta.clear()
        now = self._monotonic()
        pending: list[tuple[float, int, AnalysisJob]] = [
            (now, index, job) for index, job in enumerate(ready_jobs)
        ]
        heapq.heapify(pending)
        sequence = len(pending)
        while pending or self._active:
            self._dispatch_ready(pool, pending, self._monotonic())
            self._handle_deadlines()
            if not pending and not self._active:
                break
            timeout = self._next_wait_timeout(pending)
            try:
                kind, job_id = self._notifications.get(timeout=timeout)
            except queue.Empty:
                continue
            if kind == "cancel":
                with self._state_lock:
                    entry = self._active.get(job_id)
                if entry is not None:
                    entry.cancellation.cancel()
                remaining = [item for item in pending if item[2].job_id != job_id]
                if len(remaining) != len(pending):
                    pending[:] = remaining
                    heapq.heapify(pending)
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
                    self._pop_meta(job_id)
                    continue
                plan = self._finish_job(job_id, entry.future)
                if plan is not None:
                    sequence += 1
                    heapq.heappush(
                        pending,
                        (self._monotonic() + plan.delay, sequence, plan.job),
                    )
                    tracked.append(plan.job.job_id)
        return tuple(self._service.get_job(job_id) for job_id in tracked)

    def _load_pending(
        self,
        job_ids: Sequence[str] | None,
    ) -> tuple[tuple[str, ...], list[AnalysisJob]]:
        repository = self._service.repository
        if job_ids is None:
            jobs = repository.list_jobs(status=JobStatus.QUEUED)
            return tuple(job.job_id for job in jobs), list(jobs)
        tracked_ids = tuple(dict.fromkeys(job_ids))
        jobs: list[AnalysisJob] = []
        for job_id in tracked_ids:
            job = repository.get_job(job_id)
            if job is None:
                raise JobNotFoundError(job_id)
            jobs.append(job)
        return tracked_ids, [job for job in jobs if job.status is JobStatus.QUEUED]

    def _dispatch_ready(
        self,
        pool: Executor,
        pending: list[tuple[float, int, AnalysisJob]],
        now: float,
    ) -> None:
        while pending and len(self._active) < self._concurrency_limit and pending[0][0] <= now:
            _, _, job = heapq.heappop(pending)
            self._dispatch_job(pool, job.job_id)

    def _meta_fields(self, job_id: str) -> dict[str, object]:
        with self._state_lock:
            meta = self._job_meta.get(job_id, {})
            return {
                "correlation_id": meta.get("correlation_id"),
                "job_id": job_id,
                "attempt_no": meta.get("attempt_no"),
            }

    def _duration_ms(self, job_id: str) -> int | None:
        with self._state_lock:
            meta = self._job_meta.get(job_id)
        if meta is None or meta.get("started") is None:
            return None
        return int((self._monotonic() - float(meta["started"])) * 1000)

    def _pop_meta(self, job_id: str) -> dict[str, object]:
        with self._state_lock:
            return self._job_meta.pop(job_id, {})

    def _log(
        self,
        level: int,
        event: str,
        job_id: str,
        *,
        status: str | None = None,
        error_code: str | None = None,
        analyzer_version: str | None = None,
        analyzer_id: str | None = None,
        duration_ms: int | None = None,
        correlation_id: str | None = None,
        attempt_no: int | None = None,
        requeued_job_id: str | None = None,
    ) -> None:
        meta = self._meta_fields(job_id)
        fields = {
            "correlation_id": correlation_id or meta.get("correlation_id"),
            "job_id": job_id,
            "attempt_no": attempt_no or meta.get("attempt_no"),
            "status": status,
            "duration_ms": duration_ms,
            "error_code": error_code,
            "analyzer_version": analyzer_version,
            "analyzer_id": analyzer_id,
            "requeued_job_id": requeued_job_id,
        }
        logger.log(level, event, extra=fields)

    def _dispatch_job(self, pool: Executor, job_id: str) -> None:
        running = self._service.mark_running(job_id)
        if running is None:
            return
        with self._state_lock:
            self._job_meta[job_id] = {
                "started": self._monotonic(),
                "correlation_id": running.correlation_id,
                "attempt_no": running.attempt_no,
                "analyzer_id": running.analyzer_id,
            }
        self._log(
            logging.INFO,
            "job.started",
            job_id,
            status="running",
            analyzer_id=running.analyzer_id,
        )
        submission = self._service.repository.get(running.submission_id)
        if submission is None:
            self._service.fail_job(
                job_id,
                "submission_missing",
                f"Submission {running.submission_id!r} is no longer available",
                error_type="permanent",
            )
            self._log(
                logging.ERROR,
                "job.failed",
                job_id,
                status="failed",
                error_code="submission_missing",
                duration_ms=self._duration_ms(job_id),
            )
            self._pop_meta(job_id)
            return
        assignment = self._service.catalog.get(submission.assignment_id)
        if assignment is None:
            self._service.fail_job(
                job_id,
                "unknown_assignment",
                f"Assignment {submission.assignment_id!r} is no longer available",
                error_type="permanent",
            )
            self._log(
                logging.ERROR,
                "job.failed",
                job_id,
                status="failed",
                error_code="unknown_assignment",
                duration_ms=self._duration_ms(job_id),
            )
            self._pop_meta(job_id)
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
                error_type="permanent",
            )
            self._log(
                logging.ERROR,
                "job.failed",
                job_id,
                status="failed",
                error_code="config_changed",
                duration_ms=self._duration_ms(job_id),
            )
            self._pop_meta(job_id)
            return
        try:
            analyzer = self._registry.create(running.analyzer_id)
        except Exception as exc:
            self._service.fail_job(
                job_id,
                "analyzer_error",
                f"{type(exc).__name__}: {exc}",
                error_type="permanent",
            )
            self._log(
                logging.ERROR,
                "job.failed",
                job_id,
                status="failed",
                error_code="analyzer_error",
                duration_ms=self._duration_ms(job_id),
                analyzer_id=running.analyzer_id,
            )
            self._pop_meta(job_id)
            return
        with self._state_lock:
            meta = self._job_meta.get(job_id)
            if meta is not None:
                meta["analyzer_version"] = analyzer.analyzer_version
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
                error_type="transient",
            )
            self._log(
                logging.ERROR,
                "job.failed",
                job_id,
                status="failed",
                error_code="executor_error",
                analyzer_version=analyzer.analyzer_version,
                duration_ms=self._duration_ms(job_id),
            )
            self._pop_meta(job_id)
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
        timed_out = self._service.timeout_job(job_id, self._timeout_seconds)
        entry.cancellation.cancel()
        if timed_out is not None:
            self._log(
                logging.WARNING,
                "job.timed_out",
                job_id,
                status="timed_out",
                error_code="timeout",
                duration_ms=self._duration_ms(job_id),
            )

    def _next_wait_timeout(
        self,
        pending: list[tuple[float, int, AnalysisJob]],
    ) -> float | None:
        now = self._monotonic()
        waits: list[float] = []
        with self._state_lock:
            waits.extend(
                entry.deadline - now
                for entry in self._active.values()
                if not entry.deadline_handled
            )
        if pending and pending[0][0] > now:
            waits.append(pending[0][0] - now)
        if not waits:
            return None
        return max(0.0, min(waits))

    def _finish_job(self, job_id: str, future: Future[AnalysisReport]) -> _RetryPlan | None:
        meta = self._pop_meta(job_id)
        start = meta.get("started")
        duration_ms = int((self._monotonic() - float(start)) * 1000) if start is not None else None
        fields: dict[str, object] = {
            "correlation_id": meta.get("correlation_id"),
            "attempt_no": meta.get("attempt_no"),
            "analyzer_id": meta.get("analyzer_id"),
            "analyzer_version": meta.get("analyzer_version"),
        }
        try:
            report = future.result()
        except (FutureCancelledError, asyncio.CancelledError):
            final = self._service.cancel_job(job_id)
            if final.status is JobStatus.CANCELLED:
                self._log(
                    logging.INFO,
                    "job.cancelled",
                    job_id,
                    status="cancelled",
                    error_code="cancelled",
                    duration_ms=duration_ms,
                    **_compatible(fields),
                )
            return None
        except Exception as exc:
            if isinstance(exc, (TransientAnalyzerError, TimeoutError)):
                failed = self._service.fail_job(
                    job_id,
                    "transient_error",
                    f"{type(exc).__name__}: {exc}",
                    error_type="transient",
                )
                self._log(
                    logging.WARNING,
                    "job.transient_failure",
                    job_id,
                    status="failed",
                    error_code="transient_error",
                    duration_ms=duration_ms,
                    **_compatible(fields),
                )
                if failed is not None:
                    retry = self._service.create_retry_job(job_id)
                    if retry is not None:
                        retry_index = max(1, self._service.retry_chain_length(retry) - 1)
                        delay = self._retry_policy.delay(retry_index, self._rng)
                        self._log(
                            logging.INFO,
                            "job.requeued",
                            job_id,
                            status="queued",
                            error_code="transient_error",
                            requeued_job_id=retry.job_id,
                            duration_ms=duration_ms,
                            **_compatible(fields),
                        )
                        return _RetryPlan(job=retry, delay=delay)
                    self._log(
                        logging.ERROR,
                        "job.retry_not_scheduled",
                        job_id,
                        status="failed",
                        error_code="retry_not_scheduled",
                        duration_ms=duration_ms,
                        **_compatible(fields),
                    )
                return None
            code = (
                "permanent_error"
                if isinstance(exc, PermanentAnalyzerError)
                else "adapter_error"
                if isinstance(exc, AdapterExecutionError)
                else "execution_error"
            )
            self._service.fail_job(
                job_id,
                code,
                f"{type(exc).__name__}: {exc}",
                error_type="permanent",
            )
            self._log(
                logging.ERROR,
                "job.failed",
                job_id,
                status="failed",
                error_code=code,
                duration_ms=duration_ms,
                **_compatible(fields),
            )
            return None
        try:
            completed = self._service.complete_job(job_id, report)
        except Exception as exc:
            self._service.fail_job(
                job_id,
                "persistence_error",
                f"{type(exc).__name__}: {exc}",
                error_type="transient",
            )
            self._log(
                logging.ERROR,
                "job.persistence_error",
                job_id,
                status="failed",
                error_code="persistence_error",
                duration_ms=duration_ms,
                **_compatible(fields),
            )
            return None
        if completed is None:
            current = self._service.get_job(job_id)
            if current.status is not JobStatus.SUCCEEDED:
                self._log(
                    logging.INFO,
                    "job.late_result_discarded",
                    job_id,
                    status=current.status.value,
                    duration_ms=duration_ms,
                    **_compatible(fields),
                )
            return None
        self._log(
            logging.INFO,
            "job.completed",
            job_id,
            status="succeeded",
            analyzer_version=report.analyzer_version,
            analyzer_id=fields.get("analyzer_id"),  # type: ignore[arg-type]
            duration_ms=duration_ms,
            correlation_id=fields.get("correlation_id"),  # type: ignore[arg-type]
            attempt_no=fields.get("attempt_no"),  # type: ignore[arg-type]
        )
        return None


def _compatible(fields: dict[str, object]) -> dict[str, object]:
    return {
        "correlation_id": fields.get("correlation_id"),
        "attempt_no": fields.get("attempt_no"),
        "analyzer_id": fields.get("analyzer_id"),
        "analyzer_version": fields.get("analyzer_version"),
    }
