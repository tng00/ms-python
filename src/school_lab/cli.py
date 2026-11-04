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
from school_lab.errors import DomainError, SchemaError, UnknownAssignmentError
from school_lab.models import AnalysisContext, AnalysisReport
from school_lab.parser import parse_submission
from school_lab.repositories import (
    InMemoryAssignmentCatalog,
    InMemorySubmissionRepository,
    load_assignments,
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "import":
        return _cmd_import(args)
    if args.command == "analyze":
        return _cmd_analyze(args)
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
