import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from school_lab.repositories import load_assignments
from school_lab.similarity.compare import compare_features
from school_lab.similarity.corpus import parse_corpus_pair, parse_corpus_submission
from school_lab.similarity.pipeline import stream_corpus_features
from school_lab.similarity.service import SimilarityIndex

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
CORPUS_PATH = DATA_DIR / "similarity" / "corpus.jsonl"
PAIRS_PATH = DATA_DIR / "similarity" / "pairs.jsonl"
ASSIGNMENTS_PATH = DATA_DIR / "assignments.json"


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def load_builder() -> ModuleType:
    script_path = PROJECT_ROOT / "scripts" / "build_similarity_corpus.py"
    spec = importlib.util.spec_from_file_location("build_similarity_corpus", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def corpus_data() -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    submissions = load_jsonl(CORPUS_PATH)
    pairs = load_jsonl(PAIRS_PATH)
    by_id = {record["submission_id"]: record for record in submissions}
    return by_id, submissions, pairs


def test_corpus_meets_size_and_label_requirements(
    corpus_data: tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]],
) -> None:
    by_id, submissions, pairs = corpus_data
    assert len(submissions) >= 30
    assert len(pairs) >= 40
    assert len({record["submission_id"] for record in submissions}) == len(submissions)
    assert len({record["pair_id"] for record in pairs}) == len(pairs)
    relations = {record["derivation_relation"] for record in pairs}
    assert relations == {
        "exact_copy",
        "formatting_change",
        "identifier_rename",
        "common_template",
        "independent",
    }
    template_pairs = [record for record in pairs if record["template_only"]]
    assert len(template_pairs) >= 5
    assert all(record["derivation_relation"] == "common_template" for record in template_pairs)
    assert {record["split"] for record in pairs} == {"tuning", "evaluation"}
    assert {record["split"] for record in submissions} == {"tuning", "evaluation"}
    assert any(record["split"] == "tuning" for record in pairs)
    assert any(record["split"] == "evaluation" for record in pairs)

    tuning_families = {record["family_id"] for record in submissions if record["split"] == "tuning"}
    evaluation_families = {
        record["family_id"] for record in submissions if record["split"] == "evaluation"
    }
    assert tuning_families.isdisjoint(evaluation_families)

    for record in submissions:
        submission = parse_corpus_submission(record)
        assert submission.provenance.strip()
        assert submission.variant.strip()
        if submission.derived_from is not None:
            assert submission.derived_from in by_id
            origin = by_id[submission.derived_from]
            assert origin["family_id"] == submission.family_id
            assert origin["assignment_id"] == submission.assignment_id
        assert submission.assignment_id in {"lab-1", "lab-2"}

    for record in pairs:
        pair = parse_corpus_pair(record)
        assert pair.left_submission_id in by_id
        assert pair.right_submission_id in by_id
        left = by_id[pair.left_submission_id]
        right = by_id[pair.right_submission_id]
        assert pair.left_submission_id != pair.right_submission_id
        assert left["student_id"] != right["student_id"]
        assert left["assignment_id"] == right["assignment_id"] == pair.assignment_id
        assert left["split"] == right["split"] == pair.split
        assert left["family_id"] == pair.left_family_id
        assert right["family_id"] == pair.right_family_id
        if pair.left_family_id == pair.right_family_id:
            assert pair.family_id == pair.left_family_id
        else:
            assert pair.family_id is None
        assert pair.provenance.strip()
        assert pair.derivation_relation in {
            "exact_copy",
            "formatting_change",
            "identifier_rename",
            "common_template",
            "independent",
        }
        assert pair.template_only == (pair.derivation_relation == "common_template")


def test_corpus_is_reproducible_from_builder_script(
    corpus_data: tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]],
) -> None:
    _, submissions, pairs = corpus_data
    builder = load_builder()
    built_submissions, built_pairs = builder.build_corpus()
    assert built_submissions == submissions
    assert built_pairs == pairs


def test_corpus_pairs_have_expected_similarity_acceptance(
    corpus_data: tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]],
) -> None:
    by_id, _, pairs = corpus_data
    catalog = load_assignments(ASSIGNMENTS_PATH)
    indexed: dict[str, SimilarityIndex] = {}
    for method in ("token", "ast"):
        index = SimilarityIndex()
        for features in stream_corpus_features(CORPUS_PATH, catalog, method=method):
            index.add(features)
        indexed[method] = index

    line_counts = {
        submission_id: max(1, len(record["code"].splitlines()))
        for submission_id, record in by_id.items()
    }
    by_pair_id: dict[str, dict[str, Any]] = {pair["pair_id"]: pair for pair in pairs}

    for pair_record in pairs:
        pair = parse_corpus_pair(pair_record)
        all_results = {}
        for method in ("token", "ast"):
            left = indexed[method].get(pair.left_submission_id)
            right = indexed[method].get(pair.right_submission_id)
            assert left is not None and right is not None
            result = compare_features(left, right, threshold=0.5, max_evidence=20)
            all_results[method] = result
            assert result.left_submission_id == pair.left_submission_id
            assert result.right_submission_id == pair.right_submission_id
            if result.score is not None:
                assert 0.0 <= result.score <= 1.0
            for evidence in result.evidence:
                assert evidence.submission_id in {
                    pair.left_submission_id,
                    pair.right_submission_id,
                }
                assert evidence.field == "code"
                assert 1 <= evidence.start_line <= evidence.end_line
                assert evidence.end_line <= line_counts[evidence.submission_id]
        token_result = all_results["token"]
        ast_result = all_results["ast"]

        if pair.derivation_relation in {"exact_copy", "formatting_change"}:
            assert token_result.score == 1.0
            if ast_result.status == "ok":
                assert ast_result.score == 1.0
                assert ast_result.review_required is True
            else:
                assert ast_result.status == "syntax_error"
                assert ast_result.score is None
                assert ast_result.review_required is False
            assert token_result.review_required is True
        elif pair.derivation_relation == "identifier_rename":
            assert token_result.score is not None
            assert token_result.score < 1.0
            assert ast_result.score == 1.0
            assert ast_result.review_required is True
        elif pair.derivation_relation == "common_template":
            assert pair.template_only is True
            for result in all_results.values():
                assert result.score == 1.0
                assert result.template.template_explained is True
                assert result.review_required is False
                assert "allowed template" in result.explanation
        elif pair.derivation_relation == "independent":
            for result in all_results.values():
                if result.status == "insufficient_data":
                    assert result.score is None
                    assert result.review_required is False
                    continue
                if pair.pair_id == "pair-065":
                    assert result.score == 1.0
                    assert result.template.template_explained is False
                    assert result.review_required is True
                    continue
                assert result.score is not None
                assert result.score < 0.5
                assert result.review_required is False

    for method in ("token", "ast"):
        boilerplate = compare_features(
            indexed[method].get("sub-bp-1"),
            indexed[method].get("sub-bp-2"),
            threshold=0.5,
        )
        assert boilerplate.score == 1.0
        assert boilerplate.template.template_explained is False
        assert boilerplate.review_required is True

    syntax_pair = by_pair_id["pair-066"]
    assert syntax_pair["derivation_relation"] == "exact_copy"
    syntax_ast = compare_features(
        indexed["ast"].get("sub-syntax-1"),
        indexed["ast"].get("sub-syntax-2"),
        threshold=0.5,
    )
    assert syntax_ast.score is None
    assert syntax_ast.status == "syntax_error"

    empty_pair = compare_features(
        indexed["token"].get("sub-empty-1"),
        indexed["token"].get("sub-empty-2"),
        threshold=0.5,
    )
    assert empty_pair.score is None
    assert empty_pair.status == "insufficient_data"
