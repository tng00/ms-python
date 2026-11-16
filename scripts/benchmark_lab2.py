"""Run and save the reproducible Lab 2 benchmark and profiling experiment."""

import argparse
import json
from pathlib import Path

from school_lab.similarity.benchmark import (
    BENCHMARK_SEED,
    DEFAULT_MAX_EVIDENCE,
    DEFAULT_NGRAM_SIZE,
    DEFAULT_REPEATS,
    DEFAULT_REVIEW_THRESHOLD,
    DEFAULT_SIZES,
    DEFAULT_TOP_K,
    FAMILY_SIZE,
    Strategy,
    run_benchmark,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = PROJECT_ROOT / "reports" / "lab2" / "benchmark.json"


def _parse_sizes(raw: str) -> tuple[int, ...]:
    values: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        values.append(int(part))
    if not values:
        raise argparse.ArgumentTypeError("sizes must contain at least one integer")
    return tuple(values)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=_parse_sizes, default=DEFAULT_SIZES)
    parser.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    parser.add_argument("--seed", type=int, default=BENCHMARK_SEED)
    parser.add_argument("--family-size", type=int, default=FAMILY_SIZE)
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K)
    parser.add_argument("--method", choices=("token", "ast"), default="token")
    parser.add_argument("--ngram-size", type=int, default=DEFAULT_NGRAM_SIZE)
    parser.add_argument(
        "--review-threshold",
        type=float,
        default=DEFAULT_REVIEW_THRESHOLD,
    )
    parser.add_argument("--max-evidence", type=int, default=DEFAULT_MAX_EVIDENCE)
    parser.add_argument("--profile-size", type=int, default=None)
    parser.add_argument(
        "--mode",
        choices=("baseline", "optimized", "both"),
        default="both",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    strategies: tuple[Strategy, ...]
    if args.mode == "both":
        strategies = ("baseline", "optimized")
    elif args.mode == "baseline":
        strategies = ("baseline",)
    else:
        strategies = ("optimized",)

    payload = run_benchmark(
        sizes=args.sizes,
        repeats=args.repeats,
        seed=args.seed,
        family_size=args.family_size,
        top_k=args.top_k,
        method=args.method,
        ngram_size=args.ngram_size,
        review_threshold=args.review_threshold,
        max_evidence=args.max_evidence,
        profile_size=args.profile_size,
        strategies=strategies,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote benchmark artifact: {args.output}")
    for strategy_name, measurement in payload["strategies"].items():
        print(f"[{strategy_name}]")
        for size in measurement["sizes"]:
            print(
                f"  N={size['record_count']}: "
                f"wall_median={size['wall_seconds_median']:.4f}s "
                f"(load={size['load_seconds_median']:.4f}s, "
                f"analyze={size['analyze_seconds_median']:.4f}s), "
                f"peak_median={size['peak_memory_bytes_median']}B, "
                f"candidates={size['candidate_pairs_evaluated']}, "
                f"top_k={size['top_k_returned']}"
            )
    if payload["semantic_equivalence"]:
        print(f"Semantic equivalence: all_equal={payload['semantic_equivalence']['all_equal']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
