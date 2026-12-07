# 管理 API 契约（实施计划 Task 3）：CAS 409/400、全集替换、健康与状态。
import json
import socket
import time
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
        return e.code, json.loads(e.read())


class AdminApiTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_healthz_and_status(self):
        self.assertEqual(call(f"{self.gw.base_url}/healthz"), (200, {"ok": True}))
        code, status = call(f"{self.gw.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(status["name"], "atlasfabric")
        self.assertTrue(status["version"])
        self.assertEqual(status["upstreams"], 0)

    def test_status_capabilities_and_upstreams_health(self):
        # 0.1.9 C：能力门控 + 逐上游健康（空根形态）
        code, status = call(f"{self.gw.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(set(status["capabilities"]), {"engine_domain", "gpu"})
        self.assertIs(status["capabilities"]["engine_domain"], False)  # 无引擎在册
        self.assertIsInstance(status["capabilities"]["gpu"], bool)  # 值随机器，不 assert
        self.assertEqual(status["upstreams_health"], [])

        # 引擎在册 → engine_domain True（/api/gpu source 事实源不动；
        # 引擎模型与 upstream 模型错开，model_conflict fail-closed 不误触）
        (self.gw.root / "config" / "engines.json").write_text(
            json.dumps({"revision": 0, "engines": {"e1": {
                "type": "vllm", "models": ["engine-demo-model"], "port": 28999,
                "gpu_role": "exclusive", "launch": {"argv": ["true"]}}}}),
            encoding="utf-8")
        _, status = call(f"{self.gw.base_url}/api/status")
        self.assertIs(status["capabilities"]["engine_domain"], True)

        # 三态收敛：活端点探测→ok；disabled/unbound 配置派生即时可见
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        live_port = srv.getsockname()[1]
        try:
            prof = {"kind": "cloud", "models": ["demo-model"], "credential_ref": None,
                    "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                    "source": "user", "note": ""}
            off = dict(prof, enabled=False)
            code, _ = call(f"{self.gw.base_url}/admin/profiles", "PUT", {
                "expected_revision": 0,
                "profiles": {"live": prof, "off": off, "loose": prof}})
            self.assertEqual(code, 200)
            code, _ = call(f"{self.gw.base_url}/admin/bindings", "PUT", {
                "expected_revision": 0,
                "bindings": {"live": {"host_scope": "this-host",
                                      "openai_base_url":
                                          f"http://127.0.0.1:{live_port}"}}})
            self.assertEqual(code, 200)
            rows = {}
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                _, status = call(f"{self.gw.base_url}/api/status")
                rows = {r["id"]: r["state"] for r in status["upstreams_health"]}
                if rows.get("live") == "ok":
                    break
                time.sleep(0.2)
            self.assertEqual(rows.get("live"), "ok")  # 探测收敛（后台线程，不阻塞请求）
            self.assertEqual(rows.get("off"), "disabled")
            self.assertEqual(rows.get("loose"), "unbound")
        finally:
            srv.close()

    def test_put_revision_conflict_409(self):
        ok_body = {"expected_revision": 0, "profiles": {"u1": {
            "kind": "cloud", "models": ["demo-model"], "credential_ref": None,
            "ingress": {"openai": True, "anthropic": True}, "enabled": True,
            "source": "user", "note": ""}}}
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT", ok_body)
        self.assertEqual((code, out["revision"]), (200, 1))
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT", ok_body)
        self.assertEqual(code, 409)
        self.assertEqual(out["error"], "revision_conflict")
        self.assertEqual(out["current_revision"], 1)

    def test_put_invalid_url_400(self):
        code, out = call(f"{self.gw.base_url}/admin/bindings", "PUT", {
            "expected_revision": 0,
            "bindings": {"u1": {"openai_base_url": "ftp://not-http",
                                "host_scope": "this-host"}},
        })
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(out["issues"])

    def test_admin_full_set_replace(self):
        prof = {"kind": "cloud", "models": ["demo-model"], "credential_ref": None,
                "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                "source": "user", "note": ""}
        bnd = {"openai_base_url": "http://127.0.0.1:9", "host_scope": "this-host"}
        call(f"{self.gw.base_url}/admin/profiles", "PUT",
             {"expected_revision": 0, "profiles": {"a": prof, "b": prof}})
        call(f"{self.gw.base_url}/admin/bindings", "PUT",
             {"expected_revision": 0, "bindings": {"a": bnd, "b": bnd}})
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT",
                         {"expected_revision": 1, "profiles": {"b": prof}})
        self.assertEqual((code, out["revision"]), (200, 2))
        _, view = call(f"{self.gw.base_url}/admin/profiles")
        self.assertEqual(set(view["profiles"]), {"b"})


class ProfilesKeyChannelTest(unittest.TestCase):
    """Task 6 前置（评审裁决）：PUT /admin/profiles 增加 write-only key 字段。

    A2 同则（与 /admin/keys 一致）：输入契约维持旧形明文 key；CAS 先行提交，
    secrets 落盘在后——409 路径零副作用；落盘条目只存 ref，明文只进
    secrets/upstreams/<id>（0600）；全量替换清孤儿槽位（防明文累积）。"""

    KEY_A = "af-synthetic-key-alpha-0199"
    KEY_B = "af-synthetic-key-beta-0199"

    def setUp(self):
        self.gw = GatewayFixture()
        self.prof = {"kind": "cloud", "models": ["demo-model"],
                     "credential_ref": None,
                     "ingress": {"openai": True, "anthropic": True},
                     "enabled": True, "source": "user", "note": ""}

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, profiles, expected):
        return call(f"{self.gw.base_url}/admin/profiles", "PUT",
                    {"expected_revision": expected, "profiles": profiles})

    def test_key_writes_secret_and_sets_ref(self):
        code, out = self._put(
            {"u1": dict(self.prof, key=self.KEY_A)}, 0)
        self.assertEqual(code, 200)
        # 落盘条目无明文、只存 ref
        _, view = call(f"{self.gw.base_url}/admin/profiles")
        entry = view["profiles"]["u1"]
        self.assertNotIn("key", entry)
        self.assertEqual(entry["credential_ref"], "upstreams/u1")
        # 明文只进 secrets 槽位（0600），profiles.json 无明文
        slot = self.gw.root / "secrets" / "upstreams" / "u1"
        self.assertEqual(slot.read_text(encoding="utf-8"), self.KEY_A)
        self.assertEqual(slot.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(self.KEY_A,
                         (self.gw.root / "config" / "profiles.json").read_text(encoding="utf-8"))

    def test_key_rotation_and_untouched_ref(self):
        code, _ = self._put({"u1": dict(self.prof, key=self.KEY_A)}, 0)
        self.assertEqual(code, 200)
        # 不带 key 的后续编辑：ref 保持，槽位值不变
        _, view = call(f"{self.gw.base_url}/admin/profiles")
        code, _ = self._put({"u1": view["profiles"]["u1"]}, 1)
        self.assertEqual(code, 200)
        slot = self.gw.root / "secrets" / "upstreams" / "u1"
        self.assertEqual(slot.read_text(encoding="utf-8"), self.KEY_A)
        # 带 key 的再次提交：轮换槽位值
        code, _ = self._put({"u1": dict(self.prof, key=self.KEY_B)}, 2)
        self.assertEqual(code, 200)
        self.assertEqual(slot.read_text(encoding="utf-8"), self.KEY_B)

    def test_conflict_writes_no_secret(self):
        code, _ = self._put({"u1": self.prof}, 0)
        self.assertEqual(code, 200)
        code, out = self._put({"u1": dict(self.prof, key=self.KEY_A)}, 0)
        self.assertEqual(code, 409)
        self.assertEqual(out["error"], "revision_conflict")
        self.assertFalse((self.gw.root / "secrets" / "upstreams" / "u1").exists())

    def test_key_invalid_shapes_rejected(self):
        for bad in ("", 123, None):
            code, out = self._put({"u1": dict(self.prof, key=bad)}, 0)
            self.assertEqual(code, 400)
            self.assertEqual(out["error"], "invalid_config")
        # None 等价缺省？否——write-only 通道显式拒收非字符串，缺省用不传字段
        self.assertFalse((self.gw.root / "secrets" / "upstreams" / "u1").exists())

    def test_orphan_slot_cleanup_on_full_replace(self):
        code, _ = self._put({"u1": dict(self.prof, key=self.KEY_A),
                             "u2": dict(self.prof, key=self.KEY_B)}, 0)
        self.assertEqual(code, 200)
        udir = self.gw.root / "secrets" / "upstreams"
        self.assertEqual({p.name for p in udir.iterdir()}, {"u1", "u2"})
        code, _ = self._put({"u1": dict(self.prof, key=self.KEY_A)}, 1)
        self.assertEqual(code, 200)
        self.assertEqual({p.name for p in udir.iterdir()}, {"u1"})

    def test_key_with_foreign_ref_rejected(self):
        # key 通道只写本条目派生槽位；显式他指 ref 与 key 并存 → fail-closed
        code, out = self._put(
            {"u1": dict(self.prof, credential_ref="upstreams/other", key=self.KEY_A)}, 0)
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")

    def test_shared_foreign_ref_slot_survives_replace(self):
        # 安全评审 #7-2：孤儿判定必须按「已提交 credential_ref 引用集」，不得按
        # profile id——他指共享槽位不被任何 id 命名，误删即静默丢失凭据。
        (self.gw.root / "secrets" / "upstreams").mkdir(parents=True, exist_ok=True)
        slot = self.gw.root / "secrets" / "upstreams" / "pool-slot"
        slot.write_text(self.KEY_A, encoding="utf-8")
        code, _ = self._put({
            "u1": dict(self.prof, credential_ref="upstreams/pool-slot"),
            "u2": dict(self.prof, credential_ref="upstreams/pool-slot"),
        }, 0)
        self.assertEqual(code, 200)
        self.assertTrue(slot.exists())  # 两 profile 仍引用共享槽位，不得清理
        # 引用移除后才清理
        code, _ = self._put({"u1": dict(self.prof, credential_ref="upstreams/pool-slot")}, 1)
        self.assertEqual(code, 200)
        self.assertTrue(slot.exists())  # u1 仍引用
        code, _ = self._put({"u1": self.prof}, 2)
        self.assertEqual(code, 200)
        self.assertFalse(slot.exists())  # 引用归零 → 清理

    def test_key_with_control_chars_rejected(self):
        # 安全评审 #7-5：明文进 Authorization 头——控制字符（含 CRLF 头注入形）
        # 在写通道 fail-closed 拒收；错误信息不回显值本身。
        evil = "af-syn\r\nX-Injected: 1"
        code, out = self._put({"u1": dict(self.prof, key=evil)}, 0)
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")
        self.assertNotIn(evil, json.dumps(out))  # 不回显
        self.assertFalse((self.gw.root / "secrets" / "upstreams" / "u1").exists())
        for bad in ("af-syn\t9", "af-syn\x009", "af-syn\x0b9", "af-syn\x7f9"):
            code, out = self._put({"u1": dict(self.prof, key=bad)}, 0)
            self.assertEqual(code, 400)
        # 空格是合法 header 内容（RFC 7230 field-content），不拒
        code, out = self._put({"u1": dict(self.prof, key="af-syn 9")}, 0)
        self.assertEqual(code, 200)


if __name__ == "__main__":
    unittest.main()
