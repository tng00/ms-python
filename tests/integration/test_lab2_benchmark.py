import json
from pathlib import Path
from typing import Any

import pytest

from school_lab.repositories import load_assignments
from school_lab.similarity.benchmark import (
    BENCHMARK_SCHEMA_ID,
    analyze_index_baseline,
    semantic_fingerprint,
    semantic_payload,
)
from school_lab.similarity.models import SimilarityConfig
from school_lab.similarity.pipeline import stream_corpus_features
from school_lab.similarity.service import SimilarityIndex, analyze_index

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
CORPUS_PATH = DATA_DIR / "similarity" / "corpus.jsonl"
ASSIGNMENTS_PATH = DATA_DIR / "assignments.json"
BENCHMARK_PATH = PROJECT_ROOT / "reports" / "lab2" / "benchmark.json"


def _build_index(method: str) -> tuple[SimilarityIndex, dict[str, str]]:
    catalog = load_assignments(ASSIGNMENTS_PATH)
    index = SimilarityIndex()
    for features in stream_corpus_features(CORPUS_PATH, catalog, method=method):
        index.add(features)
    templates = {
        assignment.assignment_id: assignment.allowed_template for assignment in catalog.values()
    }
    return index, templates


@pytest.mark.parametrize(
    ("method", "threshold", "top_k"),
    [
        ("token", 0.35, 20),
        ("ast", 0.5, 20),
    ],
)
def test_baseline_and_optimized_match_on_full_corpus(
    method: str,
    threshold: float,
    top_k: int,
) -> None:
    index, templates = _build_index(method)
    config = SimilarityConfig(
        method=method,
        top_k=top_k,
        review_threshold=threshold,
        config_version="lab2-equivalence",
    )
    baseline = analyze_index_baseline(index, config, templates)
    optimized = analyze_index(index, config, templates)
    assert semantic_payload(baseline) == semantic_payload(optimized)
    assert semantic_fingerprint(baseline) == semantic_fingerprint(optimized)
    assert baseline.pairs == optimized.pairs
    assert baseline.revisions == optimized.revisions
    assert baseline.config_hash == optimized.config_hash
    assert baseline.candidate_pairs_evaluated == optimized.candidate_pairs_evaluated


def test_saved_benchmark_artifact_is_reproducible_and_equivalent() -> None:
    saved: dict[str, Any] = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
    assert saved["schema_id"] == BENCHMARK_SCHEMA_ID
    parameters = saved["parameters"]
    assert parameters["sizes"] == [100, 1000, 5000]
    assert parameters["repeats"] >= 3
    assert parameters["concurrency"] == 1
    assert parameters["method"] == "token"
    assert parameters["ngram_size"] == 3
    assert parameters["top_k"] == 10
    assert parameters["family_size"] == 5
    assert parameters["seed"] == 2026
    assert parameters["config_version"] == "lab2-bench-v1"
    assert saved["environment"]["python_version"]
    assert saved["environment"]["platform"]
    assert saved["environment"]["cpu_count"] >= 1
    assert "wall_time" in saved["measurement_protocol"]
    assert "peak_memory" in saved["measurement_protocol"]

    strategies = saved["strategies"]
    assert set(strategies) == {"baseline", "optimized"}
    for strategy_name in ("baseline", "optimized"):
        measurement = strategies[strategy_name]
        sizes = measurement["sizes"]
        assert [size["record_count"] for size in sizes] == [100, 1000, 5000]
        for size in sizes:
            assert size["repeats"] == parameters["repeats"]
            assert size["submissions_processed"] == size["record_count"]
            assert size["candidate_pairs_evaluated"] == 2 * size["record_count"]
            assert size["top_k_returned"] == parameters["top_k"]
            assert size["wall_seconds_median"] > 0
            assert size["load_seconds_median"] > 0
            assert size["analyze_seconds_median"] > 0
            assert size["peak_memory_bytes_median"] > 0
            assert size["peak_memory_bytes_max"] >= size["peak_memory_bytes_median"]
            assert len(size["timed_runs"]) == parameters["repeats"]
            assert len(size["memory_runs"]) == parameters["repeats"]
            assert len(size["semantic_fingerprint"]) == 64
        profiles = measurement["profiles"]
        assert set(profiles) == {"1000"}
        profile = profiles["1000"]
        assert profile["record_count"] == 1000
        assert profile["top_by_tottime"]
        assert profile["top_by_cumtime"]
        assert profile["semantic_fingerprint"] == sizes[1]["semantic_fingerprint"]
        tracemalloc_capture = next(size for size in sizes if size["record_count"] == 1000)[
            "tracemalloc_top"
        ]
        assert tracemalloc_capture

    equivalence = saved["semantic_equivalence"]
    assert equivalence["all_equal"] is True
    for size in (100, 1000, 5000):
        entry = equivalence[str(size)]
        assert entry["fingerprints_equal"] is True
        assert entry["candidate_pairs_equal"] is True
        assert entry["top_k_equal"] is True
        assert entry["baseline_fingerprint"] == entry["optimized_fingerprint"]

    assert (
        strategies["baseline"]["profiles"]["1000"]["top_by_tottime"]
        != strategies["optimized"]["profiles"]["1000"]["top_by_tottime"]
    )
    baseline_functions = {
        entry["function"] for entry in strategies["baseline"]["profiles"]["1000"]["top_by_tottime"]
    }
    assert "_build_evidence" in baseline_functions
