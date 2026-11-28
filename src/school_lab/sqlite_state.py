"""Durable SQLite implementation of the state repository port."""

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from school_lab.models import (
    AIDeclaration,
    AnalysisJob,
    AnalysisReport,
    Evidence,
    Finding,
    JobStatus,
    Submission,
)

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
    submission_id TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    student_id TEXT NOT NULL,
    assignment_id TEXT NOT NULL,
    submitted_at TEXT NOT NULL,
    text TEXT NOT NULL,
    code TEXT NOT NULL,
    template_id TEXT,
    ai_declaration_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL REFERENCES submissions(submission_id),
    submission_hash TEXT NOT NULL,
    analyzer_id TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK (attempt_no >= 1),
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    error_code TEXT,
    error_message TEXT,
    mode TEXT NOT NULL,
    config_version TEXT NOT NULL,
    UNIQUE (submission_id, analyzer_id, config_hash, attempt_no)
);

CREATE INDEX IF NOT EXISTS idx_jobs_submission_id ON jobs(submission_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS job_idempotency (
    idempotency_key TEXT PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE REFERENCES jobs(job_id),
    request_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
    report_id TEXT NOT NULL UNIQUE,
    submission_id TEXT NOT NULL,
    submission_hash TEXT NOT NULL,
    analyzer_id TEXT NOT NULL,
    analyzer_version TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    findings_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    review_required INTEGER NOT NULL CHECK (review_required IN (0, 1))
);
"""


def _submission_params(submission: Submission) -> tuple[object, ...]:
    return (
        submission.submission_id,
        submission.schema_version,
        submission.student_id,
        submission.assignment_id,
        submission.submitted_at,
        submission.text,
        submission.code,
        submission.template_id,
        json.dumps(
            {
                "used": submission.ai_declaration.used,
                "tool": submission.ai_declaration.tool,
                "purpose": submission.ai_declaration.purpose,
                "verified_by_student": submission.ai_declaration.verified_by_student,
            },
            ensure_ascii=False,
        ),
    )


def _row_to_submission(row: sqlite3.Row) -> Submission:
    declaration = json.loads(row["ai_declaration_json"])
    return Submission(
        schema_version=int(row["schema_version"]),
        submission_id=row["submission_id"],
        student_id=row["student_id"],
        assignment_id=row["assignment_id"],
        submitted_at=row["submitted_at"],
        text=row["text"],
        code=row["code"],
        template_id=row["template_id"],
        ai_declaration=AIDeclaration(
            used=bool(declaration["used"]),
            tool=declaration["tool"],
            purpose=declaration["purpose"],
            verified_by_student=bool(declaration["verified_by_student"]),
        ),
    )


def _job_params(job: AnalysisJob) -> tuple[object, ...]:
    return (
        job.job_id,
        job.submission_id,
        job.submission_hash,
        job.analyzer_id,
        job.config_hash,
        job.status.value,
        job.attempt_no,
        job.created_at,
        job.started_at,
        job.finished_at,
        job.error_code,
        job.error_message,
        job.mode,
        job.config_version,
    )


def _row_to_job(row: sqlite3.Row) -> AnalysisJob:
    return AnalysisJob(
        job_id=row["job_id"],
        submission_id=row["submission_id"],
        submission_hash=row["submission_hash"],
        analyzer_id=row["analyzer_id"],
        config_hash=row["config_hash"],
        status=JobStatus(row["status"]),
        attempt_no=int(row["attempt_no"]),
        created_at=row["created_at"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        error_code=row["error_code"],
        error_message=row["error_message"],
        mode=row["mode"],
        config_version=row["config_version"],
    )


def _finding_payload(finding: Finding) -> dict[str, object]:
    return {
        "kind": finding.kind,
        "score": finding.score,
        "evidence": [
            {
                "submission_id": evidence.submission_id,
                "field": evidence.field,
                "start_line": evidence.start_line,
                "end_line": evidence.end_line,
            }
            for evidence in finding.evidence
        ],
        "explanation": finding.explanation,
    }


def _report_params(job_id: str, report: AnalysisReport) -> tuple[object, ...]:
    return (
        job_id,
        report.report_id,
        report.submission_id,
        report.submission_hash,
        report.analyzer_id,
        report.analyzer_version,
        report.config_hash,
        json.dumps(
            [_finding_payload(finding) for finding in report.findings],
            ensure_ascii=False,
        ),
        report.created_at,
        int(report.review_required),
    )


def _row_to_report(row: sqlite3.Row) -> AnalysisReport:
    findings: list[Finding] = []
    for item in json.loads(row["findings_json"]):
        findings.append(
            Finding(
                kind=item["kind"],
                score=item["score"],
                evidence=tuple(
                    Evidence(
                        submission_id=evidence["submission_id"],
                        field=evidence["field"],
                        start_line=int(evidence["start_line"]),
                        end_line=int(evidence["end_line"]),
                    )
                    for evidence in item["evidence"]
                ),
                explanation=item["explanation"],
            )
        )
    return AnalysisReport(
        report_id=row["report_id"],
        submission_id=row["submission_id"],
        submission_hash=row["submission_hash"],
        analyzer_id=row["analyzer_id"],
        analyzer_version=row["analyzer_version"],
        config_hash=row["config_hash"],
        findings=tuple(findings),
        created_at=row["created_at"],
        review_required=bool(row["review_required"]),
    )


def _validate_report_matches_job(job: AnalysisJob, report: AnalysisReport) -> None:
    if (
        report.submission_id != job.submission_id
        or report.submission_hash != job.submission_hash
        or report.analyzer_id != job.analyzer_id
        or report.config_hash != job.config_hash
    ):
        raise ValueError("Report does not match its analysis job")


class SQLiteStateRepository:
    """Transactional SQLite storage for submissions, jobs, and reports.

    The repository keeps one connection and serializes access with a re-entrant
    lock.  Nested ``transaction()`` calls use SQLite savepoints so service-level
    transactions remain atomic when repository helpers also open one.
    """

    def __init__(self, path: str | Path) -> None:
        raw_path = str(path)
        if raw_path == ":memory:":
            target = ":memory:"
        else:
            db_path = Path(path)
            db_path.parent.mkdir(parents=True, exist_ok=True)
            target = str(db_path)
        self._path = target
        self._lock = threading.RLock()
        self._depth = 0
        self._closed = False
        self._connection = sqlite3.connect(
            target,
            check_same_thread=False,
            isolation_level=None,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        version = int(self._connection.execute("PRAGMA user_version").fetchone()[0])
        if version not in {0, SCHEMA_VERSION}:
            self._connection.close()
            raise RuntimeError(
                f"Unsupported state database schema version {version}; expected {SCHEMA_VERSION}"
            )
        self._connection.executescript(_SCHEMA)
        if version == 0:
            self._connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @property
    def path(self) -> str:
        return self._path

    def __enter__(self) -> "SQLiteStateRepository":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError("SQLite state repository is closed")

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            self._check_open()
            outermost = self._depth == 0
            savepoint = f"school_lab_sp_{self._depth + 1}"
            if outermost:
                self._connection.execute("BEGIN IMMEDIATE")
            else:
                self._connection.execute(f"SAVEPOINT {savepoint}")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if outermost:
                    self._connection.execute("ROLLBACK")
                else:
                    self._connection.execute(f"ROLLBACK TO {savepoint}")
                    self._connection.execute(f"RELEASE {savepoint}")
                raise
            else:
                self._depth -= 1
                if outermost:
                    self._connection.execute("COMMIT")
                else:
                    self._connection.execute(f"RELEASE {savepoint}")

    def get(self, submission_id: str) -> Submission | None:
        with self._lock:
            self._check_open()
            row = self._connection.execute(
                "SELECT * FROM submissions WHERE submission_id = ?",
                (submission_id,),
            ).fetchone()
        return None if row is None else _row_to_submission(row)

    def add(self, submission: Submission) -> None:
        with self.transaction():
            if self.get(submission.submission_id) is not None:
                raise ValueError(f"Submission {submission.submission_id!r} already exists")
            self._connection.execute(
                """
                INSERT INTO submissions (
                    submission_id, schema_version, student_id, assignment_id,
                    submitted_at, text, code, template_id, ai_declaration_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _submission_params(submission),
            )

    def get_job(self, job_id: str) -> AnalysisJob | None:
        with self._lock:
            self._check_open()
            row = self._connection.execute(
                "SELECT * FROM jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        return None if row is None else _row_to_job(row)

    def get_job_by_idempotency_key(self, idempotency_key: str) -> AnalysisJob | None:
        with self._lock:
            self._check_open()
            row = self._connection.execute(
                """
                SELECT jobs.* FROM jobs
                JOIN job_idempotency ON job_idempotency.job_id = jobs.job_id
                WHERE job_idempotency.idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
        return None if row is None else _row_to_job(row)

    def add_job(
        self,
        job: AnalysisJob,
        *,
        idempotency_key: str,
        request_hash: str,
    ) -> None:
        if not idempotency_key.strip():
            raise ValueError("idempotency_key must be non-empty")
        if not request_hash.strip():
            raise ValueError("request_hash must be non-empty")
        with self.transaction():
            if self.get(job.submission_id) is None:
                raise ValueError(f"Submission {job.submission_id!r} does not exist")
            if self.get_job(job.job_id) is not None:
                raise ValueError(f"Analysis job {job.job_id!r} already exists")
            if self.get_job_by_idempotency_key(idempotency_key) is not None:
                raise ValueError(f"Idempotency key {idempotency_key!r} already exists")
            attempt_row = self._connection.execute(
                """
                SELECT 1 FROM jobs
                WHERE submission_id = ? AND analyzer_id = ? AND config_hash = ?
                  AND attempt_no = ?
                """,
                (job.submission_id, job.analyzer_id, job.config_hash, job.attempt_no),
            ).fetchone()
            if attempt_row is not None:
                raise ValueError(
                    f"Attempt {job.attempt_no} already exists for submission "
                    f"{job.submission_id!r} and analyzer {job.analyzer_id!r}"
                )
            self._connection.execute(
                """
                INSERT INTO jobs (
                    job_id, submission_id, submission_hash, analyzer_id, config_hash,
                    status, attempt_no, created_at, started_at, finished_at,
                    error_code, error_message, mode, config_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _job_params(job),
            )
            self._connection.execute(
                "INSERT INTO job_idempotency (idempotency_key, job_id, request_hash) "
                "VALUES (?, ?, ?)",
                (idempotency_key, job.job_id, request_hash),
            )

    def update_job(self, job: AnalysisJob) -> None:
        with self.transaction():
            existing = self.get_job(job.job_id)
            if existing is None:
                raise ValueError(f"Analysis job {job.job_id!r} does not exist")
            immutable_existing = (
                existing.submission_id,
                existing.submission_hash,
                existing.analyzer_id,
                existing.config_hash,
                existing.attempt_no,
                existing.created_at,
                existing.mode,
                existing.config_version,
            )
            immutable_new = (
                job.submission_id,
                job.submission_hash,
                job.analyzer_id,
                job.config_hash,
                job.attempt_no,
                job.created_at,
                job.mode,
                job.config_version,
            )
            if immutable_existing != immutable_new:
                raise ValueError("Cannot change immutable analysis job fields")
            self._connection.execute(
                """
                UPDATE jobs SET
                    status = ?, started_at = ?, finished_at = ?,
                    error_code = ?, error_message = ?
                WHERE job_id = ?
                """,
                (
                    job.status.value,
                    job.started_at,
                    job.finished_at,
                    job.error_code,
                    job.error_message,
                    job.job_id,
                ),
            )

    def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        submission_id: str | None = None,
    ) -> tuple[AnalysisJob, ...]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            parameters.append(JobStatus(status).value)
        if submission_id is not None:
            clauses.append("submission_id = ?")
            parameters.append(submission_id)
        query = "SELECT * FROM jobs"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at, job_id"
        with self._lock:
            self._check_open()
            rows = self._connection.execute(query, tuple(parameters)).fetchall()
        return tuple(_row_to_job(row) for row in rows)

    def count_jobs(self, status: JobStatus) -> int:
        with self._lock:
            self._check_open()
            row = self._connection.execute(
                "SELECT COUNT(*) FROM jobs WHERE status = ?",
                (JobStatus(status).value,),
            ).fetchone()
        return int(row[0])

    def next_attempt_no(
        self,
        submission_id: str,
        analyzer_id: str,
        config_hash: str,
    ) -> int:
        with self._lock:
            self._check_open()
            row = self._connection.execute(
                """
                SELECT COALESCE(MAX(attempt_no), 0) FROM jobs
                WHERE submission_id = ? AND analyzer_id = ? AND config_hash = ?
                """,
                (submission_id, analyzer_id, config_hash),
            ).fetchone()
        return int(row[0]) + 1

    def save_report(self, job_id: str, report: AnalysisReport) -> None:
        with self.transaction():
            job = self.get_job(job_id)
            if job is None:
                raise ValueError(f"Analysis job {job_id!r} does not exist")
            if self.get_report(job_id) is not None:
                raise ValueError(f"Report for job {job_id!r} already exists")
            duplicate = self._connection.execute(
                "SELECT 1 FROM reports WHERE report_id = ?",
                (report.report_id,),
            ).fetchone()
            if duplicate is not None:
                raise ValueError(f"Report {report.report_id!r} already exists")
            _validate_report_matches_job(job, report)
            self._connection.execute(
                """
                INSERT INTO reports (
                    job_id, report_id, submission_id, submission_hash, analyzer_id,
                    analyzer_version, config_hash, findings_json, created_at,
                    review_required
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                _report_params(job_id, report),
            )

    def get_report(self, job_id: str) -> AnalysisReport | None:
        with self._lock:
            self._check_open()
            row = self._connection.execute(
                "SELECT * FROM reports WHERE job_id = ?",
                (job_id,),
            ).fetchone()
        return None if row is None else _row_to_report(row)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._connection.close()
