import json
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from school_lab.ports import SourceRecord, SubmissionSource
from school_lab.sources import InMemorySubmissionSource, JsonlSubmissionSource

SourceFactory = Callable[[list[dict[str, Any]]], SubmissionSource]


@pytest.fixture(params=["jsonl", "memory"])
def source_factory(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> SourceFactory:
    if request.param == "jsonl":

        def make_jsonl(records: list[dict[str, Any]]) -> SubmissionSource:
            path = tmp_path / "records.jsonl"
            lines = [json.dumps(record) for record in records]
            path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            return JsonlSubmissionSource(path)

        return make_jsonl

    def make_memory(records: list[dict[str, Any]]) -> SubmissionSource:
        return InMemorySubmissionSource(records)

    return make_memory


def test_source_requires_context_manager(source_factory: SourceFactory) -> None:
    source = source_factory([{"id": 1}])

    with pytest.raises(RuntimeError):
        list(source)


def test_source_yields_records_with_line_numbers(source_factory: SourceFactory) -> None:
    source = source_factory([{"id": 1}, {"id": 2}])

    with source as entered:
        assert entered is source
        records = list(source)

    assert records == [
        SourceRecord(line=1, payload={"id": 1}),
        SourceRecord(line=2, payload={"id": 2}),
    ]


def test_source_yields_nothing_for_empty_input(source_factory: SourceFactory) -> None:
    source = source_factory([])

    with source:
        assert list(source) == []


def test_source_can_be_reused_after_exit(source_factory: SourceFactory) -> None:
    source = source_factory([{"id": 1}])

    with source:
        first = list(source)
    with source:
        second = list(source)

    assert first == second


def test_source_cannot_be_entered_twice(source_factory: SourceFactory) -> None:
    source = source_factory([{"id": 1}])

    with source, pytest.raises(RuntimeError):
        source.__enter__()


def test_source_does_not_mutate_input_records(source_factory: SourceFactory) -> None:
    records = [{"id": 1, "nested": {"value": True}}]
    original = deepcopy(records)
    source = source_factory(records)

    with source:
        list(source)

    assert records == original
