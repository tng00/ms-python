"""Managed analysis jobs: queueing, bounded execution, and durable state."""

from school_lab.jobs.adapters import ControlledAnalyzer
from school_lab.jobs.cancellation import CancellationToken
from school_lab.jobs.diagnostics import build_diagnostics
from school_lab.jobs.executor import AnalysisJobExecutor
from school_lab.jobs.retry import RetryPolicy
from school_lab.jobs.service import JobEnqueueResult, JobService

__all__ = [
    "AnalysisJobExecutor",
    "CancellationToken",
    "ControlledAnalyzer",
    "JobEnqueueResult",
    "JobService",
    "RetryPolicy",
    "build_diagnostics",
]
