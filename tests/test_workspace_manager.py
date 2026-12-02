"""Workspace allocation and worktree isolation tests."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from factory.errors import WorkspaceError
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition
from factory.workspace.manager import WorkspaceLease, WorkspaceManager

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
GIT = shutil.which("git")


def _task(
    *, isolation: str = "worktree", capabilities: tuple[str, ...] = (), branch: str | None = None
) -> TaskEnvelope:
    workspace: dict[str, object] = {
        "workspace_id": "ws-task.a",
        "isolation": isolation,
    }
    if branch is not None:
        workspace["branch"] = branch
    return TaskEnvelope.model_validate(
        {
            "task_id": "task.a",
            "workflow_id": "wf.test",
            "title": "Change a file",
            "description": "Change one file.",
            "role": "coder",
            "status": "ready",
            "capabilities": list(capabilities),
            "workspace": workspace,
            "created_at": NOW.isoformat(),
            "updated_at": NOW.isoformat(),
        }
    )


def _workflow() -> WorkflowDefinition:
    return WorkflowDefinition.model_validate(
        {
            "workflow_id": "wf.test",
            "name": "Test workflow",
            "description": "A workflow for workspace tests.",
            "tasks": [
                {
                    "task_id": "task.a",
                    "title": "Change a file",
                    "role": "coder",
                    "description": "Change one file.",
                }
            ],
        }
    )


def test_shared_task_uses_target_root(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    manager = WorkspaceManager(tmp_path / "workspaces", target_root=target)

    lease = manager.prepare(_task(isolation="shared"), _workflow())

    assert lease.path == target.resolve()
    assert lease.isolated is False


def test_worktree_requires_git_branch_capability(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    manager = WorkspaceManager(tmp_path / "workspaces", target_root=target)

    with pytest.raises(WorkspaceError) as caught:
        manager.prepare(_task(capabilities=("filesystem.write",)), _workflow())
    assert "git.branch" in caught.value.message


def test_worktree_requires_a_git_repository(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    manager = WorkspaceManager(tmp_path / "workspaces", target_root=target)

    with pytest.raises(WorkspaceError) as caught:
        manager.prepare(
            _task(capabilities=("filesystem.write", "git.branch")), _workflow()
        )
    assert "git repository" in caught.value.message


def test_worktree_rejects_unsafe_branch_name(tmp_path: Path) -> None:
    target = tmp_path / "target"
    (target / ".git").mkdir(parents=True)
    manager = WorkspaceManager(tmp_path / "workspaces", target_root=target)

    with pytest.raises(WorkspaceError):
        manager.prepare(
            _task(
                capabilities=("filesystem.write", "git.branch"),
                branch="../escape",
            ),
            _workflow(),
        )


def test_release_refuses_paths_outside_the_managed_root(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    manager = WorkspaceManager(tmp_path / "workspaces", target_root=target)

    with pytest.raises(WorkspaceError):
        manager.release(WorkspaceLease(task_id="task.a", path=target, isolated=True))


@pytest.mark.skipif(GIT is None, reason="git is not installed")
def test_worktree_is_created_used_and_released(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "factory@example.invalid")
    _git(repo, "config", "user.name", "Factory Test")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "initial")

    manager = WorkspaceManager(tmp_path / "workspaces", target_root=repo)
    task = _task(capabilities=("filesystem.write", "git.branch"))
    lease = manager.prepare(task, _workflow())

    assert lease.isolated is True
    assert lease.path.is_dir()
    assert (lease.path / "README.md").read_text(encoding="utf-8") == "base\n"

    (lease.path / "new.txt").write_text("worktree change\n", encoding="utf-8")
    assert (lease.path / "new.txt").exists()
    assert not (repo / "new.txt").exists()

    listed = manager.list_worktrees()
    assert [item.path for item in listed] == [lease.path]

    manager.release(lease)
    assert not lease.path.exists()


def _git(repo: Path, *args: str) -> None:
    completed = subprocess.run(
        [GIT or "git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr)
