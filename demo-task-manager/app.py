"""Small deterministic task-management application used for end-to-end evaluation."""

from __future__ import annotations

import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


class TaskStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def initialize(self) -> None:
        with sqlite3.connect(self.path) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS tasks "
                "(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
                "completed INTEGER NOT NULL DEFAULT 0)"
            )

    def list(self) -> list[dict[str, object]]:
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute(
                "SELECT id, title, completed FROM tasks ORDER BY id"
            ).fetchall()
        return [
            {"id": row[0], "title": row[1], "completed": bool(row[2])}
            for row in rows
        ]

    def create(self, title: str) -> dict[str, object]:
        title = title.strip()
        if not title:
            raise ValueError("title is required")
        with sqlite3.connect(self.path) as connection:
            cursor = connection.execute(
                "INSERT INTO tasks(title, completed) VALUES (?, 0)", (title,)
            )
            task_id = int(cursor.lastrowid)
        return {"id": task_id, "title": title, "completed": False}

    def complete(self, task_id: int) -> bool:
        with sqlite3.connect(self.path) as connection:
            cursor = connection.execute(
                "UPDATE tasks SET completed = 1 WHERE id = ?", (task_id,)
            )
            return cursor.rowcount == 1


def make_handler(store: TaskStore):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: object) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if urlparse(self.path).path == "/api/tasks":
                self._send(200, store.list())
            elif urlparse(self.path).path == "/health":
                self._send(200, {"ok": True})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            if urlparse(self.path).path == "/api/tasks":
                length = int(self.headers.get("Content-Length", "0"))
                try:
                    payload = json.loads(self.rfile.read(length))
                    task = store.create(str(payload["title"]))
                except (json.JSONDecodeError, KeyError, ValueError) as exc:
                    self._send(400, {"error": str(exc)})
                    return
                self._send(201, task)
            else:
                self._send(404, {"error": "not found"})

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8765, db: Path | str = "tasks.db") -> None:
    store = TaskStore(db)
    store.initialize()
    ThreadingHTTPServer((host, port), make_handler(store)).serve_forever()


if __name__ == "__main__":
    serve()
