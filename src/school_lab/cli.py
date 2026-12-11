"""Command-line entry point for the online school intake and analysis service."""

import argparse
import json
import os
import sqlite3
import sys
import uuid
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from school_lab.acceptance import AcceptanceService, AcceptanceStatus
from school_lab.analysis import AnalysisService, AnalyzerRegistry
from school_lab.analyzers import build_default_registry
from school_lab.backup import backup_database, restore_database
from school_lab.errors import (
    AnalyzerExecutionError,
    DomainError,
    QueueFullError,
    SchemaError,
    UnknownAssignmentError,
)
from school_lab.jobs.diagnostics import build_diagnostics
from school_lab.jobs.executor import AnalysisJobExecutor
from school_lab.jobs.retry import RetryPolicy
from school_lab.jobs.service import JobEnqueueResult, JobService
from school_lab.models import AnalysisContext, AnalysisJob, AnalysisReport, JobStatus
from school_lab.observability import configure_logging
from school_lab.parser import parse_submission
from school_lab.plugins import PluginLoadError, load_plugins_config
from school_lab.ports import StateRepository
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
from school_lab.sqlite_state import SQLiteStateRepository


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

    analyze_parser = subparsers.add_parser(
        "analyze",
        help="Run analyzers on a JSONL file or execute a stored analysis job",
    )
    analyze_parser.add_argument(
        "path",
        type=Path,
        nargs="?",
        help="Path to a JSONL file (legacy one-shot mode)",
    )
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
    analyze_parser.add_argument(
        "--db",
        type=Path,
        help="SQLite state database; enables persistent job mode",
    )
    analyze_parser.add_argument(
        "--submission-id",
        help="Stored submission to enqueue and execute",
    )
    analyze_parser.add_argument(
        "--job-id",
        help="Existing stored job to execute",
    )
    analyze_parser.add_argument(
        "--all-queued",
        action="store_true",
        help="Execute every queued job in the state database",
    )
    analyze_parser.add_argument(
        "--idempotency-key",
        help="Idempotency key for --submission-id",
    )
    analyze_parser.add_argument(
        "--mode",
        choices=("baseline", "stub"),
        default="baseline",
        help="Analysis mode for a new job (default: baseline)",
    )
    analyze_parser.add_argument(
        "--config-version",
        default="1",
        help="Configuration version for a new job (default: 1)",
    )
    analyze_parser.add_argument(
        "--concurrency-limit",
        type=int,
        default=2,
        help="Maximum number of concurrently running stored jobs (default: 2)",
    )
    analyze_parser.add_argument(
        "--queue-limit",
        type=int,
        default=64,
        help="Maximum number of queued stored jobs (default: 64)",
    )
    analyze_parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Per-job timeout in seconds (default: 30)",
    )
    analyze_parser.add_argument(
        "--executor",
        choices=("thread", "process"),
        default="thread",
        help="Executor backend for stored jobs (default: thread)",
    )
    analyze_parser.add_argument(
        "--max-attempts",
        type=int,
        default=3,
        help="Maximum attempts for transient failures (default: 3)",
    )
    analyze_parser.add_argument(
        "--plugins",
        type=Path,
        help="JSON config listing Python plugin files to register",
    )

    submit_parser = subparsers.add_parser(
        "submit",
        help="Persist submissions from a JSONL file in a SQLite state database",
    )
    submit_parser.add_argument("path", type=Path, help="Path to a JSONL submissions file")
    submit_parser.add_argument(
        "--assignments",
        type=Path,
        required=True,
        help="Path to assignments.json",
    )
    submit_parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="SQLite state database",
    )

    status_parser = subparsers.add_parser(
        "status",
        help="Show stored analysis jobs",
    )
    status_parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="SQLite state database",
    )
    status_parser.add_argument(
        "--assignments",
        type=Path,
        required=True,
        help="Path to assignments.json",
    )
    status_parser.add_argument("--job-id", help="Filter by job identifier")
    status_parser.add_argument("--submission-id", help="Filter by submission identifier")
    status_parser.add_argument(
        "--status",
        choices=tuple(status.value for status in JobStatus),
        help="Filter by job status",
    )

    report_parser = subparsers.add_parser(
        "report",
        help="Show the stored report of a succeeded job",
    )
    report_parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="SQLite state database",
    )
    report_parser.add_argument(
        "--assignments",
        type=Path,
        required=True,
        help="Path to assignments.json",
    )
    report_parser.add_argument("--job-id", required=True, help="Job identifier")

    decision_parser = subparsers.add_parser(
        "decision",
        help="Record, retrieve, or list human teacher decisions on reports",
    )
    decision_parser.add_argument("--db", type=Path, required=True, help="SQLite state database")
    decision_parser.add_argument(
        "--assignments",
        type=Path,
        required=True,
        help="Path to assignments.json",
    )
    decision_parser.add_argument("--report-id", help="Report identifier")
    decision_parser.add_argument("--teacher-id", help="Teacher identifier (e.g. t-001)")
    decision_parser.add_argument(
        "--outcome",
        choices=("no_issue", "needs_clarification", "policy_violation"),
        help="Decision outcome",
    )
    decision_parser.add_argument(
        "--rationale",
        help="Required and non-empty when outcome is policy_violation",
    )
    decision_parser.add_argument("--decision-id", help="Retrieve an existing decision by id")
    decision_parser.add_argument(
        "--list",
        action="store_true",
        help="List the decision history for --report-id",
    )

    backup_parser = subparsers.add_parser("backup", help="Create a SQLite state backup")
    backup_parser.add_argument("--db", type=Path, required=True, help="SQLite state database")
    backup_parser.add_argument("--output", type=Path, required=True, help="Backup file path")

    restore_parser = subparsers.add_parser("restore", help="Restore a SQLite state backup")
    restore_parser.add_argument(
        "--db", type=Path, required=True, help="Destination SQLite database"
    )
    restore_parser.add_argument("--input", type=Path, required=True, help="Backup file path")

    diagnostics_parser = subparsers.add_parser(
        "diagnostics",
        help="Generate a diagnostic summary from the durable job journal",
    )
    diagnostics_parser.add_argument("--db", type=Path, required=True, help="SQLite state database")
    diagnostics_parser.add_argument("--output", type=Path, help="Write the JSON summary to a file")

    recover_parser = subparsers.add_parser(
        "recover",
        help="Reconcile interrupted jobs after a restart",
    )
    recover_parser.add_argument("--db", type=Path, required=True, help="SQLite state database")
    recover_parser.add_argument(
        "--assignments",
        type=Path,
        required=True,
        help="Path to assignments.json",
    )
    recover_parser.add_argument(
        "--retry",
        action="store_true",
        help="Requeue interrupted attempts when max_attempts allows it",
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
    batch_parser.add_argument(
        "--db",
        type=Path,
        help="Optional SQLite state database for durable batch history",
    )
    batch_parser.add_argument(
        "--max-attempts",
        type=int,
        default=3,
        help="Maximum attempts for transient failures (default: 3)",
    )
    batch_parser.add_argument(
        "--plugins",
        type=Path,
        help="JSON config listing Python plugin files to register",
    )
    return parser


def _load_catalog(path: Path) -> tuple[InMemoryAssignmentCatalog | None, int]:
    try:
        return load_assignments(path), 0
    except (OSError, json.JSONDecodeError, DomainError) as exc:
        print(f"Cannot load assignments: {exc}", file=sys.stderr)
        return None, 2


def _registry_with_plugins(path: Path | None) -> tuple[AnalyzerRegistry | None, int]:
    registry = build_default_registry()
    if path is None:
        return registry, 0
    try:
        load_plugins_config(path, registry)
    except PluginLoadError as exc:
        print(f"Cannot load plugins: {exc}", file=sys.stderr)
        return None, 2
    return registry, 0


def _open_repository(path: Path | None) -> StateRepository:
    if path is None:
        return InMemorySubmissionRepository()
    return SQLiteStateRepository(path)


def _print_error(message: str) -> None:
    print(message, file=sys.stderr)


def _cmd_submit(args: argparse.Namespace) -> int:
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    try:
        repository = SQLiteStateRepository(args.db)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        _print_error(f"Cannot open state database: {exc}")
        return 2
    try:
        acceptance = AcceptanceService(repository, catalog)
        with JsonlSubmissionSource(args.path) as source:
            report = acceptance.import_source(source)
    except OSError as exc:
        _print_error(f"Cannot read submissions: {exc}")
        return 2
    finally:
        repository.close()
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    try:
        repository = SQLiteStateRepository(args.db)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        _print_error(f"Cannot open state database: {exc}")
        return 2
    registry = build_default_registry()
    try:
        service = JobService(repository, catalog, registry)
        if args.job_id is not None:
            jobs: tuple[AnalysisJob, ...] = (service.get_job(args.job_id),)
        else:
            jobs = service.list_jobs(
                status=JobStatus(args.status) if args.status is not None else None,
                submission_id=args.submission_id,
            )
    except DomainError as exc:
        _print_error(str(exc))
        return 2
    finally:
        repository.close()
    print(json.dumps({"jobs": [asdict(job) for job in jobs]}, ensure_ascii=False, indent=2))
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    try:
        repository = SQLiteStateRepository(args.db)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        _print_error(f"Cannot open state database: {exc}")
        return 2
    registry = build_default_registry()
    try:
        service = JobService(repository, catalog, registry)
        report = service.get_report(args.job_id)
    except DomainError as exc:
        _print_error(str(exc))
        return 2
    finally:
        repository.close()
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0


def _cmd_decision(args: argparse.Namespace) -> int:
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    try:
        repository = SQLiteStateRepository(args.db)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        _print_error(f"Cannot open state database: {exc}")
        return 2
    try:
        service = JobService(repository, catalog, build_default_registry())
        if args.list:
            if args.report_id is None:
                _print_error("--report-id is required with --list")
                return 2
            decisions = service.list_teacher_decisions_by_report(args.report_id)
            payload: object = {
                "report_id": args.report_id,
                "decisions": [asdict(item) for item in decisions],
            }
        elif args.decision_id is not None:
            decision = service.get_teacher_decision(args.decision_id)
            if decision is None:
                _print_error(f"Decision {args.decision_id!r} not found")
                return 2
            payload = asdict(decision)
        else:
            if args.report_id is None or args.teacher_id is None or args.outcome is None:
                _print_error("--report-id, --teacher-id and --outcome are required to create")
                return 2
            created = service.create_teacher_decision(
                decision_id=f"decision-{uuid.uuid4()}",
                report_id=args.report_id,
                teacher_id=args.teacher_id,
                outcome=args.outcome,
                rationale=args.rationale,
            )
            payload = asdict(created)
    except (DomainError, ValueError) as exc:
        _print_error(str(exc))
        return 2
    finally:
        repository.close()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _cmd_backup(args: argparse.Namespace) -> int:
    try:
        output = backup_database(args.db, args.output)
    except (OSError, ValueError, sqlite3.Error) as exc:
        _print_error(f"Cannot create backup: {exc}")
        return 2
    print(json.dumps({"source": str(args.db), "backup": str(output)}, ensure_ascii=False))
    return 0


def _cmd_restore(args: argparse.Namespace) -> int:
    try:
        output = restore_database(args.input, args.db)
    except (OSError, ValueError, sqlite3.Error) as exc:
        _print_error(f"Cannot restore backup: {exc}")
        return 2
    print(json.dumps({"backup": str(args.input), "restored": str(output)}, ensure_ascii=False))
    return 0


def _latest_jobs(jobs: Sequence[AnalysisJob]) -> tuple[AnalysisJob, ...]:
    latest: dict[tuple[str, str, str], AnalysisJob] = {}
    for job in jobs:
        key = (job.submission_id, job.analyzer_id, job.config_hash)
        current = latest.get(key)
        if current is None or job.attempt_no >= current.attempt_no:
            latest[key] = job
    return tuple(latest.values())


def _cmd_diagnostics(args: argparse.Namespace) -> int:
    try:
        repository = SQLiteStateRepository(args.db)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        _print_error(f"Cannot open state database: {exc}")
        return 2
    try:
        payload = build_diagnostics(repository)
    finally:
        repository.close()
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


def _cmd_recover(args: argparse.Namespace) -> int:
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    try:
        repository = SQLiteStateRepository(args.db)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        _print_error(f"Cannot open state database: {exc}")
        return 2
    registry = build_default_registry()
    try:
        service = JobService(repository, catalog, registry)
        recovered = service.recover_incomplete_jobs(retry_transient=args.retry)
        payload = {
            "recovered": [asdict(job) for job in recovered],
            "diagnostics": build_diagnostics(repository),
        }
    except DomainError as exc:
        _print_error(str(exc))
        return 2
    finally:
        repository.close()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _cmd_persistent_analyze(args: argparse.Namespace) -> int:
    if args.path is not None:
        _print_error("A path cannot be combined with persistent job mode")
        return 2
    selectors = sum(
        (
            args.submission_id is not None,
            args.job_id is not None,
            bool(args.all_queued),
        )
    )
    if selectors != 1:
        _print_error("Choose exactly one of --submission-id, --job-id, or --all-queued")
        return 2
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    registry, status = _registry_with_plugins(args.plugins)
    if registry is None:
        return status
    selected = tuple(args.analyzers) if args.analyzers else registry.ids()
    unknown = [analyzer_id for analyzer_id in selected if analyzer_id not in registry.ids()]
    if unknown:
        _print_error(f"Unknown analyzer: {unknown[0]}")
        return 2
    if args.submission_id is not None and args.idempotency_key is not None and len(selected) != 1:
        _print_error("--idempotency-key requires exactly one --analyzer")
        return 2
    try:
        repository = SQLiteStateRepository(args.db)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        _print_error(f"Cannot open state database: {exc}")
        return 2
    try:
        service = JobService(
            repository,
            catalog,
            registry,
            queue_limit=args.queue_limit,
            max_attempts=args.max_attempts,
        )
        recovered = service.recover_incomplete_jobs(retry_transient=True)
        executor = AnalysisJobExecutor(
            service,
            registry,
            concurrency_limit=args.concurrency_limit,
            timeout_seconds=args.timeout,
            backend=args.executor,
            retry_policy=RetryPolicy(),
        )
        with executor:
            if args.job_id is not None:
                job_ids = [service.get_job(args.job_id).job_id]
            elif args.all_queued:
                job_ids = [job.job_id for job in service.list_jobs(status=JobStatus.QUEUED)]
            else:
                assert args.submission_id is not None
                job_ids = []
                for analyzer_id in selected:
                    key = args.idempotency_key or (
                        f"cli:{args.submission_id}:{analyzer_id}:{args.mode}:{args.config_version}"
                    )
                    result: JobEnqueueResult = service.enqueue_analysis(
                        args.submission_id,
                        analyzer_id,
                        key,
                        mode=args.mode,
                        config_version=args.config_version,
                    )
                    job_ids.append(result.job.job_id)
            jobs = executor.run_queued(job_ids) if job_ids else ()
    except (DomainError, ValueError) as exc:
        _print_error(f"Cannot execute jobs: {exc}")
        return 2
    finally:
        repository.close()

    payload = {
        "jobs": [asdict(job) for job in jobs],
        "recovered": [asdict(job) for job in recovered],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    latest = _latest_jobs(jobs)
    return 0 if all(job.status is JobStatus.SUCCEEDED for job in latest) else 1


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
    persistent = (
        args.db is not None
        or args.submission_id is not None
        or args.job_id is not None
        or bool(args.all_queued)
    )
    if persistent:
        if args.db is None:
            _print_error("Persistent job mode requires --db")
            return 2
        return _cmd_persistent_analyze(args)
    if args.path is None:
        _print_error("A JSONL path is required in legacy analyze mode")
        return 2
    catalog, status = _load_catalog(args.assignments)
    if catalog is None:
        return status
    registry, status = _registry_with_plugins(args.plugins)
    if registry is None:
        return status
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
                    try:
                        reports.append(service.analyze(submission, context, analyzer_id))
                    except AnalyzerExecutionError as exc:
                        errors.append(
                            f"line {record.line}: {type(exc).__name__}: "
                            f"analyzer {analyzer_id}: {exc}"
                        )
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
    registry, status = _registry_with_plugins(args.plugins)
    if registry is None:
        return status
    selected = tuple(args.analyzers) if args.analyzers else registry.ids()
    unknown = [analyzer_id for analyzer_id in selected if analyzer_id not in registry.ids()]
    if unknown:
        print(f"Unknown analyzer: {unknown[0]}", file=sys.stderr)
        return 2
    try:
        repository = _open_repository(args.db)
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"Cannot open state database: {exc}", file=sys.stderr)
        return 2
    try:
        try:
            service = JobService(
                repository,
                catalog,
                registry,
                queue_limit=args.queue_limit,
                max_attempts=args.max_attempts,
            )
            executor = AnalysisJobExecutor(
                service,
                registry,
                concurrency_limit=args.concurrency_limit,
                timeout_seconds=args.timeout,
                backend=args.executor,
                retry_policy=RetryPolicy(),
            )
        except ValueError as exc:
            print(f"Invalid executor configuration: {exc}", file=sys.stderr)
            return 2
        service.recover_incomplete_jobs(retry_transient=True)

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
                            f"line {record.line}: conflict: submission_id: "
                            f"{submission.submission_id}"
                        )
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
                        job_ids.append(result.job.job_id)
                final_jobs = executor.run_queued(job_ids) if job_ids else ()
        except (DomainError, ValueError) as exc:
            print(f"Cannot execute jobs: {exc}", file=sys.stderr)
            return 2
    finally:
        repository.close()

    payload: dict[str, object] = {
        "jobs": [asdict(job) for job in final_jobs],
        "rejected": rejected,
        "errors": errors,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    for error in errors:
        print(error, file=sys.stderr)
    failed = any(job.status is not JobStatus.SUCCEEDED for job in _latest_jobs(final_jobs))
    return 1 if errors or rejected or failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    if os.environ.get("SCHOOL_LAB_LOG"):
        configure_logging()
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
    if args.command == "submit":
        return _cmd_submit(args)
    if args.command == "status":
        return _cmd_status(args)
    if args.command == "report":
        return _cmd_report(args)
    if args.command == "decision":
        return _cmd_decision(args)
    if args.command == "backup":
        return _cmd_backup(args)
    if args.command == "restore":
        return _cmd_restore(args)
    if args.command == "diagnostics":
        return _cmd_diagnostics(args)
    if args.command == "recover":
        return _cmd_recover(args)
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
