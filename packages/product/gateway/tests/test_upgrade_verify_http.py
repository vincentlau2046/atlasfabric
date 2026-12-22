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

    def test_grant_real_requires_succeeded_terminal(self):
        # 生命周期门（安全复审）：非成功态一律不可发起真实验证
        (self.gw.root / "upgrade-jobs" / f"job-{JOB}.json").write_text(json.dumps({
            "jobId": JOB, "state": "prepared", "steps": [], "createdAt": 1,
            "source": {"version": "0.1.52"}, "target": {"version": "0.1.53"},
        }), encoding="utf-8")
        code, body = call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
                          body={"job_id": JOB, "mode": "real"})
        self.assertEqual(code, 409)
        self.assertEqual(body.get("error"), "job_not_verifiable")
        # synthetic 不受生命周期门限制（零外部调用可重复）
        code2, _ = call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
                        body={"job_id": JOB, "mode": "synthetic"})
        self.assertEqual(code2, 200)

    def test_outcome_concurrent_exactly_one_persisted(self):
        # TOCTOU 收口（安全复审）：并发回写恰一份先落，后到者幂等回读同值
        import threading
        call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
             body={"job_id": JOB, "mode": "real"})
        results = []
        def worker(outcome):
            results.append(call(f"{self.gw.base_url}/admin/upgrade/verify/outcome",
                                method="POST",
                                body={"job_id": JOB, "outcome": outcome, "detail": outcome}))
        threads = [threading.Thread(target=worker, args=(o,)) for o in ("ok", "timeout")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        rec = json.loads((self.gw.root / "upgrade-jobs" / f"verify-{JOB}.json").read_text())
        persisted = rec["outcome"]
        self.assertIn(persisted, ("ok", "timeout"))
        for code, body in results:
            self.assertEqual(code, 200)
            self.assertEqual(body["outcome"], persisted, "迟到结果不得改写先到判定")

    def test_outcome_detail_redacted_at_ledger_boundary(self):
        # 脱敏（安全复审）：上游错误回显凭据形态串 → 账本只存 [REDACTED]
        call(f"{self.gw.base_url}/admin/upgrade/verify", method="POST",
             body={"job_id": JOB, "mode": "real"})
        code, body = call(f"{self.gw.base_url}/admin/upgrade/verify/outcome", method="POST",
                          body={"job_id": JOB, "outcome": "failed",
                                "detail": "upstream echo: sk-af-verify-secret-9xBearer abcdef0123456789abcdef0123456789"})
        self.assertEqual(code, 200)
        self.assertNotIn("sk-af-verify-secret", body["detail"])
        self.assertIn("[REDACTED]", body["detail"])
        self.assertNotIn("abcdef0123456789", body["detail"])

    def test_instance_proof_hmac_challenge(self):
        # 对端身份证明（安全复审）：HMAC(nonce, token)——只有持有锁 token 的
        # 实例能给出正确签名；CLI 发送凭据前核验此签名。
        import hashlib
        import hmac
        nonce = "ab" * 16
        code, body = call(f"{self.gw.base_url}/admin/instance/proof?nonce={nonce}")
        self.assertEqual(code, 200)
        expected = hmac.new(b"test-token", nonce.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(body["proof"], expected)
        self.assertEqual(len(body["token_fp"]), 12)
        # 非法 nonce 形 → 400；错误 nonce → 签名不匹配（客户端核验拒绝）
        code2, _ = call(f"{self.gw.base_url}/admin/instance/proof?nonce=zz")
        self.assertEqual(code2, 400)
        code3, body3 = call(f"{self.gw.base_url}/admin/instance/proof?nonce={'cd' * 16}")
        self.assertEqual(code3, 200)
        self.assertNotEqual(body3["proof"], expected)


if __name__ == "__main__":
    unittest.main()
