"""Structured JSON logging with an explicit allow-list of safe fields."""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import TextIO

_LOG_FIELDS = (
    "correlation_id",
    "job_id",
    "attempt_no",
    "status",
    "duration_ms",
    "error_code",
    "analyzer_version",
    "analyzer_id",
    "requeued_job_id",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for field_name in _LOG_FIELDS:
            if hasattr(record, field_name):
                payload[field_name] = getattr(record, field_name)
        if record.exc_info and record.exc_info[1] is not None:
            payload["error_type"] = type(record.exc_info[1]).__name__
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def configure_logging(
    stream: TextIO | None = None,
    *,
    level: int = logging.INFO,
) -> logging.Logger:
    logger = logging.getLogger("school-lab")
    logger.handlers.clear()
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return logger


logging.getLogger("school-lab").addHandler(logging.NullHandler())
