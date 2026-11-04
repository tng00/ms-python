import io
from pathlib import Path

import pytest

from school_lab.ports import SourceRecord
from school_lab.sources import JsonlSubmissionSource


class TrackingStream(io.StringIO):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.close_count = 0

    def close(self) -> None:
        self.close_count += 1
        super().close()


def test_jsonl_source_skips_blank_lines_and_keeps_original_line_numbers(tmp_path: Path) -> None:
    path = tmp_path / "submissions.jsonl"
    path.write_text('{"id": 1}\n\n{"id": 2}\n', encoding="utf-8")

    with JsonlSubmissionSource(path) as source:
        records = list(source)

    assert records == [
        SourceRecord(line=1, payload={"id": 1}),
        SourceRecord(line=3, payload={"id": 2}),
    ]


def test_jsonl_source_reports_invalid_json_and_continues(tmp_path: Path) -> None:
    path = tmp_path / "submissions.jsonl"
    path.write_text('{"id": 1}\n{broken\n{"id": 2}\n', encoding="utf-8")

    with JsonlSubmissionSource(path) as source:
        records = list(source)

    assert records[0] == SourceRecord(line=1, payload={"id": 1})
    assert records[1].line == 2
    assert records[1].payload is None
    assert records[1].format_error is not None
    assert "Invalid JSON" in records[1].format_error
    assert records[2] == SourceRecord(line=3, payload={"id": 2})


def test_jsonl_source_closes_file_on_completion() -> None:
    stream = TrackingStream('{"id": 1}\n')
    source = JsonlSubmissionSource(Path("unused.jsonl"), opener=lambda _: stream)

    with source:
        records = list(source)

    assert records == [SourceRecord(line=1, payload={"id": 1})]
    assert stream.closed
    assert stream.close_count == 1


def test_jsonl_source_closes_file_on_early_exit() -> None:
    stream = TrackingStream('{"id": 1}\n{"id": 2}\n')
    source = JsonlSubmissionSource(Path("unused.jsonl"), opener=lambda _: stream)

    with source:
        for record in source:
            assert record.line == 1
            break

    assert stream.closed
    assert stream.close_count == 1


def test_jsonl_source_closes_file_on_exception() -> None:
    stream = TrackingStream('{"id": 1}\n')
    source = JsonlSubmissionSource(Path("unused.jsonl"), opener=lambda _: stream)

    with pytest.raises(RuntimeError, match="boom"), source:
        raise RuntimeError("boom")

    assert stream.closed
    assert stream.close_count == 1


def test_jsonl_source_iteration_outside_context_raises() -> None:
    stream = TrackingStream('{"id": 1}\n')
    source = JsonlSubmissionSource(Path("unused.jsonl"), opener=lambda _: stream)

    with pytest.raises(RuntimeError):
        list(source)

    assert stream.close_count == 0


def test_jsonl_source_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError), JsonlSubmissionSource(tmp_path / "missing.jsonl"):
        pass
