# 引擎配置域（③-2 Task 1）：CAS 写入、形态校验、模型冲突（engine↔upstream 双向
# fail-closed）、端口冲突、损坏拒启动。语义出处：计划 R1/R8。
import json
import urllib.error
import urllib.request
import unittest

from tests._harness import GatewayFixture, seed_upstreams
from atlasfabric_gateway import config


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def eng(models=("demo-model",), port=8010, **over):
    spec = {"type": "vllm", "models": list(models), "port": port,
            "gpu_role": "exclusive", "launch": {"argv": ["/bin/true"]}}
    spec.update(over)
    return spec


class EnginesConfigTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_get_empty_and_put_valid(self):
        self.assertEqual(call(f"{self.gw.base_url}/admin/engines"),
                         (200, {"revision": 0, "engines": {}}))
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": eng()}})
        self.assertEqual((code, out["revision"]), (200, 1))
        code, view = call(f"{self.gw.base_url}/admin/engines")
        self.assertEqual(view["engines"]["e1"]["port"], 8010)

    def test_put_revision_conflict_409(self):
        body = {"expected_revision": 0, "engines": {"e1": eng()}}
        call(f"{self.gw.base_url}/admin/engines", "PUT", body)
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT", body)
        self.assertEqual((code, out["error"], out["current_revision"]),
                         (409, "revision_conflict", 1))

    def test_invalid_specs_400(self):
        cases = [
            ("缺 launch", eng(launch=None)),
            ("argv 空", eng(launch={"argv": []})),
            ("argv 非字符串", eng(launch={"argv": [1]})),
            ("env 非字符串值", eng(launch={"argv": ["/bin/true"], "env": {"K": 1}})),
            ("models 空", eng(models=[])),
            ("gpu_role 非法", eng(gpu_role="owner")),
            ("端口越界", eng(port=80)),
            ("端口布尔", eng(port=True)),
            ("type 空", eng(type="")),
            ("sleep 非布尔", eng(sleep={"enabled": "yes"})),
            ("ready_timeout 非数字", eng(ready_timeout="soon")),  # M3：类型化，防账本写入后 ValueError
            ("health_url 非字符串", eng(health_url=5)),  # A-ENG5：类型化
            ("health_url 非相对路径", eng(health_url="http://127.0.0.1:9/health")),
            ("health_url 协议相对", eng(health_url="//host/path")),
            ("health_url 空串", eng(health_url="")),
            ("health_url 原始空格", eng(health_url="/he alth")),  # 安全评审 M1
            ("health_url 控制字符", eng(health_url="/he\talth")),  # 安全评审 M1
            ("health_url 非 ASCII 未编码", eng(health_url="/héalth")),  # 安全评审 M1
            ("引擎 id 保留字 idle", None),  # 单独断言（id 层校验，见下）
        ]
        for name, spec in cases[:-1]:
            code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                             {"expected_revision": 0, "engines": {"e1": spec}})
            self.assertEqual(code, 400, name)
            self.assertEqual(out["error"], "invalid_config", name)
            self.assertTrue(out["issues"], name)
        # M4：idle 是 switch 逃生保留字，不得作为引擎 id
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"idle": eng()}})
        self.assertEqual((code, out["error"]), (400, "invalid_config"))

    def test_health_url_valid_accepted(self):
        # A-ENG5（excluded A-2）：可选 health_url（相对路径）入 spec——
        # 健康端点非 /health、/v1/models 的引擎（IF 每引擎端点不同）
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": eng(health_url="/custom/health")}})
        self.assertEqual(code, 200, out)
        _, view = call(f"{self.gw.base_url}/admin/engines")
        self.assertEqual(view["engines"]["e1"]["health_url"], "/custom/health")

    def test_engine_engine_model_conflict_400(self):
        # M1：引擎间模型重复 fail-closed（不得静默先到者优先）
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": eng(models=("dup-model",)),
                                      "e2": eng(models=("dup-model",))}})
        self.assertEqual((code, out["error"]), (400, "invalid_config"))
        self.assertIn("model_conflict", " ".join(out["issues"]))

    def test_engine_model_conflicts_upstream(self):
        seed_upstreams(self.gw.root,
                       {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                               "models": ["demo-model"]}})
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": eng(models=("demo-model",))}})
        self.assertEqual(code, 400)
        self.assertIn("model_conflict", " ".join(out["issues"]))

    def test_upstream_model_conflicts_engine(self):
        call(f"{self.gw.base_url}/admin/engines", "PUT",
             {"expected_revision": 0, "engines": {"e1": eng(models=("demo-model",))}})
        # A1 分层：冲突检查在 PUT /admin/profiles 上（profile 不得与引擎争模型）
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT",
                         {"expected_revision": 0,
                          "profiles": {"u1": {"kind": "cloud", "models": ["demo-model"],
                                              "credential_ref": None,
                                              "ingress": {"openai": True, "anthropic": True},
                                              "enabled": True, "source": "user",
                                              "note": ""}}})
        self.assertEqual(code, 400)
        self.assertIn("model_conflict", " ".join(out["issues"]))

    def test_port_conflict_between_engines(self):
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"a": eng(port=8010), "b": eng(port=8010)}})
        self.assertEqual(code, 400)
        self.assertIn("port_conflict", " ".join(out["issues"]))

    def test_corrupted_engines_json_rejects_startup(self):
        self.gw.stop()
        path = config.engines_path(self.gw.root)
        path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            config.load_root(self.gw.root)


if __name__ == "__main__":
    unittest.main()
