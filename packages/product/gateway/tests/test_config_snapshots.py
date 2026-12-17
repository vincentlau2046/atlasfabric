# Q09 T2（0.1.44 工单 39cc）：脱敏导出/差异/最近有效配置快照与 CAS 恢复。
# 零明文门禁：API Key（sk-af-*）/OAuth token/key_digest 全值零泄露。
import json
import unittest
import urllib.request

from atlasfabric_gateway import config as config_mod
from atlasfabric_gateway.config_snapshots import (list_snapshots,
                                                  restore_snapshot,
                                                  snapshot_last_good)
from tests._harness import GatewayFixture, seed_upstreams
from tests.test_bridge_http import KEY, call


def _write_domains(root):
    config_mod.write_profiles(root, {
        "p1": {"kind": "cloud", "models": ["m1"], "credential_ref": None,
               "ingress": {"openai": True, "anthropic": False},
               "enabled": True, "source": "user", "note": ""}}, 0)
    # binding id 须与 profile id 一致（server.py _validate_bindings）；
    # host_scope 定值 "this-host"（bindings 机器绑定）。
    config_mod.write_bindings(root, {
        "p1": {"openai_base_url": "https://x.example/v1",
               "host_scope": "this-host"}}, 0)
    config_mod.write_keys(root, [
        {"id": "k1", "ref": "keys/k1", "name": "default", "enabled": True}], 0)


class SnapshotRollingTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = __import__("pathlib").Path(self._tmp.name) / "afroot"
        self.root.mkdir(parents=True)
        config_mod.load_root(self.root)   # 布局目录（config/data/...）先建
        _write_domains(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_rolling_keep_five(self):
        names = [snapshot_last_good(self.root) for _ in range(7)]
        self.assertTrue(all(names))
        snaps = list_snapshots(self.root)
        self.assertEqual(len(snaps), 5)   # 滚动保留最近 5
        self.assertEqual(snaps[0]["name"], names[-1])   # 最新在前
        self.assertNotIn(names[0], [s["name"] for s in snaps])   # 最旧被剪

    def test_snapshot_captures_revisions_and_files(self):
        snapshot_last_good(self.root)
        snap = list_snapshots(self.root)[0]
        self.assertEqual(snap["revisions"]["profiles"], 1)
        self.assertIn("profiles.json", snap["files"])
        self.assertIn("keys.json", snap["files"])

    def test_restore_cas_conflict_and_success(self):
        name = snapshot_last_good(self.root)
        # CAS 冲突：current profiles rev=1，expected 0 → 409 语义
        out = restore_snapshot(self.root, name, {"profiles": 0})
        self.assertFalse(out["restored"])
        self.assertIn("profiles", out["conflict"])
        # CAS 一致 → 恢复 + integrity 基线重建（无 unknown 漂移）
        out = restore_snapshot(self.root, name,
                               {"profiles": 1, "bindings": 1, "keys": 1})
        self.assertTrue(out["restored"])
        integ = config_mod.read_integrity(self.root)
        self.assertEqual(integ.get("profiles"), "ok")
        # 恢复后快照钩子语义：restore 也可再快照（调用方职责——此处只钉纯函数面）


    def test_restore_rejects_traversal_names(self):
        # 安全评审钉（0.1.44 auto review HIGH）：恢复名严格语法整匹配先于
        # 路径拼接——snap- 前缀 + ../ 穿越形一律 no_such_snapshot
        snapshot_last_good(self.root)
        for evil in ("snap-../../config", "snap-../../secrets",
                     "../config", "snap-x", "snap-20260101T000000-ZZ",
                     "snap-20260101T000000-deadbeef"):
            out = restore_snapshot(self.root, evil, {})
            self.assertFalse(out["restored"], evil)
            self.assertEqual(out["error"], "no_such_snapshot", evil)


class SnapshotEndpointTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        _write_domains(self.gw.root)
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": "https://s.example/v1", "api_key": "sk-live-secret-0001",
                   "models": ["m1"]}})
        # 一次提交成功 → 快照钩子应已落一份（profiles 单域 PUT 全集——
        # seed_upstreams 的 u1 profile 在场，全量替换不得留悬挂 binding）
        req = urllib.request.Request(f"{self.gw.base_url}/admin/profiles")
        req.add_header("Authorization", f"Bearer {KEY}")
        with urllib.request.urlopen(req, timeout=10) as r:
            cur = json.loads(r.read())
        profiles = dict(cur["profiles"])
        profiles["p1"] = {"kind": "cloud", "models": ["m1"],
                          "credential_ref": None,
                          "ingress": {"openai": True, "anthropic": False},
                          "enabled": True, "source": "user", "note": "x"}
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT", {
            "expected_revision": cur["revision"], "profiles": profiles})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_commit_hook_creates_snapshot_and_list_endpoint(self):
        snaps = list_snapshots(self.gw.root)
        self.assertGreaterEqual(len(snaps), 1)   # 提交成功钩子已落
        code, _h, body = self._get("/admin/config/snapshots")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(body["snapshots"]), 1)

    def _get(self, path):
        req = urllib.request.Request(f"{self.gw.base_url}{path}")
        req.add_header("Authorization", f"Bearer {KEY}")
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), json.loads(r.read())

    def test_export_zero_plaintext_gate(self):
        code, _h, body = self._get("/admin/config/export")
        self.assertEqual(code, 200)
        raw = json.dumps(body)
        # 零明文门禁：上游 API key / sk-af-* 形 / OAuth token 字样零出现
        self.assertNotIn("sk-live-secret-0001", raw)
        self.assertNotIn("sk-af-", raw)
        self.assertNotIn("refresh_token", raw)
        # keys 只出指纹（digest 形）——ref/id 可见、明文不可见
        self.assertTrue(all("digest" in k for k in body.get("keys", [])))

    def test_diff_endpoint_preview(self):
        code, _h, exp = self._get("/admin/config/export")
        self.assertEqual(code, 200)
        other = json.loads(json.dumps(exp))
        other["profiles"]["p2"] = {"kind": "cloud", "models": ["m2"]}
        del other["profiles"]["p1"]
        req = urllib.request.Request(f"{self.gw.base_url}/admin/config/diff",
                                     data=json.dumps({"local": exp, "other": other}).encode(),
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {KEY}")
        with urllib.request.urlopen(req, timeout=10) as r:
            body = json.loads(r.read())
        # diff_export 语义：新增=本机独有（对端缺失）、移除=对端独有
        self.assertIn("profiles: 新增 p1", "\n".join(body["diff"]))
        self.assertIn("profiles: 移除 p2", "\n".join(body["diff"]))


if __name__ == "__main__":
    unittest.main()
