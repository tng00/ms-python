import threading
from concurrent.futures import CancelledError

import pytest

from school_lab.analysis import AnalysisContext
from school_lab.jobs.adapters import ControlledAnalyzer
from school_lab.jobs.cancellation import CancellationToken
from school_lab.models import AIDeclaration, Assignment, Submission


def _submission() -> Submission:
    return Submission(
        schema_version=1,
        submission_id="sub-1",
        student_id="student-1",
        assignment_id="lab-1",
        submitted_at="2026-05-01T10:00:00+00:00",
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


def _context() -> AnalysisContext:
    return AnalysisContext(
        assignment=Assignment(
            assignment_id="lab-1",
            allowed_template="def solve():\n    return result\n",
            requirements=("Requirement",),
        )
    )


def test_controlled_delay_adapter_completes_after_release() -> None:
    adapter = ControlledAnalyzer(behavior="delay")
    adapter.release()

    report = adapter.analyze(_submission(), _context())

    assert report.analyzer_id == "controlled"
    assert report.findings[0].explanation == "Controlled analyzer completed (delay)."
    assert adapter.calls == 1


def test_controlled_error_adapter_raises_configured_error() -> None:
    adapter = ControlledAnalyzer(behavior="error", error_message="boom")

    with pytest.raises(RuntimeError, match="boom"):
        adapter.analyze(_submission(), _context())


def test_controlled_adapter_rejects_unknown_behavior() -> None:
    with pytest.raises(ValueError, match="behavior"):
        ControlledAnalyzer(behavior="magic")  # type: ignore[arg-type]


def test_cancellable_adapter_stops_when_token_is_cancelled() -> None:
    adapter = ControlledAnalyzer(behavior="hang")
    cancellation = CancellationToken()
    thread = threading.Thread(
        target=lambda: (adapter.started.wait(2), cancellation.cancel()),
    )

    thread.start()
    try:
        with pytest.raises(CancelledError, match="cancelled"):
            adapter.analyze_cancellable(_submission(), _context(), cancellation)
    finally:
        thread.join(timeout=2)


def test_cancellable_adapter_checks_an_already_cancelled_token() -> None:
    adapter = ControlledAnalyzer(behavior="hang")
    cancellation = CancellationToken()
    cancellation.cancel()

    with pytest.raises(CancelledError):
        adapter.analyze_cancellable(_submission(), _context(), cancellation)


def test_cancellation_token_callbacks_run_exactly_once() -> None:
    token = CancellationToken()
    calls: list[str] = []
    token.add_callback(lambda: calls.append("first"))
    token.cancel()
    token.add_callback(lambda: calls.append("late"))
    token.cancel()

    assert token.is_cancelled is True
    assert token.wait(0.01) is True
    assert calls == ["first", "late"]
