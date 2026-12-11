# 块10 O4 S1：oauth 存储域（secrets/oauth/<account_id>.json 0600 + 掩码读面 +
# 单飞刷新骨架）。语义锚：ledger docs/sdd/2026-12-11-block10-o4-oauth-quota/
# progress.md S1 + R-O4-2（脱敏红线：掩码面/异常面绝不含 token 明文）+
# R-O4-6（进程内单飞 + 距过期 <120s 阈值 + 原子落盘）+ N-O4-3（备份面：
# secrets/ 域 A2 动态入代已覆盖 oauth 子目录，restore 按 secrets/ 前缀对账）。
# 全部 fixture 用合成 token（synthetic-*），无真实凭据/真实 provider 组合。
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path

from atlasfabric_gateway import oauth
from atlasfabric_gateway.config import ConfigError, load_root
from atlasfabric_gateway.upgrade import backup_data_root, restore_data_root

ACCESS = "synthetic-access-token"
REFRESH = "synthetic-refresh-token"
ROTATED = "synthetic-rotated-access-token"
ROTATED_REFRESH = "synthetic-rotated-refresh-token"
PROVIDER = "synthetic-provider"
MASK_KEYS = {"account_id", "provider", "expired", "expires_at", "has_refresh"}


class OAuthStoreDomainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        load_root(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, account_id="acct-1", root=None, **kw):
        oauth.save_account(
            self.root if root is None else root, account_id,
            provider=kw.pop("provider", PROVIDER),
            access_token=kw.pop("access_token", ACCESS),
            refresh_token=kw.pop("refresh_token", REFRESH),
            expires_at=kw.pop("expires_at", int(time.time()) + 3600),
            scope=kw.pop("scope", "synthetic-scope"),
            **kw,
        )

    # ---------- 权限纪律（cloud.py secrets 域 0600/0700 同族） ----------

    def test_permissions_0600_file_0700_dirs_module_self_sufficient(self):
        # 空根（不经 load_root 预置骨架）——存储域自身必须建全 0700 secrets 链
        with tempfile.TemporaryDirectory() as bare:
            root = Path(bare)
            self.save("acct-1", root=root)
            f = oauth.account_path(root, "acct-1")
            self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(f.parent).st_mode), 0o700)
            self.assertEqual(
                stat.S_IMODE(os.stat(root / "secrets").st_mode), 0o700)

    # ---------- 内容与内部读面（完整凭据只走内部函数） ----------

    def test_internal_load_roundtrip_full_record(self):
        self.save("acct-1", labels={"team": "synthetic"})
        rec = oauth.load_account(self.root, "acct-1")
        self.assertEqual(rec["access_token"], ACCESS)
        self.assertEqual(rec["refresh_token"], REFRESH)
        self.assertEqual(rec["provider"], PROVIDER)
        self.assertEqual(rec["labels"], {"team": "synthetic"})
        self.assertIsInstance(rec["expires_at"], int)
        self.assertIsInstance(rec["created_at"], int)

    def test_load_missing_returns_none(self):
        self.assertIsNone(oauth.load_account(self.root, "nope"))

    def test_load_corrupt_account_file_fails_closed(self):
        self.save("acct-1")
        oauth.account_path(self.root, "acct-1").write_text(
            "{not json", encoding="utf-8")
        with self.assertRaises(ConfigError):
            oauth.load_account(self.root, "acct-1")

    # ---------- 掩码读面（R-O4-2：绝不含 token 明文） ----------

    def test_masked_status_exact_fields_never_token_plaintext(self):
        self.save("acct-1")
        s = oauth.account_status(self.root, "acct-1")
        self.assertEqual(set(s), MASK_KEYS)
        self.assertEqual(s["account_id"], "acct-1")
        self.assertEqual(s["provider"], PROVIDER)
        self.assertFalse(s["expired"])
        self.assertEqual(s["expires_at"], oauth.load_account(
            self.root, "acct-1")["expires_at"])
        self.assertTrue(s["has_refresh"])
        dump = json.dumps(s)
        self.assertNotIn(ACCESS, dump)
        self.assertNotIn(REFRESH, dump)
        self.assertNotIn("token", dump.lower())

    def test_masked_status_missing_returns_none(self):
        self.assertIsNone(oauth.account_status(self.root, "nope"))

    def test_masked_list_empty_and_sorted(self):
        self.assertEqual(oauth.list_account_statuses(self.root), [])
        self.save("acct-2")
        self.save("acct-1")
        statuses = oauth.list_account_statuses(self.root)
        self.assertEqual([s["account_id"] for s in statuses],
                         ["acct-1", "acct-2"])
        for s in statuses:
            self.assertEqual(set(s), MASK_KEYS)
            dump = json.dumps(s)
            self.assertNotIn(ACCESS, dump)
            self.assertNotIn(REFRESH, dump)

    def test_masked_has_refresh_false_when_no_refresh_token(self):
        self.save("acct-1", refresh_token="")
        self.assertFalse(
            oauth.account_status(self.root, "acct-1")["has_refresh"])

    def test_status_expired_by_past_expires_at(self):
        self.save("acct-1", expires_at=int(time.time()) - 10)
        self.assertTrue(oauth.account_status(self.root, "acct-1")["expired"])

    def test_status_expired_flag_without_touching_credentials(self):
        self.save("acct-1")
        oauth.mark_expired(self.root, "acct-1")
        self.assertTrue(oauth.account_status(self.root, "acct-1")["expired"])
        rec = oauth.load_account(self.root, "acct-1")
        self.assertEqual(rec["access_token"], ACCESS)  # 标记不抹凭据
        self.assertTrue(rec["expired"])

    def test_masked_status_excludes_labels(self):
        self.save("acct-1", labels={"team": "synthetic"})
        self.assertNotIn("labels",
                         oauth.account_status(self.root, "acct-1"))

    # ---------- account_id 文法（防路径穿越，RED 必含 ../ 拒绝） ----------

    def test_account_id_grammar_rejects_traversal_and_bad_forms(self):
        for bad in ("../evil", "..", "a/b", "", "x" * 65, "acct.1",
                    "a b", 5, None):
            with self.assertRaises(ValueError):
                self.save(bad)
            with self.assertRaises(ValueError):
                oauth.account_path(self.root, bad)

    def test_account_id_grammar_accepts_valid_forms(self):
        for good in ("acct-1", "A_b-C9", "x" * 64):
            self.save(good, expires_at=int(time.time()) + 60)
        self.assertEqual(len(oauth.list_account_statuses(self.root)), 3)

    # ---------- 原子落盘纪律 ----------

    def test_atomic_overwrite_leaves_no_tmp_residue(self):
        self.save("acct-1")
        self.save("acct-1", access_token=ROTATED)
        names = sorted(p.name for p in oauth.oauth_dir(self.root).iterdir())
        self.assertEqual(names, ["acct-1.json"])  # 无 .tmp 残留
        self.assertEqual(
            oauth.load_account(self.root, "acct-1")["access_token"], ROTATED)

    # ---------- 单飞刷新骨架（R-O4-6：双检锁，refresher 注入 hook） ----------

    def test_refresh_not_needed_skips_refresher(self):
        self.save("acct-1", expires_at=int(time.time()) + 3600)
        calls = []

        def refresher(record):
            calls.append(record)
            return {"access_token": ROTATED, "expires_at": int(time.time()) + 60}

        rec = oauth.refresh_if_needed(self.root, "acct-1", refresher=refresher)
        self.assertEqual(calls, [])  # 未到期不调
        self.assertEqual(rec["access_token"], ACCESS)

    def test_refresh_needed_calls_once_and_persists(self):
        now = int(time.time())
        self.save("acct-1", expires_at=now + 30)
        calls = []

        def refresher(record):
            calls.append(dict(record))
            return {"access_token": ROTATED, "refresh_token": ROTATED_REFRESH,
                    "expires_at": now + 3600}

        rec = oauth.refresh_if_needed(self.root, "acct-1", refresher=refresher)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["access_token"], ACCESS)  # 收到现凭据
        self.assertEqual(rec["access_token"], ROTATED)
        stored = oauth.load_account(self.root, "acct-1")
        self.assertEqual(stored["access_token"], ROTATED)
        self.assertEqual(stored["refresh_token"], ROTATED_REFRESH)
        self.assertNotIn(ACCESS, json.dumps(stored))  # 旧 token 不残留
        self.assertIsNone(stored.get("expired"))  # 正常路径无失败标记
        self.assertFalse(
            oauth.account_status(self.root, "acct-1")["expired"])

    def test_refresh_skew_threshold_parameterized(self):
        now = int(time.time())
        self.save("acct-1", expires_at=now + 30)
        calls = []

        def refresher(record):
            calls.append(record)
            return {"access_token": ROTATED, "expires_at": now + 3600}

        oauth.refresh_if_needed(self.root, "acct-1", skew_s=0,
                                refresher=refresher)
        self.assertEqual(len(calls), 0)  # 距过期 30s > skew 0：不刷
        oauth.refresh_if_needed(self.root, "acct-1", skew_s=60,
                                refresher=refresher)
        self.assertEqual(len(calls), 1)  # 距过期 30s < skew 60：刷

    def test_refresh_concurrent_two_threads_single_call(self):
        now = int(time.time())
        self.save("acct-1", expires_at=now + 30)
        calls = []

        def refresher(record):
            calls.append(record)
            time.sleep(0.2)  # 放大竞态窗
            return {"access_token": ROTATED, "expires_at": now + 3600}

        barrier = threading.Barrier(2)
        results = {}

        def worker():
            barrier.wait()
            results[threading.get_ident()] = oauth.refresh_if_needed(
                self.root, "acct-1", refresher=refresher)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(len(calls), 1)  # 并发刷新永不发生（R-O4-6）
        self.assertEqual(len(results), 2)
        for rec in results.values():
            self.assertEqual(rec["access_token"], ROTATED)  # 双方拿到同代新凭据

    def test_refresh_failure_marks_expired_and_sanitizes_message(self):
        now = int(time.time())
        self.save("acct-1", expires_at=now + 30)

        def bad_refresher(record):
            # 模拟上游错误回显凭据（R-O4-2：异常面必须滤掉）
            raise RuntimeError(f"token endpoint 500: rotated={ROTATED_REFRESH}")

        with self.assertRaises(oauth.OAuthRefreshError) as ctx:
            oauth.refresh_if_needed(self.root, "acct-1", refresher=bad_refresher)
        msg = str(ctx.exception)
        for secret in (ACCESS, REFRESH, ROTATED_REFRESH):
            self.assertNotIn(secret, msg)  # 脱敏红线：str(exc) 无 token 明文
        stored = oauth.load_account(self.root, "acct-1")
        self.assertTrue(stored["expired"])  # 原子落盘同路径
        self.assertEqual(stored["access_token"], ACCESS)  # 原凭据保留
        self.assertTrue(oauth.account_status(self.root, "acct-1")["expired"])

    def test_refresh_after_failure_recovers_and_clears_flag(self):
        now = int(time.time())
        self.save("acct-1", expires_at=now + 30)

        def bad_refresher(record):
            raise RuntimeError("synthetic refresh outage")

        with self.assertRaises(oauth.OAuthRefreshError):
            oauth.refresh_if_needed(self.root, "acct-1", refresher=bad_refresher)
        rec = oauth.refresh_if_needed(
            self.root, "acct-1",
            refresher=lambda r: {"access_token": ROTATED,
                                 "expires_at": now + 3600})
        self.assertEqual(rec["access_token"], ROTATED)
        stored = oauth.load_account(self.root, "acct-1")
        self.assertIsNone(stored.get("expired"))  # 成功刷新清除失败标记
        self.assertFalse(
            oauth.account_status(self.root, "acct-1")["expired"])

    def test_refresh_missing_account_raises(self):
        def refresher(record):
            return {"access_token": ROTATED, "expires_at": int(time.time()) + 60}

        with self.assertRaises(oauth.OAuthError):
            oauth.refresh_if_needed(self.root, "nope", refresher=refresher)

    def test_refresh_without_refresher_when_needed_raises(self):
        # S1 骨架：需刷新而 refresher 未注入 → 显式拒绝（S2 落真实现）
        self.save("acct-1", expires_at=int(time.time()) + 30)
        with self.assertRaises(oauth.OAuthError):
            oauth.refresh_if_needed(self.root, "acct-1")

    # ---------- N-O4-3 备份面（R-O4-7 裁决：secrets/oauth 不入整代备份） ----------
    # （S1 原断言「sweeps oauth accounts」按块10 O4 评审收编 R-O4-7 调整：
    #   两案权衡择「不入」——回退丢号可重授权、代价低、不扩大静态密面；
    #   restore 侧按混代对账收敛，oauth 子目录随之整体不出现。）

    def test_backup_excludes_oauth_accounts_and_restore_converges(self):
        # secrets 域须有在册成员（cloud_secrets.env）才触发 restore 的世代
        # 对账（终审 I3 既有语义：未枚举过 secrets 域的旧代备份不清理现场）
        from atlasfabric_gateway import cloud as cloud_mod
        cloud_mod.secrets_set(self.root, "ATLASFABRIC_SYNTHETIC_KEY",
                              "synthetic-x")
        self.save("acct-keep")
        backup = backup_data_root(self.root)
        # 断言排除：oauth 账号不入备份、manifest 无 oauth 成员
        self.assertFalse(
            (backup / "secrets" / "oauth" / "acct-keep.json").is_file())
        self.assertFalse(
            any(rel.startswith("secrets/oauth/")
                for rel in self._manifest_members(backup)))
        # 备份后新增账号 = 混代残留：restore 收敛到备份代（移除）
        self.save("acct-post-backup")
        restore_data_root(self.root, backup)
        self.assertIsNone(oauth.load_account(self.root, "acct-post-backup"))
        self.assertIsNone(oauth.load_account(self.root, "acct-keep"))
        # restore 后 oauth 目录不出现（回退丢号 → 重新 device 授权恢复）
        self.assertFalse((self.root / "secrets" / "oauth").exists())
        # 其余 secrets 域照常入备份/回填
        self.assertTrue(
            (self.root / "secrets" / "cloud_secrets.env").is_file())

    @staticmethod
    def _manifest_members(backup: Path) -> list[str]:
        import json
        return list(json.loads(
            (backup / "manifest.json").read_text(encoding="utf-8"))
            .get("members", {}))


if __name__ == "__main__":
    unittest.main()
