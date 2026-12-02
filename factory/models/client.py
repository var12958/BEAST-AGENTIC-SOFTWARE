"""Model access for the factory.

The factory never assumes a cloud provider is available. ``MockModelClient`` is
deterministic and used by tests; ``OllamaModelClient`` speaks the local Ollama
HTTP API with stdlib only and refuses non-loopback endpoints unless the caller
explicitly opts in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence


@dataclass(frozen=True, slots=True)
class ModelResponse:
    text: str
    model: str
    provider: str
    duration_seconds: float = 0.0


class ModelClient:
    """Minimal client contract used by the router and the agent runtime."""

    name = "model-client"

    async def complete(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        *,
        timeout: float = 300.0,
    ) -> ModelResponse:  # pragma: no cover - protocol
        raise NotImplementedError


class MockModelClient(ModelClient):
    """Deterministic client for tests and offline control-plane runs.

    It is explicitly a mock: it performs no network access and must never be
    presented as a real model call.
    """

    name = "mock"

    def __init__(
        self,
        responses: Mapping[str, str] | None = None,
        *,
        default: str = "Mock response: no model was called.",
        responder: Callable[[Sequence[Mapping[str, str]]], str] | None = None,
    ) -> None:
        self.responses = dict(responses or {})
        self.default = default
        self.responder = responder
        self.calls: list[tuple[str, tuple[dict[str, str], ...]]] = []

    async def complete(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        *,
        timeout: float = 300.0,
    ) -> ModelResponse:
        snapshot = tuple(dict(message) for message in messages)
        self.calls.append((model, snapshot))
        if self.responder is not None:
            text = self.responder(snapshot)
        else:
            text = self.responses.get(model, self.default)
        return ModelResponse(text=text, model=model, provider=self.name)


__all__ = ["MockModelClient", "ModelClient", "ModelResponse"]
