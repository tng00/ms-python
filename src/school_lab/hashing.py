"""Stable SHA-256 hashing for submission content and analyzer configuration."""

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from school_lab.models import Submission


def canonical_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def sha256_hex(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def submission_payload(submission: Submission) -> dict[str, Any]:
    declaration = submission.ai_declaration
    return {
        "schema_version": submission.schema_version,
        "student_id": submission.student_id,
        "assignment_id": submission.assignment_id,
        "text": submission.text,
        "code": submission.code,
        "template_id": submission.template_id,
        "ai_declaration": {
            "used": declaration.used,
            "tool": declaration.tool,
            "purpose": declaration.purpose,
            "verified_by_student": declaration.verified_by_student,
        },
    }


def submission_hash(submission: Submission) -> str:
    return sha256_hex(submission_payload(submission))
