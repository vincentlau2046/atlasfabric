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
  error TEXT,
  ttft_ms INTEGER,
  tokens_in INTEGER,
  tokens_in_cached INTEGER,
  tokens_out INTEGER
)
"""

# 有序迁移表：(目标 user_version, 待加列)。ALTER 非幂等 → 执行前按 table_info 判列存在。
_MIGRATION_COLUMNS: list[tuple[int, str]] = [
    (2, "ttft_ms"),
    (2, "tokens_in"),
    (2, "tokens_in_cached"),
    (2, "tokens_out"),
]


class RequestLog:
    SCHEMA_VERSION = 2

    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        with self._write_lock:
            self._conn.execute(_SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if version >= self.SCHEMA_VERSION:
            return
        existing = {r[1] for r in self._conn.execute("PRAGMA table_info(requests)").fetchall()}
        for target, column in _MIGRATION_COLUMNS:
            if column not in existing:
                self._conn.execute(f"ALTER TABLE requests ADD COLUMN {column} INTEGER")
        self._conn.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")

    def record(self, route: str, model: str | None, upstream: str | None,
               status: int, duration_ms: int, request_bytes: int,
               response_bytes: int, error: str | None = None, *,
               ttft_ms: int | None = None, tokens_in: int = 0,
               tokens_in_cached: int = 0, tokens_out: int = 0) -> None:
        with self._write_lock:
            self._conn.execute(
                "INSERT INTO requests (ts, route, model, upstream, status, duration_ms, request_bytes, response_bytes, error,"
                " ttft_ms, tokens_in, tokens_in_cached, tokens_out) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (now_iso(), route, model, upstream, int(status), int(duration_ms),
                 int(request_bytes), int(response_bytes), error,
                 None if ttft_ms is None else int(ttft_ms), int(tokens_in),
                 int(tokens_in_cached), int(tokens_out)),
            )
            self._conn.commit()

    def total(self) -> int:
        with self._write_lock:
            cur = self._conn.execute("SELECT COUNT(*) FROM requests")
            return int(cur.fetchone()[0])

    def recent(self, limit: int = 50) -> list[dict]:
        with self._write_lock:
            cur = self._conn.execute(
                "SELECT ts, route, model, upstream, status, duration_ms, request_bytes, response_bytes, error,"
                " ttft_ms, tokens_in, tokens_in_cached, tokens_out "
                "FROM requests ORDER BY id DESC LIMIT ?",
                (int(limit),),
            )
            cols = ["ts", "route", "model", "upstream", "status", "duration_ms", "request_bytes", "response_bytes", "error",
                    "ttft_ms", "tokens_in", "tokens_in_cached", "tokens_out"]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def window_rows(self, from_ts: str | None) -> list[dict]:
        """按窗口起点取行（from_ts=None → 全历史），供 /api/metrics 聚合。"""
        with self._write_lock:
            if from_ts is None:
                cur = self._conn.execute(
                    "SELECT ts, model, status, duration_ms, ttft_ms, tokens_in, tokens_in_cached, tokens_out, error "
                    "FROM requests ORDER BY id ASC")
            else:
                cur = self._conn.execute(
                    "SELECT ts, model, status, duration_ms, ttft_ms, tokens_in, tokens_in_cached, tokens_out, error "
                    "FROM requests WHERE ts >= ? ORDER BY id ASC", (from_ts,))
            cols = ["ts", "model", "status", "duration_ms", "ttft_ms", "tokens_in", "tokens_in_cached", "tokens_out", "error"]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
