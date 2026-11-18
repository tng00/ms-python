"""Measure sequential, thread, and process execution for Lab 3."""

import argparse
import json
from pathlib import Path

from school_lab.jobs.benchmark import BENCHMARK_SCHEMA_ID, run_benchmark


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("reports/lab3/benchmark.json"))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--delay-jobs", type=int, default=12)
    parser.add_argument("--delay-seconds", type=float, default=0.03)
    parser.add_argument("--delay-concurrency", type=int, default=4)
    parser.add_argument("--cpu-jobs", type=int, default=8)
    parser.add_argument("--cpu-iterations", type=int, default=1_000_000)
    parser.add_argument("--cpu-concurrency", type=int, default=4)
    parser.add_argument("--mixed-delay-jobs", type=int, default=6)
    parser.add_argument("--mixed-concurrency", type=int, default=4)
    args = parser.parse_args()
    payload = run_benchmark(
        repeats=args.repeats,
        delay_jobs=args.delay_jobs,
        delay_seconds=args.delay_seconds,
        delay_concurrency=args.delay_concurrency,
        cpu_jobs=args.cpu_jobs,
        cpu_iterations=args.cpu_iterations,
        cpu_concurrency=args.cpu_concurrency,
        mixed_delay_jobs=args.mixed_delay_jobs,
        mixed_concurrency=args.mixed_concurrency,
    )
    assert payload["schema_id"] == BENCHMARK_SCHEMA_ID
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
