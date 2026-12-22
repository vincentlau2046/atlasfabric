"""T-09 · U3 客户端复核 D3——网关授权面（POST /admin/upgrade/verify[+/outcome，
GET /admin/upgrade/verify/<id>）。单次授权账本落任务目录（与 CLI 同源
verify-<jobId>.json）；合成验证不占授权位；结果未知禁止自动补发。"""

import json
import urllib.error
import urllib.request
import unittest

from tests._harness import GatewayFixture


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, {}


JOB = "1234567890abcdef"


class UpgradeVerifyHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        jobs = self.gw.root / "upgrade-jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / f"job-{JOB}.json").write_text(json.dumps({
            "jobId": JOB, "state": "succeeded", "steps": [], "createdAt": 1,
            "source": {"version": "0.1.52"}, "target": {"version": "0.1.53"},
        }), encoding="utf-8")

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_grant_real_is_single_use_with_unknown_outcome_state(self):
        code, body = call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
                          body={"job_id": JOB, "mode": "real"})
        self.assertEqual(code, 200, body)
        self.assertTrue(body["grant"].startswith("real-"))
        # 消费位已落盘（outcome 空=结果未知态）
        rec = json.loads((self.gw.root / "upgrade-jobs" / f"verify-{JOB}.json").read_text())
        self.assertIsNone(rec["outcome"])
        # 二次授权 409 + 待复核指引
        code2, body2 = call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
                            body={"job_id": JOB, "mode": "real"})
        self.assertEqual(code2, 409)
        self.assertEqual(body2.get("error"), "verify_already_consumed")
        self.assertIn("待复核", body2.get("detail", ""))

    def test_grant_synthetic_repeatable_no_ledger(self):
        for _ in range(2):
            code, body = call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
                              body={"job_id": JOB, "mode": "synthetic"})
            self.assertEqual(code, 200)
            self.assertTrue(body["grant"].startswith("syn-"))
        self.assertFalse((self.gw.root / "upgrade-jobs" / f"verify-{JOB}.json").exists())

    def test_grant_shape_and_unknown_job(self):
        code, _ = call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
                       body={"job_id": JOB, "mode": "bogus"})
        self.assertEqual(code, 400)
        code, body = call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
                          body={"job_id": "f" * 16, "mode": "real"})
        self.assertEqual(code, 404)
        self.assertEqual(body.get("error"), "job_not_found")

    def test_outcome_flow_idempotent_no_overwrite(self):
        call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
             body={"job_id": JOB, "mode": "real"})
        code, body = call(f"{self.gw.base_url}/admin/upgrade/verify/outcome", method="POST",
                          body={"job_id": JOB, "outcome": "timeout", "detail": "30s 无响应"})
        self.assertEqual(code, 200)
        self.assertEqual(body["outcome"], "timeout")
        # 迟到的 ok 不覆盖待复核判定
        code2, body2 = call(f"{self.gw.base_url}/admin/upgrade/verify/outcome", method="POST",
                            body={"job_id": JOB, "outcome": "ok", "detail": "late"})
        self.assertEqual(code2, 200)
        self.assertEqual(body2["outcome"], "timeout")
        # 状态读面
        code3, body3 = call(f"{self.gw.base_url}/admin/upgrade/verify/{JOB}")
        self.assertEqual(code3, 200)
        self.assertEqual(body3["outcome"], "timeout")
        self.assertEqual(body3["mode"], "real")
        code4, _ = call(f"{self.gw.base_url}/admin/upgrade/verify/{'e' * 16}")
        self.assertEqual(code4, 404)

    def test_outcome_without_grant_409(self):
        code, body = call(f"{self.gw.base_url}/admin/upgrade/verify/outcome", method="POST",
                          body={"job_id": JOB, "outcome": "ok", "detail": ""})
        self.assertEqual(code, 409)
        self.assertEqual(body.get("error"), "verify_grant_missing")

    def test_endpoints_registered_no_store(self):
        # 回环守卫同族：非本机绑定被拒（_guard_local 由统一分派保证，此处验 404 形）
        code, _ = call(f"{self.gw.base_url}/admin/upgrade/verify/{'ab'}")
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main()
