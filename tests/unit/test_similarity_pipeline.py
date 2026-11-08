import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from school_lab.models import Assignment
from school_lab.ports import SourceRecord
from school_lab.repositories import InMemoryAssignmentCatalog
from school_lab.similarity.corpus import CorpusLineError
from school_lab.similarity.pipeline import (
    iter_corpus_features,
    iter_corpus_submissions,
    stream_corpus_features,
)
from school_lab.sources import JsonlSubmissionSource

CATALOG = InMemoryAssignmentCatalog(
    [
        Assignment(
            assignment_id="lab-1",
            allowed_template="def solve():\n    return result\n",
            requirements=("Implement solve",),
        )
    ]
)


def raw_submission(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "submission_id": "sub-001",
        "student_id": "student-001",
        "assignment_id": "lab-1",
        "family_id": "fam-01",
        "split": "tuning",
        "variant": "original",
        "derived_from": None,
        "provenance": "synthetic test fixture",
        "code": "x = 1\n",
    }
    data.update(overrides)
    return data


def test_iter_corpus_submissions_validates_records() -> None:
    records = [
        SourceRecord(line=2, payload=raw_submission()),
        SourceRecord(line=3, format_error="Invalid JSON: bad"),
    ]
    iterator = iter_corpus_submissions(records)
    first = next(iterator)
    assert first.submission_id == "sub-001"
    with pytest.raises(CorpusLineError) as error:
        next(iterator)
    assert error.value.line == 3
    assert error.value.field == "$"

    schema_iterator = iter_corpus_submissions(
        [SourceRecord(line=4, payload=raw_submission(split="bad"))]
    )
    with pytest.raises(CorpusLineError) as schema_error:
        next(schema_iterator)
    assert schema_error.value.line == 4
    assert schema_error.value.field == "split"


def test_iter_corpus_submissions_empty() -> None:
    assert list(iter_corpus_submissions([])) == []


def test_iter_corpus_features_is_lazy_and_closes_without_pulling_more() -> None:
    consumed: list[int] = []

    def records() -> Iterator[SourceRecord]:
        consumed.append(1)
        yield SourceRecord(line=1, payload=raw_submission())
        consumed.append(2)
        raise AssertionError("second record must not be read")

    iterator = iter_corpus_features(records(), CATALOG, method="token")
    features = next(iterator)
    assert features.submission_id == "sub-001"
    assert features.method == "token"
    assert consumed == [1]
    iterator.close()
    assert consumed == [1]


def test_iter_corpus_features_checks_assignment_with_source_line() -> None:
    records = [
        SourceRecord(line=1, payload=raw_submission()),
        SourceRecord(line=2, payload=raw_submission(assignment_id="missing")),
    ]
    iterator = iter_corpus_features(records, CATALOG, method="ast")
    first = next(iterator)
    assert first.method == "ast"
    with pytest.raises(CorpusLineError) as error:
        next(iterator)
    assert error.value.line == 2
    assert error.value.field == "assignment_id"
    assert "missing" in error.value.message


def test_iter_corpus_features_reports_schema_error_with_line() -> None:
    iterator = iter_corpus_features(
        [SourceRecord(line=7, payload=raw_submission(split="bad"))],
        CATALOG,
    )
    with pytest.raises(CorpusLineError) as error:
        next(iterator)
    assert error.value.line == 7
    assert error.value.field == "split"


def test_iter_corpus_features_propagates_invalid_method() -> None:
    iterator = iter_corpus_features(
        [SourceRecord(line=1, payload=raw_submission())],
        CATALOG,
        method="mystery",  # type: ignore[arg-type]
    )
    with pytest.raises(ValueError, match="Unknown similarity method"):
        next(iterator)


def test_stream_corpus_features_is_lazy_and_reports_line(tmp_path: Path) -> None:
    path = tmp_path / "corpus.jsonl"
    path.write_text(
        json.dumps(raw_submission())
        + "\n"
        + json.dumps(raw_submission(assignment_id="missing"))
        + "\n",
        encoding="utf-8",
    )
    iterator = stream_corpus_features(path, CATALOG, method="token")
    features = next(iterator)
    assert features.submission_id == "sub-001"
    with pytest.raises(CorpusLineError) as error:
        next(iterator)
    assert error.value.line == 2
    assert error.value.field == "assignment_id"


def test_stream_corpus_features_closes_source_on_early_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "corpus.jsonl"
    path.write_text(json.dumps(raw_submission()) + "\n", encoding="utf-8")
    closed: list[bool] = []

    class TrackingSource(JsonlSubmissionSource):
        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            closed.append(True)
            super().__exit__(exc_type, exc, tb)

    monkeypatch.setattr("school_lab.similarity.pipeline.JsonlSubmissionSource", TrackingSource)
    iterator = stream_corpus_features(path, CATALOG)
    next(iterator)
    assert closed == []
    iterator.close()
    assert closed == [True]


def test_stream_corpus_features_closes_source_on_exhaustion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "corpus.jsonl"
    path.write_text(json.dumps(raw_submission()) + "\n", encoding="utf-8")
    closed: list[bool] = []

    class TrackingSource(JsonlSubmissionSource):
        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            closed.append(True)
            super().__exit__(exc_type, exc, tb)

    monkeypatch.setattr("school_lab.similarity.pipeline.JsonlSubmissionSource", TrackingSource)
    features = list(stream_corpus_features(path, CATALOG, method="ast"))
    assert [item.submission_id for item in features] == ["sub-001"]
    assert closed == [True]


def test_stream_corpus_features_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "empty.jsonl"
    path.write_text("\n\n", encoding="utf-8")
    assert list(stream_corpus_features(path, CATALOG)) == []
