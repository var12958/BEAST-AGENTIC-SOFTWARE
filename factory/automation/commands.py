"""Simple auditable command registry mapped to factory workflows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from factory.errors import ExecutionError


@dataclass(frozen=True, slots=True)
class FactoryCommand:
    name: str
    description: str
    handler: Callable[..., Any]


class CommandRegistry:
    def __init__(self) -> None:
        self._commands: dict[str, FactoryCommand] = {}

    def register(
        self,
        name: str,
        description: str,
        handler: Callable[..., Any],
    ) -> FactoryCommand:
        normalized = name.strip().lower()
        if not normalized:
            raise ExecutionError("Command name is required.")
        if normalized in self._commands:
            raise ExecutionError(
                "Duplicate factory command.",
                context={"name": normalized},
            )
        command = FactoryCommand(normalized, description, handler)
        self._commands[normalized] = command
        return command

    def get(self, name: str) -> FactoryCommand:
        try:
            return self._commands[name.strip().lower()]
        except KeyError as exc:
            raise ExecutionError(
                "Unknown factory command.",
                context={"name": name},
                cause=exc,
            ) from exc

    def list(self) -> tuple[FactoryCommand, ...]:
        return tuple(sorted(self._commands.values(), key=lambda item: item.name))

    def execute(self, name: str, *args: Any, **kwargs: Any) -> Any:
        return self.get(name).handler(*args, **kwargs)


__all__ = ["CommandRegistry", "FactoryCommand"]
