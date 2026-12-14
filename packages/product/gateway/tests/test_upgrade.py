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

    def test_restore_restores_committed_wal_frames(self):
        # F01（0.1.31 Q02）：备份成对捕 wal（未 checkpoint 已提交帧），但
        # restore 只回填主库并摘目标 sidecar——备份 wal 的已提交帧被静默
        # 丢弃（对读 1 行、恢复 0 行）。修法（D1）：manifest 增记 wal 成员，
        # restore 主库回填后同代 wal 跟回。注意：本用例在 restore 前不得
        # 打开备份对——打开即自愈（恢复读会 checkpoint 备份自身），红会假绿。
        dbp = self.root / "data" / "requests.db"
        dbp.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(dbp)
        con.execute("PRAGMA journal_mode=wal")
        con.execute("CREATE TABLE requests (ts TEXT)")
        con.execute("INSERT INTO requests VALUES ('2026-12-01T00:00:00Z')")
        con.commit()  # 不 close、不 checkpoint → 行仍在 -wal
        try:
            out = upgrade.backup_data_root(self.root)
        finally:
            con.close()  # close 只 checkpoint 活库，不动备份
        self.assertTrue((out / "data" / "requests.db-wal").is_file())
        # 现场毁损（Q02 矩阵格：临时库覆盖普通库）——有效空库覆盖+摘 sidecar
        empty = sqlite3.connect(dbp)
        empty.execute("DROP TABLE IF EXISTS requests")
        empty.commit()
        empty.close()
        # restore：全程不打开备份对
        upgrade.restore_data_root(self.root, out)
        # 恢复后对读：已提交帧必须随配对回填存续（表与行同在 wal 帧——
        # RED 时整表消失，防御式读为 0 行断言而非 OperationalError）
        rcon = sqlite3.connect(dbp)
        tbl = rcon.execute("SELECT name FROM sqlite_master "
                           "WHERE type='table' AND name='requests'").fetchone()
        rows = (rcon.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
                if tbl else 0)
        rcon.close()
        self.assertEqual(rows, 1)

    def test_restore_refuses_corrupt_candidate_before_switch(self):
        # Q02 矩阵（损坏备份）+D2 verify-then-switch：暂存候选 quick_check
        # 失败 → 拒绝切换、目标零变更、原始备份保留（fail-closed；
        # 备份向字节级镜像哲学不变，恢复向增验证门）
        dbp = self.root / "data" / "requests.db"
        dbp.parent.mkdir(parents=True, exist_ok=True)
        live_bytes = b"corrupt-but-mine-live-content"
        dbp.write_bytes(live_bytes)
        out = upgrade.backup_data_root(self.root)  # 损坏库照常备份
        (out / "data" / "requests.db").write_bytes(b"truncated-not-sqlite")
        with self.assertRaises(ValueError):
            upgrade.restore_data_root(self.root, out)
        self.assertEqual(dbp.read_bytes(), live_bytes)  # 目标零变更
        self.assertTrue((out / "data" / "requests.db").is_file())  # 备份保留

    def test_restore_stage_cleaned_on_verify_failure(self):
        # Q02 中断面：验证失败后无 .restore-stage-* 残留
        dbp = self.root / "data" / "requests.db"
        dbp.parent.mkdir(parents=True, exist_ok=True)
        dbp.write_bytes(b"live")
        out = upgrade.backup_data_root(self.root)
        (out / "data" / "requests.db").write_bytes(b"truncated-not-sqlite")
        with self.assertRaises(ValueError):
            upgrade.restore_data_root(self.root, out)
        self.assertEqual(list(self.root.glob(".restore-stage-*")), [])

    def test_restore_keeps_pre_restore_snapshot_and_prunes_on_next(self):
        # Q02（D3）：切换前快照失败前数据 → data/backups/pre-restore-<ts>/；
        # 下一次成功 restore 清理上一代 prev（保留最新一代）
        dbp = self.root / "data" / "requests.db"
        dbp.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(dbp)
        con.execute("CREATE TABLE t(v TEXT)")
        con.execute("INSERT INTO t VALUES ('gen1')")
        con.commit()
        con.close()
        backup1 = upgrade.backup_data_root(self.root)
        con = sqlite3.connect(dbp)
        con.execute("UPDATE t SET v='gen2'")
        con.commit()
        con.close()
        upgrade.restore_data_root(self.root, backup1)
        rcon = sqlite3.connect(dbp)
        self.assertEqual(rcon.execute("SELECT v FROM t").fetchone()[0], "gen1")
        rcon.close()
        prevs = sorted((self.root / "data" / "backups").glob("pre-restore-*"))
        self.assertEqual(len(prevs), 1)
        snap = sqlite3.connect(prevs[0] / "data" / "requests.db")
        self.assertEqual(snap.execute("SELECT v FROM t").fetchone()[0], "gen2")
        snap.close()
        # 第二轮：新 prev 生成、旧 prev 清理（保留最新）
        backup2 = upgrade.backup_data_root(self.root)
        con = sqlite3.connect(dbp)
        con.execute("UPDATE t SET v='gen3'")
        con.commit()
        con.close()
        upgrade.restore_data_root(self.root, backup2)
        prevs = sorted((self.root / "data" / "backups").glob("pre-restore-*"))
        self.assertEqual(len(prevs), 1)
        snap = sqlite3.connect(prevs[0] / "data" / "requests.db")
        self.assertEqual(snap.execute("SELECT v FROM t").fetchone()[0], "gen3")
        snap.close()

    def test_pre_restore_dir_not_managed_store(self):
        # Mac T5 建议（非阻塞收编）：pre-restore 快照域不是受管存储——
        # restore 不回填其内容入目标树。存续期由 D3 剪枝策略治理
        # （成功 restore 清旧代保新代），非「跨代必然存续」。
        self.assertFalse(any(r.startswith("data/backups")
                             for r in upgrade.MANAGED_STORES))
        dbp = self.root / "data" / "requests.db"
        dbp.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(dbp)
        con.execute("CREATE TABLE t(v TEXT)")
        con.execute("INSERT INTO t VALUES ('v1')")
        con.commit()
        con.close()
        backup = upgrade.backup_data_root(self.root)
        prev = self.root / "data" / "backups" / "pre-restore-earlier"
        (prev / "data").mkdir(parents=True, exist_ok=True)
        (prev / "data" / "requests.db").write_bytes(b"prev-is-not-a-member")
        con = sqlite3.connect(dbp)
        con.execute("UPDATE t SET v='v2'")
        con.commit()
        con.close()
        upgrade.restore_data_root(self.root, backup)
        # 目标树回填的是备份代（v1）——prev 内容永不入受管位
        rcon = sqlite3.connect(dbp)
        self.assertEqual(rcon.execute("SELECT v FROM t").fetchone()[0], "v1")
        rcon.close()

    def test_backup_includes_pools_json(self):
        # A-PS5（块6 T9，pools-storage audit #5）：池域入整代备份——pools.json
        # 已是第一类配置域（版本令牌分量/integrity/CAS 均含池），备份漏池域 =
        # 升级/回退演练对池域不成立「整代可恢复」（回退后 pools.json 停留
        # 新版形态 = 混代）。
        _old_schema_db(self.root)
        (self.root / "config" / "pools.json").write_text(
            json.dumps({"revision": 3, "pools": {}}), encoding="utf-8")
        out = upgrade.backup_data_root(self.root)
        self.assertTrue((out / "config" / "pools.json").is_file())
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["members"]["config/pools.json"])

    def test_restore_roundtrip_pools_json(self):
        # A-PS5：回退恢复路径覆盖——现场损坏后按备份代回填
        _old_schema_db(self.root)
        (self.root / "config" / "pools.json").write_text(
            '{"revision": 3, "pools": {"fabric-a": {}}}', encoding="utf-8")
        backup = upgrade.backup_data_root(self.root)
        (self.root / "config" / "pools.json").write_text("damaged", encoding="utf-8")
        upgrade.restore_data_root(self.root, backup)
        self.assertEqual((self.root / "config" / "pools.json").read_text(),
                         '{"revision": 3, "pools": {"fabric-a": {}}}')

    def test_restore_reconciles_pools_generation(self):
        # A-PS5：混代防——备份代无 pools.json（旧代）而现场后写 → 回退时移除
        #（保留即混代；整代对账语义与台账域同则）
        _old_schema_db(self.root)
        backup = upgrade.backup_data_root(self.root)  # 该代无 pools.json
        (self.root / "config" / "pools.json").write_text(
            json.dumps({"revision": 9, "pools": {"fabric-x": {}}}),
            encoding="utf-8")
        upgrade.restore_data_root(self.root, backup)
        self.assertFalse((self.root / "config" / "pools.json").exists())

    def test_backup_writes_manifest_with_absentees(self):
        # 终审 C1：备份代须显式记录在册/缺席成员（含台账域），restore 据此对账
        _old_schema_db(self.root)
        out = upgrade.backup_data_root(self.root)
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        members = manifest["members"]
        self.assertTrue(members["data/requests.db"])
        self.assertFalse(members["data/packs-state.json"])
        self.assertFalse(members["data/import_observability.json"])
        self.assertFalse(members["data/import_state.json"])

    def test_restore_full_generation_reconciles(self):
        # 终审 C1：回退=整代对账——在册成员回填；缺席成员（含后写的台账）移除；
        # 陈旧 sqlite sidecar 摘除（旧库配新 wal = 腐蚀）
        _old_schema_db(self.root)
        backup = upgrade.backup_data_root(self.root)
        # 现场漂移：新 wal、新台账、新 packs-state
        (self.root / "data" / "requests.db").write_bytes(b"newer-db")
        (self.root / "data" / "requests.db-wal").write_bytes(b"stale-wal")
        (self.root / "data" / "import_observability.json").write_text("{}")
        (self.root / "data" / "packs-state.json").write_text("{}")
        upgrade.restore_data_root(self.root, backup)
        self.assertEqual((self.root / "data" / "requests.db").read_bytes(),
                         backup.joinpath("data", "requests.db").read_bytes())
        self.assertFalse((self.root / "data" / "requests.db-wal").exists())
        self.assertFalse((self.root / "data" / "import_observability.json").exists())
        self.assertFalse((self.root / "data" / "packs-state.json").exists())
        # 幂等：重复 restore 收敛
        upgrade.restore_data_root(self.root, backup)
        self.assertEqual((self.root / "data" / "requests.db").read_bytes(),
                         backup.joinpath("data", "requests.db").read_bytes())

    def test_probe_readonly_leaves_wal_untouched(self):
        # 终审 I9：schema 探测只读——rw 打开在 close 时会 checkpoint 掉 wal，
        # 先于备份改变源库（备份不再是"上一代形态"）
        dbp = self.root / "data" / "requests.db"
        dbp.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(dbp)
        con.execute("PRAGMA journal_mode=wal")
        con.execute("CREATE TABLE requests (ts TEXT)")
        con.execute("INSERT INTO requests VALUES ('2026-12-01T00:00:00Z')")
        con.commit()
        con.close()
        # 用只读连接留出未 checkpoint 的 wal（ro close 不回收）
        keeper = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
        keeper.execute("SELECT COUNT(*) FROM requests").fetchone()
        self.assertTrue(dbp.with_name("requests.db-wal").exists())
        before = dbp.read_bytes()
        self.assertTrue(upgrade.migration_pending(self.root))
        self.assertEqual(dbp.read_bytes(), before)
        self.assertTrue(dbp.with_name("requests.db-wal").exists())
        keeper.close()

    def test_backup_covers_secrets_generation(self):
        # A2（安全评审 #10 收编）：secrets 域入整代快照；restore 混代对账——
        # 快照后新增的 secrets 文件不属于该代，restore 时移除。
        config.write_secret(self.root, "keys/k-a", "sk-snap-value-a")
        config.write_secret(self.root, "upstreams/u1", "sk-snap-value-b")
        backup = upgrade.backup_data_root(self.root)
        self.assertTrue((backup / "secrets" / "keys" / "k-a").is_file())
        self.assertTrue((backup / "secrets" / "upstreams" / "u1").is_file())
        config.write_secret(self.root, "keys/k-late", "sk-late-value")
        upgrade.restore_data_root(self.root, backup)
        self.assertEqual((self.root / "secrets" / "keys" / "k-a").read_text(),
                         "sk-snap-value-a")
        self.assertFalse((self.root / "secrets" / "keys" / "k-late").exists())

    def test_restore_preserves_secrets_when_manifest_predates_enumeration(self):
        # 终审 I3：0.1.8 代 manifest 无 secrets 成员 =「该代未枚举 secrets 域」，
        # ≠「备份时 secrets 为空」——restore 不得把现场 secrets（如升级后配置的
        # cloud_secrets.env）当混代残留删除（凭据不可再生；孤儿文件无害可清）。
        backup = upgrade.backup_data_root(self.root)
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        self.assertFalse(
            [rel for rel in manifest["members"] if rel.startswith("secrets/")])
        config.write_secret(self.root, "keys/k-a", "sk-live-value")
        (self.root / "secrets" / "cloud_secrets.env").write_text(
            "CF_KEY=sk-cloud\n", encoding="utf-8")
        upgrade.restore_data_root(self.root, backup)
        self.assertEqual((self.root / "secrets" / "keys" / "k-a").read_text(),
                         "sk-live-value")
        self.assertTrue((self.root / "secrets" / "cloud_secrets.env").is_file())

    def test_backup_includes_keys_bak(self):
        # A2：keys.json.bak（0.1.7 回滚材料）与 upstreams.json.bak 同则入册
        (self.root / "config" / "keys.json.bak").write_text("{}", encoding="utf-8")
        backup = upgrade.backup_data_root(self.root)
        self.assertTrue((backup / "config" / "keys.json.bak").is_file())
        upgrade.restore_data_root(self.root, backup)
        self.assertTrue((self.root / "config" / "keys.json.bak").is_file())

    def test_restore_rejects_manifest_path_escape(self):
        # 安全评审 #5：manifest 成员名越界（secrets/../../…）→ fail-closed 拒绝，
        # 目标零变更——路径穿越不得借 restore 落盘。
        config.write_secret(self.root, "keys/k-a", "sk-value-a")
        backup = upgrade.backup_data_root(self.root)
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        manifest["members"]["secrets/../../config/keys.json"] = True
        (backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (backup / "secrets" / "keys" / "k-a").write_text("sk-poison", encoding="utf-8")
        with self.assertRaises(ValueError):
            upgrade.restore_data_root(self.root, backup)
        self.assertEqual((self.root / "secrets" / "keys" / "k-a").read_text(),
                         "sk-value-a")

    def test_restore_validates_members_before_mutation(self):
        # 安全评审 #5：在册成员缺文件 → 先整体校验后落笔——不得出现
        # 「前半已回填、后半中断」的部分恢复（校验失败时目标零变更）。
        (self.root / "config" / "upstreams.json").write_text('{"v":"pre"}',
                                                             encoding="utf-8")
        (self.root / "config" / "keys.json").write_text("{}", encoding="utf-8")
        backup = upgrade.backup_data_root(self.root)
        (self.root / "config" / "upstreams.json").write_text('{"v":"post"}',
                                                             encoding="utf-8")
        (backup / "config" / "keys.json").unlink()  # 在册却缺文件
        with self.assertRaises(FileNotFoundError):
            upgrade.restore_data_root(self.root, backup)
        # 零变更：排在缺件成员之前的 upstreams.json 不得已被回填
        self.assertEqual((self.root / "config" / "upstreams.json").read_text(),
                         '{"v":"post"}')
        self.assertEqual((self.root / "config" / "keys.json").read_text(), "{}")

    def test_restore_rejects_manifest_secrets_undercount(self):
        # 安全评审 #6：新格式 manifest 的 secrets 清单缺失 ≠ 空清单——
        # 备份 secrets/ 有文件而清单零 secrets 成员 → 清单疑似损坏，fail-closed。
        config.write_secret(self.root, "keys/k-a", "sk-value-a")
        backup = upgrade.backup_data_root(self.root)
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        manifest["members"] = {k: v for k, v in manifest["members"].items()
                               if not k.startswith("secrets/")}
        (backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ValueError):
            upgrade.restore_data_root(self.root, backup)
        self.assertEqual((self.root / "secrets" / "keys" / "k-a").read_text(),
                         "sk-value-a")

    def test_probe_opens_readonly_uri(self):
        # 终审 I9（契约钉）：探测必须以 mode=ro 打开——独占场景下 rw close
        # 会 checkpoint/回收 wal，先于备份改变源库
        dbp = _old_schema_db(self.root)
        calls = []
        real_connect = sqlite3.connect

        def spying_connect(target, *a, **kw):
            calls.append((target, kw))
            return real_connect(target, *a, **kw)

        with unittest.mock.patch.object(upgrade.sqlite3, "connect",
                                        side_effect=spying_connect):
            upgrade.migration_pending(self.root)
        probe_calls = [c for c in calls if "requests.db" in str(c[0])]
        self.assertTrue(probe_calls)
        self.assertTrue(all(c[1].get("uri") and "mode=ro" in str(c[0])
                            for c in probe_calls),
                        f"探测应为只读 URI 打开: {probe_calls}")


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
