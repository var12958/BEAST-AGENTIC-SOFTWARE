"""Configuration loading and validation tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from factory.config import load_config
from factory.errors import ConfigurationError
from tests.conftest import DEFAULT_MODELS, write_text


def test_loads_valid_configuration(factory_project: Path) -> None:
    config = load_config(factory_project)

    assert config.name == "Test Factory"
    assert config.max_workers == 1
    assert config.ecc_snapshot_dir == (factory_project / "vendor" / "everything-claude-code").resolve()
    assert config.beast_source == (factory_project / "BEAST").resolve()
    assert config.model_policy.for_role("coder").timeout_seconds == 1800
    assert config.model_policy.for_role("unknown-role").model == "qwen3:8b"


def test_environment_overrides_paths_and_log_level(factory_project: Path) -> None:
    config = load_config(
        factory_project,
        environ={
            "FACTORY_LOG_LEVEL": "debug",
            "FACTORY_MAX_WORKERS": "3",
            "FACTORY_STATE_DIR": "custom-state",
        },
    )

    assert config.log_level == "DEBUG"
    assert config.max_workers == 3
    assert config.state_dir == (factory_project / "custom-state").resolve()


def test_unknown_top_level_section_is_rejected(factory_project: Path) -> None:
    path = factory_project / "config" / "factory.toml"
    path.write_text(path.read_text(encoding="utf-8") + "\n[extra]\nvalue = 1\n", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="Unknown configuration key"):
        load_config(factory_project)


def test_unknown_factory_key_is_rejected(factory_project: Path) -> None:
    path = factory_project / "config" / "factory.toml"
    path.write_text(
        path.read_text(encoding="utf-8").replace("max_workers = 1", "max_workers = 1\nbogus = true"),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError) as caught:
        load_config(factory_project)
    assert "bogus" in str(caught.value)


def test_invalid_log_level_is_rejected(factory_project: Path) -> None:
    with pytest.raises(ConfigurationError, match="Invalid log level"):
        load_config(factory_project, environ={"FACTORY_LOG_LEVEL": "LOUD"})


def test_missing_config_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="not found"):
        load_config(tmp_path)


def test_invalid_toml_is_reported(factory_project: Path) -> None:
    write_text(factory_project / "config" / "factory.toml", "[factory\nname =")
    with pytest.raises(ConfigurationError, match="not valid TOML"):
        load_config(factory_project)


def test_missing_ecc_snapshot_is_rejected(factory_project: Path) -> None:
    (factory_project / "vendor" / "everything-claude-code").rmdir()
    with pytest.raises(ConfigurationError, match="ECC snapshot"):
        load_config(factory_project)


def test_missing_beast_source_is_rejected(factory_project: Path) -> None:
    import shutil

    shutil.rmtree(factory_project / "BEAST")
    with pytest.raises(ConfigurationError, match="BEAST source"):
        load_config(factory_project)


def test_cloud_model_without_opt_in_is_rejected(factory_project: Path) -> None:
    models = DEFAULT_MODELS.replace(
        'model = "qwen3:8b"\nfallbacks = []',
        'model = "qwen3:cloud"\nfallbacks = []',
        1,
    )
    write_text(factory_project / "config" / "models.toml", models)

    with pytest.raises(ConfigurationError, match="without explicit consent"):
        load_config(factory_project)


def test_cloud_model_with_opt_in_is_allowed(factory_project: Path) -> None:
    models = DEFAULT_MODELS.replace(
        'model = "qwen3:8b"\nfallbacks = []\nallow_cloud = false',
        'model = "qwen3:cloud"\nfallbacks = []\nallow_cloud = true',
        1,
    )
    write_text(factory_project / "config" / "models.toml", models)

    config = load_config(factory_project)
    assert config.model_policy.for_role("default").allow_cloud is True


def test_missing_default_role_is_rejected(factory_project: Path) -> None:
    write_text(
        factory_project / "config" / "models.toml",
        '[models]\ndefault_policy = "local_first"\n\n'
        '[roles.coder]\nprovider = "ollama"\nmodel = "qwen3:8b"\n',
    )
    with pytest.raises(ConfigurationError, match="roles.default"):
        load_config(factory_project)


def test_unknown_model_policy_is_rejected(factory_project: Path) -> None:
    write_text(
        factory_project / "config" / "models.toml",
        DEFAULT_MODELS.replace('default_policy = "local_first"', 'default_policy = "cloud_first"'),
    )
    with pytest.raises(ConfigurationError, match="local_first"):
        load_config(factory_project)


def test_unknown_role_key_is_rejected(factory_project: Path) -> None:
    write_text(
        factory_project / "config" / "models.toml",
        DEFAULT_MODELS + "\nsecret_key = \"x\"\n",
    )
    with pytest.raises(ConfigurationError, match="Unknown configuration key"):
        load_config(factory_project)


def test_explicit_models_path_wins(factory_project: Path, tmp_path: Path) -> None:
    alternate = tmp_path / "alternate-models.toml"
    alternate.write_text(DEFAULT_MODELS, encoding="utf-8")

    config = load_config(factory_project, models_path=alternate)
    assert config.model_policy.roles["default"].model == "qwen3:8b"


def test_to_dict_omits_nothing_sensitive(factory_project: Path) -> None:
    payload = load_config(factory_project).to_dict()
    text = str(payload).lower()
    assert "api_key" not in text
    assert "password" not in text
    assert payload["model_policy"]["default_policy"] == "local_first"
