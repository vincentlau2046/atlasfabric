# 请求日志契约（实施计划 Task 3）：元数据行、无请求体/无密钥、状态计数。
import http.client
import json
import os
import shutil
import tempfile
import unittest
import urllib.request
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway.requestlog import RequestLog

from tests._harness import GatewayFixture, seed_upstreams
from tests._stub import StubUpstream

CHAT = "/v1/chat/completions"
KEY = "sk-e2e-local-0000000000000000"


class RequestLogTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = StubUpstream()
        self.stub.start({CHAT: ("json", (200, {"ok": True}))})
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "sk-upstream", "models": ["demo-model"]},
        })

    def tearDown(self):
        self.gw.stop()
        self.stub.stop()
        self.gw.cleanup()

    def _post(self, model="demo-model", key=KEY):
        conn = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=5)
        conn.request("POST", CHAT, body=json.dumps({"model": model, "messages": []}).encode(),
                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        resp = conn.getresponse()
        resp.read()
        status = resp.status
        conn.close()
        return status

    def test_rows_recorded_without_bodies(self):
        self._post()
        self._post()
        self._post(model="other-model")  # 404 也入账
        self._post(key="sk-wrong")  # 401 也入账
        with urllib.request.urlopen(f"{self.gw.base_url}/api/requests?limit=50", timeout=5) as r:
            out = json.loads(r.read())
        rows = out["requests"]
        self.assertGreaterEqual(len(rows), 4)
        allowed = {"ts", "route", "model", "upstream", "status", "duration_ms", "request_bytes", "response_bytes", "error",
                   "ttft_ms", "tokens_in", "tokens_in_cached", "tokens_out",
                   "key_name",  # v4（P2 D5）：审计列——标识名/ID，绝非 key 明文
                   "pool_summary",  # v5（块4 T5/N7）：池摘要（C1 固定码，无上游原文）
                   "provider",  # v6（块10 O4 S6）：provider 归属列（云端转发记账）
                   "direction",  # v7（0.1.41 T3/Q38-7）：记账 direction 枚举列
                   "id"}  # v8 面（0.1.56 R3）：行 id（关联号）——跳转主键，非身份字段
        for row in rows:
            self.assertTrue(set(row) <= allowed)
            self.assertNotIn("body", row)
            self.assertNotIn("key", row)
        self.assertEqual(rows[0]["route"], CHAT)
        statuses = {row["status"] for row in rows}
        self.assertTrue({200, 404, 401} <= statuses)
        with urllib.request.urlopen(f"{self.gw.base_url}/api/status", timeout=5) as r:
            status_view = json.loads(r.read())
        self.assertGreaterEqual(status_view["requests_total"], 4)


class RequestLogPermsTest(unittest.TestCase):
    """加固（0.1.10 ③）：requests.db 文件本体 0600（sqlite 以 umask 落 0644）、
    自建父目录 0700；与 data/ 同隐私类的纵深防御——既有库二次打开自愈、写入后不回退。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="af-rl-perms-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_db_0600_and_fresh_parent_0700(self):
        old = os.umask(0o022)
        try:
            db = Path(self.tmp) / "data" / "requests.db"
            RequestLog(db)
            self.assertEqual(db.stat().st_mode & 0o777, 0o600, "requests.db 应为 0600")
            self.assertEqual(db.parent.stat().st_mode & 0o777, 0o700, "自建父目录应为 0700")
        finally:
            os.umask(old)

    def test_existing_db_self_heals_and_survives_writes(self):
        old = os.umask(0o022)
        try:
            db = Path(self.tmp) / "requests.db"
            RequestLog(db)
            os.chmod(db, 0o644)  # 模拟存量 0.1.9 库（umask 落 0644）
            rl = RequestLog(db)
            self.assertEqual(db.stat().st_mode & 0o777, 0o600, "二次打开应自愈到 0600")
            rl.record("/v1/chat/completions", None, None, 200, 1, 0, 0)
            self.assertEqual(db.stat().st_mode & 0o777, 0o600, "写入后仍 0600")
            self.assertEqual(rl.total(), 1)
        finally:
            os.umask(old)


class LegacySchemaMigrationTest(unittest.TestCase):
    """T8 e2e 暴露（原 0.1.8 起潜伏）：v0 夹具库（9 列无 id）经启动迁移后
    recent()/window_rows() 的 ORDER BY id 崩——id 列从不被迁移补齐。
    rowid 语义对两种表形一致（id INTEGER PRIMARY KEY 即 rowid 别名；
    无显式 id 时隐式 rowid 仍单调），读路径改 rowid 修复。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="af-reqlog-legacy-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _legacy_db(self):
        import sqlite3
        db = Path(self.tmp) / "requests.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE requests (ts TEXT, route TEXT, model TEXT,"
                    " upstream TEXT, status INTEGER, duration_ms INTEGER,"
                    " request_bytes INTEGER, response_bytes INTEGER, error TEXT)")
        con.execute("INSERT INTO requests VALUES ('2026-12-01T00:00:00Z',"
                    "'/v1/chat','if-model-a','u-a',200,10,10,10,NULL)")
        con.execute("PRAGMA user_version = 0")
        con.commit()
        con.close()
        return db

    def test_recent_on_migrated_legacy_db(self):
        rl = RequestLog(self._legacy_db())
        rl.record("/v1/chat/completions", "fabric-x", "pool:c1", 200, 1, 0, 0,
                  pool_summary={"v": 1, "pool": "fabric-x"})
        rows = rl.recent(limit=10)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["upstream"], "pool:c1")  # 最新在前
        self.assertEqual(rows[1]["model"], "if-model-a")  # 迁移旧行在列
        self.assertIsNone(rows[1]["pool_summary"])

    def test_window_rows_on_migrated_legacy_db(self):
        rl = RequestLog(self._legacy_db())
        rl.record("/v1/chat/completions", None, None, 200, 1, 0, 0)
        rows = rl.window_rows(None)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["model"], None)  # 新行在尾（ASC）

    def test_window_rows_with_from_ts_on_migrated_legacy_db(self):
        """安全评审补充：带时间窗分支同崩（WHERE ts >= ? ORDER BY id）。"""
        rl = RequestLog(self._legacy_db())
        rl.record("/v1/chat/completions", None, None, 200, 1, 0, 0)
        rows = rl.window_rows("2026-12-01T00:00:00Z")
        self.assertEqual(len(rows), 2)
        rows = rl.window_rows("2030-01-01T00:00:00Z")
        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
