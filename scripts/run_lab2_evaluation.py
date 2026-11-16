"""Run and save the deterministic Lab 2 fixed-corpus evaluation."""

import argparse
import json
from pathlib import Path

from school_lab.similarity.evaluation import (
    evaluation_payload,
    format_method_summary,
    run_evaluation,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = PROJECT_ROOT / "data" / "similarity" / "corpus.jsonl"
DEFAULT_PAIRS = PROJECT_ROOT / "data" / "similarity" / "pairs.jsonl"
DEFAULT_ASSIGNMENTS = PROJECT_ROOT / "data" / "assignments.json"
DEFAULT_OUTPUT = PROJECT_ROOT / "reports" / "lab2" / "evaluation.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--pairs", type=Path, default=DEFAULT_PAIRS)
    parser.add_argument("--assignments", type=Path, default=DEFAULT_ASSIGNMENTS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    report = run_evaluation(args.corpus, args.pairs, args.assignments)
    payload = evaluation_payload(report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote evaluation artifact: {args.output}")
    for evaluation in report.methods:
        print(format_method_summary(evaluation))
    print(f"Error analysis cases: {len(report.error_analysis)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
