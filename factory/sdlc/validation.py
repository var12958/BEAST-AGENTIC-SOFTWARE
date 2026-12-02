"""Real command validation on an explicit project workspace."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path

from factory.errors import ExecutionError


@dataclass(frozen=True, slots=True)
class CommandResult:
    command: tuple[str, ...]
    cwd: str
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "command": list(self.command),
            "cwd": self.cwd,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_seconds": self.duration_seconds,
            "timed_out": self.timed_out,
        }


class ValidationRunner:
    """Run bounded validation commands directly in a target workspace."""

    def __init__(self, *, timeout_seconds: float = 1800.0) -> None:
        if timeout_seconds <= 0:
            raise ExecutionError("Validation timeout must be positive.")
        self.timeout_seconds = timeout_seconds

    async def run(
        self,
        command: tuple[str, ...] | list[str],
        *,
        cwd: Path | str,
    ) -> CommandResult:
        args = tuple(str(item) for item in command)
        if not args:
            raise ExecutionError("A validation command is required.")
        workspace = Path(cwd).expanduser().resolve()
        if not workspace.is_dir():
            raise ExecutionError(
                "Validation workspace does not exist.",
                context={"cwd": str(workspace)},
            )
        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                cwd=workspace,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except (OSError, ValueError) as exc:
            raise ExecutionError(
                "The validation command could not be started.",
                context={"command": list(args), "cwd": str(workspace)},
                cause=exc,
            ) from exc

        communicate = asyncio.create_task(process.communicate())
        started = time.monotonic()
        try:
            stdout, stderr = await asyncio.wait_for(
                asyncio.shield(communicate), timeout=self.timeout_seconds
            )
        except asyncio.TimeoutError:
            await _terminate(process)
            stdout, stderr = await communicate
            return CommandResult(
                command=args,
                cwd=str(workspace),
                exit_code=-1,
                stdout=stdout.decode("utf-8", errors="replace"),
                stderr=stderr.decode("utf-8", errors="replace"),
                duration_seconds=time.monotonic() - started,
                timed_out=True,
            )
        except asyncio.CancelledError:
            await _terminate(process)
            await asyncio.gather(communicate, return_exceptions=True)
            raise

        return CommandResult(
            command=args,
            cwd=str(workspace),
            exit_code=process.returncode if process.returncode is not None else -1,
            stdout=stdout.decode("utf-8", errors="replace"),
            stderr=stderr.decode("utf-8", errors="replace"),
            duration_seconds=time.monotonic() - started,
        )


async def _terminate(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await process.wait()


__all__ = ["CommandResult", "ValidationRunner"]
