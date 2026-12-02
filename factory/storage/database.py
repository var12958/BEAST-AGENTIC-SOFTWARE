"""SQLite connection management and transactions.

Every operation gets a short-lived connection with foreign keys enabled. Write
operations use ``BEGIN IMMEDIATE`` so a read-modify-write cycle cannot be
interleaved with another writer. The database file is created explicitly by
``initialize``; no connection has implicit DDL side effects.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from factory.errors import StorageError
from factory.storage.schema import SCHEMA_SQL, SCHEMA_VERSION

_BUSY_TIMEOUT_SECONDS = 30.0


class Database:
    """Owns the SQLite file and its schema version."""

    def __init__(self, path: Path | str) -> None:
        candidate = Path(path)
        if not str(candidate).strip():
            raise StorageError("A database path is required.")
        self.path = candidate.expanduser().resolve()
        self._initialized = False

    def initialize(self) -> None:
        """Create the schema if absent and verify the version."""
        if self._initialized:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(
                "The state directory could not be created.",
                context={"path": str(self.path.parent)},
                cause=exc,
            ) from exc

        try:
            with self.connect() as connection:
                connection.executescript(SCHEMA_SQL)
                row = connection.execute(
                    "SELECT value FROM schema_meta WHERE key = 'schema_version'"
                ).fetchone()
                if row is None:
                    connection.execute(
                        "INSERT INTO schema_meta(key, value) VALUES('schema_version', ?)",
                        (str(SCHEMA_VERSION),),
                    )
                    connection.commit()
                else:
                    found = _parse_version(row["value"])
                    if found > SCHEMA_VERSION:
                        raise StorageError(
                            "The database schema is newer than this build supports.",
                            context={"found": found, "supported": SCHEMA_VERSION},
                        )
                    if found < SCHEMA_VERSION:
                        if found != 1:
                            raise StorageError(
                                "The database schema is older than this build supports; "
                                "an explicit migration is required.",
                                context={"found": found, "supported": SCHEMA_VERSION},
                            )
                        connection.execute(
                            "UPDATE schema_meta SET value = ? "
                            "WHERE key = 'schema_version'",
                            (str(SCHEMA_VERSION),),
                        )
                        connection.commit()
        except sqlite3.Error as exc:
            raise StorageError(
                "The database could not be initialized.",
                context={"path": str(self.path)},
                cause=exc,
            ) from exc
        self._initialized = True

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open one configured connection and always close it."""
        try:
            connection = sqlite3.connect(
                self.path,
                timeout=_BUSY_TIMEOUT_SECONDS,
                isolation_level=None,
            )
        except sqlite3.Error as exc:
            raise StorageError(
                "The database could not be opened.",
                context={"path": str(self.path)},
                cause=exc,
            ) from exc
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute(f"PRAGMA busy_timeout = {int(_BUSY_TIMEOUT_SECONDS * 1000)}")
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run a write transaction; roll back on any exception."""
        with self.connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                raise StorageError("The database transaction could not begin.", cause=exc) from exc
            try:
                yield connection
            except BaseException:
                connection.rollback()
                raise
            else:
                connection.commit()


def _parse_version(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise StorageError(
            "The database schema version is not an integer.",
            context={"value": value},
            cause=exc,
        ) from exc


__all__ = ["Database"]
