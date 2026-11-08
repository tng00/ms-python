"""Lazy read -> validate -> features pipeline over JSONL sources."""

from collections.abc import Iterable, Iterator
from pathlib import Path

from school_lab.errors import SchemaError
from school_lab.ports import AssignmentCatalog, SourceRecord
from school_lab.similarity.corpus import CorpusLineError, parse_corpus_submission
from school_lab.similarity.feature_base import NGRAM_SIZE
from school_lab.similarity.features import extract_features
from school_lab.similarity.models import CodeFeatures, CorpusSubmission, Method
from school_lab.sources import JsonlSubmissionSource


def iter_corpus_submissions(
    source: Iterable[SourceRecord],
) -> Iterator[CorpusSubmission]:
    for record in source:
        if record.format_error is not None:
            raise CorpusLineError(record.line, "$", record.format_error)
        try:
            yield parse_corpus_submission(record.payload)
        except SchemaError as exc:
            raise CorpusLineError(record.line, exc.field, exc.message) from exc


def iter_corpus_features(
    source: Iterable[SourceRecord],
    assignments: AssignmentCatalog,
    *,
    method: Method = "token",
    ngram_size: int = NGRAM_SIZE,
) -> Iterator[CodeFeatures]:
    for record in source:
        if record.format_error is not None:
            raise CorpusLineError(record.line, "$", record.format_error)
        try:
            submission = parse_corpus_submission(record.payload)
        except SchemaError as exc:
            raise CorpusLineError(record.line, exc.field, exc.message) from exc
        assignment = assignments.get(submission.assignment_id)
        if assignment is None:
            raise CorpusLineError(
                record.line,
                "assignment_id",
                f"Assignment {submission.assignment_id!r} is not defined in assignments.json",
            )
        yield extract_features(
            submission,
            assignment,
            method=method,
            ngram_size=ngram_size,
        )


def stream_corpus_features(
    path: Path,
    assignments: AssignmentCatalog,
    *,
    method: Method = "token",
    ngram_size: int = NGRAM_SIZE,
) -> Iterator[CodeFeatures]:
    with JsonlSubmissionSource(path) as source:
        yield from iter_corpus_features(
            source,
            assignments,
            method=method,
            ngram_size=ngram_size,
        )
