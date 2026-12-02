"""Local Ollama client tests."""

from __future__ import annotations

import io
import json
import urllib.request

import pytest

from factory.models.ollama import OllamaModelClient


@pytest.mark.parametrize("json_mode", [False, True])
def test_chat_only_requests_json_format_when_enabled(
    monkeypatch: pytest.MonkeyPatch, json_mode: bool
) -> None:
    captured: dict[str, object] = {}

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return io.BytesIO(
            json.dumps({"message": {"content": '{"ok": true}'}}).encode("utf-8")
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    client = OllamaModelClient(json_mode=json_mode)

    assert client._chat("qwen3:8b", [{"role": "user", "content": "Return JSON"}], 10) == (
        '{"ok": true}'
    )
    payload = captured["payload"]
    assert isinstance(payload, dict)
    if json_mode:
        assert payload["format"] == "json"
    else:
        assert "format" not in payload
