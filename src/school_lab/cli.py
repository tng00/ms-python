"""Command-line entry point for the online school intake service."""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from school_lab.acceptance import AcceptanceService
from school_lab.errors import DomainError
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "import":
        return _cmd_import(args)
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
