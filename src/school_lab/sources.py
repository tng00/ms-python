"""Submission sources feeding raw records into the intake service."""

import json
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import TracebackType
from typing import Self, TextIO

from school_lab.ports import SourceRecord

Opener = Callable[[Path], TextIO]


def _open_text(path: Path) -> TextIO:
    return path.open("r", encoding="utf-8")


class JsonlSubmissionSource:
    """Reads a JSONL file and keeps it open only inside a context manager."""

    def __init__(self, path: Path, *, opener: Opener = _open_text) -> None:
        self._path = path
        self._opener = opener
        self._file: TextIO | None = None

    def __enter__(self) -> Self:
        if self._file is not None:
            raise RuntimeError("Source is already open")
        self._file = self._opener(self._path)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        file = self._file
        self._file = None
        if file is not None:
            file.close()

    def __iter__(self) -> Iterator[SourceRecord]:
        if self._file is None:
            raise RuntimeError("JsonlSubmissionSource must be used as a context manager")
        for line_number, line in enumerate(self._file, start=1):
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                yield SourceRecord(
                    line=line_number,
                    format_error=f"Invalid JSON: {exc.msg} at column {exc.pos}",
                )
                continue
            yield SourceRecord(line=line_number, payload=payload)


class InMemorySubmissionSource:
    """In-memory submission source with the same lifecycle contract as the JSONL source."""

    def __init__(self, records: Iterable[object]) -> None:
        self._records = tuple(records)
        self._open = False

    def __enter__(self) -> Self:
        if self._open:
            raise RuntimeError("Source is already open")
        self._open = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._open = False

    def __iter__(self) -> Iterator[SourceRecord]:
        if not self._open:
            raise RuntimeError("InMemorySubmissionSource must be used as a context manager")
        for line_number, payload in enumerate(self._records, start=1):
            yield SourceRecord(line=line_number, payload=payload)
