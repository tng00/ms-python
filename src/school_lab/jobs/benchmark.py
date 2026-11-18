"""Reproducible sequential/thread/process measurements for managed analysis jobs."""

import os
import platform
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from school_lab.analysis import AnalysisContext, AnalysisService, AnalyzerRegistry
from school_lab.analyzers import LengthAnalyzer
from school_lab.hashing import sha256_hex
from school_lab.jobs.executor import AnalysisJobExecutor, Backend
from school_lab.jobs.service import JobService
from school_lab.models import (
    AIDeclaration,
    AnalysisReport,
    Assignment,
    Finding,
    JobStatus,
    Submission,
)
from school_lab.repositories import InMemoryAssignmentCatalog, InMemorySubmissionRepository

BENCHMARK_SCHEMA_ID = "school-lab-lab3-benchmark-v1"


class DelayAnalyzer:
    """Blocking adapter used to model a slow external source."""

    analyzer_id = "bench-delay"
    analyzer_version = "1.0.0"

    def __init__(self, delay_seconds: float) -> None:
        self.delay_seconds = delay_seconds

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        time.sleep(self.delay_seconds)
        return _report(self, submission, context, "delayed completion")


class CpuBoundAnalyzer:
    """Deterministic CPU-bound analyzer for the process comparison."""

    analyzer_id = "bench-cpu"
    analyzer_version = "1.0.0"

    def __init__(self, iterations: int) -> None:
        self.iterations = iterations

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        checksum = 0
        for index in range(self.iterations):
            checksum = (checksum * 1103515245 + index) & 0xFFFFFFFF
        return _report(self, submission, context, f"cpu checksum={checksum}")


class FailingAnalyzer:
    """Controlled adapter error included in the mixed workload."""

    analyzer_id = "bench-failing"
    analyzer_version = "1.0.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        raise RuntimeError("benchmark adapter failure")


def _report(
    analyzer: object,
    submission: Submission,
    context: AnalysisContext,
    explanation: str,
) -> AnalysisReport:
    from school_lab.analysis import build_report

    finding = Finding(
        kind="rubric_feedback",
        score=None,
        evidence=(),
        explanation=explanation,
    )
    return build_report(
        submission=submission,
        context=context,
        analyzer_id=analyzer.analyzer_id,  # type: ignore[attr-defined]
        analyzer_version=analyzer.analyzer_version,  # type: ignore[attr-defined]
        findings=(finding,),
    )


def _submission(index: int, prefix: str, assignment_id: str) -> Submission:
    return Submission(
        schema_version=1,
        submission_id=f"{prefix}-{index:04d}",
        student_id=f"{prefix}-student-{index:04d}",
        assignment_id=assignment_id,
        submitted_at="2026-05-01T10:00:00+00:00",
        text="Synthetic benchmark submission.",
        code=f"def solve():\n    return {index}\n",
        template_id=None,
        ai_declaration=AIDeclaration(
            used=False,
            tool=None,
            purpose=None,
            verified_by_student=True,
        ),
    )


@dataclass(frozen=True, slots=True)
class WorkloadSpec:
    submission: Submission
    analyzer_id: str


def _delay_workload(count: int, delay_seconds: float) -> list[WorkloadSpec]:
    return [
        WorkloadSpec(
            submission=_submission(index, "delay", "lab-bench"),
            analyzer_id=DelayAnalyzer.analyzer_id,
        )
        for index in range(count)
    ]


def _cpu_workload(count: int) -> list[WorkloadSpec]:
    return [
        WorkloadSpec(
            submission=_submission(index, "cpu", "lab-bench"),
            analyzer_id=CpuBoundAnalyzer.analyzer_id,
        )
        for index in range(count)
    ]


def _mixed_workload(delay_count: int, delay_seconds: float) -> list[WorkloadSpec]:
    specs = _delay_workload(delay_count, delay_seconds)
    specs.append(
        WorkloadSpec(
            submission=_submission(900, "mixed-cpu", "lab-bench"),
            analyzer_id=CpuBoundAnalyzer.analyzer_id,
        )
    )
    specs.append(
        WorkloadSpec(
            submission=_submission(901, "mixed-failing", "lab-bench"),
            analyzer_id=FailingAnalyzer.analyzer_id,
        )
    )
    return specs


def _registry_for(
    *,
    delay_seconds: float,
    cpu_iterations: int,
) -> AnalyzerRegistry:
    registry = AnalyzerRegistry()
    registry.register(
        DelayAnalyzer.analyzer_id,
        lambda: DelayAnalyzer(delay_seconds),
    )
    registry.register(
        CpuBoundAnalyzer.analyzer_id,
        lambda: CpuBoundAnalyzer(cpu_iterations),
    )
    registry.register(FailingAnalyzer.analyzer_id, FailingAnalyzer)
    return registry


def _catalog() -> InMemoryAssignmentCatalog:
    return InMemoryAssignmentCatalog(
        [
            Assignment(
                assignment_id="lab-bench",
                allowed_template="def solve():\n    return result\n",
                requirements=("Benchmark",),
            )
        ]
    )


def _context(catalog: InMemoryAssignmentCatalog) -> AnalysisContext:
    assignment = catalog.get("lab-bench")
    assert assignment is not None
    return AnalysisContext(assignment=assignment)


def _is_error_report(report: AnalysisReport) -> bool:
    return any(finding.kind == "processing_error" for finding in report.findings)


def _run_sequential_once(
    specs: list[WorkloadSpec],
    registry: AnalyzerRegistry,
    catalog: InMemoryAssignmentCatalog,
) -> tuple[int, dict[str, int]]:
    statuses: dict[str, int] = {}
    errors = 0
    context = _context(catalog)
    service = AnalysisService(registry)
    for spec in specs:
        report = service.analyze(spec.submission, context, spec.analyzer_id)
        failed = _is_error_report(report)
        errors += int(failed)
        status = "failed" if failed else "succeeded"
        statuses[status] = statuses.get(status, 0) + 1
    return errors, statuses


def _run_executor_once(
    specs: list[WorkloadSpec],
    registry: AnalyzerRegistry,
    catalog: InMemoryAssignmentCatalog,
    *,
    concurrency_limit: int,
    backend: Backend,
) -> tuple[int, dict[str, int]]:
    repository = InMemorySubmissionRepository()
    for spec in specs:
        repository.add(spec.submission)
    service = JobService(
        repository,
        catalog,
        registry,
        queue_limit=len(specs),
    )
    job_ids: list[str] = []
    for index, spec in enumerate(specs):
        job = service.enqueue_analysis(
            spec.submission.submission_id,
            spec.analyzer_id,
            f"bench:{index}:{spec.submission.submission_id}",
        ).job
        job_ids.append(job.job_id)
    with AnalysisJobExecutor(
        service,
        registry,
        concurrency_limit=concurrency_limit,
        timeout_seconds=120.0,
        backend=backend,
    ) as executor:
        jobs = executor.run_queued(job_ids)
    statuses: dict[str, int] = {}
    for job in jobs:
        statuses[job.status.value] = statuses.get(job.status.value, 0) + 1
    errors = sum(1 for job in jobs if job.status is not JobStatus.SUCCEEDED)
    return errors, statuses


def _measure(
    runner: Any,
    repeats: int,
) -> dict[str, object]:
    wall_runs: list[float] = []
    throughput_runs: list[float] = []
    error_counts: list[int] = []
    status_counts: list[dict[str, int]] = []
    for _ in range(repeats):
        start = time.perf_counter()
        errors, statuses = runner()
        wall = time.perf_counter() - start
        job_count = sum(statuses.values())
        wall_runs.append(wall)
        throughput_runs.append(job_count / wall if wall > 0 else 0.0)
        error_counts.append(errors)
        status_counts.append(statuses)
    return {
        "wall_seconds_median": statistics.median(wall_runs),
        "throughput_jobs_per_second_median": statistics.median(throughput_runs),
        "error_count": error_counts[-1],
        "error_counts": error_counts,
        "wall_seconds_runs": wall_runs,
        "throughput_runs": throughput_runs,
        "status_counts": status_counts,
    }


def _environment() -> dict[str, object]:
    return {
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "executable": sys.executable,
    }


def run_benchmark(
    *,
    repeats: int = 3,
    delay_jobs: int = 12,
    delay_seconds: float = 0.03,
    delay_concurrency: int = 4,
    cpu_jobs: int = 8,
    cpu_iterations: int = 1_000_000,
    cpu_concurrency: int = 4,
    mixed_delay_jobs: int = 6,
    mixed_concurrency: int = 4,
) -> dict[str, object]:
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    if min(delay_jobs, cpu_jobs, mixed_delay_jobs) < 1:
        raise ValueError("workload sizes must be positive")
    if delay_seconds <= 0 or cpu_iterations <= 0:
        raise ValueError("delay and CPU work must be positive")
    if min(delay_concurrency, cpu_concurrency, mixed_concurrency) < 1:
        raise ValueError("concurrency limits must be positive")

    catalog = _catalog()
    delay_specs = _delay_workload(delay_jobs, delay_seconds)
    cpu_specs = _cpu_workload(cpu_jobs)
    mixed_specs = _mixed_workload(mixed_delay_jobs, delay_seconds)
    delay_registry = _registry_for(delay_seconds=delay_seconds, cpu_iterations=cpu_iterations)
    cpu_registry = _registry_for(delay_seconds=delay_seconds, cpu_iterations=cpu_iterations)
    mixed_registry = _registry_for(delay_seconds=delay_seconds, cpu_iterations=cpu_iterations)

    delay_results: dict[str, object] = {
        "sequential": _measure(
            lambda: _run_sequential_once(delay_specs, delay_registry, catalog),
            repeats,
        ),
        "threads": _measure(
            lambda: _run_executor_once(
                delay_specs,
                delay_registry,
                catalog,
                concurrency_limit=delay_concurrency,
                backend="thread",
            ),
            repeats,
        ),
    }
    cpu_results: dict[str, object] = {
        "sequential": _measure(
            lambda: _run_sequential_once(cpu_specs, cpu_registry, catalog),
            repeats,
        ),
        "threads": _measure(
            lambda: _run_executor_once(
                cpu_specs,
                cpu_registry,
                catalog,
                concurrency_limit=cpu_concurrency,
                backend="thread",
            ),
            repeats,
        ),
        "processes": _measure(
            lambda: _run_executor_once(
                cpu_specs,
                cpu_registry,
                catalog,
                concurrency_limit=cpu_concurrency,
                backend="process",
            ),
            repeats,
        ),
    }
    selected_sequential = _measure(
        lambda: _run_sequential_once(mixed_specs, mixed_registry, catalog),
        repeats,
    )
    selected_concurrent = _measure(
        lambda: _run_executor_once(
            mixed_specs,
            mixed_registry,
            catalog,
            concurrency_limit=mixed_concurrency,
            backend="thread",
        ),
        repeats,
    )
    notes = (
        "Последовательный режим вызывает анализаторы напрямую в текущем потоке. "
        "Конкурентные режимы используют управляемые задания, ограничение concurrency "
        "и один и тот же набор сдач; повторы включают запуск и закрытие executor."
    )
    return {
        "schema_id": BENCHMARK_SCHEMA_ID,
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": _environment(),
        "parameters": {
            "repeats": repeats,
            "delay_jobs": delay_jobs,
            "delay_seconds": delay_seconds,
            "delay_concurrency": delay_concurrency,
            "cpu_jobs": cpu_jobs,
            "cpu_iterations": cpu_iterations,
            "cpu_concurrency": cpu_concurrency,
            "mixed_delay_jobs": mixed_delay_jobs,
            "mixed_concurrency": mixed_concurrency,
            "selected_backend": "thread",
            "selected_timeout_seconds": 120.0,
            "load_model": "deterministic synthetic submissions; fixed delay or fixed CPU loop",
        },
        "results": {
            "delaying_source": delay_results,
            "cpu_analysis": cpu_results,
            "selected_mode": {
                "backend": "thread",
                "concurrency_limit": mixed_concurrency,
                "job_count": len(mixed_specs),
                "sequential": selected_sequential,
                "concurrent": selected_concurrent,
                "error_count_equal": (
                    selected_sequential["error_count"] == selected_concurrent["error_count"]
                ),
            },
        },
        "notes": notes,
        "analyzer_versions": {
            LengthAnalyzer.analyzer_id: LengthAnalyzer.analyzer_version,
            DelayAnalyzer.analyzer_id: DelayAnalyzer.analyzer_version,
            CpuBoundAnalyzer.analyzer_id: CpuBoundAnalyzer.analyzer_version,
            FailingAnalyzer.analyzer_id: FailingAnalyzer.analyzer_version,
        },
        "config_hash_examples": {
            "baseline": sha256_hex(_context(catalog).config_payload()),
        },
    }
