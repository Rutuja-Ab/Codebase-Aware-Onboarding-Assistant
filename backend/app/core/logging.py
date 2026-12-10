"""Structured JSON logging with request ID injection and secret redaction."""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from app.core.request_context import get_request_id

_REDACTED_VALUE = "[REDACTED]"
_SENSITIVE_KEY_FRAGMENTS = (
    "secret",
    "token",
    "password",
    "api_key",
    "authorization",
    "cookie",
    "ip",
    "prompt",
    "body",
)
_STANDARD_LOG_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys())


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(fragment in lowered for fragment in _SENSITIVE_KEY_FRAGMENTS)


def redact_mapping(data: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow-redacted copy of log metadata, hiding sensitive fields."""
    sanitized: dict[str, Any] = {}
    for key, value in data.items():
        if _is_sensitive_key(key):
            sanitized[key] = _REDACTED_VALUE
        elif isinstance(value, dict):
            sanitized[key] = redact_mapping(value)
        else:
            sanitized[key] = value
    return sanitized


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line JSON with UTC timestamps and request IDs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = get_request_id()
        if request_id:
            payload["request_id"] = request_id

        extra_fields = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _STANDARD_LOG_ATTRS and key != "taskName"
        }
        if extra_fields:
            payload.update(redact_mapping(extra_fields))

        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__

        return json.dumps(payload, default=str)


def configure_logging(log_level: str) -> None:
    """Configure root logging to emit structured JSON to stdout."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(log_level.upper())
