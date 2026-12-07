# 引擎配置域（③-2 Task 1）：CAS 写入、形态校验、模型冲突（engine↔upstream 双向
# fail-closed）、端口冲突、损坏拒启动。语义出处：计划 R1/R8。
import json
import urllib.error
import urllib.request
import unittest

from tests._harness import GatewayFixture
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
            # 0.1.10：launch 判别式（process argv ｜ docker）——docker 形态
            ("docker 缺 image", eng(launch={"runtime": "docker", "container_port": 8100})),
            ("docker container_port 越界", eng(launch={"runtime": "docker", "image": "af/e:1",
                                                       "container_port": 70000})),
            ("docker container_port 布尔", eng(launch={"runtime": "docker", "image": "af/e:1",
                                                       "container_port": True})),
            ("docker 与 argv 混用", eng(launch={"runtime": "docker", "image": "af/e:1",
                                                "container_port": 8100,
                                                "argv": ["/bin/true"]})),
            ("docker 未知键", eng(launch={"runtime": "docker", "image": "af/e:1",
                                          "container_port": 8100, "gpu": "x"})),
            ("docker runtime 值非法", eng(launch={"runtime": "podman", "image": "af/e:1",
                                                  "container_port": 8100})),
            ("docker volumes 非法条目", eng(launch={"runtime": "docker", "image": "af/e:1",
                                                    "container_port": 8100,
                                                    "volumes": [{"host": "/d"}]})),
            ("docker env 非字符串值", eng(launch={"runtime": "docker", "image": "af/e:1",
                                                  "container_port": 8100, "env": {"K": 1}})),
            # process 形态同样未知键 fail-closed（两形态对称）
            ("process 未知键", eng(launch={"argv": ["/bin/true"], "image": "af/e:1"})),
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

    def test_docker_launch_spec_roundtrip(self):
        # 0.1.10：合法 docker spec PUT 200，GET /admin/engines 读回 launch 字段完整
        launch = {"runtime": "docker", "image": "af/ninfer-engine:1.0",
                  "container_port": 8000, "args": ["--model", "m"],
                  "volumes": [{"host": "/data/models", "container": "/models"}],
                  "env": {"K": "V"}, "docker_args": ["--gpus", "all"]}
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"d1": eng(launch=launch)}})
        self.assertEqual(code, 200)
        code, view = call(f"{self.gw.base_url}/admin/engines")
        self.assertEqual(view["engines"]["d1"]["launch"], launch)

    def test_docker_launch_rejects_unmanaged_options_and_malformed_mounts(self):
        base = {"runtime": "docker", "image": "af/stub:1", "container_port": 8000}
        for fields in (
            {"docker_args": ["--hostname", "stub"]},
            {"docker_args": ["--gpus"]},
            {"volumes": [{"host": "/fixture", "container": "/data", "read_only": "yes"}]},
            {"volumes": [{"host": "/fixture", "container": "/data", "unexpected": True}]},
        ):
            with self.subTest(fields=fields):
                url = f"{self.gw.base_url}/admin/engines"
                _, current = call(url)
                code, out = call(url, "PUT", {"expected_revision": current["revision"],
                                              "engines": {"e1": eng(launch={**base, **fields})}})
                self.assertEqual((code, out.get("error")), (400, "invalid_config"))

    def test_engine_engine_model_conflict_400(self):
        # M1：引擎间模型重复 fail-closed（不得静默先到者优先）
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": eng(models=("dup-model",)),
                                      "e2": eng(models=("dup-model",))}})
        self.assertEqual((code, out["error"]), (400, "invalid_config"))
        self.assertIn("model_conflict", " ".join(out["issues"]))

    def test_engine_model_conflicts_upstream(self):
        call(f"{self.gw.base_url}/admin/upstreams", "PUT",
             {"expected_revision": 0,
              "upstreams": {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                                   "models": ["demo-model"]}}})
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": eng(models=("demo-model",))}})
        self.assertEqual(code, 400)
        self.assertIn("model_conflict", " ".join(out["issues"]))

    def test_upstream_model_conflicts_engine(self):
        call(f"{self.gw.base_url}/admin/engines", "PUT",
             {"expected_revision": 0, "engines": {"e1": eng(models=("demo-model",))}})
        code, out = call(f"{self.gw.base_url}/admin/upstreams", "PUT",
                         {"expected_revision": 0,
                          "upstreams": {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                                               "models": ["demo-model"]}}})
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
