"""SQLite schema for factory state.

The schema is intentionally small and explicit. Statuses and identifiers are
stored both as indexed columns and inside validated JSON payloads; the indexed
columns exist for scheduling queries, while the JSON payload remains the
canonical serialized envelope.

Events are append-only. Triggers block UPDATE and DELETE so a bug or a future
repository cannot rewrite history.
"""

from __future__ import annotations

SCHEMA_VERSION = 2

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflows (
    workflow_id    TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    description    TEXT NOT NULL,
    status         TEXT NOT NULL,
    max_parallel   INTEGER NOT NULL,
    fail_fast      INTEGER NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    definition_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id       TEXT PRIMARY KEY,
    workflow_id   TEXT NOT NULL REFERENCES workflows(workflow_id),
    status        TEXT NOT NULL,
    attempt       INTEGER NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    version       INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS tasks_by_workflow_status
    ON tasks(workflow_id, status);

CREATE TABLE IF NOT EXISTS results (
    result_id     TEXT PRIMARY KEY,
    workflow_id   TEXT NOT NULL REFERENCES workflows(workflow_id),
    task_id       TEXT NOT NULL REFERENCES tasks(task_id),
    attempt       INTEGER NOT NULL,
    status        TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    UNIQUE (task_id, attempt)
);

CREATE INDEX IF NOT EXISTS results_by_task ON results(task_id);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id   TEXT PRIMARY KEY,
    workflow_id   TEXT NOT NULL REFERENCES workflows(workflow_id),
    task_id       TEXT NOT NULL REFERENCES tasks(task_id),
    kind          TEXT NOT NULL,
    status        TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    expires_at    TEXT,
    decided_at    TEXT,
    decided_by    TEXT,
    payload_json  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS approvals_by_task_status
    ON approvals(task_id, status);

CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      TEXT NOT NULL UNIQUE,
    workflow_id   TEXT NOT NULL REFERENCES workflows(workflow_id),
    task_id       TEXT REFERENCES tasks(task_id),
    sequence      INTEGER NOT NULL,
    event_type    TEXT NOT NULL,
    timestamp     TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    UNIQUE (workflow_id, sequence)
);

CREATE INDEX IF NOT EXISTS events_by_workflow_sequence
    ON events(workflow_id, sequence);

CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id   TEXT PRIMARY KEY,
    workflow_id   TEXT NOT NULL REFERENCES workflows(workflow_id),
    task_id       TEXT REFERENCES tasks(task_id),
    kind          TEXT NOT NULL,
    status        TEXT NOT NULL,
    revision      INTEGER NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    UNIQUE (workflow_id, kind, revision)
);

CREATE TRIGGER IF NOT EXISTS events_append_only_update
BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS events_append_only_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;
"""

__all__ = ["SCHEMA_SQL", "SCHEMA_VERSION"]
