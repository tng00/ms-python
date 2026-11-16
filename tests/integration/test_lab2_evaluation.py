import json
from pathlib import Path

import pytest

from school_lab.similarity.evaluation import (
    evaluation_payload,
    run_evaluation,
)
from school_lab.similarity.models import POSITIVE_RELATIONS

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
CORPUS_PATH = DATA_DIR / "similarity" / "corpus.jsonl"
PAIRS_PATH = DATA_DIR / "similarity" / "pairs.jsonl"
ASSIGNMENTS_PATH = DATA_DIR / "assignments.json"
ARTIFACT_PATH = PROJECT_ROOT / "reports" / "lab2" / "evaluation.json"


def test_evaluation_compares_two_methods_on_same_fixed_evaluation_set() -> None:
    report = run_evaluation(CORPUS_PATH, PAIRS_PATH, ASSIGNMENTS_PATH)
    assert report.corpus.submission_count >= 30
    assert report.corpus.pair_count >= 40
    assert report.corpus.template_pair_count >= 5
    assert report.corpus.split_pair_counts == (("evaluation", 37), ("tuning", 30))
    assert report.corpus.families_disjoint is True
    assert set(report.corpus.tuning_families).isdisjoint(report.corpus.evaluation_families)
    assert [evaluation.method for evaluation in report.methods] == ["token", "ast"]

    token, ast = report.methods
    assert token.selection.threshold == 0.35
    assert ast.selection.threshold == 0.5
    assert token.config_version == "lab2-eval-v1"
    assert ast.config_version == "lab2-eval-v1"
    assert token.config_hash != ast.config_hash

    assert token.selection.tuning_metrics.total_pairs == 30
    assert ast.selection.tuning_metrics.total_pairs == 30
    assert token.selection.tuning_metrics.confusion.true_positive == 24
    assert token.selection.tuning_metrics.confusion.true_negative == 6
    assert token.selection.tuning_metrics.confusion.false_positive == 0
    assert token.selection.tuning_metrics.confusion.false_negative == 0
    assert ast.selection.tuning_metrics.confusion.true_positive == 24
    assert ast.selection.tuning_metrics.confusion.true_negative == 6
    assert ast.selection.tuning_metrics.confusion.false_positive == 0
    assert ast.selection.tuning_metrics.confusion.false_negative == 0

    token_metrics = token.evaluation_metrics
    ast_metrics = ast.evaluation_metrics
    assert token_metrics.split == "evaluation"
    assert ast_metrics.split == "evaluation"
    assert token_metrics.total_pairs == ast_metrics.total_pairs == 37
    assert token_metrics.undefined == 1
    assert token_metrics.undefined_by_status == (("insufficient_data", 1),)
    assert token_metrics.undefined_share == pytest.approx(1 / 37)
    assert token_metrics.confusion.true_positive == 13
    assert token_metrics.confusion.false_positive == 1
    assert token_metrics.confusion.true_negative == 10
    assert token_metrics.confusion.false_negative == 12
    assert token_metrics.precision == pytest.approx(13 / 14)
    assert token_metrics.recall == pytest.approx(13 / 25)
    assert token_metrics.f1 == pytest.approx(26 / 39)

    assert ast_metrics.undefined == 2
    assert ast_metrics.undefined_by_status == (
        ("insufficient_data", 1),
        ("syntax_error", 1),
    )
    assert ast_metrics.undefined_share == pytest.approx(2 / 37)
    assert ast_metrics.confusion.true_positive == 24
    assert ast_metrics.confusion.false_positive == 1
    assert ast_metrics.confusion.true_negative == 10
    assert ast_metrics.confusion.false_negative == 0
    assert ast_metrics.precision == pytest.approx(24 / 25)
    assert ast_metrics.recall == pytest.approx(1.0)
    assert ast_metrics.f1 == pytest.approx(48 / 49)
    assert ast_metrics.f1 > token_metrics.f1

    token_pairs = token.pair_results
    ast_pairs = ast.pair_results
    assert len(token_pairs) == len(ast_pairs) == 37
    assert [pair.pair_id for pair in token_pairs] == [pair.pair_id for pair in ast_pairs]
    assert {pair.pair_id for pair in token_pairs}.isdisjoint(
        {
            "pair-001",
            "pair-002",
            "pair-049",
            "pair-055",
        }
    )
    assert all(pair.split == "evaluation" for pair in token_pairs)
    assert all(
        pair.expected_positive == (pair.derivation_relation in POSITIVE_RELATIONS)
        for pair in token_pairs
    )
    assert [pair.derivation_relation for pair in token_pairs] == [
        pair.derivation_relation for pair in ast_pairs
    ]
    assert all(pair.status == "ok" or pair.score is None for pair in token_pairs)
    assert all(pair.status == "ok" or pair.score is None for pair in ast_pairs)
    assert all(
        pair.review_required is False for pair in token_pairs + ast_pairs if pair.template_only
    )
    assert any(pair.review_required for pair in token_pairs)
    assert any(pair.review_required for pair in ast_pairs)


def test_evaluation_error_analysis_includes_required_cases() -> None:
    report = run_evaluation(CORPUS_PATH, PAIRS_PATH, ASSIGNMENTS_PATH)
    items = report.error_analysis
    assert len(items) >= 3
    categories = {item.category for item in items}
    assert "common_template_control" in categories
    assert "false_negative" in categories
    assert "false_positive" in categories
    assert "undefined_result" in categories
    assert all(item.analysis.strip() for item in items)
    assert all(item.title.strip() for item in items)
    assert all(
        item.status == "ok" and item.score is not None
        for item in items
        if item.category == "false_negative"
    )
    false_positive = next(item for item in items if item.category == "false_positive")
    assert false_positive.pair_id == "pair-065"
    assert false_positive.predicted_positive is True
    assert false_positive.expected_positive is False
    assert false_positive.template_explained is False

    template_controls = [item for item in items if item.category == "common_template_control"]
    assert template_controls
    assert all(item.template_only for item in template_controls)
    assert all(item.template_explained for item in template_controls)
    assert all(item.score == 1.0 for item in template_controls)
    assert all(item.predicted_positive is False for item in template_controls)
    assert any("шаблон" in item.analysis for item in template_controls)

    undefined = [item for item in items if item.category == "undefined_result"]
    assert {item.method for item in undefined} == {"token", "ast"}
    assert any(item.status == "syntax_error" for item in undefined)
    assert any(item.status == "insufficient_data" for item in undefined)


def test_saved_evaluation_artifact_is_reproducible() -> None:
    assert ARTIFACT_PATH.exists()
    saved = json.loads(ARTIFACT_PATH.read_text(encoding="utf-8"))
    report = run_evaluation(CORPUS_PATH, PAIRS_PATH, ASSIGNMENTS_PATH)
    recomputed = json.loads(
        json.dumps(evaluation_payload(report), ensure_ascii=False, sort_keys=True)
    )
    assert saved == recomputed
    assert saved["schema_id"] == "lab2-evaluation-v1"
    assert saved["analyzer_version"] == "2.0.0"
    assert saved["ngram_size"] == 3
    assert saved["max_evidence"] == 20
    assert saved["threshold_grid_step"] == 0.01
    assert saved["threshold_grid_size"] == 101
    assert saved["corpus"]["families_disjoint"] is True
    assert len(saved["error_analysis"]) >= 3
