# 0.1.8 ③：升级/回滚演练机件（upgrade.py）——整代备份 + 迁移前置钩子 fail-closed。
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from atlasfabric_gateway import config, server as server_mod, upgrade
from atlasfabric_gateway.requestlog import RequestLog


def _old_schema_db(root: Path, *, user_version: int = 0) -> Path:
    """v1 形态老库（无 v2+ 列）+ user_version，供迁移演练。"""
    dbp = root / "data" / "requests.db"
    dbp.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(dbp)
    con.execute("CREATE TABLE requests (ts TEXT, route TEXT, model TEXT,"
                " upstream TEXT, status INTEGER, duration_ms INTEGER,"
                " request_bytes INTEGER, response_bytes INTEGER, error TEXT)")
    con.execute("INSERT INTO requests VALUES ('2026-12-01T00:00:00Z','/v1/chat',"
                "'m-a','u-a',200,10,10,10,NULL)")
    con.execute(f"PRAGMA user_version = {user_version}")
    con.commit()
    con.close()
    return dbp


class UpgradeUnitTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_migration_pending_old_schema(self):
        _old_schema_db(self.root)
        self.assertTrue(upgrade.migration_pending(self.root))

    def test_migration_pending_absent_and_current(self):
        self.assertFalse(upgrade.migration_pending(self.root))  # 无库
        RequestLog(self.root / "data" / "requests.db")          # 现行 schema
        self.assertFalse(upgrade.migration_pending(self.root))

    def test_migration_pending_never_downgrades_future(self):
        # Review 5：未来版本（> SCHEMA_VERSION）永不降级、不做备份迁移动作
        _old_schema_db(self.root, user_version=999)
        self.assertFalse(upgrade.migration_pending(self.root))
        self.assertIsNone(upgrade.ensure_backup(self.root))

    def test_backup_mirrors_existing_stores(self):
        _old_schema_db(self.root)
        (self.root / "config" / "upstreams.json").write_text(
            json.dumps({"revision": 1, "upstreams": {}}), encoding="utf-8")
        out = upgrade.backup_data_root(self.root)
        self.assertTrue(out.is_dir())
        self.assertTrue((out / "data" / "requests.db").is_file())
        self.assertTrue((out / "config" / "upstreams.json").is_file())
        self.assertFalse((out / "config" / "engines.json").exists())  # 缺席不备份
        self.assertEqual((out / "data" / "requests.db").read_bytes(),
                         (self.root / "data" / "requests.db").read_bytes())

    def test_backup_atomic_no_partial_on_failure(self):
        # 复制中途失败（mock copy2）→ 不留 <final> 目录，tmp 已清理
        import unittest.mock
        _old_schema_db(self.root)
        with unittest.mock.patch.object(upgrade.shutil, "copy2",
                                        side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                upgrade.backup_data_root(self.root)
        self.assertEqual(list((self.root / "data" / "backups").iterdir()), [])

    def test_restore_roundtrip(self):
        _old_schema_db(self.root)
        (self.root / "config" / "upstreams.json").write_text("{}", encoding="utf-8")
        backup = upgrade.backup_data_root(self.root)
        # 破坏现场 → 回退 → 与备份一致
        (self.root / "config" / "upstreams.json").write_text("damaged", encoding="utf-8")
        (self.root / "data" / "requests.db").write_bytes(b"trashed")
        upgrade.restore_data_root(self.root, backup)
        self.assertEqual((self.root / "config" / "upstreams.json").read_text(), "{}")
        self.assertEqual((self.root / "data" / "requests.db").read_bytes(),
                         backup.joinpath("data", "requests.db").read_bytes())

    def test_backup_corrupt_db_still_backs_up(self):
        # Review/E：库损坏 → pending True（保守），备份照常完成（copy 字节级）
        dbp = self.root / "data" / "requests.db"
        dbp.parent.mkdir(parents=True, exist_ok=True)
        dbp.write_bytes(b"truncated-not-sqlite")
        self.assertTrue(upgrade.migration_pending(self.root))
        out = upgrade.backup_data_root(self.root)
        self.assertTrue((out / "data" / "requests.db").is_file())

    def test_backup_includes_wal_sidecar(self):
        # 安全复审⑤（与导入 R3 同类）：WAL 模式库未 checkpoint 的已提交行
        # 必须随 db + -wal 成对副本保留，纯 db 字节拷贝会丢已提交数据
        dbp = self.root / "data" / "requests.db"
        dbp.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(dbp)
        con.execute("PRAGMA journal_mode=wal")
        con.execute("CREATE TABLE requests (ts TEXT)")
        con.execute("INSERT INTO requests VALUES ('2026-12-01T00:00:00Z')")
        con.commit()  # 不 close、不 checkpoint → 行仍在 -wal
        try:
            out = upgrade.backup_data_root(self.root)
            self.assertTrue((out / "data" / "requests.db-wal").is_file())
            bcon = sqlite3.connect(out / "data" / "requests.db")
            rows = bcon.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
            bcon.close()
            self.assertEqual(rows, 1)
        finally:
            con.close()


class UpgradeStartupHookTest(unittest.TestCase):
    """测试 F：启动钩子 HTTP 级——旧 schema 起网关 → 备份生成 + 库已迁移 + 原行还在。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)
        _old_schema_db(self.root)
        self.server = server_mod.make_server(self.root, "127.0.0.1", 0,
                                             "test-token", None)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3)
        self._tmp.cleanup()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}",
                                    timeout=10) as r:
            return r.status, json.loads(r.read())

    def test_startup_backs_up_then_migrates(self):
        code, _ = self._get("/healthz")
        self.assertEqual(code, 200)
        backups = list((self.root / "data" / "backups").iterdir())
        self.assertEqual(len(backups), 1)
        old_copy = backups[0] / "data" / "requests.db"
        self.assertTrue(old_copy.is_file())
        con = sqlite3.connect(old_copy)
        cols = {r[1] for r in con.execute("PRAGMA table_info(requests)")}
        self.assertNotIn("ttft_ms", cols)          # 备份保留上一代形态
        self.assertEqual(con.execute("SELECT COUNT(*) FROM requests").fetchone()[0], 1)
        con.close()
        dbp = self.root / "data" / "requests.db"
        con = sqlite3.connect(dbp)
        version = con.execute("PRAGMA user_version").fetchone()[0]
        cols = {r[1] for r in con.execute("PRAGMA table_info(requests)")}
        rows = con.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
        con.close()
        self.assertEqual(version, RequestLog.SCHEMA_VERSION)
        self.assertIn("ttft_ms", cols)
        self.assertEqual(rows, 1)
