"""Fail-closed capability approval policy.

Only capabilities in ``auto_approved`` may run without a recorded approval.
The safe default is read-only filesystem access. Everything else — writes,
shell, tests, git mutations, network, dependency installation — requires an
explicit, persisted approval.
"""

from __future__ import annotations

from dataclasses import dataclass

from factory.schemas.approval import ApprovalRequest
from factory.schemas.enums import ApprovalKind, ApprovalStatus, Capability
from factory.schemas.task import TaskEnvelope

DEFAULT_AUTO_APPROVED: frozenset[Capability] = frozenset({Capability.FILESYSTEM_READ})
_APPROVAL_KINDS: dict[Capability, ApprovalKind] = {
    Capability.NETWORK_ACCESS: ApprovalKind.NETWORK,
    Capability.DEPENDENCIES_INSTALL: ApprovalKind.DEPENDENCY_INSTALL,
    Capability.GIT_MERGE: ApprovalKind.MERGE,
}


@dataclass(frozen=True, slots=True)
class ApprovalPolicy:
    auto_approved: frozenset[Capability] = DEFAULT_AUTO_APPROVED

    def required_capabilities(self, task: TaskEnvelope) -> tuple[Capability, ...]:
        return tuple(
            capability
            for capability in task.capabilities
            if capability not in self.auto_approved
        )

    def requires_approval(self, task: TaskEnvelope) -> bool:
        return bool(self.required_capabilities(task))

    def approval_kind_for(self, capability: Capability) -> ApprovalKind:
        return _APPROVAL_KINDS.get(capability, ApprovalKind.CAPABILITY)

    def approved_capabilities(
        self, approvals: tuple[ApprovalRequest, ...]
    ) -> frozenset[Capability]:
        return frozenset(
            approval.capability
            for approval in approvals
            if approval.status is ApprovalStatus.APPROVED
            and approval.capability is not None
        )

    def missing_capabilities(
        self,
        task: TaskEnvelope,
        approvals: tuple[ApprovalRequest, ...],
    ) -> tuple[Capability, ...]:
        approved = self.approved_capabilities(approvals)
        return tuple(
            capability
            for capability in self.required_capabilities(task)
            if capability not in approved
        )

    def is_fully_approved(
        self,
        task: TaskEnvelope,
        approvals: tuple[ApprovalRequest, ...],
    ) -> bool:
        return not self.missing_capabilities(task, approvals)

    def has_blocking_decision(
        self,
        task: TaskEnvelope,
        approvals: tuple[ApprovalRequest, ...],
    ) -> bool:
        """True when a required capability has a denied or expired approval."""
        required = set(self.required_capabilities(task))
        return any(
            approval.capability in required
            and approval.status in {ApprovalStatus.DENIED, ApprovalStatus.EXPIRED}
            for approval in approvals
        )

    def pending_approvals(
        self,
        task: TaskEnvelope,
        approvals: tuple[ApprovalRequest, ...],
    ) -> tuple[ApprovalRequest, ...]:
        required = set(self.required_capabilities(task))
        return tuple(
            approval
            for approval in approvals
            if approval.capability in required
            and approval.status is ApprovalStatus.PENDING
        )


__all__ = ["ApprovalPolicy", "DEFAULT_AUTO_APPROVED"]
