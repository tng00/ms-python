import pytest

from school_lab.models import Assignment
from school_lab.similarity.benchmark import (
    BENCHMARK_SCHEMA_ID,
    build_synthetic_workload,
    measure_strategy,
    run_benchmark,
    semantic_fingerprint,
    semantic_payload,
)
from school_lab.similarity.compare import compare_features
from school_lab.similarity.corpus import parse_corpus_submission
from school_lab.similarity.models import (
    CodeFeatures,
    CorpusSubmission,
    SimilarityConfig,
)
from school_lab.similarity.service import SimilarityIndex, analyze_index
from school_lab.similarity.token_features import extract_token_features


def _features_for_records(
    records: tuple[dict[str, object], ...],
    assignment: Assignment,
) -> list[CodeFeatures]:
    features: list[CodeFeatures] = []
    for record in records:
        submission = CorpusSubmission(
            submission_id=str(record["submission_id"]),
            student_id=str(record["student_id"]),
            assignment_id=assignment.assignment_id,
            family_id=str(record["family_id"]),
            split="tuning",
            variant="original",
            derived_from=None,
            provenance="synthetic test fixture",
            code=str(record["code"]),
        )
        features.append(extract_token_features(submission, assignment))
    return features


def _index_of(features: list[CodeFeatures]) -> SimilarityIndex:
    index = SimilarityIndex()
    for item in features:
        index.add(item)
    return index


def test_synthetic_workload_is_deterministic_and_family_scoped() -> None:
    first = build_synthetic_workload(10, seed=2026)
    second = build_synthetic_workload(10, seed=2026)
    changed = build_synthetic_workload(10, seed=2027)
    assert first == second
    assert first.record_count == 10
    assert first.family_size == 5
    assert len(first.assignments) == 2
    assert len(first.records) == 10
    assert first.records != changed.records
    assert len({record["submission_id"] for record in first.records}) == 10
    assert len({record["student_id"] for record in first.records}) == 10
    assert {record["assignment_id"] for record in first.records} == {
        assignment.assignment_id for assignment in first.assignments
    }
    for record in first.records:
        parsed = parse_corpus_submission(record)
        assert parsed.provenance
        assert parsed.code.startswith("def solve():\n")
    assert len(first.templates) == 2


@pytest.mark.parametrize(
    ("record_count", "family_size", "message"),
    [
        (9, 5, "multiple"),
        (0, 5, "multiple"),
        (10, 1, "family_size"),
        (3, 5, "multiple"),
    ],
)
def test_synthetic_workload_rejects_invalid_parameters(
    record_count: int,
    family_size: int,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        build_synthetic_workload(record_count, family_size=family_size)


def test_synthetic_workload_default_templates_are_derived_from_assignments() -> None:
    workload = build_synthetic_workload(5)
    assert workload.templates == {"bench-a00000": "def solve():\n    return result\n"}


def test_semantic_payload_is_stable_and_ignores_report_metadata() -> None:
    workload = build_synthetic_workload(5)
    assignment = workload.assignments[0]
    features = _features_for_records(workload.records[:2], assignment)
    index = _index_of(features)
    report_one = analyze_index(index, SimilarityConfig(top_k=2), workload.templates)
    report_two = analyze_index(index, SimilarityConfig(top_k=2), workload.templates)
    assert report_one.report_id != report_two.report_id
    assert semantic_payload(report_one) == semantic_payload(report_two)
    assert semantic_fingerprint(report_one) == semantic_fingerprint(report_two)


def test_run_benchmark_small_baseline_and_optimized_are_equivalent() -> None:
    payload = run_benchmark(
        sizes=(10,),
        repeats=1,
        seed=7,
        top_k=3,
        profile_size=10,
    )
    assert payload["schema_id"] == BENCHMARK_SCHEMA_ID
    assert payload["parameters"]["concurrency"] == 1
    assert payload["parameters"]["sizes"] == [10]
    assert payload["environment"]["python_version"]
    assert set(payload["strategies"]) == {"baseline", "optimized"}
    for strategy in ("baseline", "optimized"):
        measurement = payload["strategies"][strategy]
        assert measurement["strategy"] == strategy
        size = measurement["sizes"][0]
        assert size["record_count"] == 10
        assert size["repeats"] == 1
        assert size["submissions_processed"] == 10
        assert size["candidate_pairs_evaluated"] == 20
        assert size["top_k_returned"] == 3
        assert size["wall_seconds_median"] > 0
        assert size["load_seconds_median"] > 0
        assert size["analyze_seconds_median"] > 0
        assert size["peak_memory_bytes_median"] > 0
        assert len(size["semantic_fingerprint"]) == 64
        assert size["timed_runs"]
        assert size["memory_runs"]
        assert size["tracemalloc_top"]
        profile = measurement["profiles"]["10"]
        assert profile["record_count"] == 10
        assert profile["top_by_tottime"]
        assert profile["top_by_cumtime"]
        assert profile["semantic_fingerprint"] == size["semantic_fingerprint"]
    equivalence = payload["semantic_equivalence"]
    assert equivalence["all_equal"] is True
    assert equivalence["10"]["fingerprints_equal"] is True
    assert equivalence["10"]["candidate_pairs_equal"] is True
    assert equivalence["10"]["top_k_equal"] is True
    assert equivalence["10"]["baseline_fingerprint"] == equivalence["10"]["optimized_fingerprint"]


def test_run_benchmark_single_strategy_has_no_equivalence() -> None:
    payload = run_benchmark(
        sizes=(5,),
        repeats=1,
        profile_size=5,
        strategies=("optimized",),
    )
    assert list(payload["strategies"]) == ["optimized"]
    assert payload["semantic_equivalence"] == {}


def test_run_benchmark_rejects_invalid_strategy_lists() -> None:
    with pytest.raises(ValueError, match="unique strategy"):
        run_benchmark(sizes=(5,), repeats=1, strategies=())
    with pytest.raises(ValueError, match="unique strategy"):
        run_benchmark(
            sizes=(5,),
            repeats=1,
            strategies=("optimized", "optimized"),
        )


def test_measure_strategy_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError, match="repeats"):
        measure_strategy("optimized", sizes=(5,), repeats=0)
    with pytest.raises(ValueError, match="sizes"):
        measure_strategy("optimized", sizes=(), repeats=1)
    with pytest.raises(ValueError, match="sizes"):
        measure_strategy("optimized", sizes=(5, 5), repeats=1)
    with pytest.raises(ValueError, match="sizes"):
        measure_strategy("optimized", sizes=(0,), repeats=1)
    with pytest.raises(ValueError, match="profile_size"):
        measure_strategy("optimized", sizes=(5,), repeats=1, profile_size=10)
    with pytest.raises(ValueError, match="family_size"):
        measure_strategy(
            "optimized",
            sizes=(5,),
            repeats=1,
            profile_size=5,
            family_size=1,
        )


def test_score_and_compare_agree_for_benchmark_features() -> None:
    workload = build_synthetic_workload(5)
    assignment = workload.assignments[0]
    features = _features_for_records(workload.records[:2], assignment)
    pair = compare_features(features[0], features[1], threshold=0.5)
    assert pair.score is not None
    assert 0.8 <= pair.score < 1.0
    assert pair.status == "ok"
    report = analyze_index(_index_of(features), SimilarityConfig(top_k=1), workload.templates)
    assert report.pairs[0].score == pair.score
