import json
from pathlib import Path
from typing import Any

import pytest

from school_lab.errors import SchemaError
from school_lab.similarity.corpus import (
    CorpusLineError,
    parse_corpus_pair,
    parse_corpus_submission,
    parse_corpus_submissions_from_text,
    stream_corpus_pairs,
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


def raw_pair(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "pair_id": "pair-001",
        "left_submission_id": "sub-001",
        "right_submission_id": "sub-002",
        "assignment_id": "lab-1",
        "family_id": "fam-01",
        "left_family_id": "fam-01",
        "right_family_id": "fam-01",
        "split": "tuning",
        "derivation_relation": "exact_copy",
        "template_only": False,
        "provenance": "synthetic pair provenance",
    }
    data.update(overrides)
    return data


def test_parse_corpus_submission_valid() -> None:
    submission = parse_corpus_submission(raw_submission())
    assert submission.submission_id == "sub-001"
    assert submission.student_id == "student-001"
    assert submission.assignment_id == "lab-1"
    assert submission.family_id == "fam-01"
    assert submission.split == "tuning"
    assert submission.variant == "original"
    assert submission.derived_from is None
    assert submission.provenance == "synthetic test fixture"
    assert submission.code == "x = 1\n"
    with_origin = parse_corpus_submission(raw_submission(derived_from="sub-000"))
    assert with_origin.derived_from == "sub-000"


@pytest.mark.parametrize(
    ("mutation", "field"),
    [
        (lambda data: data.pop("code"), "code"),
        (lambda data: data.update(extra=1), "extra"),
        (lambda data: data.update(submission_id=1), "submission_id"),
        (lambda data: data.update(student_id="  "), "student_id"),
        (lambda data: data.update(assignment_id=None), "assignment_id"),
        (lambda data: data.update(family_id=""), "family_id"),
        (lambda data: data.update(split="test"), "split"),
        (lambda data: data.update(variant=" "), "variant"),
        (lambda data: data.update(derived_from=" "), "derived_from"),
        (lambda data: data.update(derived_from=1), "derived_from"),
        (lambda data: data.update(provenance=1), "provenance"),
        (lambda data: data.update(code=1), "code"),
    ],
)
def test_parse_corpus_submission_rejects_invalid_fields(mutation: Any, field: str) -> None:
    data = raw_submission()
    mutation(data)
    with pytest.raises(SchemaError) as exc_info:
        parse_corpus_submission(data)
    assert exc_info.value.field == field


def test_parse_corpus_submission_requires_object() -> None:
    with pytest.raises(SchemaError, match="Expected a JSON object"):
        parse_corpus_submission([])


def test_parse_corpus_submission_rejects_non_string_keys() -> None:
    data: dict[Any, Any] = raw_submission()
    data[1] = "x"
    with pytest.raises(SchemaError, match="Object keys must be strings"):
        parse_corpus_submission(data)


@pytest.mark.parametrize(
    "relation",
    ["exact_copy", "formatting_change", "identifier_rename", "common_template", "independent"],
)
def test_parse_corpus_pair_valid_relations(relation: str) -> None:
    pair = parse_corpus_pair(raw_pair(derivation_relation=relation))
    assert pair.derivation_relation == relation
    assert pair.pair_id == "pair-001"
    assert pair.family_id == "fam-01"
    assert pair.template_only is False


def test_parse_corpus_pair_allows_cross_family_null_family() -> None:
    pair = parse_corpus_pair(
        raw_pair(
            family_id=None,
            right_family_id="fam-02",
            derivation_relation="independent",
            template_only=False,
        )
    )
    assert pair.family_id is None
    assert pair.left_family_id == "fam-01"
    assert pair.right_family_id == "fam-02"


@pytest.mark.parametrize(
    ("mutation", "field"),
    [
        (lambda data: data.pop("pair_id"), "pair_id"),
        (lambda data: data.update(extra=1), "extra"),
        (
            lambda data: data.update(left_submission_id="sub-001", right_submission_id="sub-001"),
            "right_submission_id",
        ),
        (lambda data: data.update(family_id="fam-99"), "family_id"),
        (lambda data: data.update(left_family_id=""), "left_family_id"),
        (lambda data: data.update(right_family_id=1), "right_family_id"),
        (lambda data: data.update(split="holdout"), "split"),
        (lambda data: data.update(derivation_relation="plagiarism"), "derivation_relation"),
        (lambda data: data.update(template_only="yes"), "template_only"),
        (lambda data: data.update(provenance=" "), "provenance"),
    ],
)
def test_parse_corpus_pair_rejects_invalid_fields(mutation: Any, field: str) -> None:
    data = raw_pair()
    mutation(data)
    with pytest.raises(SchemaError) as exc_info:
        parse_corpus_pair(data)
    assert exc_info.value.field == field


def test_parse_corpus_pair_requires_object() -> None:
    with pytest.raises(SchemaError, match="Expected a JSON object"):
        parse_corpus_pair("not-an-object")


def test_parse_corpus_submissions_from_text_is_iterative() -> None:
    text = (
        json.dumps(raw_submission())
        + "\n\n"
        + json.dumps(raw_submission(submission_id="sub-002"))
        + "\n"
    )
    iterator = parse_corpus_submissions_from_text(text)
    first = next(iterator)
    assert first.submission_id == "sub-001"
    second = next(iterator)
    assert second.submission_id == "sub-002"
    assert list(iterator) == []


def test_parse_corpus_submissions_from_text_reports_line_errors() -> None:
    with pytest.raises(CorpusLineError) as format_error:
        list(parse_corpus_submissions_from_text("{not json}\n"))
    assert format_error.value.line == 1
    assert format_error.value.field == "$"
    with pytest.raises(CorpusLineError) as schema_error:
        list(
            parse_corpus_submissions_from_text(
                json.dumps(raw_submission()) + "\n" + json.dumps(raw_submission(split="bad")) + "\n"
            )
        )
    assert schema_error.value.line == 2
    assert schema_error.value.field == "split"


def test_stream_corpus_pairs_reads_valid_and_rejects_invalid_file(tmp_path: Path) -> None:
    valid_path = tmp_path / "pairs.jsonl"
    valid_path.write_text(json.dumps(raw_pair()) + "\n", encoding="utf-8")
    pairs = list(stream_corpus_pairs(valid_path))
    assert [pair.pair_id for pair in pairs] == ["pair-001"]

    invalid_path = tmp_path / "invalid-pairs.jsonl"
    invalid_path.write_text("{bad json}\n", encoding="utf-8")
    with pytest.raises(CorpusLineError) as format_error:
        list(stream_corpus_pairs(invalid_path))
    assert format_error.value.line == 1
    assert format_error.value.field == "$"

    schema_path = tmp_path / "schema-pairs.jsonl"
    schema_path.write_text(
        json.dumps(raw_pair()) + "\n" + json.dumps(raw_pair(template_only=1)) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(CorpusLineError) as schema_error:
        list(stream_corpus_pairs(schema_path))
    assert schema_error.value.line == 2
    assert schema_error.value.field == "template_only"
