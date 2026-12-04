# 请求日志（实施计划 Task 3）：SQLite 元数据账——无请求体、无密钥。
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from .config import now_iso

_SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  route TEXT NOT NULL,
  model TEXT,
  upstream TEXT,
  status INTEGER NOT NULL,
  duration_ms INTEGER NOT NULL,
  request_bytes INTEGER NOT NULL,
  response_bytes INTEGER NOT NULL,
  error TEXT
)
"""


class RequestLog:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        with self._write_lock:
            self._conn.execute(_SCHEMA)
            self._conn.commit()

    def record(self, route: str, model: str | None, upstream: str | None,
               status: int, duration_ms: int, request_bytes: int,
               response_bytes: int, error: str | None = None) -> None:
        with self._write_lock:
            self._conn.execute(
                "INSERT INTO requests (ts, route, model, upstream, status, duration_ms, request_bytes, response_bytes, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (now_iso(), route, model, upstream, int(status), int(duration_ms),
                 int(request_bytes), int(response_bytes), error),
            )
            self._conn.commit()

    def total(self) -> int:
        with self._write_lock:
            cur = self._conn.execute("SELECT COUNT(*) FROM requests")
            return int(cur.fetchone()[0])

    def recent(self, limit: int = 50) -> list[dict]:
        with self._write_lock:
            cur = self._conn.execute(
                "SELECT ts, route, model, upstream, status, duration_ms, request_bytes, response_bytes, error "
                "FROM requests ORDER BY id DESC LIMIT ?",
                (int(limit),),
            )
            cols = ["ts", "route", "model", "upstream", "status", "duration_ms", "request_bytes", "response_bytes", "error"]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
