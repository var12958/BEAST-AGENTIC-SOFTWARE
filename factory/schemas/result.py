"""Structured execution result returned by an agent or tool run."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from factory.schemas.common import (
    Identifier,
    OptionalText,
    RelativePath,
    ShortText,
    StrictModel,
)
from factory.schemas.enums import ResultStatus, ValidationStatus

Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ErrorInfo(StrictModel):
    code: Identifier
    message: ShortText
    retryable: bool = False
    details: dict[str, JsonValue] = Field(default_factory=dict)


class Artifact(StrictModel):
    name: ShortText
    path: RelativePath
    sha256: Sha256 | None = None
    media_type: str | None = Field(default=None, max_length=255)


class ValidationOutcome(StrictModel):
    name: Identifier
    status: ValidationStatus
    exit_code: int | None = None
    duration_seconds: float = Field(default=0.0, ge=0.0)
    output: OptionalText = ""


class ResultEnvelope(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    task_id: Identifier
    attempt: int = Field(ge=1, le=10)
    status: ResultStatus
    summary: ShortText
    changed_files: tuple[RelativePath, ...] = ()
    commands_run: tuple[str, ...] = ()
    validations: tuple[ValidationOutcome, ...] = ()
    artifacts: tuple[Artifact, ...] = ()
    error: ErrorInfo | None = None
    started_at: AwareDatetime
    finished_at: AwareDatetime
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_result(self) -> "ResultEnvelope":
        if self.finished_at < self.started_at:
            raise ValueError("finished_at must not precede started_at")
        if self.status is ResultStatus.FAILED and self.error is None:
            raise ValueError("a failed result must include error details")
        if self.status is ResultStatus.SUCCEEDED and self.error is not None:
            raise ValueError("a succeeded result must not include error details")
        if len(set(self.changed_files)) != len(self.changed_files):
            raise ValueError("changed_files must not contain duplicates")
        return self


__all__ = [
    "Artifact",
    "ErrorInfo",
    "ResultEnvelope",
    "Sha256",
    "ValidationOutcome",
]
