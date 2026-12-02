"""Fail-closed command, path, and secret governance."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from factory.errors import PolicyError

_DESTRUCTIVE_TOKENS = re.compile(
    r"(?:^|[;&|]\s*)(?:rm\s+-rf|format\b|diskpart\b|shutdown\b|reboot\b|"
    r"git\s+reset\s+--hard|git\s+clean\s+-fd)",
    re.IGNORECASE,
)


class CommandValidator:
    def validate(self, argv: Iterable[str]) -> tuple[str, ...]:
        command = tuple(str(item) for item in argv)
        if not command:
            raise PolicyError("An empty command is not allowed.")
        text = " ".join(command)
        if _DESTRUCTIVE_TOKENS.search(text):
            raise PolicyError(
                "Destructive command blocked.",
                context={"command": text[:1_000]},
            )
        return command


class PathContainment:
    def __init__(self, workspace: Path | str) -> None:
        self.workspace = Path(workspace).expanduser().resolve()

    def resolve(self, relative: Path | str) -> Path:
        candidate = Path(relative)
        if candidate.is_absolute():
            raise PolicyError(
                "Absolute paths are not allowed.",
                context={"path": str(candidate)},
            )
        resolved = (self.workspace / candidate).resolve()
        try:
            resolved.relative_to(self.workspace)
        except ValueError as exc:
            raise PolicyError(
                "Path escapes the controlled workspace.",
                context={"path": str(candidate), "workspace": str(self.workspace)},
                cause=exc,
            ) from exc
        return resolved


class SecretRedactor:
    _PATTERN = re.compile(
        r"(?i)(\b(?:password|passwd|secret|token|api[_-]?key)\b\s*[:=]\s*)([^\s,;]+)",
    )

    def redact(self, text: str) -> str:
        return self._PATTERN.sub(r"\1<redacted>", text)


__all__ = ["CommandValidator", "PathContainment", "SecretRedactor"]
