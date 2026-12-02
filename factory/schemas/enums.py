"""Enumerations shared by factory envelopes and the future orchestrator."""

from __future__ import annotations

from enum import StrEnum


class Capability(StrEnum):
    FILESYSTEM_READ = "filesystem.read"
    FILESYSTEM_WRITE = "filesystem.write"
    SHELL_EXECUTE = "shell.execute"
    TESTS_EXECUTE = "tests.execute"
    GIT_READ = "git.read"
    GIT_BRANCH = "git.branch"
    GIT_COMMIT = "git.commit"
    GIT_MERGE = "git.merge"
    NETWORK_ACCESS = "network.access"
    DEPENDENCIES_INSTALL = "dependencies.install"


class TaskStatus(StrEnum):
    DRAFT = "draft"
    AWAITING_APPROVAL = "awaiting_approval"
    READY = "ready"
    RUNNING = "running"
    VALIDATING = "validating"
    REVIEWING = "reviewing"
    AWAITING_MERGE = "awaiting_merge"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


TERMINAL_TASK_STATUSES = frozenset(
    {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.BLOCKED, TaskStatus.CANCELLED}
)


class WorkflowStatus(StrEnum):
    DRAFT = "draft"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ResultStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


class ValidationStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"


class ApprovalKind(StrEnum):
    CAPABILITY = "capability"
    COMMAND = "command"
    NETWORK = "network"
    DEPENDENCY_INSTALL = "dependency_install"
    MERGE = "merge"
    DESTRUCTIVE = "destructive"
    CLOUD_MODEL = "cloud_model"
    ARCHITECTURE = "architecture"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"


class EventType(StrEnum):
    WORKFLOW_CREATED = "workflow.created"
    WORKFLOW_STARTED = "workflow.started"
    WORKFLOW_COMPLETED = "workflow.completed"
    WORKFLOW_FAILED = "workflow.failed"
    WORKFLOW_CANCELLED = "workflow.cancelled"
    TASK_CREATED = "task.created"
    TASK_STATE_CHANGED = "task.state_changed"
    TASK_STARTED = "task.started"
    TASK_COMPLETED = "task.completed"
    TASK_FAILED = "task.failed"
    TASK_RETRIED = "task.retried"
    VALIDATION_COMPLETED = "validation.completed"
    MERGE_COMPLETED = "merge.completed"
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_DECIDED = "approval.decided"
    HANDOFF_CREATED = "handoff.created"
    RECOVERY_PERFORMED = "recovery.performed"
    LOG = "log"
    REQUIREMENTS_CREATED = "requirements.created"
    REQUIREMENTS_APPROVED = "requirements.approved"
    ARCHITECTURE_CREATED = "architecture.created"
    ARCHITECTURE_APPROVED = "architecture.approved"
    TASK_DAG_CREATED = "task_dag.created"
    TEST_RUN_COMPLETED = "test_run.completed"
    REVIEW_COMPLETED = "review.completed"
    SECURITY_REVIEW_COMPLETED = "security_review.completed"
    DOCUMENTATION_COMPLETED = "documentation.completed"


class IsolationMode(StrEnum):
    SHARED = "shared"
    WORKTREE = "worktree"
