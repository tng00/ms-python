"""Runtime validation of untrusted submission and assignment data."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from school_lab.errors import SchemaError
from school_lab.models import AIDeclaration, Assignment, Submission

_SUBMISSION_FIELDS = frozenset(
    {
        "schema_version",
        "submission_id",
        "student_id",
        "assignment_id",
        "submitted_at",
        "text",
        "code",
        "template_id",
        "ai_declaration",
    }
)
_AI_DECLARATION_FIELDS = frozenset({"used", "tool", "purpose", "verified_by_student"})
_ASSIGNMENT_FIELDS = frozenset({"assignment_id", "allowed_template", "requirements"})


def _field(prefix: str, name: str) -> str:
    return f"{prefix}.{name}" if prefix else name


def _require_object(value: object, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise SchemaError(field, f"Expected a JSON object, got {type(value).__name__}")
    return value


def _check_keys(data: Mapping[str, Any], expected: frozenset[str], prefix: str) -> None:
    for key in data:
        if not isinstance(key, str):
            raise SchemaError(prefix or "$", "Object keys must be strings")
    keys = set(data)
    missing = sorted(expected - keys)
    if missing:
        name = missing[0]
        raise SchemaError(_field(prefix, name), f"Missing required field {name!r}")
    extra = sorted(keys - expected)
    if extra:
        name = extra[0]
        raise SchemaError(_field(prefix, name), f"Unknown field {name!r}")


def _read_str(data: Mapping[str, Any], key: str, field: str) -> str:
    value = data[key]
    if not isinstance(value, str):
        raise SchemaError(field, f"Expected a string, got {type(value).__name__}")
    return value


def _read_non_empty_str(data: Mapping[str, Any], key: str, field: str) -> str:
    value = _read_str(data, key, field)
    if not value.strip():
        raise SchemaError(field, "Value must be non-empty after strip()")
    return value


def _read_bool(data: Mapping[str, Any], key: str, field: str) -> bool:
    value = data[key]
    if not isinstance(value, bool):
        raise SchemaError(field, f"Expected a boolean, got {type(value).__name__}")
    return value


def _read_optional_str(data: Mapping[str, Any], key: str, field: str) -> str | None:
    value = data[key]
    if value is not None and not isinstance(value, str):
        raise SchemaError(field, f"Expected a string or null, got {type(value).__name__}")
    return value


def _read_template_id(data: Mapping[str, Any]) -> str | None:
    value = _read_optional_str(data, "template_id", "template_id")
    if value is not None and not value.strip():
        raise SchemaError("template_id", "Template identifier must be non-empty or null")
    return value


def _read_schema_version(data: Mapping[str, Any]) -> int:
    value = data["schema_version"]
    if isinstance(value, bool) or not isinstance(value, int) or value != 1:
        raise SchemaError("schema_version", "Only integer schema_version 1 is supported")
    return value


def _read_submitted_at(data: Mapping[str, Any]) -> str:
    value = _read_str(data, "submitted_at", "submitted_at")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise SchemaError("submitted_at", f"Expected an ISO 8601 datetime: {exc}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SchemaError("submitted_at", "Datetime must include a timezone offset")
    return value


def _parse_ai_declaration(raw: object) -> AIDeclaration:
    data = _require_object(raw, "ai_declaration")
    _check_keys(data, _AI_DECLARATION_FIELDS, "ai_declaration")
    used = _read_bool(data, "used", "ai_declaration.used")
    tool = _read_optional_str(data, "tool", "ai_declaration.tool")
    purpose = _read_optional_str(data, "purpose", "ai_declaration.purpose")
    if used:
        for name, value in (("tool", tool), ("purpose", purpose)):
            if value is None or not value.strip():
                raise SchemaError(
                    f"ai_declaration.{name}",
                    f"{name} must be a non-empty string when used is true",
                )
    verified = _read_bool(data, "verified_by_student", "ai_declaration.verified_by_student")
    return AIDeclaration(
        used=used,
        tool=tool,
        purpose=purpose,
        verified_by_student=verified,
    )


def parse_submission(raw: object) -> Submission:
    data = _require_object(raw, "$")
    _check_keys(data, _SUBMISSION_FIELDS, "")
    schema_version = _read_schema_version(data)
    submission_id = _read_non_empty_str(data, "submission_id", "submission_id")
    student_id = _read_non_empty_str(data, "student_id", "student_id")
    assignment_id = _read_non_empty_str(data, "assignment_id", "assignment_id")
    submitted_at = _read_submitted_at(data)
    text = _read_str(data, "text", "text")
    code = _read_str(data, "code", "code")
    if not text.strip() and not code.strip():
        raise SchemaError("text", "At least one of text or code must be non-empty")
    template_id = _read_template_id(data)
    declaration = _parse_ai_declaration(data["ai_declaration"])
    return Submission(
        schema_version=schema_version,
        submission_id=submission_id,
        student_id=student_id,
        assignment_id=assignment_id,
        submitted_at=submitted_at,
        text=text,
        code=code,
        template_id=template_id,
        ai_declaration=declaration,
    )


def parse_assignments(raw: object) -> tuple[Assignment, ...]:
    if not isinstance(raw, list):
        raise SchemaError("$", "Expected a JSON array of assignments")
    assignments: list[Assignment] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        prefix = f"[{index}]"
        data = _require_object(item, prefix)
        _check_keys(data, _ASSIGNMENT_FIELDS, prefix)
        assignment_id = _read_non_empty_str(
            data,
            "assignment_id",
            _field(prefix, "assignment_id"),
        )
        if assignment_id in seen:
            raise SchemaError(
                _field(prefix, "assignment_id"),
                f"Duplicate assignment_id {assignment_id!r}",
            )
        seen.add(assignment_id)
        allowed_template = _read_str(
            data,
            "allowed_template",
            _field(prefix, "allowed_template"),
        )
        requirements_raw = data["requirements"]
        if not isinstance(requirements_raw, list):
            raise SchemaError(
                _field(prefix, "requirements"),
                "Expected an array of strings",
            )
        requirements: list[str] = []
        for req_index, requirement in enumerate(requirements_raw):
            req_field = _field(prefix, f"requirements[{req_index}]")
            if not isinstance(requirement, str) or not requirement.strip():
                raise SchemaError(req_field, "Requirement must be a non-empty string")
            requirements.append(requirement)
        assignments.append(
            Assignment(
                assignment_id=assignment_id,
                allowed_template=allowed_template,
                requirements=tuple(requirements),
            )
        )
    return tuple(assignments)
