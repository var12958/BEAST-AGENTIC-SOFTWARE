"""Approval requests. The policy engine is fail-closed around this envelope."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, JsonValue, model_validator

from factory.schemas.common import Identifier, ShortText, StrictModel
from factory.schemas.enums import ApprovalKind, ApprovalStatus, Capability


class ApprovalRequest(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    approval_id: Identifier
    workflow_id: Identifier
    task_id: Identifier
    kind: ApprovalKind
    status: ApprovalStatus = ApprovalStatus.PENDING
    requested_by: Identifier
    reason: ShortText
    capability: Capability | None = None
    command: str | None = Field(default=None, max_length=10_000)
    created_at: AwareDatetime
    expires_at: AwareDatetime | None = None
    decided_at: AwareDatetime | None = None
    decided_by: str | None = Field(default=None, max_length=200)
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_approval(self) -> "ApprovalRequest":
        if self.expires_at is not None and self.expires_at <= self.created_at:
            raise ValueError("expires_at must be after created_at")
        if self.kind is ApprovalKind.CAPABILITY and self.capability is None:
            raise ValueError("capability approvals must name a capability")
        if self.kind is ApprovalKind.COMMAND and not self.command:
            raise ValueError("command approvals must include the command")

        if self.status is ApprovalStatus.PENDING:
            if self.decided_at is not None or self.decided_by is not None:
                raise ValueError("pending approvals must not carry a decision")
        elif self.status in {ApprovalStatus.APPROVED, ApprovalStatus.DENIED}:
            if self.decided_at is None or not self.decided_by:
                raise ValueError("decided approvals must include decided_at and decided_by")
        elif self.status is ApprovalStatus.EXPIRED and self.decided_at is None:
            raise ValueError("expired approvals must include decided_at")
        return self
