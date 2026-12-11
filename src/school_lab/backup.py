"""Consistent SQLite backup and restore through the online backup API."""

import sqlite3
from pathlib import Path


def _check_sqlite(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(path)
    connection = sqlite3.connect(str(path))
    try:
        try:
            result = connection.execute("PRAGMA integrity_check").fetchone()
        except sqlite3.DatabaseError as exc:
            raise ValueError(f"{path} is not a valid SQLite database: {exc}") from exc
    finally:
        connection.close()
    if result is None or result[0] != "ok":
        raise ValueError(f"SQLite integrity check failed for {path}")


def _copy_database(source: Path, destination: Path) -> None:
    source_path = source.resolve()
    destination_path = destination.resolve()
    if source_path == destination_path:
        raise ValueError("Source and destination database paths must differ")
    _check_sqlite(source_path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(source_path)
    dst = sqlite3.connect(destination_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    _check_sqlite(destination_path)


def backup_database(source: str | Path, destination: str | Path) -> Path:
    """Create a consistent copy of the SQLite state database."""
    target = Path(destination)
    _copy_database(Path(source), target)
    return target


def restore_database(backup: str | Path, destination: str | Path) -> Path:
    """Restore a backup into a destination SQLite database."""
    target = Path(destination)
    _copy_database(Path(backup), target)
    return target
