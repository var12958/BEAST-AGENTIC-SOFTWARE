"""Structured error tests."""

from __future__ import annotations

from factory.errors import (
    ConfigurationError,
    FactoryError,
    IntegrityError,
    SchemaValidationError,
)


def test_error_has_stable_code_and_context() -> None:
    error = ConfigurationError("Bad config.", context={"key": "value"})

    payload = error.to_dict()

    assert error.code == "configuration_error"
    assert payload["error"] == "configuration_error"
    assert payload["context"] == {"key": "value"}
    assert "key='value'" in str(error)


def test_error_preserves_cause_in_payload() -> None:
    cause = ValueError("root cause")
    error = FactoryError("Failure.", cause=cause)

    assert error.to_dict()["cause"] == "ValueError: root cause"


def test_error_hierarchy_codes() -> None:
    assert IntegrityError.code == "integrity_error"
    assert SchemaValidationError.code == "schema_validation_error"
    assert isinstance(IntegrityError("x"), FactoryError)
