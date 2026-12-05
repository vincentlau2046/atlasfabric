# 请求日志 schema v2 迁移（③-3 Task 1）：token/TTFT 列、user_version 迁移、幂等。
import sqlite3
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway.requestlog import RequestLog


def _make_v1_db(db_path: Path) -> None:
    """手工构造 v1（0.1.3 及以前）库：无 token/TTFT 列，user_version=1。"""
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS requests ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  ts TEXT NOT NULL, route TEXT NOT NULL, model TEXT, upstream TEXT,"
        "  status INTEGER NOT NULL, duration_ms INTEGER NOT NULL,"
        "  request_bytes INTEGER NOT NULL, response_bytes INTEGER NOT NULL,"
        "  error TEXT)"
    )
    conn.execute(
        "INSERT INTO requests (ts, route, model, upstream, status, duration_ms,"
        " request_bytes, response_bytes, error)"
        " VALUES ('2026-12-05T10:00:00Z','local','m1','u1',200,120,10,20,NULL)"
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()


class RequestLogMigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "requests.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_fresh_db_has_v2_columns_and_user_version(self):
        rl = RequestLog(self.db)
        rl.record("local", "m", "u", 200, 5, 1, 2,
                  ttft_ms=42, tokens_in=10, tokens_in_cached=4, tokens_out=5)
        row = rl.recent(1)[0]
        self.assertEqual(row["ttft_ms"], 42)
        self.assertEqual(row["tokens_in"], 10)
        self.assertEqual(row["tokens_in_cached"], 4)
        self.assertEqual(row["tokens_out"], 5)
        conn = sqlite3.connect(str(self.db))
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],
                         RequestLog.SCHEMA_VERSION)

    def test_v1_db_migrates_and_keeps_old_rows(self):
        _make_v1_db(self.db)
        rl = RequestLog(self.db)
        # 旧行新列按 NULL 存在（不伪造 0）
        row = rl.recent(1)[0]
        self.assertEqual(row["model"], "m1")
        self.assertIsNone(row["tokens_in"])
        # 迁移后可写新列
        rl.record("local", "m2", "u", 200, 8, 1, 2, tokens_in=7, tokens_out=3)
        rows = rl.recent(2)
        self.assertEqual(rows[0]["tokens_in"], 7)
        self.assertEqual(rows[1]["model"], "m1")

    def test_reinit_is_idempotent(self):
        rl = RequestLog(self.db)
        rl.record("local", "m", "u", 200, 5, 1, 2, tokens_in=1)
        rl2 = RequestLog(self.db)  # 模拟重启：重复初始化
        rl2.record("local", "m", "u", 200, 5, 1, 2, tokens_in=1)
        self.assertEqual(rl2.total(), 2)
        # 重复初始化不重复加列（列数不变）
        conn = sqlite3.connect(str(self.db))
        cols = [r[1] for r in conn.execute("PRAGMA table_info(requests)").fetchall()]
        self.assertEqual(cols.count("tokens_in"), 1)

    def test_record_defaults_keep_old_signature(self):
        rl = RequestLog(self.db)
        rl.record("local", "m", "u", 404, 3, 1, 2, error="no_route")
        row = rl.recent(1)[0]
        self.assertEqual(row["tokens_in"], 0)
        self.assertIsNone(row["ttft_ms"])


if __name__ == "__main__":
    unittest.main()
