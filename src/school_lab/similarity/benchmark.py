"""Reproducible profiling benchmark for the Lab 2 similarity pipeline."""

from __future__ import annotations

import cProfile
import gc
import math
import os
import platform
import pstats
import sys
import time
import tracemalloc
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from types import MappingProxyType
from typing import Any, Literal

from school_lab.hashing import sha256_hex
from school_lab.models import Assignment
from school_lab.repositories import InMemoryAssignmentCatalog
from school_lab.similarity.compare import compare_features
from school_lab.similarity.models import (
    CodeFeatures,
    Method,
    RevisionGroup,
    SimilarityConfig,
    SimilarityPair,
    SimilarityReport,
)
from school_lab.similarity.pipeline import iter_corpus_features
from school_lab.similarity.service import (
    SimilarityIndex,
    analyze_index,
    similarity_config_payload,
)
from school_lab.sources import InMemorySubmissionSource

Strategy = Literal["baseline", "optimized"]

BENCHMARK_SCHEMA_ID = "lab2-benchmark-v1"
DEFAULT_SIZES: tuple[int, ...] = (100, 1000, 5000)
DEFAULT_REPEATS = 3
BENCHMARK_SEED = 2026
FAMILY_SIZE = 5
DEFAULT_TOP_K = 10
DEFAULT_NGRAM_SIZE = 3
DEFAULT_REVIEW_THRESHOLD = 0.5
DEFAULT_MAX_EVIDENCE = 20
BENCHMARK_CONFIG_VERSION = "lab2-bench-v1"
BENCHMARK_ANALYZER_VERSION = "2.0.0"
SYNTHETIC_TEMPLATE = "def solve():\n    return result\n"
PROJECT_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True, slots=True)
class SyntheticWorkload:
    record_count: int
    family_size: int
    seed: int
    records: tuple[dict[str, object], ...]
    assignments: tuple[Assignment, ...]
    templates: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        if len(self.records) != self.record_count:
            raise ValueError("record_count does not match records length")
        if not self.templates:
            object.__setattr__(
                self,
                "templates",
                MappingProxyType(
                    {
                        assignment.assignment_id: assignment.allowed_template
                        for assignment in self.assignments
                    }
                ),
            )


@dataclass(frozen=True, slots=True)
class TimedRun:
    wall_seconds: float
    load_seconds: float
    analyze_seconds: float


@dataclass(frozen=True, slots=True)
class MemoryRun:
    peak_memory_bytes: int
    semantic_fingerprint: str
    allocations: tuple[AllocationStats, ...] = ()


@dataclass(frozen=True, slots=True)
class AllocationStats:
    location: str
    size_bytes: int
    count: int


@dataclass(frozen=True, slots=True)
class SizeMeasurement:
    record_count: int
    repeats: int
    timed_runs: tuple[TimedRun, ...]
    memory_runs: tuple[MemoryRun, ...]
    wall_seconds_median: float
    load_seconds_median: float
    analyze_seconds_median: float
    peak_memory_bytes_median: int
    peak_memory_bytes_max: int
    submissions_processed: int
    candidate_pairs_evaluated: int
    top_k_returned: int
    semantic_fingerprint: str
    tracemalloc_top: tuple[AllocationStats, ...]


@dataclass(frozen=True, slots=True)
class ProfileEntry:
    path: str
    line: int
    function: str
    primitive_calls: int
    total_calls: int
    tottime_seconds: float
    cumtime_seconds: float


@dataclass(frozen=True, slots=True)
class StrategyMeasurement:
    strategy: Strategy
    sizes: tuple[SizeMeasurement, ...]
    profiles: Mapping[str, Any]


def _synthetic_code(family_index: int, member_index: int, seed: int) -> str:
    base = (seed + family_index * 17) % 89 + 2
    adjustment = (seed + family_index * 13 + member_index * 7) % 31 + 1
    return (
        "def solve():\n"
        f"    values_{family_index} = [1, 2, 3, 4, 5, 6, 7]\n"
        f"    total_{family_index} = 0\n"
        f"    for value_{family_index} in values_{family_index}:\n"
        f"        if value_{family_index} % 2 == 0:\n"
        f"            total_{family_index} += value_{family_index}\n"
        "        else:\n"
        f"            total_{family_index} -= value_{family_index}\n"
        f"    base_{family_index} = {base}\n"
        f"    adjustment_{family_index} = {adjustment}\n"
        f"    return total_{family_index} + base_{family_index} + adjustment_{family_index}\n"
    )


def build_synthetic_workload(
    record_count: int,
    *,
    seed: int = BENCHMARK_SEED,
    family_size: int = FAMILY_SIZE,
) -> SyntheticWorkload:
    """Build deterministic synthetic records, one assignment per family.

    Each family has its own assignment_id so candidate generation stays within
    a family and does not grow quadratically across families.
    """
    if family_size < 2:
        raise ValueError("family_size must be at least 2")
    if record_count < family_size or record_count % family_size != 0:
        raise ValueError("record_count must be a positive multiple of family_size")
    family_count = record_count // family_size
    records: list[dict[str, object]] = []
    assignments: list[Assignment] = []
    for family_index in range(family_count):
        assignment_id = f"bench-a{family_index:05d}"
        assignments.append(
            Assignment(
                assignment_id=assignment_id,
                allowed_template=SYNTHETIC_TEMPLATE,
                requirements=("Synthetic benchmark assignment",),
            )
        )
        for member_index in range(family_size):
            records.append(
                {
                    "submission_id": f"bench-s{family_index:05d}-{member_index:02d}",
                    "student_id": f"bench-u{family_index:05d}-{member_index:02d}",
                    "assignment_id": assignment_id,
                    "family_id": f"bench-f{family_index:05d}",
                    "split": "tuning",
                    "variant": f"member-{member_index}",
                    "derived_from": None,
                    "provenance": (
                        "Deterministic synthetic benchmark record; no real student data."
                    ),
                    "code": _synthetic_code(family_index, member_index, seed),
                }
            )
    return SyntheticWorkload(
        record_count=record_count,
        family_size=family_size,
        seed=seed,
        records=tuple(records),
        assignments=tuple(assignments),
    )


def semantic_payload(report: SimilarityReport) -> dict[str, Any]:
    """Return the deterministic part of a report (no report_id/created_at)."""
    return {
        "analyzer_version": report.analyzer_version,
        "candidate_pairs_evaluated": report.candidate_pairs_evaluated,
        "config_hash": report.config_hash,
        "config_version": report.config_version,
        "method": report.method,
        "pairs": [asdict(pair) for pair in report.pairs],
        "review_threshold": report.review_threshold,
        "revisions": [asdict(revision) for revision in report.revisions],
        "skipped_same_student_pairs": report.skipped_same_student_pairs,
        "submissions_processed": report.submissions_processed,
    }


def semantic_fingerprint(report: SimilarityReport) -> str:
    return sha256_hex(semantic_payload(report))


def _ordered_pair_baseline(
    left: CodeFeatures,
    right: CodeFeatures,
    *,
    config: SimilarityConfig,
) -> SimilarityPair:
    if left.submission_id <= right.submission_id:
        first, second = left, right
    else:
        first, second = right, left
    return compare_features(
        first,
        second,
        threshold=config.review_threshold,
        max_evidence=config.max_evidence,
    )


def _baseline_revisions(
    index: SimilarityIndex,
) -> tuple[tuple[RevisionGroup, ...], int]:
    groups: dict[tuple[str, str], list[str]] = {}
    for features in index.all():
        key = (features.assignment_id, features.student_id)
        groups.setdefault(key, []).append(features.submission_id)
    revisions: list[RevisionGroup] = []
    skipped_pairs = 0
    for (assignment_id, student_id), submission_ids in sorted(groups.items()):
        if len(submission_ids) > 1:
            revisions.append(
                RevisionGroup(
                    assignment_id=assignment_id,
                    student_id=student_id,
                    submission_ids=tuple(sorted(submission_ids)),
                )
            )
            skipped_pairs += len(submission_ids) * (len(submission_ids) - 1) // 2
    return tuple(revisions), skipped_pairs


def _baseline_pair_sort_key(pair: SimilarityPair) -> tuple[float, str, str, str]:
    score = math.inf if pair.score is None else -pair.score
    return (score, pair.left_submission_id, pair.right_submission_id, pair.method)


def analyze_index_baseline(
    index: SimilarityIndex,
    config: SimilarityConfig,
    templates: Mapping[str, str],
) -> SimilarityReport:
    """Frozen pre-optimization reference: full details for every candidate."""
    candidates = index.candidate_pairs()
    pairs: list[SimilarityPair] = []
    all_features = index.all()
    for left_index, right_index in candidates:
        pairs.append(
            _ordered_pair_baseline(
                all_features[left_index],
                all_features[right_index],
                config=config,
            )
        )
    pairs.sort(key=_baseline_pair_sort_key)
    revisions, skipped_pairs = _baseline_revisions(index)
    payload = similarity_config_payload(config, templates)
    return SimilarityReport(
        report_id=str(uuid.uuid4()),
        method=config.method,
        analyzer_version=config.analyzer_version,
        config_version=config.config_version,
        config_hash=sha256_hex(payload),
        review_threshold=config.review_threshold,
        submissions_processed=len(index),
        candidate_pairs_evaluated=len(candidates),
        skipped_same_student_pairs=skipped_pairs,
        revisions=revisions,
        pairs=tuple(pairs[: config.top_k]),
        created_at=datetime.now(UTC).isoformat(),
    )


def _normalize_profile_path(filename: str) -> str:
    if filename in {"~", "<string>"}:
        return filename
    path = Path(filename)
    try:
        resolved = path.resolve()
        return resolved.relative_to(PROJECT_ROOT).as_posix()
    except (OSError, ValueError):
        pass
    parts = path.parts
    if "Lib" in parts:
        index = parts.index("Lib")
        return "python-lib/" + "/".join(parts[index + 1 :])
    return path.name


def _run_once(
    workload: SyntheticWorkload,
    config: SimilarityConfig,
    *,
    strategy: Strategy,
) -> tuple[SimilarityReport, float, float]:
    catalog = InMemoryAssignmentCatalog(workload.assignments)
    index = SimilarityIndex()
    load_start = time.perf_counter()
    with InMemorySubmissionSource(workload.records) as source:
        for features in iter_corpus_features(
            source,
            catalog,
            method=config.method,
            ngram_size=config.ngram_size,
        ):
            index.add(features)
    load_end = time.perf_counter()
    analyze_start = time.perf_counter()
    if strategy == "baseline":
        report = analyze_index_baseline(index, config, workload.templates)
    else:
        report = analyze_index(index, config, workload.templates)
    analyze_end = time.perf_counter()
    return report, load_end - load_start, analyze_end - analyze_start


def _capture_allocations() -> tuple[AllocationStats, ...]:
    snapshot = tracemalloc.take_snapshot()
    statistics = snapshot.statistics("lineno")[:10]
    allocations: list[AllocationStats] = []
    for stat in statistics:
        frame = stat.traceback[0]
        allocations.append(
            AllocationStats(
                location=f"{_normalize_profile_path(frame.filename)}:{frame.lineno}",
                size_bytes=stat.size,
                count=stat.count,
            )
        )
    return tuple(allocations)


def _run_memory_once(
    workload: SyntheticWorkload,
    config: SimilarityConfig,
    *,
    strategy: Strategy,
    capture_allocations: bool,
) -> MemoryRun:
    gc.collect()
    tracemalloc.start()
    report: SimilarityReport | None = None
    try:
        report, _, _ = _run_once(workload, config, strategy=strategy)
        _, peak = tracemalloc.get_traced_memory()
        allocations = _capture_allocations() if capture_allocations else ()
    finally:
        if tracemalloc.is_tracing():
            tracemalloc.stop()
    if report is None:
        raise RuntimeError("Benchmark run did not produce a report")
    fingerprint = semantic_fingerprint(report)
    return MemoryRun(
        peak_memory_bytes=peak,
        semantic_fingerprint=fingerprint,
        allocations=allocations,
    )


def _profile_entries(
    stats: dict[tuple[str, int, str], tuple[int, int, float, float, Any]],
    *,
    sort_index: int,
    top_n: int,
) -> tuple[ProfileEntry, ...]:
    ordered = sorted(stats.items(), key=lambda item: item[1][sort_index], reverse=True)
    entries: list[ProfileEntry] = []
    for (filename, line, function), values in ordered[:top_n]:
        primitive_calls, total_calls, tottime, cumtime, _ = values
        entries.append(
            ProfileEntry(
                path=_normalize_profile_path(filename),
                line=line,
                function=function,
                primitive_calls=primitive_calls,
                total_calls=total_calls,
                tottime_seconds=round(tottime, 6),
                cumtime_seconds=round(cumtime, 6),
            )
        )
    return tuple(entries)


def _profile_strategy(
    workload: SyntheticWorkload,
    config: SimilarityConfig,
    *,
    strategy: Strategy,
    top_n: int = 12,
) -> dict[str, Any]:
    profiler = cProfile.Profile()
    profiler.enable()
    try:
        report, _, _ = _run_once(workload, config, strategy=strategy)
    finally:
        profiler.disable()
    fingerprint = semantic_fingerprint(report)
    stats = pstats.Stats(profiler).stats
    total_primitive_calls = sum(values[0] for values in stats.values())
    total_calls = sum(values[1] for values in stats.values())
    total_time = sum(values[2] for values in stats.values())
    return {
        "record_count": workload.record_count,
        "total_primitive_calls": total_primitive_calls,
        "total_calls": total_calls,
        "total_tottime_seconds": round(total_time, 6),
        "semantic_fingerprint": fingerprint,
        "top_by_tottime": [
            asdict(entry) for entry in _profile_entries(stats, sort_index=2, top_n=top_n)
        ],
        "top_by_cumtime": [
            asdict(entry) for entry in _profile_entries(stats, sort_index=3, top_n=top_n)
        ],
    }


def measure_strategy(
    strategy: Strategy,
    *,
    sizes: tuple[int, ...] = DEFAULT_SIZES,
    repeats: int = DEFAULT_REPEATS,
    seed: int = BENCHMARK_SEED,
    family_size: int = FAMILY_SIZE,
    top_k: int = DEFAULT_TOP_K,
    method: Method = "token",
    ngram_size: int = DEFAULT_NGRAM_SIZE,
    review_threshold: float = DEFAULT_REVIEW_THRESHOLD,
    max_evidence: int = DEFAULT_MAX_EVIDENCE,
    profile_size: int | None = None,
) -> StrategyMeasurement:
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    if not sizes:
        raise ValueError("sizes must not be empty")
    if len(set(sizes)) != len(sizes) or any(size < 1 for size in sizes):
        raise ValueError("sizes must be unique positive integers")
    if profile_size is None:
        profile_size = sizes[min(1, len(sizes) - 1)]
    if profile_size not in sizes:
        raise ValueError("profile_size must be one of sizes")
    config = SimilarityConfig(
        method=method,
        ngram_size=ngram_size,
        top_k=top_k,
        review_threshold=review_threshold,
        max_evidence=max_evidence,
        config_version=BENCHMARK_CONFIG_VERSION,
        analyzer_version=BENCHMARK_ANALYZER_VERSION,
    )
    measurements: list[SizeMeasurement] = []
    profile_workload: SyntheticWorkload | None = None
    for record_count in sizes:
        workload = build_synthetic_workload(
            record_count,
            seed=seed,
            family_size=family_size,
        )
        if record_count == profile_size:
            profile_workload = workload
        timed_runs: list[TimedRun] = []
        fingerprints: set[str] = set()
        counts: tuple[int, int, int] | None = None
        for _ in range(repeats):
            gc.collect()
            report, load_seconds, analyze_seconds = _run_once(
                workload,
                config,
                strategy=strategy,
            )
            wall_seconds = load_seconds + analyze_seconds
            timed_runs.append(
                TimedRun(
                    wall_seconds=wall_seconds,
                    load_seconds=load_seconds,
                    analyze_seconds=analyze_seconds,
                )
            )
            fingerprints.add(semantic_fingerprint(report))
            counts = (
                report.submissions_processed,
                report.candidate_pairs_evaluated,
                len(report.pairs),
            )
            del report
        if len(fingerprints) != 1:
            raise RuntimeError("Timed benchmark runs produced different semantic reports")

        memory_runs: list[MemoryRun] = []
        tracemalloc_top: tuple[AllocationStats, ...] = ()
        for memory_index in range(repeats):
            capture = record_count == profile_size and memory_index == 0
            memory_run = _run_memory_once(
                workload,
                config,
                strategy=strategy,
                capture_allocations=capture,
            )
            if memory_run.semantic_fingerprint not in fingerprints:
                raise RuntimeError("Memory benchmark run produced a different report")
            if capture:
                tracemalloc_top = memory_run.allocations
            memory_runs.append(memory_run)

        assert counts is not None
        submissions_processed, candidate_pairs_evaluated, top_k_returned = counts
        peaks = [run.peak_memory_bytes for run in memory_runs]
        measurements.append(
            SizeMeasurement(
                record_count=record_count,
                repeats=repeats,
                timed_runs=tuple(timed_runs),
                memory_runs=tuple(
                    MemoryRun(
                        peak_memory_bytes=run.peak_memory_bytes,
                        semantic_fingerprint=run.semantic_fingerprint,
                    )
                    for run in memory_runs
                ),
                wall_seconds_median=round(
                    float(median(run.wall_seconds for run in timed_runs)),
                    6,
                ),
                load_seconds_median=round(
                    float(median(run.load_seconds for run in timed_runs)),
                    6,
                ),
                analyze_seconds_median=round(
                    float(median(run.analyze_seconds for run in timed_runs)),
                    6,
                ),
                peak_memory_bytes_median=round(float(median(peaks))),
                peak_memory_bytes_max=max(peaks),
                submissions_processed=submissions_processed,
                candidate_pairs_evaluated=candidate_pairs_evaluated,
                top_k_returned=top_k_returned,
                semantic_fingerprint=next(iter(fingerprints)),
                tracemalloc_top=tracemalloc_top,
            )
        )

    if profile_workload is None:
        raise RuntimeError("Profile workload was not built")
    profiles = {
        str(profile_workload.record_count): _profile_strategy(
            profile_workload,
            config,
            strategy=strategy,
        )
    }
    return StrategyMeasurement(
        strategy=strategy,
        sizes=tuple(measurements),
        profiles=profiles,
    )


def environment_payload() -> dict[str, object]:
    return {
        "cpu_count": os.cpu_count(),
        "machine": platform.machine(),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "python_implementation": platform.python_implementation(),
        "python_version": platform.python_version(),
        "python_version_full": sys.version,
        "system": platform.system(),
    }


def _payload_for_measurement(measurement: StrategyMeasurement) -> dict[str, Any]:
    return {
        "strategy": measurement.strategy,
        "sizes": [asdict(size) for size in measurement.sizes],
        "profiles": dict(measurement.profiles),
    }


def run_benchmark(
    *,
    sizes: tuple[int, ...] = DEFAULT_SIZES,
    repeats: int = DEFAULT_REPEATS,
    seed: int = BENCHMARK_SEED,
    family_size: int = FAMILY_SIZE,
    top_k: int = DEFAULT_TOP_K,
    method: Method = "token",
    ngram_size: int = DEFAULT_NGRAM_SIZE,
    review_threshold: float = DEFAULT_REVIEW_THRESHOLD,
    max_evidence: int = DEFAULT_MAX_EVIDENCE,
    profile_size: int | None = None,
    strategies: tuple[Strategy, ...] = ("baseline", "optimized"),
) -> dict[str, Any]:
    if not strategies or len(set(strategies)) != len(strategies):
        raise ValueError("strategies must contain unique strategy names")
    config = SimilarityConfig(
        method=method,
        ngram_size=ngram_size,
        top_k=top_k,
        review_threshold=review_threshold,
        max_evidence=max_evidence,
        config_version=BENCHMARK_CONFIG_VERSION,
        analyzer_version=BENCHMARK_ANALYZER_VERSION,
    )
    measurements: dict[str, StrategyMeasurement] = {}
    for strategy in strategies:
        measurements[strategy] = measure_strategy(
            strategy,
            sizes=sizes,
            repeats=repeats,
            seed=seed,
            family_size=family_size,
            top_k=top_k,
            method=method,
            ngram_size=ngram_size,
            review_threshold=review_threshold,
            max_evidence=max_evidence,
            profile_size=profile_size,
        )

    equivalence: dict[str, Any] = {}
    if "baseline" in measurements and "optimized" in measurements:
        baseline_by_size = {
            measurement.record_count: measurement for measurement in measurements["baseline"].sizes
        }
        optimized_by_size = {
            measurement.record_count: measurement for measurement in measurements["optimized"].sizes
        }
        for size in sizes:
            baseline = baseline_by_size[size]
            optimized = optimized_by_size[size]
            equivalence[str(size)] = {
                "baseline_fingerprint": baseline.semantic_fingerprint,
                "optimized_fingerprint": optimized.semantic_fingerprint,
                "fingerprints_equal": (
                    baseline.semantic_fingerprint == optimized.semantic_fingerprint
                ),
                "candidate_pairs_equal": (
                    baseline.candidate_pairs_evaluated == optimized.candidate_pairs_evaluated
                ),
                "top_k_equal": baseline.top_k_returned == optimized.top_k_returned,
            }
        effective_profile_size = (
            profile_size if profile_size is not None else sizes[min(1, len(sizes) - 1)]
        )
        profiles_equal = (
            all(equivalence[str(size)]["fingerprints_equal"] for size in sizes)
            and measurements["baseline"].profiles[str(effective_profile_size)][
                "semantic_fingerprint"
            ]
            == measurements["optimized"].profiles[str(effective_profile_size)][
                "semantic_fingerprint"
            ]
        )
        equivalence["all_equal"] = profiles_equal

    return {
        "schema_id": BENCHMARK_SCHEMA_ID,
        "environment": environment_payload(),
        "parameters": {
            "sizes": list(sizes),
            "repeats": repeats,
            "seed": seed,
            "family_size": family_size,
            "top_k": top_k,
            "method": method,
            "ngram_size": ngram_size,
            "review_threshold": review_threshold,
            "max_evidence": max_evidence,
            "profile_size": profile_size
            if profile_size is not None
            else sizes[min(1, len(sizes) - 1)],
            "config_version": config.config_version,
            "analyzer_version": config.analyzer_version,
            "concurrency": 1,
        },
        "measurement_protocol": {
            "wall_time": (
                "time.perf_counter around fresh streaming load and analyze, "
                "without tracemalloc enabled"
            ),
            "peak_memory": (
                "separate fresh run with tracemalloc.start(); get_traced_memory() "
                "peak before taking allocation snapshot"
            ),
            "aggregation": "median over repeats; max peak also recorded",
            "stages": {
                "load": "JSONL-compatible in-memory source -> validate -> features -> index",
                "analyze": "candidate pairs -> ranking -> top-k report",
                "total": "load + analyze",
            },
        },
        "strategies": {
            name: _payload_for_measurement(measurement)
            for name, measurement in measurements.items()
        },
        "semantic_equivalence": equivalence,
    }


__all__ = [
    "BENCHMARK_ANALYZER_VERSION",
    "BENCHMARK_CONFIG_VERSION",
    "BENCHMARK_SCHEMA_ID",
    "BENCHMARK_SEED",
    "DEFAULT_MAX_EVIDENCE",
    "DEFAULT_NGRAM_SIZE",
    "DEFAULT_REPEATS",
    "DEFAULT_REVIEW_THRESHOLD",
    "DEFAULT_SIZES",
    "DEFAULT_TOP_K",
    "FAMILY_SIZE",
    "AllocationStats",
    "MemoryRun",
    "ProfileEntry",
    "SizeMeasurement",
    "StrategyMeasurement",
    "SyntheticWorkload",
    "TimedRun",
    "analyze_index_baseline",
    "build_synthetic_workload",
    "environment_payload",
    "measure_strategy",
    "run_benchmark",
    "semantic_fingerprint",
    "semantic_payload",
]
