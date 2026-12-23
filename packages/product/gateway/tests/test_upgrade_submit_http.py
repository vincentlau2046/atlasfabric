"""T-08 · U3——POST /admin/upgrade/plan 与 /admin/upgrade/jobs HTTP 契约。

计划提交面：材料路径一律服务端从私有缓存派生（HTTP 写口拒绝任意包/URL/
命令/路径）；确认串=计划标识（D1）；申请面同步在册后 handoff 交接 worker，
幂等键复用原任务，计划冲突/失效 409。0.1.52 仅合成验证（real 拒绝）。
"""

import json
import os
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests._harness import GatewayFixture

PKG_ROOT = Path(__file__).resolve().parents[2]
PLAN_ID_LEN = 64


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, {}


def _sha256(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


class UpgradeSubmitHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        # 运行实例归属双源核验（evidence 要求：launcher.json × gateway.lock × 活进程）
        (self.gw.root / "launcher.json").write_text(json.dumps({
            "pid": os.getpid(), "port": self.gw.port, "token": "test-token"}))
        (self.gw.root / "gateway.lock").write_text(json.dumps({
            "pid": os.getpid(), "port": self.gw.port, "token": "test-token"}))
        # 私有缓存：回退包（当前版本）+ 候选包（下一 patch）
        import re
        pkg_version = json.loads((PKG_ROOT / "package.json").read_text())["version"]
        self.installed = pkg_version
        patch = int(re.fullmatch(r"0\.1\.(\d+)", pkg_version).group(1))
        self.target = f"0.1.{patch + 1}"
        cache = self.gw.root / "upgrade-jobs" / "cache"
        cache.mkdir(parents=True)
        (cache / f"atlaswork-atlasfabric-{self.installed}-aaaaaaaaaaaa.tgz").write_bytes(b"src")
        (cache / f"atlaswork-atlasfabric-{self.target}-bbbbbbbbbbbb.tgz").write_bytes(b"dst")

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_post_plan_returns_plan_sheet(self):
        code, body = call(f"{self.gw.base_url}/admin/upgrade/plan", method="POST",
                          body={"target_version": self.target})
        self.assertEqual(code, 200, body)
        self.assertRegex(body["plan_id"], r"^[0-9a-f]{64}$")
        self.assertEqual(body["confirmation"], body["plan_id"])
        self.assertEqual(body["target"]["version"], self.target)
        self.assertEqual(body["source"]["version"], self.installed)
        self.assertNotIn("token", json.dumps(body))
        # 缓存材料已按摘要切片命名就位
        cache = self.gw.root / "upgrade-jobs" / "cache"
        named = list(cache.glob(f"atlaswork-atlasfabric-{self.installed}-{body['source']['sha256'][:12]}.tgz"))
        self.assertEqual(len(named), 1)

    def test_post_plan_cache_miss_409(self):
        cache = self.gw.root / "upgrade-jobs" / "cache"
        for f in cache.glob("*.tgz"):
            f.unlink()
        code, body = call(f"{self.gw.base_url}/admin/upgrade/plan", method="POST",
                          body={"target_version": self.target})
        self.assertEqual(code, 409)
        self.assertEqual(body.get("error"), "cache_miss")

    def test_post_plan_rejects_path_supply(self):
        # HTTP 写口拒绝任意路径：body 只接受 target_version，多给即 400
        code, body = call(f"{self.gw.base_url}/admin/upgrade/plan", method="POST",
                          body={"target_version": self.target, "target_tgz": "/etc/passwd"})
        self.assertEqual(code, 400)

    def test_post_jobs_creates_and_hands_off(self):
        _, plan = call(f"{self.gw.base_url}/admin/upgrade/plan", method="POST",
                       body={"target_version": self.target})
        code, body = call(f"{self.gw.base_url}/admin/upgrade/jobs", method="POST", body={
            "plan_id": plan["plan_id"], "confirmation": plan["confirmation"],
            "idempotency_key": "k1", "verify_mode": "synthetic"})
        self.assertEqual(code, 202, body)
        self.assertRegex(body["job_id"], r"^[0-9a-f]{16}$")
        self.assertEqual(body["state"], "prepared")
        # 任务在册（同源目录）
        self.assertTrue((self.gw.root / "upgrade-jobs" / f"job-{body['job_id']}.json").exists())

    def test_post_jobs_idempotent_reuse_and_conflict(self):
        _, plan = call(f"{self.gw.base_url}/admin/upgrade/plan", method="POST",
                       body={"target_version": self.target})
        payload = {"plan_id": plan["plan_id"], "confirmation": plan["confirmation"],
                   "idempotency_key": "k1", "verify_mode": "synthetic"}
        code1, body1 = call(f"{self.gw.base_url}/admin/upgrade/jobs", method="POST", body=payload)
        self.assertEqual(code1, 202)
        code2, body2 = call(f"{self.gw.base_url}/admin/upgrade/jobs", method="POST", body=payload)
        self.assertEqual(code2, 202)
        self.assertEqual(body1["job_id"], body2["job_id"], "同键幂等复用原任务")
        # 同计划换键 → 409（计划已被其他幂等键占用）
        payload2 = {**payload, "idempotency_key": "k2"}
        code3, body3 = call(f"{self.gw.base_url}/admin/upgrade/jobs", method="POST", body=payload2)
        self.assertEqual(code3, 409)
        self.assertEqual(body3.get("error"), "plan_conflict")

    def test_post_jobs_confirmation_mismatch_409(self):
        _, plan = call(f"{self.gw.base_url}/admin/upgrade/plan", method="POST",
                       body={"target_version": self.target})
        code, body = call(f"{self.gw.base_url}/admin/upgrade/jobs", method="POST", body={
            "plan_id": plan["plan_id"], "confirmation": "f" * 64,
            "idempotency_key": "k3", "verify_mode": "synthetic"})
        self.assertEqual(code, 409)
        self.assertEqual(body.get("error"), "confirmation_mismatch")

    def test_post_jobs_unknown_plan_409(self):
        code, body = call(f"{self.gw.base_url}/admin/upgrade/jobs", method="POST", body={
            "plan_id": "a" * 64, "confirmation": "b" * 64,
            "idempotency_key": "k4", "verify_mode": "synthetic"})
        self.assertEqual(code, 409)
        self.assertEqual(body.get("error"), "plan_unknown")

    def test_post_jobs_rejects_real_verify_mode(self):
        _, plan = call(f"{self.gw.base_url}/admin/upgrade/plan", method="POST",
                       body={"target_version": self.target})
        code, body = call(f"{self.gw.base_url}/admin/upgrade/jobs", method="POST", body={
            "plan_id": plan["plan_id"], "confirmation": plan["confirmation"],
            "idempotency_key": "k5", "verify_mode": "real"})
        self.assertEqual(code, 400)
        self.assertEqual(body.get("error"), "verify_mode_unavailable")

    def test_post_jobs_shape_validation(self):
        for bad in (
            {"plan_id": "短", "confirmation": "b" * 64, "idempotency_key": "k"},
            {"plan_id": "a" * 64, "confirmation": "b" * 64, "idempotency_key": "坏/键"},
        ):
            code, _ = call(f"{self.gw.base_url}/admin/upgrade/jobs", method="POST", body=bad)
            self.assertEqual(code, 400, bad)


if __name__ == "__main__":
    unittest.main()
