"""Unit tests for structured JSON logging and secret redaction (ARCHITECTURE §13.4)."""

import json
import logging

from app.core.logging import JsonLogFormatter, redact_mapping
from app.core.request_context import reset_request_id, set_request_id


def test_redact_mapping_masks_sensitive_keys() -> None:
    redacted = redact_mapping(
        {
            "route": "/healthz",
            "api_key": "fake-secret",
            "nested": {"session_token": "fake-token", "status": 200},
        }
    )

    assert redacted["route"] == "/healthz"
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["nested"]["session_token"] == "[REDACTED]"
    assert redacted["nested"]["status"] == 200


def test_json_formatter_includes_request_id_and_redacts_extra() -> None:
    formatter = JsonLogFormatter()
    token = set_request_id("req-log-1")
    try:
        record = logging.LogRecord(
            name="app.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello",
            args=(),
            exc_info=None,
        )
        record.route = "/healthz"
        record.client_ip = "127.0.0.1"
        parsed = json.loads(formatter.format(record))
    finally:
        reset_request_id(token)

    assert parsed["message"] == "hello"
    assert parsed["request_id"] == "req-log-1"
    assert parsed["route"] == "/healthz"
    assert parsed["client_ip"] == "[REDACTED]"
