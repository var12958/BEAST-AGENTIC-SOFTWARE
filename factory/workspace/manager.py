"""Workspace allocation and git worktree isolation.

Shared tasks run directly in the configured target repository. A task that
declares ``isolation = "worktree"`` runs in a dedicated ``git worktree`` under
the factory's workspace directory. Creating a worktree is a git mutation, so it
requires the task to hold the ``git.branch`` capability; the orchestrator's
approval policy decides whether that capability was granted before the task
became runnable.

Worktrees are never deleted implicitly. ``release`` removes exactly one
registered worktree under the managed root and refuses paths outside it.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from factory.errors import GitError, WorkspaceError
from factory.schemas.enums import Capability, IsolationMode
from factory.schemas.task import TaskEnvelope
from factory.schemas.workflow import WorkflowDefinition

_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")


@dataclass(frozen=True, slots=True)
class WorkspaceLease:
    """The directory one task is allowed to write to."""

    task_id: str
    path: Path
    isolated: bool
    branch: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "task_id": self.task_id,
            "path": str(self.path),
            "isolated": self.isolated,
            "branch": self.branch,
        }


class WorkspaceManager:
    """Allocate shared or worktree-isolated directories for tasks."""

    def __init__(
        self,
        root: Path | str,
        *,
        target_root: Path | str,
        git_executable: str = "git",
        timeout: float = 120.0,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.target_root = Path(target_root).expanduser().resolve()
        self.git_executable = git_executable
        self.timeout = timeout

    def prepare(
        self, task: TaskEnvelope, workflow: WorkflowDefinition
    ) -> WorkspaceLease:
        isolation = (
            task.workspace.isolation
            if task.workspace is not None
            else IsolationMode.SHARED
        )
        if isolation is IsolationMode.SHARED:
            return WorkspaceLease(
                task_id=task.task_id,
                path=self.target_root,
                isolated=False,
            )

        if Capability.GIT_BRANCH not in task.capabilities:
            raise WorkspaceError(
                "Worktree isolation requires the git.branch capability.",
                context={
                    "task_id": task.task_id,
                    "capabilities": [item.value for item in task.capabilities],
                },
            )
        if not self.target_root.is_dir():
            raise WorkspaceError(
                "The target repository does not exist.",
                context={"path": str(self.target_root)},
            )
        if not self._is_git_repo():
            raise WorkspaceError(
                "Worktree isolation requires a git repository target.",
                context={"path": str(self.target_root)},
            )

        branch = task.workspace.branch if task.workspace is not None else None
        if branch is not None:
            if not _BRANCH_RE.match(branch) or ".." in branch or branch.endswith("/"):
                raise WorkspaceError(
                    "The worktree branch name is not safe.",
                    context={"branch": branch},
                )

        path = self.root / _segment(workflow.workflow_id) / _segment(task.task_id)
        if path.exists():
            if (path / ".git").exists() or (path / ".git").is_file():
                return WorkspaceLease(
                    task_id=task.task_id,
                    path=path,
                    isolated=True,
                    branch=branch,
                )
            raise WorkspaceError(
                "The worktree path exists but is not a git worktree; refusing to "
                "overwrite it.",
                context={"path": str(path)},
            )

        path.parent.mkdir(parents=True, exist_ok=True)
        if branch is None:
            args = ["worktree", "add", "--detach", str(path), "HEAD"]
        else:
            args = ["worktree", "add", "-b", branch, str(path), "HEAD"]
        self._run_git(args)
        return WorkspaceLease(
            task_id=task.task_id,
            path=path,
            isolated=True,
            branch=branch,
        )

    def release(self, lease: WorkspaceLease) -> None:
        """Remove one managed worktree. Shared workspaces are left untouched."""
        if not lease.isolated:
            return
        path = lease.path.resolve()
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise WorkspaceError(
                "Refusing to release a worktree outside the managed workspace root.",
                context={"path": str(path), "root": str(self.root)},
                cause=exc,
            ) from exc
        if not path.exists():
            return
        self._run_git(["worktree", "remove", "--force", str(path)])
        self._run_git(["worktree", "prune"])

    def list_worktrees(self) -> tuple[WorkspaceLease, ...]:
        if not self.root.is_dir():
            return ()
        found: list[WorkspaceLease] = []
        for workflow_dir in sorted(path for path in self.root.iterdir() if path.is_dir()):
            for task_dir in sorted(
                path for path in workflow_dir.iterdir() if path.is_dir()
            ):
                if (task_dir / ".git").exists() or (task_dir / ".git").is_file():
                    found.append(
                        WorkspaceLease(
                            task_id=task_dir.name,
                            path=task_dir,
                            isolated=True,
                        )
                    )
        return tuple(found)

    def _is_git_repo(self) -> bool:
        marker = self.target_root / ".git"
        return marker.is_dir() or marker.is_file()

    def _run_git(self, args: list[str]) -> str:
        command = [self.git_executable, "-C", str(self.target_root), *args]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise GitError(
                "The git executable was not found.",
                context={"executable": self.git_executable},
                cause=exc,
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise GitError(
                "A git command timed out.",
                context={"args": args, "timeout": self.timeout},
                cause=exc,
            ) from exc
        if completed.returncode != 0:
            raise GitError(
                "A git command failed.",
                context={
                    "args": args,
                    "returncode": completed.returncode,
                    "stderr": completed.stderr.strip()[:1_000],
                },
            )
        return completed.stdout


def _segment(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or cleaned in {".", ".."} or "/" in cleaned or "\\" in cleaned:
        raise WorkspaceError(
            "A workflow or task identifier is not safe as a path segment.",
            context={"value": value},
        )
    return cleaned


__all__ = ["WorkspaceLease", "WorkspaceManager"]
