"""Fail-closed approval policy tests."""

from __future__ import annotations

from datetime import datetime, timezone

from factory.domain.policy import ApprovalPolicy
from factory.schemas.approval import ApprovalRequest
from factory.schemas.enums import (
    ApprovalKind,
    ApprovalStatus,
    Capability,
    TaskStatus,
)
from factory.schemas.task import TaskEnvelope

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _task(capabilities: tuple[Capability, ...]) -> TaskEnvelope:
    return TaskEnvelope.model_validate(
        {
            "task_id": "task.one",
            "workflow_id": "wf.one",
            "title": "Task",
            "description": "Task description.",
            "role": "coder",
            "status": TaskStatus.READY.value,
            "capabilities": [item.value for item in capabilities],
            "created_at": NOW.isoformat(),
            "updated_at": NOW.isoformat(),
        }
    )


def _approval(
    capability: Capability, status: ApprovalStatus
) -> ApprovalRequest:
    data = {
        "approval_id": f"apr-{capability.name.lower()}",
        "workflow_id": "wf.one",
        "task_id": "task.one",
        "kind": "capability",
        "status": status.value,
        "requested_by": "factory.policy",
        "reason": "Needs approval.",
        "capability": capability.value,
        "created_at": NOW.isoformat(),
    }
    if status in {ApprovalStatus.APPROVED, ApprovalStatus.DENIED}:
        data["decided_at"] = NOW.isoformat()
        data["decided_by"] = "reviewer"
    if status is ApprovalStatus.EXPIRED:
        data["decided_at"] = NOW.isoformat()
    return ApprovalRequest.model_validate(data)


def test_read_only_is_auto_approved() -> None:
    policy = ApprovalPolicy()
    task = _task((Capability.FILESYSTEM_READ,))

    assert not policy.requires_approval(task)
    assert policy.required_capabilities(task) == ()


def test_every_mutating_capability_requires_approval() -> None:
    policy = ApprovalPolicy()
    task = _task(
        (
            Capability.FILESYSTEM_WRITE,
            Capability.SHELL_EXECUTE,
            Capability.NETWORK_ACCESS,
            Capability.GIT_COMMIT,
        )
    )

    assert policy.requires_approval(task)
    assert set(policy.required_capabilities(task)) == {
        Capability.FILESYSTEM_WRITE,
        Capability.SHELL_EXECUTE,
        Capability.NETWORK_ACCESS,
        Capability.GIT_COMMIT,
    }


def test_only_approved_capabilities_unlock_a_task() -> None:
    policy = ApprovalPolicy()
    task = _task((Capability.FILESYSTEM_WRITE,))

    assert not policy.is_fully_approved(task, ())
    assert not policy.is_fully_approved(
        task, (_approval(Capability.FILESYSTEM_WRITE, ApprovalStatus.PENDING),)
    )
    assert policy.is_fully_approved(
        task, (_approval(Capability.FILESYSTEM_WRITE, ApprovalStatus.APPROVED),)
    )


def test_denied_and_expired_approvals_block() -> None:
    policy = ApprovalPolicy()
    task = _task((Capability.FILESYSTEM_WRITE,))

    assert policy.has_blocking_decision(
        task, (_approval(Capability.FILESYSTEM_WRITE, ApprovalStatus.DENIED),)
    )
    assert policy.has_blocking_decision(
        task, (_approval(Capability.FILESYSTEM_WRITE, ApprovalStatus.EXPIRED),)
    )
    assert not policy.has_blocking_decision(
        task, (_approval(Capability.FILESYSTEM_WRITE, ApprovalStatus.PENDING),)
    )


def test_approval_kinds_are_mapped_without_overriding_policy() -> None:
    policy = ApprovalPolicy()

    assert policy.approval_kind_for(Capability.NETWORK_ACCESS) is ApprovalKind.NETWORK
    assert (
        policy.approval_kind_for(Capability.DEPENDENCIES_INSTALL)
        is ApprovalKind.DEPENDENCY_INSTALL
    )
    assert policy.approval_kind_for(Capability.GIT_MERGE) is ApprovalKind.MERGE
    assert (
        policy.approval_kind_for(Capability.FILESYSTEM_WRITE)
        is ApprovalKind.CAPABILITY
    )
