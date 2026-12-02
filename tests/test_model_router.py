"""Per-role model routing tests."""

from __future__ import annotations

import asyncio

import pytest

from factory.config import ModelPolicy, ModelRoleConfig
from factory.errors import ModelRateLimitedError, ModelUnavailableError
from factory.models.client import ModelClient, ModelResponse
from factory.models.router import ModelRouter


class ScriptedClient(ModelClient):
    name = "scripted"

    def __init__(self, behaviour: dict[str, object]) -> None:
        self.behaviour = behaviour
        self.calls: list[str] = []

    async def complete(self, model, messages, *, timeout=300.0):
        self.calls.append(model)
        outcome = self.behaviour.get(model)
        if isinstance(outcome, BaseException):
            raise outcome
        if outcome is None:
            raise ModelUnavailableError(
                "model is unavailable", context={"model": model}
            )
        return ModelResponse(text=str(outcome), model=model, provider=self.name)


def _policy(**roles: ModelRoleConfig) -> ModelPolicy:
    configured = {
        "default": ModelRoleConfig(
            role="default", provider="ollama", model="default:1b"
        ),
        **roles,
    }
    return ModelPolicy(default_policy="local_first", roles=configured)


def test_primary_model_answers_without_fallback() -> None:
    client = ScriptedClient({"coder:8b": "done"})
    router = ModelRouter(
        _policy(
            coder=ModelRoleConfig(
                role="coder",
                provider="ollama",
                model="coder:8b",
                fallbacks=("coder:1b",),
            )
        ),
        client,
    )

    result = asyncio.run(router.complete("coder", [{"role": "user", "content": "hi"}]))

    assert result.response.text == "done"
    assert result.usage.model == "coder:8b"
    assert result.usage.fallback_used is False
    assert client.calls == ["coder:8b"]


def test_fallback_is_used_when_primary_is_unavailable() -> None:
    client = ScriptedClient(
        {
            "coder:8b": ModelUnavailableError("down"),
            "coder:1b": "fallback answer",
        }
    )
    router = ModelRouter(
        _policy(
            coder=ModelRoleConfig(
                role="coder",
                provider="ollama",
                model="coder:8b",
                fallbacks=("coder:1b",),
            )
        ),
        client,
    )

    result = asyncio.run(router.complete("coder", [{"role": "user", "content": "hi"}]))

    assert result.response.text == "fallback answer"
    assert result.usage.fallback_used is True
    assert [item["model"] for item in result.usage.attempts] == ["coder:8b", "coder:1b"]
    assert client.calls == ["coder:8b", "coder:1b"]


def test_cloud_model_is_never_used_without_opt_in() -> None:
    client = ScriptedClient({})
    router = ModelRouter(
        _policy(
            coder=ModelRoleConfig(
                role="coder",
                provider="ollama",
                model="qwen3:cloud",
                allow_cloud=False,
            )
        ),
        client,
    )

    with pytest.raises(ModelUnavailableError) as caught:
        asyncio.run(router.complete("coder", [{"role": "user", "content": "hi"}]))

    assert caught.value.context["attempts"][0]["error"] == "cloud_not_allowed"
    assert client.calls == []


def test_rate_limit_is_not_retried_through_fallbacks() -> None:
    client = ScriptedClient(
        {
            "coder:8b": ModelRateLimitedError(
                "monthly limit reached", context={"status": 429}
            ),
            "coder:1b": "should not be used",
        }
    )
    router = ModelRouter(
        _policy(
            coder=ModelRoleConfig(
                role="coder",
                provider="ollama",
                model="coder:8b",
                fallbacks=("coder:1b",),
            )
        ),
        client,
    )

    with pytest.raises(ModelRateLimitedError):
        asyncio.run(router.complete("coder", [{"role": "user", "content": "hi"}]))

    assert client.calls == ["coder:8b"]


def test_all_models_unavailable_raises_with_attempts() -> None:
    client = ScriptedClient(
        {
            "coder:8b": ModelUnavailableError("down"),
            "coder:1b": ModelUnavailableError("also down"),
        }
    )
    router = ModelRouter(
        _policy(
            coder=ModelRoleConfig(
                role="coder",
                provider="ollama",
                model="coder:8b",
                fallbacks=("coder:1b",),
            )
        ),
        client,
    )

    with pytest.raises(ModelUnavailableError) as caught:
        asyncio.run(router.complete("coder", [{"role": "user", "content": "hi"}]))

    attempts = caught.value.context["attempts"]
    assert [item["model"] for item in attempts] == ["coder:8b", "coder:1b"]
    assert all(item["ok"] is False for item in attempts)
