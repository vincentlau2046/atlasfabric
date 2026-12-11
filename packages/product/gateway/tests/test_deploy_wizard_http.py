# 部署向导 HTTP 契约（0.1.5 P4 Step 2）：/admin/deploy/{options,search}。
# search 出网路径经 _default_search_transport 注入密闭（单元不出网）。
import json
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from tests._harness import GatewayFixture


def call(url, method="GET"):
    req = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), json.loads(e.read())


def _ms_raw():
    return {"Data": {"Model": {"Models": [{"Path": "org", "Name": "m1",
                                           "Downloads": 3, "Pipelines": []}],
                               "TotalCount": 7}}}


class DeployWizardHttpTest(unittest.TestCase):
    def setUp(self):
        self.f = GatewayFixture()
        self.base = self.f.base_url

    def tearDown(self):
        self.f.stop()
        self.f.cleanup()

    def test_options_shape(self):
        code, _, body = call(f"{self.base}/admin/deploy/options")
        self.assertEqual(code, 200)
        self.assertEqual(body["capabilities"], ["llm", "embedding", "tts", "asr", "ocr"])
        self.assertEqual([e["id"] for e in body["engines"]],
                         ["llama_cpp", "vllm", "sglang", "docker"])
        for e in body["engines"]:
            self.assertIn("available", e)
        self.assertIn(body["platform"]["os"], ("darwin", "linux"))
        self.assertIsInstance(body["platform"]["nvidia"], bool)
        self.assertEqual(body["deployment_modes"],
                         {"llama_cpp": ["packs-catalog"], "vllm": ["packs-catalog"],
                          "sglang": ["packs-catalog"], "docker": ["packs-catalog"]})

    def test_options_available_follows_engines(self):
        # 引擎域声明 vllm 型引擎 → options.engines 的 vllm.available 翻真
        req = urllib.request.Request(
            f"{self.base}/admin/engines", method="PUT",
            data=json.dumps({"expected_revision": 0,
                             "engines": {"my-vllm": {
                                 "type": "vllm", "models": ["m1"], "port": 29311,
                                 "gpu_role": "exclusive",
                                 "launch": {"argv": ["sleep", "0"]}}}}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 200)
        _, _, body = call(f"{self.base}/admin/deploy/options")
        av = {e["id"]: e["available"] for e in body["engines"]}
        self.assertEqual(av, {"llama_cpp": False, "vllm": True, "sglang": False,
                              "docker": False})

    def test_search_success_and_no_store(self):
        from atlasfabric_gateway import deploy_wizard as dw
        with patch.object(dw, "_default_search_transport", lambda u, p: _ms_raw()):
            code, hdrs, body = call(f"{self.base}/admin/deploy/search?q=qwen")
        self.assertEqual(code, 200)
        self.assertEqual(body["total"], 7)
        self.assertEqual(body["models"][0]["id"], "org/m1")
        self.assertIn("no-store", (hdrs.get("Cache-Control") or "").lower())

    def test_search_invalid_request_400(self):
        code, hdrs, body = call(f"{self.base}/admin/deploy/search")
        self.assertEqual(code, 400)
        self.assertEqual(body["code"], "invalid_request")
        self.assertIn("no-store", (hdrs.get("Cache-Control") or "").lower())

    def test_search_traversal_rejected_400(self):
        code, _, body = call(f"{self.base}/admin/deploy/search?q=a..b")
        self.assertEqual(code, 400)
        self.assertEqual(body["code"], "invalid_request")

    def test_search_transport_failure_502(self):
        from atlasfabric_gateway import deploy_wizard as dw

        def boom(u, p):
            raise OSError("net down")

        with patch.object(dw, "_default_search_transport", boom):
            code, _, body = call(f"{self.base}/admin/deploy/search?q=q")
        self.assertEqual(code, 502)
        self.assertEqual(body["code"], "search_failed")


if __name__ == "__main__":
    unittest.main()
