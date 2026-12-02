"""Structured JSON logging with secret redaction."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any, Mapping, TextIO

_SECRET_KEY = re.compile(
    r"(?i)(?:api[_-]?key|access[_-]?token|secret|password|passwd|authorization|private[_-]?key)"
)
_REDACTED = "<redacted>"

_TEXT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{8,})"),
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{8,})"),
    re.compile(r"\b(xox[baprs]-[A-Za-z0-9-]{8,})"),
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|secret|password|authorization)"
        r"(\s*[=:]\s*)(['\"]?)([^\s'\"]{4,})"
    ),
)


def redact_text(value: str) -> str:
    """Redact obvious credential shapes from free-form text."""
    result = _TEXT_PATTERNS[0].sub(r"\1" + _REDACTED, value)
    for pattern in _TEXT_PATTERNS[1:4]:
        result = pattern.sub(_REDACTED, result)
    result = _TEXT_PATTERNS[4].sub(
        lambda match: f"{match.group(1)}{match.group(2)}{match.group(3)}{_REDACTED}",
        result,
    )
    return result


def redact_value(value: Any, *, depth: int = 0) -> Any:
    """Recursively redact values held under credential-like keys."""
    if depth > 8:
        return "<max-depth>"
    if isinstance(value, Mapping):
        return {
            str(key): (
                _REDACTED
                if _SECRET_KEY.search(str(key))
                else redact_value(item, depth=depth + 1)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [redact_value(item, depth=depth + 1) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with context and redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }
        context = getattr(record, "context", None)
        if isinstance(context, Mapping):
            payload["context"] = redact_value(context)
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def configure_logging(
    level: str = "INFO",
    *,
    stream: TextIO | None = None,
) -> logging.Logger:
    """Configure the root factory logger once and return it."""
    numeric = getattr(logging, level.upper(), None)
    if not isinstance(numeric, int):
        numeric = logging.INFO

    logger = logging.getLogger("factory")
    logger.setLevel(numeric)
    logger.propagate = False

    for handler in list(logger.handlers):
        if getattr(handler, "_factory_handler", False):
            logger.removeHandler(handler)

    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter())
    handler._factory_handler = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"factory.{name}")
