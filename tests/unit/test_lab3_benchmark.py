import pytest

from school_lab.jobs.benchmark import BENCHMARK_SCHEMA_ID, run_benchmark


def test_benchmark_compares_same_workload_across_modes() -> None:
    payload = run_benchmark(
        repeats=1,
        delay_jobs=1,
        delay_seconds=0.001,
        delay_concurrency=1,
        cpu_jobs=1,
        cpu_iterations=100,
        cpu_concurrency=1,
        mixed_delay_jobs=1,
        mixed_concurrency=1,
    )

    assert payload["schema_id"] == BENCHMARK_SCHEMA_ID
    assert payload["environment"]["python_version"]
    results = payload["results"]
    assert set(results["delaying_source"]) == {"sequential", "threads"}
    assert set(results["cpu_analysis"]) == {"sequential", "threads", "processes"}
    for section in ("delaying_source", "cpu_analysis"):
        for measurement in results[section].values():
            assert measurement["wall_seconds_median"] > 0
            assert measurement["throughput_jobs_per_second_median"] > 0
            assert measurement["error_counts"] == [0]
    selected = results["selected_mode"]
    assert selected["error_count_equal"] is True
    assert selected["sequential"]["error_count"] == 1
    assert selected["concurrent"]["error_count"] == 1
    assert selected["concurrent"]["status_counts"] == [{"succeeded": 2, "failed": 1}]


def test_benchmark_validates_parameters() -> None:
    with pytest.raises(ValueError, match="repeats"):
        run_benchmark(repeats=0)
    with pytest.raises(ValueError, match="workload sizes"):
        run_benchmark(delay_jobs=0)
    with pytest.raises(ValueError, match="delay and CPU work"):
        run_benchmark(delay_seconds=0)
    with pytest.raises(ValueError, match="concurrency"):
        run_benchmark(mixed_concurrency=0)
