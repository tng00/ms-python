"""Application ports expressed as structural protocols."""

from collections.abc import Iterator
from dataclasses import dataclass
from types import TracebackType
from typing import Protocol, Self

from school_lab.models import AnalysisContext, AnalysisReport, Assignment, Submission


class SubmissionRepository(Protocol):
    def get(self, submission_id: str) -> Submission | None: ...

    def add(self, submission: Submission) -> None: ...


class AssignmentCatalog(Protocol):
    def get(self, assignment_id: str) -> Assignment | None: ...


@dataclass(frozen=True, slots=True)
class SourceRecord:
    line: int
    payload: object | None = None
    format_error: str | None = None


class SubmissionSource(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    def __iter__(self) -> Iterator[SourceRecord]: ...


class Analyzer(Protocol):
    analyzer_id: str
    analyzer_version: str

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport: ...
