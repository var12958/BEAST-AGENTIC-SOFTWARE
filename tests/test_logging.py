"""Structured logging and redaction tests."""

from __future__ import annotations

import io
import json
import logging

from factory.logging import JsonFormatter, configure_logging, get_logger, redact_text, redact_value


def test_redacts_bearer_and_provider_tokens() -> None:
    text = (
        "Authorization: Bearer abcdefghijklmnop "
        "key sk-abcdefghijklmnop "
        "token ghp_abcdefghijklmnop "
        "slack xoxb-abcdefghijklmnop"
    )
    redacted = redact_text(text)

    assert "abcdefghijklmnop" not in redacted
    assert "<redacted>" in redacted


def test_redacts_key_value_shapes() -> None:
    redacted = redact_text('api_key = "super-secret-value" password: hunter2')

    assert "super-secret-value" not in redacted
    assert "hunter2" not in redacted


def test_redact_value_walks_nested_structures() -> None:
    payload = {
        "request": {"api_key": "sk-abcdefghijklmnop"},
        "items": [{"password": "hunter2"}, "Bearer abcdefghijklmnop"],
    }
    redacted = redact_value(payload)

    assert redacted["request"]["api_key"] == "<redacted>"
    assert redacted["items"][0]["password"] == "<redacted>"
    assert "abcdefghijklmnop" not in redacted["items"][1]


def test_json_formatter_redacts_message_and_context() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="factory.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="api_key=abcdefgh",
        args=(),
        exc_info=None,
    )
    record.context = {"password": "hunter2", "safe": "value"}

    payload = json.loads(formatter.format(record))

    assert payload["level"] == "INFO"
    assert "abcdefgh" not in payload["message"]
    assert payload["context"]["password"] == "<redacted>"
    assert payload["context"]["safe"] == "value"


def test_configure_logging_is_idempotent_and_writes_json() -> None:
    stream = io.StringIO()
    logger = configure_logging("INFO", stream=stream)
    configure_logging("INFO", stream=stream)
    get_logger("test").info("hello")

    lines = [line for line in stream.getvalue().splitlines() if line.strip()]
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["message"] == "hello"
    assert payload["logger"] == "factory.test"
    assert logger.handlers


def test_configure_logging_ignores_invalid_level() -> None:
    stream = io.StringIO()
    logger = configure_logging("NOT-A-LEVEL", stream=stream)

    assert logger.level == logging.INFO
