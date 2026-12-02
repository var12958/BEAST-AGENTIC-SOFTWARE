"""Shared test fixtures."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REAL_ECC = PROJECT_ROOT / "vendor" / "everything-claude-code"

DEFAULT_MODELS = textwrap.dedent(
    """
    [models]
    default_policy = "local_first"

    [roles.default]
    provider = "ollama"
    model = "qwen3:8b"
    fallbacks = []
    allow_cloud = false
    timeout_seconds = 900

    [roles.coder]
    provider = "ollama"
    model = "qwen3:8b"
    fallbacks = ["qwen3:1.7b"]
    allow_cloud = false
    timeout_seconds = 1800
    """
).strip()


@pytest.fixture
def factory_project(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "vendor" / "everything-claude-code").mkdir(parents=True)
    (tmp_path / "config" / "factory.toml").write_text(
        textwrap.dedent(
            """
            [factory]
            name = "Test Factory"
            log_level = "INFO"
            max_workers = 1

            [paths]
            ecc_snapshot = "vendor/everything-claude-code"
            state = "state"
            workspaces = "workspaces"
            models = "config/models.toml"
            """
        ).strip(),
        encoding="utf-8",
    )
    (tmp_path / "config" / "models.toml").write_text(DEFAULT_MODELS, encoding="utf-8")
    return tmp_path


def write_text(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path
