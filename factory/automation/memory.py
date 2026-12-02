"""Small project-scoped memory with provenance and secret-safe writes."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from factory.errors import StorageError

_SECRET_KEYS = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|private[_-]?key)",
    re.IGNORECASE,
)


class ProjectMemory:
    def __init__(self, root: Path | str) -> None:
        self.path = (Path(root).expanduser().resolve() / "project_memory.json")
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def save(
        self,
        key: str,
        value: Any,
        *,
        provenance: str,
        kind: str = "decision",
        project_id: str = "default",
    ) -> dict[str, Any]:
        cleaned_key = key.strip()
        if not cleaned_key or _SECRET_KEYS.search(cleaned_key):
            raise StorageError(
                "Memory key is empty or may contain sensitive information.",
                context={"key": cleaned_key},
            )
        if _contains_secret(value):
            raise StorageError(
                "Memory value appears to contain sensitive information.",
                context={"key": cleaned_key},
            )
        record = {
            "project_id": project_id,
            "key": cleaned_key,
            "value": value,
            "kind": kind,
            "provenance": provenance,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        records = self._load()
        records = [item for item in records if not (
            item.get("project_id") == project_id and item.get("key") == cleaned_key
        )]
        records.append(record)
        self._write(records)
        return record

    def search(
        self,
        query: str,
        *,
        project_id: str = "default",
    ) -> tuple[dict[str, Any], ...]:
        needle = query.lower()
        return tuple(
            item for item in self._load()
            if item.get("project_id") == project_id
            and needle in json.dumps(item, sort_keys=True).lower()
        )

    def list(self, *, project_id: str = "default") -> tuple[dict[str, Any], ...]:
        return tuple(
            item for item in self._load()
            if item.get("project_id") == project_id
        )

    def compact(self, *, project_id: str = "default") -> int:
        records = self._load()
        kept = [item for item in records if item.get("project_id") == project_id]
        removed = len(records) - len(kept)
        if removed:
            self._write([item for item in records if item.get("project_id") != project_id])
        return removed

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StorageError("Project memory could not be read.", cause=exc) from exc
        return payload if isinstance(payload, list) else []

    def _write(self, records: Iterable[dict[str, Any]]) -> None:
        try:
            self.path.write_text(
                json.dumps(list(records), indent=2, sort_keys=True),
                encoding="utf-8",
            )
        except (OSError, TypeError, ValueError) as exc:
            raise StorageError("Project memory could not be persisted.", cause=exc) from exc


def _contains_secret(value: Any) -> bool:
    if isinstance(value, dict):
        for key, item in value.items():
            if _SECRET_KEYS.search(str(key)):
                return True
            if _contains_secret(item):
                return True
    elif isinstance(value, list):
        return any(_contains_secret(item) for item in value)
    elif isinstance(value, str):
        return bool(re.search(r"(sk-[A-Za-z0-9]|ghp_[A-Za-z0-9]|bearer\s+[A-Za-z0-9])", value, re.I))
    return False


__all__ = ["ProjectMemory"]
