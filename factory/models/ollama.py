"""Local-first Ollama HTTP client using only the standard library."""

from __future__ import annotations

import asyncio
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping, Sequence

from factory.errors import ModelRateLimitedError, ModelUnavailableError
from factory.models.client import ModelResponse

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class OllamaModelClient:
    """A small ``/api/chat`` client with an explicit local-only default."""

    name = "ollama"

    def __init__(
        self,
        base_url: str | None = None,
        *,
        allow_remote: bool = False,
        allow_cloud: bool = False,
        json_mode: bool = False,
    ) -> None:
        selected = (
            base_url
            or os.environ.get("OLLAMA_HOST")
            or os.environ.get("BEAST_OLLAMA_URL")
            or DEFAULT_BASE_URL
        ).strip()
        if not selected:
            selected = DEFAULT_BASE_URL
        if "://" not in selected:
            selected = f"http://{selected}"
        parts = urllib.parse.urlsplit(selected)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ModelUnavailableError(
                "The Ollama endpoint is not a valid HTTP URL.",
                context={"endpoint": selected},
            )
        if parts.hostname not in _LOOPBACK_HOSTS and not allow_remote:
            raise ModelUnavailableError(
                "A non-loopback model endpoint requires explicit opt-in.",
                context={"endpoint": selected},
            )
        self.base_url = selected.rstrip("/")
        self.allow_remote = allow_remote
        self.allow_cloud = allow_cloud
        self.json_mode = json_mode

    def _guard_model(self, model: str) -> None:
        if model.strip().lower().endswith(":cloud") and not self.allow_cloud:
            raise ModelUnavailableError(
                "A cloud model requires explicit opt-in.",
                context={"model": model},
            )

    async def available(self, model: str, *, timeout: float = 3.0) -> bool:
        self._guard_model(model)
        try:
            payload = await asyncio.to_thread(self._get_tags, timeout)
        except ModelUnavailableError:
            return False
        names = {
            str(item.get("name") or item.get("model") or "")
            for item in payload
            if isinstance(item, dict)
        }
        return model in names

    async def list_models(self, *, timeout: float = 3.0) -> tuple[str, ...]:
        payload = await asyncio.to_thread(self._get_tags, timeout)
        names = sorted(
            {
                str(item.get("name") or item.get("model") or "")
                for item in payload
                if isinstance(item, dict)
            }
            - {""}
        )
        return tuple(names)

    def _get_tags(self, timeout: float) -> list[Any]:
        request = urllib.request.Request(
            f"{self.base_url}/api/tags", method="GET"
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ModelUnavailableError(
                "The local Ollama service is not reachable.",
                context={"endpoint": self.base_url},
                cause=exc,
            ) from exc
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelUnavailableError(
                "Ollama returned an unreadable model list.",
                context={"endpoint": self.base_url},
                cause=exc,
            ) from exc
        models = payload.get("models") if isinstance(payload, dict) else None
        return list(models) if isinstance(models, list) else []

    async def complete(
        self,
        model: str,
        messages: Sequence[Mapping[str, str]],
        *,
        timeout: float = 300.0,
    ) -> ModelResponse:
        self._guard_model(model)
        started = time.monotonic()
        text = await asyncio.to_thread(self._chat, model, messages, timeout)
        return ModelResponse(
            text=text,
            model=model,
            provider=self.name,
            duration_seconds=time.monotonic() - started,
        )

    def _chat(
        self, model: str, messages: Sequence[Mapping[str, str]], timeout: float
    ) -> str:
        payload = {
            "model": model,
            "messages": [dict(message) for message in messages],
            "stream": False,
            "options": {"temperature": 0},
        }
        if self.json_mode:
            payload["format"] = "json"
        request = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code == 429:
                raise ModelRateLimitedError(
                    "Ollama reported a rate or quota limit; it will not be retried.",
                    context={"model": model, "status": exc.code, "detail": detail},
                    cause=exc,
                ) from exc
            raise ModelUnavailableError(
                "Ollama rejected the chat request.",
                context={"model": model, "status": exc.code, "detail": detail},
                cause=exc,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ModelUnavailableError(
                "The local Ollama service did not answer.",
                context={"model": model},
                cause=exc,
            ) from exc
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelUnavailableError(
                "Ollama returned an unreadable chat response.",
                context={"model": model},
                cause=exc,
            ) from exc
        if not isinstance(decoded, dict):
            raise ModelUnavailableError(
                "Ollama returned an unexpected chat response.",
                context={"model": model},
            )
        if decoded.get("error"):
            raise ModelUnavailableError(
                "Ollama reported a model error.",
                context={"model": model, "detail": str(decoded["error"])[:500]},
            )
        message = decoded.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise ModelUnavailableError(
                "Ollama returned no assistant text.",
                context={"model": model},
            )
        return content


__all__ = ["DEFAULT_BASE_URL", "OllamaModelClient"]
