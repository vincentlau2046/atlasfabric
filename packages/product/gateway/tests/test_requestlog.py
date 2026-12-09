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
                   "pool_summary"}  # v5（块4 T5/N7）：池摘要（C1 固定码，无上游原文）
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


if __name__ == "__main__":
    unittest.main()
