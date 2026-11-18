"""Controllable slow/error/hanging adapter used by tests and demonstrations."""

import threading
from concurrent.futures import CancelledError
from typing import Literal

from school_lab.analysis import build_report
from school_lab.jobs.cancellation import CancellationToken
from school_lab.models import AnalysisContext, AnalysisReport, Finding, Submission

ControlledBehavior = Literal["delay", "error", "hang"]


class ControlledAnalyzer:
    """Analyzer whose execution is gated by deterministic events.

    ``delay`` and ``hang`` wait until either ``release()`` is called or the
    cancellation token fires.  ``error`` raises a controlled exception.
    """

    analyzer_version: str = "1.0.0"

    def __init__(
        self,
        *,
        analyzer_id: str = "controlled",
        behavior: ControlledBehavior = "delay",
        started: threading.Event | None = None,
        error_message: str = "controlled adapter failure",
    ) -> None:
        if behavior not in {"delay", "error", "hang"}:
            raise ValueError(f"Unknown controlled behavior {behavior!r}")
        self.analyzer_id = analyzer_id
        self.behavior: ControlledBehavior = behavior
        self.started = started if started is not None else threading.Event()
        self.error_message = error_message
        self.calls = 0
        self._condition = threading.Condition()
        self._released = False
        self._lock = threading.Lock()

    def release(self) -> None:
        with self._condition:
            self._released = True
            self._condition.notify_all()

    def _cancel(self) -> None:
        with self._condition:
            self._condition.notify_all()

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        with self._lock:
            self.calls += 1
        self.started.set()
        if self.behavior == "error":
            raise RuntimeError(self.error_message)
        with self._condition:
            while not self._released:
                self._condition.wait()
        return self._report(submission, context)

    def analyze_cancellable(
        self,
        submission: Submission,
        context: AnalysisContext,
        cancellation: CancellationToken,
    ) -> AnalysisReport:
        with self._lock:
            self.calls += 1
        self.started.set()
        if self.behavior == "error":
            raise RuntimeError(self.error_message)
        cancellation.add_callback(self._cancel)
        if cancellation.is_cancelled:
            raise CancelledError("Controlled analyzer was cancelled")
        with self._condition:
            while not self._released and not cancellation.is_cancelled:
                self._condition.wait()
        if cancellation.is_cancelled:
            raise CancelledError("Controlled analyzer was cancelled")
        return self._report(submission, context)

    def _report(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        finding = Finding(
            kind="rubric_feedback",
            score=None,
            evidence=(),
            explanation=f"Controlled analyzer completed ({self.behavior}).",
        )
        return build_report(
            submission=submission,
            context=context,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            findings=(finding,),
        )
