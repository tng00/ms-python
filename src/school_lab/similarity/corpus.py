"""Strict parsing and streaming of the synthetic similarity corpus."""

import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, cast

from school_lab.errors import SchemaError
from school_lab.similarity.models import (
    DERIVATION_RELATIONS,
    SPLITS,
    CorpusPair,
    CorpusSubmission,
    DerivationRelation,
    Split,
)
from school_lab.sources import JsonlSubmissionSource

_SUBMISSION_FIELDS = frozenset(
    {
        "submission_id",
        "student_id",
        "assignment_id",
        "family_id",
        "split",
        "variant",
        "derived_from",
        "provenance",
        "code",
    }
)
_PAIR_FIELDS = frozenset(
    {
        "pair_id",
        "left_submission_id",
        "right_submission_id",
        "assignment_id",
        "family_id",
        "left_family_id",
        "right_family_id",
        "split",
        "derivation_relation",
        "template_only",
        "provenance",
    }
)


class CorpusLineError(Exception):
    """Raised when a corpus JSONL line cannot be read or validated."""

    def __init__(self, line: int, field: str, message: str) -> None:
        super().__init__(f"line {line}: {field}: {message}")
        self.line = line
        self.field = field
        self.message = message


def _require_object(value: object, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise SchemaError(field, f"Expected a JSON object, got {type(value).__name__}")
    return value


def _check_keys(data: Mapping[str, Any], expected: frozenset[str], prefix: str) -> None:
    for key in data:
        if not isinstance(key, str):
            raise SchemaError(prefix or "$", "Object keys must be strings")
    keys = set(data)
    missing = sorted(expected - keys)
    if missing:
        name = missing[0]
        raise SchemaError(
            f"{prefix}.{name}" if prefix else name, f"Missing required field {name!r}"
        )
    extra = sorted(keys - expected)
    if extra:
        name = extra[0]
        raise SchemaError(f"{prefix}.{name}" if prefix else name, f"Unknown field {name!r}")


def _required_str(data: Mapping[str, Any], key: str) -> str:
    value = data[key]
    if not isinstance(value, str):
        raise SchemaError(key, f"Expected a string, got {type(value).__name__}")
    if not value.strip():
        raise SchemaError(key, "Value must be non-empty after strip()")
    return value


def _optional_str(data: Mapping[str, Any], key: str) -> str | None:
    value = data[key]
    if value is None:
        return None
    if not isinstance(value, str):
        raise SchemaError(key, f"Expected a string or null, got {type(value).__name__}")
    if not value.strip():
        raise SchemaError(key, "Value must be non-empty after strip() or null")
    return value


def _required_bool(data: Mapping[str, Any], key: str) -> bool:
    value = data[key]
    if not isinstance(value, bool):
        raise SchemaError(key, f"Expected a boolean, got {type(value).__name__}")
    return value


def _required_code(data: Mapping[str, Any]) -> str:
    value = data["code"]
    if not isinstance(value, str):
        raise SchemaError("code", f"Expected a string, got {type(value).__name__}")
    return value


def _required_split(data: Mapping[str, Any]) -> Split:
    value = data["split"]
    if not isinstance(value, str) or value not in SPLITS:
        raise SchemaError("split", "Expected 'tuning' or 'evaluation'")
    return cast(Split, value)


def _required_relation(data: Mapping[str, Any]) -> DerivationRelation:
    value = data["derivation_relation"]
    if not isinstance(value, str) or value not in DERIVATION_RELATIONS:
        raise SchemaError("derivation_relation", "Unknown derivation relation")
    return cast(DerivationRelation, value)


def parse_corpus_submission(raw: object) -> CorpusSubmission:
    data = _require_object(raw, "$")
    _check_keys(data, _SUBMISSION_FIELDS, "")
    return CorpusSubmission(
        submission_id=_required_str(data, "submission_id"),
        student_id=_required_str(data, "student_id"),
        assignment_id=_required_str(data, "assignment_id"),
        family_id=_required_str(data, "family_id"),
        split=_required_split(data),
        variant=_required_str(data, "variant"),
        derived_from=_optional_str(data, "derived_from"),
        provenance=_required_str(data, "provenance"),
        code=_required_code(data),
    )


def parse_corpus_pair(raw: object) -> CorpusPair:
    data = _require_object(raw, "$")
    _check_keys(data, _PAIR_FIELDS, "")
    left_id = _required_str(data, "left_submission_id")
    right_id = _required_str(data, "right_submission_id")
    if left_id == right_id:
        raise SchemaError("right_submission_id", "A pair must reference two different submissions")
    left_family_id = _required_str(data, "left_family_id")
    right_family_id = _required_str(data, "right_family_id")
    family_id = _optional_str(data, "family_id")
    if family_id is not None and family_id not in {left_family_id, right_family_id}:
        raise SchemaError("family_id", "family_id must match at least one referenced family")
    return CorpusPair(
        pair_id=_required_str(data, "pair_id"),
        left_submission_id=left_id,
        right_submission_id=right_id,
        assignment_id=_required_str(data, "assignment_id"),
        family_id=family_id,
        left_family_id=left_family_id,
        right_family_id=right_family_id,
        split=_required_split(data),
        derivation_relation=_required_relation(data),
        template_only=_required_bool(data, "template_only"),
        provenance=_required_str(data, "provenance"),
    )


def stream_corpus_pairs(path: Path) -> Iterator[CorpusPair]:
    with JsonlSubmissionSource(path) as source:
        for record in source:
            if record.format_error is not None:
                raise CorpusLineError(record.line, "$", record.format_error)
            try:
                yield parse_corpus_pair(record.payload)
            except SchemaError as exc:
                raise CorpusLineError(record.line, exc.field, exc.message) from exc


def parse_corpus_submissions_from_text(text: str) -> Iterator[CorpusSubmission]:
    """Test helper and simple iterator over JSONL text, one record at a time."""
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise CorpusLineError(line_number, "$", f"Invalid JSON: {exc.msg}") from exc
        try:
            yield parse_corpus_submission(raw)
        except SchemaError as exc:
            raise CorpusLineError(line_number, exc.field, exc.message) from exc
