"""Structured errors for the Agentic Software Factory.

Every failure that crosses a module boundary is raised as a ``FactoryError``
subclass with a stable code. Callers may add context, but must not swallow the
error or replace it with a success-shaped value.
"""

from __future__ import annotations

from typing import Any, Mapping


class FactoryError(Exception):
    """Base class for expected factory failures."""

    code = "factory_error"

    def __init__(
        self,
        message: str,
        *,
        context: Mapping[str, Any] | None = None,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.context: dict[str, Any] = dict(context or {})
        self.cause = cause

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error": self.code,
            "message": self.message,
        }
        if self.context:
            payload["context"] = self.context
        if self.cause is not None:
            payload["cause"] = f"{type(self.cause).__name__}: {self.cause}"
        return payload

    def __str__(self) -> str:
        if not self.context:
            return self.message
        details = ", ".join(f"{key}={value!r}" for key, value in self.context.items())
        return f"{self.message} ({details})"


class ConfigurationError(FactoryError):
    code = "configuration_error"


class ComponentError(FactoryError):
    code = "component_error"


class ComponentParseError(ComponentError):
    code = "component_parse_error"


class ComponentNotFoundError(ComponentError):
    code = "component_not_found"


class SnapshotError(FactoryError):
    code = "snapshot_error"


class IntegrityError(SnapshotError):
    code = "integrity_error"


class SchemaValidationError(FactoryError):
    code = "schema_validation_error"


class BeastIntegrationError(FactoryError):
    code = "beast_integration_error"


class ContractViolationError(BeastIntegrationError):
    code = "beast_contract_violation"


class ReadOnlyViolationError(BeastIntegrationError):
    code = "beast_read_only_violation"


class StorageError(FactoryError):
    code = "storage_error"


class StateTransitionError(FactoryError):
    code = "state_transition_error"


class SchedulerError(FactoryError):
    code = "scheduler_error"


class ExecutionError(FactoryError):
    code = "execution_error"


class PolicyError(FactoryError):
    code = "policy_error"


class ModelError(FactoryError):
    code = "model_error"


class ModelUnavailableError(ModelError):
    code = "model_unavailable"


class ModelRateLimitedError(ModelError):
    """A provider confirmed a rate/quota limit; do not retry it blindly."""

    code = "model_rate_limited"


class WorkspaceError(FactoryError):
    code = "workspace_error"


class GitError(WorkspaceError):
    code = "git_error"


class ConflictError(WorkspaceError):
    code = "conflict_error"
