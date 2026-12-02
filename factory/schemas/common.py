"""Shared schema primitives and strict model configuration."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Annotated, Any, Mapping

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints, ValidationError

from factory.errors import SchemaValidationError
from factory.logging import redact_value

SCHEMA_VERSION = "1.0"
IDENTIFIER_PATTERN = r"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$"

Identifier = Annotated[
    str,
    StringConstraints(min_length=1, max_length=128, pattern=IDENTIFIER_PATTERN),
]
ShortText = Annotated[str, StringConstraints(min_length=1, max_length=500)]
LongText = Annotated[str, StringConstraints(min_length=1, max_length=100_000)]
OptionalText = Annotated[str, StringConstraints(max_length=20_000)]


def validate_relative_path(value: str) -> str:
    if "\\" in value:
        raise ValueError("paths must use POSIX separators")
    pure = PurePosixPath(value)
    if pure.is_absolute() or not pure.parts or ".." in pure.parts:
        raise ValueError("paths must be relative and must not escape the workspace")
    return value


RelativePath = Annotated[
    str,
    StringConstraints(min_length=1, max_length=1024),
    AfterValidator(validate_relative_path),
]


class StrictModel(BaseModel):
    """All factory envelopes reject unknown fields and are immutable."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
        validate_assignment=False,
    )


def validate_payload(kind: str, payload: Mapping[str, Any], model: type[BaseModel]) -> BaseModel:
    """Validate a payload and raise a sanitized, structured error on failure."""
    try:
        return model.model_validate(dict(payload))
    except ValidationError as exc:
        errors = []
        for item in exc.errors():
            errors.append(
                redact_value(
                    {
                        "loc": list(item.get("loc", ())),
                        "type": item.get("type"),
                        "message": item.get("msg"),
                        "input": item.get("input"),
                    }
                )
            )
        raise SchemaValidationError(
            "Payload does not conform to the schema.",
            context={"schema": kind, "errors": errors},
            cause=exc,
        ) from exc
