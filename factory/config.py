"""Configuration loading and validation.

The factory uses stdlib TOML plus explicit environment overrides. Configuration
is strict: unknown sections or keys are errors, so a typo cannot silently fall
back to a default. Secrets are read from the environment at use time and are
never stored in this configuration object.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from factory.errors import ConfigurationError

_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
_ROOT_SECTIONS = frozenset({"factory", "paths"})
_FACTORY_KEYS = frozenset({"name", "log_level", "max_workers"})
_PATH_KEYS = frozenset(
    {"ecc_snapshot", "beast_source", "state", "workspaces", "models"}
)
_MODEL_ROOT_SECTIONS = frozenset({"models", "roles"})
_MODEL_KEYS = frozenset({"default_policy"})
_ROLE_KEYS = frozenset(
    {"provider", "model", "fallbacks", "allow_cloud", "timeout_seconds"}
)


@dataclass(frozen=True, slots=True)
class ModelRoleConfig:
    """Model selection for one logical agent role."""

    role: str
    provider: str
    model: str
    fallbacks: tuple[str, ...] = ()
    allow_cloud: bool = False
    timeout_seconds: float = 900.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "provider": self.provider,
            "model": self.model,
            "fallbacks": list(self.fallbacks),
            "allow_cloud": self.allow_cloud,
            "timeout_seconds": self.timeout_seconds,
        }


@dataclass(frozen=True, slots=True)
class ModelPolicy:
    """Per-role model policy. Local-first, with explicit cloud opt-in only."""

    default_policy: str
    roles: Mapping[str, ModelRoleConfig]

    def __post_init__(self) -> None:
        object.__setattr__(self, "roles", MappingProxyType(dict(self.roles)))

    def for_role(self, role: str) -> ModelRoleConfig:
        selected = self.roles.get(role) or self.roles.get("default")
        if selected is None:
            raise ConfigurationError(
                "No model configuration exists for this role and no default role is configured.",
                context={"role": role},
            )
        return selected

    def to_dict(self) -> dict[str, Any]:
        return {
            "default_policy": self.default_policy,
            "roles": {name: role.to_dict() for name, role in self.roles.items()},
        }


@dataclass(frozen=True, slots=True)
class FactoryConfig:
    """Validated runtime configuration."""

    project_root: Path
    config_path: Path
    name: str
    log_level: str
    max_workers: int
    ecc_snapshot_dir: Path
    beast_source: Path
    state_dir: Path
    workspaces_dir: Path
    model_policy: ModelPolicy = field(repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_root": str(self.project_root),
            "config_path": str(self.config_path),
            "name": self.name,
            "log_level": self.log_level,
            "max_workers": self.max_workers,
            "ecc_snapshot_dir": str(self.ecc_snapshot_dir),
            "beast_source": str(self.beast_source),
            "state_dir": str(self.state_dir),
            "workspaces_dir": str(self.workspaces_dir),
            "model_policy": self.model_policy.to_dict(),
        }


def default_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_config(
    project_root: Path | str | None = None,
    *,
    config_path: Path | str | None = None,
    models_path: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> FactoryConfig:
    """Load, resolve, and validate factory configuration.

    Precedence: explicit arguments, then environment, then TOML, then defaults.
    Relative paths are resolved against the project root.
    """
    root = Path(project_root).expanduser().resolve() if project_root else default_project_root()
    env = dict(os.environ if environ is None else environ)

    selected_config = (
        Path(config_path).expanduser()
        if config_path
        else Path(env.get("FACTORY_CONFIG", root / "config" / "factory.toml")).expanduser()
    )
    if not selected_config.is_absolute():
        selected_config = (root / selected_config).resolve()

    data = _load_toml(selected_config)
    _reject_unknown(data, _ROOT_SECTIONS, "factory configuration", selected_config)

    factory_section = _mapping(data.get("factory", {}), "[factory]", selected_config)
    path_section = _mapping(data.get("paths", {}), "[paths]", selected_config)
    _reject_unknown(factory_section, _FACTORY_KEYS, "[factory]", selected_config)
    _reject_unknown(path_section, _PATH_KEYS, "[paths]", selected_config)

    name = _string(factory_section.get("name", "Agentic Software Factory"), "[factory].name")
    log_level = str(env.get("FACTORY_LOG_LEVEL", factory_section.get("log_level", "INFO"))).upper()
    if log_level not in _VALID_LOG_LEVELS:
        raise ConfigurationError(
            "Invalid log level.",
            context={"value": log_level, "allowed": sorted(_VALID_LOG_LEVELS)},
        )

    max_workers = _integer(
        env.get("FACTORY_MAX_WORKERS", factory_section.get("max_workers", 1)),
        "[factory].max_workers",
        minimum=1,
    )

    ecc_snapshot = _path(
        env.get("FACTORY_ECC_SNAPSHOT", path_section.get("ecc_snapshot", "vendor/everything-claude-code")),
        root,
        "paths.ecc_snapshot",
    )
    beast_source = _path(
        env.get("FACTORY_BEAST_SOURCE", path_section.get("beast_source", "../BEAST")),
        root,
        "paths.beast_source",
    )
    state_dir = _path(
        env.get("FACTORY_STATE_DIR", path_section.get("state", "state")),
        root,
        "paths.state",
    )
    workspaces_dir = _path(
        env.get("FACTORY_WORKSPACES_DIR", path_section.get("workspaces", "workspaces")),
        root,
        "paths.workspaces",
    )

    selected_models = (
        Path(models_path).expanduser()
        if models_path
        else Path(env.get("FACTORY_MODELS", path_section.get("models", "config/models.toml"))).expanduser()
    )
    if not selected_models.is_absolute():
        selected_models = (root / selected_models).resolve()

    model_policy = _load_models(selected_models)

    if not ecc_snapshot.is_dir():
        raise ConfigurationError(
            "The ECC snapshot directory does not exist.",
            context={"path": str(ecc_snapshot)},
        )
    if not beast_source.is_dir():
        raise ConfigurationError(
            "The BEAST source directory does not exist.",
            context={"path": str(beast_source)},
        )

    return FactoryConfig(
        project_root=root,
        config_path=selected_config,
        name=name,
        log_level=log_level,
        max_workers=max_workers,
        ecc_snapshot_dir=ecc_snapshot,
        beast_source=beast_source,
        state_dir=state_dir,
        workspaces_dir=workspaces_dir,
        model_policy=model_policy,
    )


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError as exc:
        raise ConfigurationError(
            "Configuration file not found.", context={"path": str(path)}, cause=exc
        ) from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(
            "Configuration file is not valid TOML.",
            context={"path": str(path)},
            cause=exc,
        ) from exc
    except OSError as exc:
        raise ConfigurationError(
            "Configuration file could not be read.",
            context={"path": str(path)},
            cause=exc,
        ) from exc
    if not isinstance(data, dict):
        raise ConfigurationError(
            "Configuration root must be a TOML table.", context={"path": str(path)}
        )
    return data


def _load_models(path: Path) -> ModelPolicy:
    data = _load_toml(path)
    _reject_unknown(data, _MODEL_ROOT_SECTIONS, "model configuration", path)
    model_section = _mapping(data.get("models", {}), "[models]", path)
    _reject_unknown(model_section, _MODEL_KEYS, "[models]", path)

    default_policy = _string(
        model_section.get("default_policy", "local_first"), "[models].default_policy"
    )
    if default_policy != "local_first":
        raise ConfigurationError(
            "Only the local_first model policy is supported in Phase 1.",
            context={"value": default_policy},
        )

    raw_roles = data.get("roles", {})
    if not isinstance(raw_roles, dict) or not raw_roles:
        raise ConfigurationError(
            "At least one model role must be configured.", context={"path": str(path)}
        )

    roles: dict[str, ModelRoleConfig] = {}
    for role_name, raw in raw_roles.items():
        role_label = f"[roles.{role_name}]"
        role_data = _mapping(raw, role_label, path)
        _reject_unknown(role_data, _ROLE_KEYS, role_label, path)

        provider = _string(role_data.get("provider"), f"{role_label}.provider")
        model = _string(role_data.get("model"), f"{role_label}.model")
        fallbacks_raw = role_data.get("fallbacks", [])
        if not isinstance(fallbacks_raw, list) or not all(
            isinstance(item, str) and item.strip() for item in fallbacks_raw
        ):
            raise ConfigurationError(
                "Model fallbacks must be a list of non-empty strings.",
                context={"path": str(path), "role": role_name},
            )
        fallbacks = tuple(item.strip() for item in fallbacks_raw)
        allow_cloud = role_data.get("allow_cloud", False)
        if not isinstance(allow_cloud, bool):
            raise ConfigurationError(
                "allow_cloud must be a boolean.",
                context={"path": str(path), "role": role_name},
            )
        timeout_seconds = _number(
            role_data.get("timeout_seconds", 900.0),
            f"{role_label}.timeout_seconds",
            minimum=1.0,
        )

        _assert_cloud_opt_in(role_name, model, allow_cloud, path)
        for fallback in fallbacks:
            _assert_cloud_opt_in(role_name, fallback, allow_cloud, path)

        roles[str(role_name)] = ModelRoleConfig(
            role=str(role_name),
            provider=provider,
            model=model,
            fallbacks=fallbacks,
            allow_cloud=allow_cloud,
            timeout_seconds=timeout_seconds,
        )

    if "default" not in roles:
        raise ConfigurationError(
            "A [roles.default] entry is required for deterministic fallback.",
            context={"path": str(path)},
        )
    return ModelPolicy(default_policy=default_policy, roles=roles)


def _assert_cloud_opt_in(
    role: str, model: str, allow_cloud: bool, path: Path
) -> None:
    if model.strip().lower().endswith(":cloud") and not allow_cloud:
        raise ConfigurationError(
            "A cloud model is configured without explicit consent.",
            context={"path": str(path), "role": role, "model": model},
        )


def _mapping(value: Any, label: str, path: Path) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigurationError(
            "Expected a TOML table.", context={"path": str(path), "section": label}
        )
    return value


def _reject_unknown(
    section: Mapping[str, Any], allowed: frozenset[str], label: str, path: Path
) -> None:
    unknown = sorted(set(section) - allowed)
    if unknown:
        raise ConfigurationError(
            "Unknown configuration key.",
            context={"path": str(path), "section": label, "keys": unknown},
        )


def _string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(
            "Expected a non-empty string.", context={"key": label}
        )
    return value.strip()


def _integer(value: Any, label: str, *, minimum: int) -> int:
    if isinstance(value, bool):
        raise ConfigurationError("Expected an integer.", context={"key": label})
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(
            "Expected an integer.", context={"key": label}, cause=exc
        ) from exc
    if parsed < minimum:
        raise ConfigurationError(
            "Integer is below the minimum.",
            context={"key": label, "minimum": minimum, "value": parsed},
        )
    return parsed


def _number(value: Any, label: str, *, minimum: float) -> float:
    if isinstance(value, bool):
        raise ConfigurationError("Expected a number.", context={"key": label})
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(
            "Expected a number.", context={"key": label}, cause=exc
        ) from exc
    if parsed < minimum:
        raise ConfigurationError(
            "Number is below the minimum.",
            context={"key": label, "minimum": minimum, "value": parsed},
        )
    return parsed


def _path(value: Any, root: Path, label: str) -> Path:
    text = _string(value, label)
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    return candidate.resolve()
