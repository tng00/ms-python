"""Command-line entry point for the online school intake and analysis service."""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from school_lab.acceptance import AcceptanceService, AcceptanceStatus
from school_lab.analysis import AnalysisService
from school_lab.analyzers import build_default_registry
from school_lab.errors import (
    DomainError,
    QueueFullError,
    SchemaError,
    UnknownAssignmentError,
)
from school_lab.jobs.executor import AnalysisJobExecutor
from school_lab.jobs.service import JobService
from school_lab.models import AnalysisContext, AnalysisReport
from school_lab.parser import parse_submission
from school_lab.repositories import (
    InMemoryAssignmentCatalog,
    InMemorySubmissionRepository,
    load_assignments,
)
from school_lab.similarity.corpus import CorpusLineError
from school_lab.similarity.models import (
    Method,
    SimilarityConfig,
    SimilarityReport,
)
from school_lab.similarity.pipeline import stream_corpus_features
from school_lab.similarity.service import (
    DEFAULT_THRESHOLDS,
    SimilarityIndex,
    analyze_index,
)
from school_lab.sources import JsonlSubmissionSource


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="school-lab",
        description="Import submissions and run extensible analyzers.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    import_parser = subparsers.add_parser("import", help="Import submissions from a JSONL file")
    import_parser.add_argument("path", type=Path, help="Path to a JSONL file")
    import_parser.add_argument(
        "--assignments",
        type=Path,
        required=True,
        help="Path to assignments.json",
    )

    analyze_parser = subparsers.add_parser("analyze", help="Run analyzers on a JSONL file")
    analyze_parser.add_argument("path", type=Path, help="Path to a JSONL file")
    analyze_parser.add_argument(
        "--assignments",
        type=Path,
        required=True,
        help="Path to assignments.json",
    )
    analyze_parser.add_argument(
        "--analyzer",
        action="append",
        dest="analyzers",
        metavar="ID",
        help="Analyzer identifier; repeat to run several (default: all registered)",
    )

    similarity_parser = subparsers.add_parser(
        "similarity",
        help="Run streaming token or AST similarity baseline over a corpus JSONL",
    )
    similarity_parser.add_argument("path", type=Path, help="Path to a corpus JSONL file")
    similarity_parser.add_argument(
        "--assignments",
        type=Path,
        required=True,
        help="Path to assignments.json",
    )
    similarity_parser.add_argument(
        "--method",
        choices=("token", "ast"),
        default="token",
        help="Similarity method (default: token)",
    )
    similarity_parser.add_argument(
        "--top-k",
        type=int,
        default=10,
        help="Number of top similarity pairs to return (default: 10)",
    )
    similarity_parser.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="Review signal threshold in [0, 1] (default: method baseline threshold)",
    )
    similarity_parser.add_argument(
        "--config-version",
        default="lab2-v1",
        help="Configuration version recorded in the report",
    )

    batch_parser = subparsers.add_parser(
        "batch",
        help="Run queued analysis jobs over a JSONL file with a bounded executor",
    )
    batch_parser.add_argument("path", type=Path, help="Path to a JSONL submissions file")
    batch_parser.add_argument(
        "--assignments",
        type=Path,
        required=True,
        help="Path to assignments.json",
    )
    batch_parser.add_argument(
        "--analyzer",
        action="append",
        dest="analyzers",
        metavar="ID",
        help="Analyzer identifier; repeat to run several (default: all registered)",
    )
    batch_parser.add_argument(
        "--concurrency-limit",
        type=int,
        default=2,
        help="Maximum number of concurrently running analyzers (default: 2)",
    )
    batch_parser.add_argument(
        "--queue-limit",
        type=int,
        default=64,
        help="Maximum number of queued jobs (default: 64)",
    )
    batch_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Per-job timeout in seconds (default: 30)",
    )
    batch_parser.add_argument(
        "--executor",
        choices=("thread", "process"),
        default="thread",
        help="Executor backend (default: thread)",
    )
    return parser


def _load_catalog(path: Path) -> tuple[InMemoryAssignmentCatalog | None, int]:
    try:
        return load_assignments(path), 0
    except (OSError, json.JSONDecodeError, DomainError) as exc:
        print(f"Cannot load assignments: {exc}", file=sys.stderr)
        return None, 2


def _cmd_import(args: argparse.Namespace) -> int:
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    service = AcceptanceService(InMemorySubmissionRepository(), catalog)
    try:
        with JsonlSubmissionSource(args.path) as source:
            report = service.import_source(source)
    except OSError as exc:
        print(f"Cannot read submissions: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    registry = build_default_registry()
    selected = tuple(args.analyzers) if args.analyzers else registry.ids()
    known = registry.ids()
    unknown = [analyzer_id for analyzer_id in selected if analyzer_id not in known]
    if unknown:
        print(f"Unknown analyzer: {unknown[0]}", file=sys.stderr)
        return 2

    service = AnalysisService(registry)
    acceptance = AcceptanceService(InMemorySubmissionRepository(), catalog)
    reports: list[AnalysisReport] = []
    errors: list[str] = []
    try:
        with JsonlSubmissionSource(args.path) as source:
            for record in source:
                if record.format_error is not None:
                    errors.append(f"line {record.line}: format_error: {record.format_error}")
                    continue
                try:
                    submission = parse_submission(record.payload)
                    result = acceptance.accept(submission)
                except SchemaError as exc:
                    errors.append(
                        f"line {record.line}: {exc.code.value}: {exc.field}: {exc.message}"
                    )
                    continue
                except UnknownAssignmentError as exc:
                    errors.append(
                        f"line {record.line}: {exc.code.value}: {exc.field}: {exc.message}"
                    )
                    continue
                if result.status is AcceptanceStatus.CONFLICT:
                    errors.append(
                        f"line {record.line}: conflict: submission_id: {submission.submission_id}"
                    )
                    continue
                if result.status is AcceptanceStatus.DUPLICATE:
                    continue
                assignment = catalog.get(submission.assignment_id)
                if assignment is None:
                    continue
                context = AnalysisContext(assignment=assignment)
                for analyzer_id in selected:
                    reports.append(service.analyze(submission, context, analyzer_id))
    except OSError as exc:
        print(f"Cannot read submissions: {exc}", file=sys.stderr)
        return 2
    print(json.dumps([asdict(report) for report in reports], ensure_ascii=False, indent=2))
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


def _cmd_similarity(args: argparse.Namespace) -> int:
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    method: Method = args.method
    threshold = args.threshold if args.threshold is not None else DEFAULT_THRESHOLDS[method]
    try:
        config = SimilarityConfig(
            method=method,
            top_k=args.top_k,
            review_threshold=threshold,
            config_version=args.config_version,
        )
    except ValueError as exc:
        print(f"Invalid similarity configuration: {exc}", file=sys.stderr)
        return 2

    index = SimilarityIndex()
    try:
        for features in stream_corpus_features(
            args.path,
            catalog,
            method=config.method,
            ngram_size=config.ngram_size,
        ):
            index.add(features)
    except OSError as exc:
        print(f"Cannot read corpus: {exc}", file=sys.stderr)
        return 2
    except CorpusLineError as exc:
        print(f"Invalid corpus: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"Invalid corpus: {exc}", file=sys.stderr)
        return 2

    templates = {
        assignment.assignment_id: assignment.allowed_template for assignment in catalog.values()
    }
    report: SimilarityReport = analyze_index(index, config, templates)
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0


def _cmd_batch(args: argparse.Namespace) -> int:
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    registry = build_default_registry()
    selected = tuple(args.analyzers) if args.analyzers else registry.ids()
    unknown = [analyzer_id for analyzer_id in selected if analyzer_id not in registry.ids()]
    if unknown:
        print(f"Unknown analyzer: {unknown[0]}", file=sys.stderr)
        return 2
    try:
        service = JobService(
            InMemorySubmissionRepository(),
            catalog,
            registry,
            queue_limit=args.queue_limit,
        )
        executor = AnalysisJobExecutor(
            service,
            registry,
            concurrency_limit=args.concurrency_limit,
            timeout_seconds=args.timeout,
            backend=args.executor,
        )
    except ValueError as exc:
        print(f"Invalid executor configuration: {exc}", file=sys.stderr)
        return 2

    acceptance = AcceptanceService(service.repository, catalog)
    accepted_ids: list[str] = []
    errors: list[str] = []
    rejected: list[dict[str, str]] = []
    try:
        with JsonlSubmissionSource(args.path) as source:
            for record in source:
                if record.format_error is not None:
                    errors.append(f"line {record.line}: format_error: {record.format_error}")
                    continue
                try:
                    submission = parse_submission(record.payload)
                    result = acceptance.accept(submission)
                except SchemaError as exc:
                    errors.append(
                        f"line {record.line}: {exc.code.value}: {exc.field}: {exc.message}"
                    )
                    continue
                except UnknownAssignmentError as exc:
                    errors.append(
                        f"line {record.line}: {exc.code.value}: {exc.field}: {exc.message}"
                    )
                    continue
                if result.status is AcceptanceStatus.CONFLICT:
                    errors.append(
                        f"line {record.line}: conflict: submission_id: {submission.submission_id}"
                    )
                    continue
                if result.status is AcceptanceStatus.DUPLICATE:
                    continue
                accepted_ids.append(submission.submission_id)
    except OSError as exc:
        print(f"Cannot read submissions: {exc}", file=sys.stderr)
        return 2

    job_ids: list[str] = []
    try:
        with executor:
            for submission_id in accepted_ids:
                for analyzer_id in selected:
                    try:
                        result = service.enqueue_analysis(
                            submission_id,
                            analyzer_id,
                            f"batch:{submission_id}:{analyzer_id}",
                        )
                    except QueueFullError as exc:
                        rejected.append(
                            {
                                "submission_id": submission_id,
                                "analyzer_id": analyzer_id,
                                "error": exc.message,
                            }
                        )
                        continue
                    if result.job.status.value == "queued":
                        job_ids.append(result.job.job_id)
            final_jobs = executor.run_queued(job_ids) if job_ids else ()
    except (DomainError, ValueError) as exc:
        print(f"Cannot execute jobs: {exc}", file=sys.stderr)
        return 2

    payload: dict[str, object] = {
        "jobs": [asdict(job) for job in final_jobs],
        "rejected": rejected,
        "errors": errors,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors or rejected else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "import":
        return _cmd_import(args)
    if args.command == "analyze":
        return _cmd_analyze(args)
    if args.command == "similarity":
        return _cmd_similarity(args)
    if args.command == "batch":
        return _cmd_batch(args)
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
