"""Per-role model routing with explicit fallbacks and no silent cloud switch."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from factory.config import ModelPolicy
from factory.errors import ModelRateLimitedError, ModelUnavailableError
from factory.models.client import ModelClient, ModelResponse


@dataclass(frozen=True, slots=True)
class ModelUsage:
    role: str
    provider: str
    model: str
    fallback_used: bool
    attempts: tuple[dict[str, Any], ...]
    duration_seconds: float
    ok: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "provider": self.provider,
            "model": self.model,
            "fallback_used": self.fallback_used,
            "attempts": list(self.attempts),
            "duration_seconds": self.duration_seconds,
            "ok": self.ok,
        }


@dataclass(frozen=True, slots=True)
class RoutingResult:
    response: ModelResponse
    usage: ModelUsage


class ModelRouter:
    """Resolve a role to a configured local model and run it."""

    def __init__(self, policy: ModelPolicy, client: ModelClient) -> None:
        self.policy = policy
        self.client = client

    def candidates(self, role: str) -> tuple[str, ...]:
        config = self.policy.for_role(role)
        return (config.model, *config.fallbacks)

    async def complete(
        self,
        role: str,
        messages: Sequence[Mapping[str, str]],
        *,
        timeout: float | None = None,
    ) -> RoutingResult:
        config = self.policy.for_role(role)
        attempts: list[dict[str, Any]] = []
        for index, model in enumerate(self.candidates(role)):
            if model.strip().lower().endswith(":cloud") and not config.allow_cloud:
                attempts.append(
                    {"model": model, "ok": False, "error": "cloud_not_allowed"}
                )
                continue
            try:
                response = await self.client.complete(
                    model,
                    messages,
                    timeout=timeout if timeout is not None else config.timeout_seconds,
                )
            except ModelRateLimitedError as exc:
                # A confirmed 429 is not a reason to hammer the same provider
                # through its fallbacks. Surface it to the caller immediately.
                attempts.append(
                    {
                        "model": model,
                        "ok": False,
                        "error": exc.code,
                        "message": exc.message,
                    }
                )
                raise ModelRateLimitedError(
                    "The model provider reported a rate or quota limit.",
                    context={"role": role, "attempts": attempts, **exc.context},
                    cause=exc,
                ) from exc
            except ModelUnavailableError as exc:
                attempts.append(
                    {"model": model, "ok": False, "error": exc.code, "message": exc.message}
                )
                continue
            attempts.append({"model": model, "ok": True})
            return RoutingResult(
                response=response,
                usage=ModelUsage(
                    role=role,
                    provider=response.provider,
                    model=response.model,
                    fallback_used=index > 0,
                    attempts=tuple(attempts),
                    duration_seconds=response.duration_seconds,
                    ok=True,
                ),
            )

        raise ModelUnavailableError(
            "No configured model could answer for this role.",
            context={"role": role, "attempts": attempts},
        )


__all__ = ["ModelRouter", "ModelUsage", "RoutingResult"]
