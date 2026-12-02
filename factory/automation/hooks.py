"""Host-independent lifecycle hook registry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable


@dataclass(frozen=True, slots=True)
class HookRegistration:
    event_type: str
    name: str
    callback: Callable[[dict[str, object]], Awaitable[None] | None]


class HookRegistry:
    def __init__(self) -> None:
        self._hooks: dict[str, tuple[HookRegistration, ...]] = {}

    def register(
        self,
        event_type: str,
        name: str,
        callback: Callable[[dict[str, object]], Awaitable[None] | None],
    ) -> HookRegistration:
        registration = HookRegistration(event_type, name, callback)
        self._hooks[event_type] = (*self._hooks.get(event_type, ()), registration)
        return registration

    async def dispatch(self, event_type: str, payload: dict[str, object]) -> tuple[str, ...]:
        fired = []
        for hook in self._hooks.get(event_type, ()):
            result = hook.callback(payload)
            if hasattr(result, "__await__"):
                await result
            fired.append(hook.name)
        return tuple(fired)


__all__ = ["HookRegistry", "HookRegistration"]
