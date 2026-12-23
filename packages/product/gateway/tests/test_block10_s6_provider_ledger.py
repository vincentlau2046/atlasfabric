# 块10 O4 S6：requests.db v6 迁移（provider 归属列）+ R-O4-7 备份面排除
# secrets/oauth + /api/metrics/providers 聚合 + 预算警戒线标注。
# 全部 fixture 用合成 provider 名/合成 token。
import json
import sqlite3
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import cloud as cloud_mod, config, oauth, quota
from atlasfabric_gateway import requestlog as rl
from atlasfabric_gateway import upgrade
from atlasfabric_gateway.requestlog import RequestLog
from tests._harness import GatewayFixture
from tests.test_bridge_http import call

V5_SCHEMA = """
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
  tokens_out INTEGER,
  key_name TEXT,
  pool_summary TEXT
)
"""


def _seed_v5_db(db_path: Path, rows: int = 1) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    con = sqlite3.connect(str(db_path))
    con.execute(V5_SCHEMA)
    for i in range(rows):
        con.execute(
            "INSERT INTO requests (ts, route, model, upstream, status,"
            " duration_ms, request_bytes, response_bytes, error)"
            " VALUES ('2026-12-11T10:00:00+00:00', '/v1/chat/completions',"
            " 'synthetic-model', 'cloud:synthetic-provider', 200, 10, 8, 8,"
            " NULL)")
    con.execute("PRAGMA user_version = 5")
    con.commit()
    con.close()


class MigrationV6Test(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "data" / "requests.db"

    def tearDown(self):
        self._tmp.cleanup()

    def test_fresh_db_creates_v7_with_provider_and_direction_columns(self):
        # 0.1.41 T3/Q38-7：v7 = provider(v6)+direction(v7) 双迁移列
        # 0.1.57 C1：v8 = request_attempts 计量明细表（requests 列零变更）
        log = RequestLog(self.db)
        version = int(sqlite3.connect(str(self.db)).execute(
            "PRAGMA user_version").fetchone()[0])
        self.assertEqual(RequestLog.SCHEMA_VERSION, 8)
        self.assertEqual(version, 8)
        cols = {r[1] for r in sqlite3.connect(str(self.db)).execute(
            "PRAGMA table_info(requests)").fetchall()}
        self.assertIn("provider", cols)
        self.assertIn("direction", cols)

    def test_v5_db_migrates_to_v6_rows_intact(self):
        _seed_v5_db(self.db, rows=2)
        log = RequestLog(self.db)
        version = int(sqlite3.connect(str(self.db)).execute(
            "PRAGMA user_version").fetchone()[0])
        self.assertEqual(version, 8)   # 0.1.57 C1：v8 顺延迁移（v7 双列钉保留于上例）
        self.assertEqual(log.total(), 2)
        rows = log.recent(limit=5)
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[0]["provider"])  # 存量行 NULL
        self.assertIsNone(rows[0]["direction"])  # v7：存量行 direction NULL
        # v6/v7 写面可用
        log.record("/v1/chat/completions", "synthetic-model", "cloud:prov", 200,
                   10, 8, 8, provider="synthetic-provider")
        self.assertEqual(log.recent(limit=1)[0]["provider"],
                         "synthetic-provider")
        log.record("/v1/responses", "m", "cloud:prov", 200, 10, 8, 8,
                   direction="responses_native")
        self.assertEqual(log.recent(limit=1)[0]["direction"],
                         "responses_native")

    def test_record_provider_persists_and_read_faces_expose(self):
        log = RequestLog(self.db)
        log.record("/v1/chat/completions", "m", "cloud:prov-a", 200, 10, 8, 8,
                   tokens_in=7, tokens_out=3, provider="prov-a")
        log.record("/v1/chat/completions", "m", "eng", 200, 10, 8, 8)  # 无归属
        # recent 按 rowid DESC：[0] = 最新（无归属），[1] = 首条（prov-a）
        self.assertIsNone(log.recent(limit=2)[0]["provider"])
        self.assertEqual(log.recent(limit=2)[1]["provider"], "prov-a")

    def test_window_provider_stats_groups_counts_and_429(self):
        log = RequestLog(self.db)
        for status, provider in ((200, "prov-a"), (200, "prov-a"),
                                 (429, "prov-a"), (200, "prov-b")):
            log.record("/v1/chat/completions", "m", f"cloud:{provider}", status,
                       10, 8, 8, tokens_in=5, tokens_out=2, provider=provider)
        stats = log.window_provider_stats(None)
        by = {s["provider"]: s for s in stats}
        self.assertEqual(by["prov-a"]["requests"], 3)
        self.assertEqual(by["prov-a"]["rate_limited"], 1)
        self.assertEqual(by["prov-a"]["tokens_in"], 15)
        self.assertEqual(by["prov-a"]["tokens_out"], 6)
        self.assertEqual(by["prov-b"]["requests"], 1)
        self.assertEqual(by["prov-b"]["rate_limited"], 0)

    def test_window_provider_stats_window_filter_and_unknown_group(self):
        log = RequestLog(self.db)
        old = (time.strftime("%Y-%m-%dT%H:%M:%S",
                             time.gmtime(time.time() - 3600)) + "+00:00")
        recent = (time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
                  + "+00:00")
        con = sqlite3.connect(str(self.db))
        con.execute("INSERT INTO requests (ts, route, upstream, status,"
                    " duration_ms, request_bytes, response_bytes, provider)"
                    " VALUES (?, '/v1', 'cloud:prov-a', 200, 1, 1, 1,"
                    " 'prov-a')", (old,))
        con.execute("INSERT INTO requests (ts, route, upstream, status,"
                    " duration_ms, request_bytes, response_bytes, provider)"
                    " VALUES (?, '/v1', 'cloud:prov-a', 200, 1, 1, 1,"
                    " 'prov-a')", (recent,))
        # 存量行（provider NULL）→ (unknown) 组
        con.execute("INSERT INTO requests (ts, route, upstream, status,"
                    " duration_ms, request_bytes, response_bytes)"
                    " VALUES (?, '/v1', 'eng', 200, 1, 1, 1)", (recent,))
        con.commit()
        con.close()
        from_ts = (time.strftime("%Y-%m-%dT%H:%M:%S",
                                 time.gmtime(time.time() - 60)) + "+00:00")
        stats = log.window_provider_stats(from_ts)
        by = {s["provider"]: s for s in stats}
        self.assertEqual(by["prov-a"]["requests"], 1)  # 旧行在窗口外
        self.assertEqual(by["(unknown)"]["requests"], 1)
        self.assertIsNone(log.recent(limit=1)[0]["provider"])

    def test_migration_midway_failure_rollback_and_backup_in_place(self):
        # R-O4-4：迁移中途失败 fail-closed——备份在案 + 库不被半写
        #（v5 user_version 不动、存量行完整；ALTER 未提交随连接收尾回滚）
        _seed_v5_db(self.db, rows=1)
        backup = upgrade.ensure_backup(self.root)
        self.assertIsNotNone(backup)
        self.assertTrue((backup / "data" / "requests.db").is_file())
        # 中途失败注入：provider 列迁移成功后重复同列 → 第二条 ALTER
        # duplicate column 报错（SQLite 对 "TEXT BOGUS" 这类怪类型名宽容，
        # 重复列是确定性的中途失败形态）
        bogus = list(rl._MIGRATION_COLUMNS) + [(6, "provider", "TEXT")]  # 重复 provider 列=确定性中途失败
        with mock.patch.object(rl, "_MIGRATION_COLUMNS", bogus):
            with self.assertRaises(sqlite3.Error):
                RequestLog(self.db)  # 重复 ALTER provider → 中途失败
        import gc
        gc.collect()  # 弃置连接收尾回滚未提交事务
        con = sqlite3.connect(str(self.db))
        version = int(con.execute("PRAGMA user_version").fetchone()[0])
        rows = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
        cols = {r[1] for r in con.execute(
            "PRAGMA table_info(requests)").fetchall()}
        con.close()
        self.assertEqual(version, 5)   # 库不被半写（user_version 未推进）
        self.assertEqual(rows, 1)      # 存量行完整
        self.assertNotIn("provider", cols)  # 半途 ALTER 已回滚
        # 修复后重开：迁移成功、行保留
        log = RequestLog(self.db)
        self.assertEqual(log.total(), 1)
        self.assertEqual(int(sqlite3.connect(str(self.db)).execute(
            "PRAGMA user_version").fetchone()[0]),
            RequestLog.SCHEMA_VERSION)


class BackupExcludesOAuthTest(unittest.TestCase):
    """R-O4-7（F-O4-4 两案权衡择「不入」）：backup_data_root 动态扫描排除
    secrets/oauth/ 子树——回退丢号可重授权、代价低、不扩大静态密面（备份
    文件不携带活 refresh_token）；代价 = restore 后需重新 device 授权。
    （本测试由 S1 的「sweeps oauth accounts」断言按裁决调整而来。）"""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        config.load_root(self.root)
        cloud_mod.secrets_set(self.root, "ATLASFABRIC_X_KEY", "synthetic-x")

    def tearDown(self):
        self._tmp.cleanup()

    def test_backup_excludes_oauth_and_restore_removes_oauth_dir(self):
        oauth.save_account(self.root, "acct-keep", provider="codex",
                           access_token="synthetic-access",
                           refresh_token="synthetic-refresh",
                           expires_at=int(time.time()) + 3600)
        backup = upgrade.backup_data_root(self.root)
        # 断言排除：oauth 账号不入备份、manifest 无 oauth 成员
        self.assertFalse(
            (backup / "secrets" / "oauth" / "acct-keep.json").is_file())
        manifest = json.loads((backup / "manifest.json").read_text())
        self.assertEqual([rel for rel in manifest["members"]
                          if rel.startswith("secrets/oauth/")], [])
        self.assertTrue(
            (backup / "secrets" / "cloud_secrets.env").is_file())  # 他域照常
        # 备份后新增账号 = 混代残留：restore 收敛到备份代
        oauth.save_account(self.root, "acct-post-backup", provider="codex",
                           access_token="synthetic-access-2",
                           refresh_token="synthetic-refresh-2",
                           expires_at=int(time.time()) + 3600)
        upgrade.restore_data_root(self.root, backup)
        self.assertIsNone(oauth.load_account(self.root, "acct-keep"))
        self.assertIsNone(oauth.load_account(self.root, "acct-post-backup"))
        # restore 后 oauth 目录不出现（整目录收敛；重授权恢复）
        self.assertFalse((self.root / "secrets" / "oauth").exists())
        # 其余 secrets 域照常回填
        self.assertTrue(
            (self.root / "secrets" / "cloud_secrets.env").is_file())

    def test_restore_recreates_secret_dirs_0700_per_level(self):
        # S6b-4（S1 遗留候选）：restore 重建目录树补逐级显式 0700——
        # Path.mkdir(parents=True) 的 mode 只落末级、中间级被 umask 侵蚀
        #（S1 存储域同款修法）。旧代备份（manifest 在册 oauth 成员）+
        # 清理后的 root → restore 重建 secrets/ 与 secrets/oauth/ 均 0700。
        import shutil as _shutil
        import stat as _stat
        import tempfile as _tempfile
        with _tempfile.TemporaryDirectory() as bare:
            backup = Path(bare) / "legacy-bak"
            (backup / "secrets" / "oauth").mkdir(parents=True)
            (backup / "secrets" / "cloud_secrets.env").write_text(
                "ATLASFABRIC_X_KEY=synthetic-x\n", encoding="utf-8")
            (backup / "secrets" / "oauth" / "acct-1.json").write_text(
                "{}", encoding="utf-8")
            (backup / "manifest.json").write_text(json.dumps(
                {"members": {"secrets/cloud_secrets.env": True,
                             "secrets/oauth/acct-1.json": True}}),
                encoding="utf-8")
            root = Path(_tempfile.mkdtemp()) / "afroot"
            try:
                config.load_root(root)
                _shutil.rmtree(root / "secrets")  # 清理目录树（restore 重建）
                upgrade.restore_data_root(root, backup)
                self.assertEqual(
                    _stat.S_IMODE((root / "secrets").stat().st_mode), 0o700)
                self.assertEqual(
                    _stat.S_IMODE(
                        (root / "secrets" / "oauth").stat().st_mode), 0o700)
                self.assertTrue(
                    (root / "secrets" / "cloud_secrets.env").is_file())
                self.assertTrue(
                    (root / "secrets" / "oauth" / "acct-1.json").is_file())
            finally:
                _shutil.rmtree(root, ignore_errors=True)


class _UsageStubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._json(200, {"data": [{"id": "synthetic-model"}]})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self._json(200, {"id": "chatcmpl-s6", "choices": [{"message": {
            "role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1}})


class MetricsProvidersHttpTest(unittest.TestCase):
    """/api/metrics/providers?window=24h|7d|30d（provider 记账列 → 聚合 +
    budget_warning 越线标注，不熔断）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": "gw-test-key"}]})
        self.assertEqual(code, 200)
        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _UsageStubHandler)
        self._srv.daemon_threads = True
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{self._srv.server_address[1]}"
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"synthetic-provider": {
                "enabled": True, "openai_base": base + "/v1",
                "enabled_models": ["synthetic-model"],
                "model_specs": {}, "aliases": {},
                "budget_warning": 5}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self._srv.shutdown()
        self._srv.server_close()
        self.gw.stop()
        self.gw.cleanup()

    def _infer(self):
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "synthetic-model",
                             "messages": []}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer gw-test-key"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status

    def _wait_recorded(self, minimum=1, timeout=3.0):
        """记账行在响应完成后落库（泵送后 _record）——断言前轮询等齐。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            code, out = call(f"{self.gw.base_url}/api/requests?limit=50")
            if len(out.get("requests") or []) >= minimum:
                return
            time.sleep(0.05)
        self.fail(f"请求账 {timeout}s 内未落 {minimum} 行")

    def test_metrics_providers_window_and_budget_warning(self):
        self.assertEqual(self._infer(), 200)
        self.assertEqual(self._infer(), 200)
        self._wait_recorded(minimum=2)
        code, out = call(f"{self.gw.base_url}/api/metrics/providers"
                         "?window=24h")
        self.assertEqual(code, 200)
        rows = {r["provider"]: r for r in out["providers"]}
        row = rows.get("synthetic-provider")
        self.assertIsNotNone(row)
        self.assertEqual(row["requests"], 2)
        self.assertEqual(row["tokens_in"], 6)
        self.assertEqual(row["tokens_in_cached"], 0)
        self.assertEqual(row["tokens_out"], 2)
        self.assertEqual(row["rate_limited"], 0)
        # 预算警戒线：窗口 token 8 > budget_warning 5 → 仅标注（不熔断，
        # 请求照常 200）；越线对象含阈值与观测值
        self.assertEqual(row["budget_warning"], {"threshold": 5, "observed": 8})
        # 7d/30d 同形
        code, out7 = call(f"{self.gw.base_url}/api/metrics/providers?window=7d")
        self.assertEqual(code, 200)
        self.assertEqual(out7["window"], "7d")
        code, out30 = call(
            f"{self.gw.base_url}/api/metrics/providers?window=30d")
        self.assertEqual(out30["window"], "30d")
        # 非法窗口回退 24h（resolve_window 同则）
        code, outbad = call(f"{self.gw.base_url}/api/metrics/providers"
                            "?window=nonsense")
        self.assertEqual(outbad["window"], "24h")

    def test_budget_below_threshold_not_annotated(self):
        body = cloud_mod.read_cloud(self.gw.root)
        provs = dict(body["providers"])
        provs["synthetic-provider"]["budget_warning"] = 1000
        cloud_mod.write_cloud(self.gw.root,
                              {"providers": provs,
                               "retired_aliases": {}},
                              body["revision"])
        self._infer()
        self._wait_recorded()
        code, out = call(f"{self.gw.base_url}/api/metrics/providers")
        row = next(r for r in out["providers"]
                   if r["provider"] == "synthetic-provider")
        self.assertNotIn("budget_warning", row)


if __name__ == "__main__":
    unittest.main()
