# 管理 API 契约（实施计划 Task 3）：CAS 409/400、全集替换、健康与状态。
import hashlib
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import unittest
from unittest import mock

from atlasfabric_gateway import config
from atlasfabric_gateway import engines as engine_mod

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

    def test_keys_put_exact_duplicate_ids_rejected(self):
        # 终审 C1：case_collisions 原语义只拦大小写歧义，精确重复 id 两条目
        # 外移后共写同一槽位（后写值胜）+ 各保留自身 enabled 元数据 →
        # disabled 凭据借 enabled 元数据复活（fail-open）。必须 400 零副作用。
        code, body = call(f"{self.gw.base_url}/admin/keys", method="PUT", body={
            "expected_revision": 0,
            "keys": [
                {"id": "dup", "key": "sk-synthetic-dup-one", "enabled": True},
                {"id": "dup", "key": "sk-synthetic-dup-two", "enabled": False},
            ]})
        self.assertEqual(code, 400)
        self.assertIn("重复", json.dumps(body, ensure_ascii=False))
        self.assertFalse((self.gw.root / "secrets" / "keys" / "dup").exists())

    def test_healthz_and_status(self):
        self.assertEqual(call(f"{self.gw.base_url}/healthz"), (200, {"ok": True}))
        code, status = call(f"{self.gw.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(status["name"], "atlasfabric")
        self.assertTrue(status["version"])
        self.assertEqual(status["upstreams"], 0)

    def test_status_gpu_probe_throttled_within_ttl(self):
        # 终审 I13：/api/status 是 launcher 启动探测 + UI 5s 轮询的热路径——
        # nvidia-smi 子进程探测带 TTL 缓存（不逐请求同步支付），且能力探测
        # 用短预算（launcher fetchOk 1s 窗口内必须应答）
        calls = []

        def probe(timeout=5.0):
            calls.append(timeout)
            return {"source": "unavailable"}

        with mock.patch.object(engine_mod, "read_nvidia_smi", probe):
            code, _ = call(f"{self.gw.base_url}/api/status")
            self.assertEqual(code, 200)
            code, _ = call(f"{self.gw.base_url}/api/status")
            self.assertEqual(code, 200)
        self.assertEqual(len(calls), 1)  # TTL 内第二次轮询不再探测
        self.assertLessEqual(calls[0], 1.0)  # 能力探测短预算，不拖满 5s

    def test_status_capabilities_and_upstreams_health(self):
        # 0.1.9 C：能力门控 + 逐上游健康（空根形态）
        code, status = call(f"{self.gw.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(set(status["capabilities"]), {"engine_domain", "gpu"})
        # 终审 I12：engine_domain = 有实例在册 或 本机是引擎域可能宿主
        # （Linux 类——引擎运行时仅支持 Linux）。零实例 Linux 宿主即见装机
        # 向导（全新 GPU 机不再「无实例→无面板→无法经 UI 注册首实例」）；
        # darwin 等非宿主且零实例才折叠。
        self.assertIs(status["capabilities"]["engine_domain"],
                      sys.platform.startswith("linux"))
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
            off = dict(prof, enabled=False, models=["demo-model-off"])
            loose = dict(prof, models=["demo-model-loose"])
            code, _ = call(f"{self.gw.base_url}/admin/profiles", "PUT", {
                "expected_revision": 0,
                "profiles": {"live": prof, "off": off, "loose": loose}})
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

    def test_status_health_probe_receipt(self):
        # 块1 T5：健康节拍回执——interval_s 构造时读一次，暂不支持热改；
        # 回执必须明示需重启，不得显示为即时生效。
        _c, status = call(f"{self.gw.base_url}/api/status")
        hp = status["health_probe"]
        self.assertEqual(hp["interval_s"], 60)  # GatewayFixture 缺省根无 health.json
        self.assertIs(hp["hot_reload"], False)
        self.assertIn("重启", hp["note"])

    def test_engine_domain_darwin_arm64_zero_instances_capable(self):
        # S2（D7②）：darwin-arm64 零实例也是引擎域可能宿主——engine_domain
        # 不再仅 Linux 系；全新 Mac 零实例即见装机向导，不再「无实例→无面板→
        # 无法经 UI 注册首实例」。旧实现（仅 linux 系）在本用例恒 False。
        with mock.patch("sys.platform", "darwin"), \
                mock.patch("platform.machine", return_value="arm64"):
            code, status = call(f"{self.gw.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertIs(status["capabilities"]["engine_domain"], True)

    def test_engine_domain_non_host_platform_folds(self):
        # S2 守护面：非宿主平台（intel Mac / Windows）零实例仍折叠。
        for plat, mach in (("darwin", "x86_64"), ("win32", "AMD64")):
            with self.subTest(platform=plat, machine=mach), \
                    mock.patch("sys.platform", plat), \
                    mock.patch("platform.machine", return_value=mach):
                _, status = call(f"{self.gw.base_url}/api/status")
            self.assertIs(status["capabilities"]["engine_domain"], False)

    def test_engine_host_capable_platform_matrix(self):
        # S2 单元面：_engine_host_capable 平台判定（linux 系全量 True /
        # darwin-arm64 True / 其余 False——D7② 双平台依据；Apple 包实装归
        # M1 窗口，判定与实装解耦）。
        from atlasfabric_gateway.server import _engine_host_capable
        cases = [("linux", "x86_64", True), ("linux", "aarch64", True),
                 ("darwin", "arm64", True), ("darwin", "x86_64", False),
                 ("win32", "AMD64", False)]
        for plat, mach, want in cases:
            with self.subTest(platform=plat, machine=mach), \
                    mock.patch("sys.platform", plat), \
                    mock.patch("platform.machine", return_value=mach):
                self.assertIs(_engine_host_capable(), want)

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
             {"expected_revision": 0,
              "profiles": {"a": prof, "b": dict(prof, models=["demo-model-b"])}})
        call(f"{self.gw.base_url}/admin/bindings", "PUT",
             {"expected_revision": 0, "bindings": {"a": bnd, "b": bnd}})
        # F1 契约：删除仍被 binding 引用的 profile 须先摘其 binding
        call(f"{self.gw.base_url}/admin/bindings", "PUT",
             {"expected_revision": 1, "bindings": {"b": bnd}})
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT",
                         {"expected_revision": 1, "profiles": {"b": prof}})
        self.assertEqual((code, out["revision"]), (200, 2))
        _, view = call(f"{self.gw.base_url}/admin/profiles")
        self.assertEqual(set(view["profiles"]), {"b"})


class AdminWriteSerializationTest(unittest.TestCase):
    """终审 C2：CAS 只序列化 JSON revision；secrets 槽位写/孤儿清理在其后，
    并发管理写可交错出「两请求均 200、槽位值与已提交 digest 不一致」。
    确定性交错：A 在首个槽位写处暂停 → B 全程完成 → A 恢复。
    有锁：B 的整个写序等 A 完成（RED 断言 B 未响应），终态槽位=终态 digest=后提交者。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_concurrent_key_rotation_serialized(self):
        real_write = config.write_secret
        entered = threading.Event()
        resume = threading.Event()
        state = {"calls": 0}

        def slow_write(root, ref, value):
            state["calls"] += 1
            if state["calls"] == 1:
                entered.set()
                resume.wait(timeout=5)
            return real_write(root, ref, value)

        results = {}

        def put(tag, key, expected):
            results[tag] = call(f"{self.gw.base_url}/admin/keys", method="PUT",
                                body={"expected_revision": expected,
                                      "keys": [{"id": "rot", "key": key}]})

        with mock.patch.object(config, "write_secret", slow_write):
            ta = threading.Thread(target=put, args=("a", "sk-synthetic-rot-a", 0))
            ta.start()
            self.assertTrue(entered.wait(timeout=5))  # A 已提交 revision 1，暂停在槽位写
            tb = threading.Thread(target=put, args=("b", "sk-synthetic-rot-b", 1))
            tb.start()
            tb.join(timeout=1.5)  # 无锁：足够 B 全程完成（RED）
            try:
                self.assertNotIn("b", results)  # 有锁：B 等 A 的整个写序
            finally:
                resume.set()
                ta.join(timeout=5)
            tb.join(timeout=5)
        self.assertEqual(results["a"][0], 200)
        self.assertEqual(results["b"][0], 200)
        # 不变量：槽位值与最后成功提交的 key_digest 一致（终态 = 后提交者 B）
        slot = config.read_secret(self.gw.root, "keys/rot")
        view = config.read_keys(self.gw.root)
        self.assertEqual(view["keys"][0]["key_digest"],
                         hashlib.sha256(slot.encode()).hexdigest()[:16])
        self.assertEqual(slot, "sk-synthetic-rot-b")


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
                             "u2": dict(self.prof, key=self.KEY_B,
                                        models=["demo-model-u2"])}, 0)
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
            "u2": dict(self.prof, credential_ref="upstreams/pool-slot",
                       models=["demo-model-u2"]),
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
