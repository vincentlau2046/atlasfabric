# Q37 T1 解释面契约出证（RED·R1/R2）——GET /admin/routing/explain
# 计划：docs/sdd/2026-12-15-q37-routing-observability/plan.md v2.1（D1-D7）。
# 钉面：判定序九例（命中来源+规范模型+未选原因+可服务性）× D1 响应形
# {model, protocol, resolution[layers {tier,hit,evidence}], pools}；
# vision/protocol 参契约（非布尔/非法=400，缺省 false）；dry-run vision
# 补参（R1：与实发 request_needs_vision 同步）；零秘密哨兵遍历（D3 白名单）；
# 并发修改屏障（配置域完整旧代或新代，Q37-1 只钉配置域）。
# 全部夹具合成（host.example/stub-*/SENTINEL_*），脱敏红线。
import json
import sys
import socket
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config

from tests._harness import GatewayFixture
from tests.test_bridge_http import KEY, call
from tests.test_pools_config import _pool
from tests.test_pools_dataplane import _cloud

STUB = str(Path(__file__).parent / "_stub_engine.py")
_PORT_BASE = 29600 + (int(time.time()) % 400) * 10
_port_counter = iter(range(1, 10 ** 6))

PROF = {"kind": "cloud", "models": ["stub-model"], "credential_ref": None,
        "ingress": {"openai": True, "anthropic": True},
        "enabled": True, "source": "user", "note": ""}


def fresh_port() -> int:
    # Q11R（0.1.46 CI 实证）：固定基址+计数器在跨模块泄漏 stub 时撞号
    # （EADDRINUSE → 引擎启动失败 502）。改 OS 实时探测空闲口——任何被占
    # 端口（含泄漏进程）一律跳过；探测-绑定残窗由 stub 侧重试不在此面。
    for _ in range(64):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]
        finally:
            s.close()
    raise RuntimeError("fresh_port: 64 次探测未得空闲端口（异常环境）")



def _engine_spec(port, models, mode="healthy"):
    return {"type": "vllm", "models": models, "port": port,
            "gpu_role": "exclusive",
            "launch": {"argv": [sys.executable, STUB, str(port), mode]},
            "ready_timeout": 10}


class _ExplainBase(unittest.TestCase):
    """公共夹具：网关实例 + 管理键；引擎子进程按用例自行启动/清理。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self._started = []

    def tearDown(self):
        for eid in self._started:  # 托管引擎显式停：子进程不悬挂
            call(f"{self.gw.base_url}/admin/engines/{eid}/stop", "POST", {})
        self.gw.stop()
        self.gw.cleanup()

    def _seed_engine(self, eid, port, models, mode="healthy"):
        """经产品启动面托管启动（classify=owned 的唯一正当形：外来进程
        classify=foreign，_engine_ready 门如实拒）。"""
        view = config.read_engines(self.gw.root)
        config.write_engines(self.gw.root,
                             {eid: _engine_spec(port, models, mode)},
                             view["revision"])
        code, out = call(f"{self.gw.base_url}/admin/engines/{eid}/start",
                         "POST", {})
        self.assertEqual(code, 200, out)
        self._started.append(eid)

    def _explain(self, model, protocol=None, vision=None):
        q = f"model={urllib.parse.quote(str(model))}"
        if protocol is not None:
            q += f"&protocol={urllib.parse.quote(str(protocol))}"
        if vision is not None:
            q += f"&vision={urllib.parse.quote(str(vision))}"
        return call(f"{self.gw.base_url}/admin/routing/explain?{q}")

    def _layers(self, out):
        return {lyr["tier"]: lyr for lyr in out["resolution"]}


class ExplainResolutionOrderTest(_ExplainBase):
    """判定序九例：每例断言命中来源+规范模型+未选原因+可服务性。"""

    # ---- 例1：就绪引擎（tier1） ----
    def test_ready_engine_hit(self):
        self._seed_engine("eng-stub", fresh_port(), ["stub-model"])
        code, out = self._explain("stub-model")
        self.assertEqual(code, 200, out)
        self.assertEqual(sorted(out), ["model", "pools", "protocol",
                                       "resolution"])
        lyr = self._layers(out)["engine"]
        self.assertTrue(lyr["hit"])
        self.assertEqual(lyr["evidence"]["eid"], "eng-stub")
        self.assertEqual(lyr["evidence"]["target_model"], "stub-model")
        self.assertTrue(lyr["evidence"]["serviceable"])
        for tier in ("default_route", "profile", "cloud"):
            self.assertFalse(self._layers(out)[tier]["hit"], out)

    # ---- 例2：default_route 优先于字典序 ----
    def test_default_route_profile_wins(self):
        rev = config.write_profiles(self.gw.root, {"p-b": {**PROF},
                                                   "p-a": {**PROF,
                                                           "default_route": True}},
                                    0)
        bnd = config.read_bindings(self.gw.root)
        config.write_bindings(self.gw.root, {
            **bnd["bindings"],
            "p-a": {"openai_base_url": "https://host.example/a"},
            "p-b": {"openai_base_url": "https://host.example/b"}},
            bnd["revision"])
        code, out = self._explain("stub-model")
        self.assertEqual(code, 200, out)
        self.assertTrue(self._layers(out)["default_route"]["hit"])
        self.assertEqual(self._layers(out)["default_route"]["evidence"]["uid"],
                         "p-a")
        prof = self._layers(out)["profile"]
        self.assertFalse(prof["hit"])
        self.assertIn("p-b", json.dumps(prof["evidence"]))  # 未选者可追溯

    # ---- 例3：字典序首启用 profile ----
    def test_lexicographic_profile(self):
        config.write_profiles(self.gw.root, {"p-b": {**PROF},
                                             "p-a": {**PROF}}, 0)
        bnd = config.read_bindings(self.gw.root)
        config.write_bindings(self.gw.root, {
            **bnd["bindings"],
            "p-a": {"openai_base_url": "https://host.example/a"},
            "p-b": {"openai_base_url": "https://host.example/b"}},
            bnd["revision"])
        code, out = self._explain("stub-model")
        self.assertEqual(code, 200, out)
        self.assertFalse(self._layers(out)["default_route"]["hit"])
        lyr = self._layers(out)["profile"]
        self.assertTrue(lyr["hit"])
        self.assertEqual(lyr["evidence"]["uid"], "p-a")

    # ---- 例4：cloud 别名与规范名同达 ----
    def test_cloud_alias_and_canonical(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-x": {"enabled": True,
                           "openai_base": "https://host.example/x",
                           "anthropic_base": None,
                           "enabled_models": ["canon-x"],
                           "model_specs": {},
                           "aliases": {"al-x": "canon-x"}}},
            "retired_aliases": {}}, 0)
        for name in ("al-x", "canon-x"):
            code, out = self._explain(name)
            self.assertEqual(code, 200, f"{name}: {out}")
            lyr = self._layers(out)["cloud"]
            self.assertTrue(lyr["hit"], (name, out))
            self.assertEqual(lyr["evidence"]["provider"], "prov-x")
            self.assertEqual(lyr["evidence"]["target_model"], "canon-x")

    # ---- 例5：未就绪引擎回落（既有 503 语义如实呈现） ----
    def test_stalled_engine_fallback_not_serviceable(self):
        port = fresh_port()  # 无监听者 → 永不就绪
        view = config.read_engines(self.gw.root)
        config.write_engines(self.gw.root, {
            "eng-dead": _engine_spec(port, ["stub-model"])},
            view["revision"])
        code, out = self._explain("stub-model")
        self.assertEqual(code, 200, out)
        lyr = self._layers(out)["engine"]
        self.assertTrue(lyr["hit"])          # 声明引擎回落命中
        self.assertFalse(lyr["evidence"]["serviceable"])
        self.assertTrue(lyr["evidence"].get("reason"))  # 未就绪原因可读
        for tier in ("default_route", "profile", "cloud"):
            self.assertFalse(self._layers(out)[tier]["hit"], out)

    # ---- 例6：字面斜杠与显式寻址碰撞（字面胜出） ----
    def test_literal_slash_beats_addressing(self):
        self._seed_engine("eng-slash", fresh_port(), ["a/b"])
        rev = config.read_profiles(self.gw.root)["revision"]
        config.write_profiles(self.gw.root, {"a": {**PROF}}, rev)
        bnd = config.read_bindings(self.gw.root)
        config.write_bindings(self.gw.root, {
            **bnd["bindings"],
            "a": {"openai_base_url": "https://host.example/a"}}, bnd["revision"])
        # 寻址形 a/b（provider=a, model=b）若被解析则与字面引擎模型撞形；
        # 契约：字面 ID 胜出 → engine 层命中
        code, out = self._explain("a/b")
        self.assertEqual(code, 200, out)
        self.assertTrue(self._layers(out)["engine"]["hit"], out)
        self.assertEqual(self._layers(out)["engine"]["evidence"]["eid"],
                         "eng-slash")

    # ---- 例7：入口禁用（ingress 门如实透出） ----
    def test_ingress_disabled_profile_not_selected(self):
        rev = config.write_profiles(self.gw.root, {
            "p-x": {**PROF, "ingress": {"openai": False, "anthropic": True}}},
            0)
        bnd = config.read_bindings(self.gw.root)
        config.write_bindings(self.gw.root, {
            **bnd["bindings"],
            "p-x": {"openai_base_url": "https://host.example/x"}},
            bnd["revision"])
        code, out = self._explain("stub-model", protocol="openai")
        self.assertEqual(code, 404, out)  # 无其他源 → 既有 no_route
        self.assertEqual(out["error"], "no_route")
        prof = self._layers(out)["profile"]
        self.assertFalse(prof["hit"])
        self.assertIn("ingress", json.dumps(prof["evidence"]).lower())

    # ---- 例8：原生与桥接（cloud anthropic 面证据） ----
    def test_cloud_native_vs_bridged_evidence(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-native": {"enabled": True,
                                "openai_base": "https://host.example/n",
                                "anthropic_base": "https://host.example/n-msg",
                                "enabled_models": ["stub-model"],
                                "model_specs": {}, "aliases": {}},
                "prov-bridge": {"enabled": True,
                                "openai_base": "https://host.example/br",
                                "anthropic_base": None,
                                "enabled_models": ["stub-model"],
                                "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        _, out = self._explain("prov-native/stub-model", protocol="anthropic")
        self.assertEqual(
            self._layers(out)["cloud"]["evidence"].get("bridge"), False)
        _, out = self._explain("prov-bridge/stub-model", protocol="anthropic")
        self.assertEqual(
            self._layers(out)["cloud"]["evidence"].get("bridge"), True)

    # ---- 例9：未知模型（管理面 404） ----
    def test_unknown_model_admin_404(self):
        code, out = self._explain("never-declared")
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "no_route")
        for tier in ("engine", "default_route", "profile", "cloud"):
            self.assertFalse(self._layers(out)[tier]["hit"], out)


class ExplainParamContractTest(_ExplainBase):
    """D1 参契约：vision 布尔（非布尔=400，缺省 false）、protocol 白名单、
    model 必填。"""

    def test_vision_non_bool_400(self):
        for bad in ("yes", "1", "true ", ""):
            code, out = self._explain("stub-model", vision=bad)
            self.assertEqual(code, 400, (bad, out))

    def test_protocol_invalid_400(self):
        code, out = self._explain("stub-model", protocol="grpc")
        self.assertEqual(code, 400, out)

    def test_model_required(self):
        code, out = call(f"{self.gw.base_url}/admin/routing/explain?protocol=openai")
        self.assertEqual(code, 400, out)
        code, out = self._explain("")
        self.assertEqual(code, 400, out)


class DryRunVisionParamTest(_ExplainBase):
    """R1 同步补参：POST /admin/pools/dry-run 增布尔 vision——实发用
    request_needs_vision(payload)，两入口必须同判（known-no 排除同形）。"""

    def _seed_pool(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-v": {"enabled": True,
                           "openai_base": "https://host.example/v",
                           "anthropic_base": None,
                           "enabled_models": ["stub-model"],
                           "model_specs": {"stub-model": {
                               "supports_vision": False}},
                           "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-v": _pool(candidates=[
                              _cloud("c1", 1, "prov-v", "stub-model")])}})
        self.assertEqual(code, 200, out)

    def _dry(self, vision=None):
        body = {"pool": "fabric-v", "protocol": "openai"}
        if vision is not None:
            body["vision"] = vision
        return call(f"{self.gw.base_url}/admin/pools/dry-run", "POST", body)

    def test_vision_true_excludes_non_whitelisted(self):  # Q37R-4 改名：允许名单语义
        self._seed_pool()
        code, out = self._dry(vision=True)
        self.assertEqual(code, 200, out)
        decisions = {d["candidate_id"] for d in out["decisions"]
                     if d["included"]}
        self.assertEqual(decisions, set(), out)  # known-no 被排除

    def test_vision_default_false_keeps(self):
        self._seed_pool()
        code, out = self._dry()
        self.assertEqual(code, 200, out)
        decisions = {d["candidate_id"] for d in out["decisions"]
                     if d["included"]}
        self.assertEqual(decisions, {"c1"}, out)  # 不带图照旧入选

    def test_vision_non_bool_400(self):
        self._seed_pool()
        code, out = self._dry(vision="yes")
        self.assertEqual(code, 400, out)


class ExplainPoolsFaceTest(_ExplainBase):
    """D1：fabric-* 命中时 pools=select_pool 决策表+candidates_view 摘要；
    vision 参影响决策表。"""

    def _seed_pool(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-p": {"enabled": True,
                           "openai_base": "https://host.example/p",
                           "anthropic_base": None,
                           "enabled_models": ["stub-model"],
                           "model_specs": {"stub-model": {
                               "supports_vision": False}},
                           "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-p": _pool(candidates=[
                              _cloud("c1", 1, "prov-p", "stub-model")])}})
        self.assertEqual(code, 200, out)

    def test_pool_model_reports_decision_table(self):
        self._seed_pool()
        code, out = self._explain("fabric-p")
        self.assertEqual(code, 200, out)
        self.assertIn("fabric-p", out["pools"])
        entry = out["pools"]["fabric-p"]
        self.assertIn("decisions", entry)
        self.assertEqual(entry["decisions"][0]["candidate_id"], "c1")

    def test_pool_model_vision_param_allowlist(self):  # Q37R-4 改名
        self._seed_pool()
        code, out = self._explain("fabric-p", vision="true")
        self.assertEqual(code, 200, out)
        entry = out["pools"]["fabric-p"]
        self.assertEqual([d for d in entry["decisions"] if d["included"]],
                         [], out)
        code, out = self._explain("fabric-p")
        entry = out["pools"]["fabric-p"]
        self.assertEqual([d["candidate_id"] for d in entry["decisions"]
                          if d["included"]], ["c1"], out)


class ExplainZeroSecretTest(_ExplainBase):
    """D3 零秘密：解释响应禁回传凭据/原始配置——哨兵遍历。"""

    SENTINEL = "SENTINEL_sk_q37_zero_secret"

    def test_no_credential_material_in_response(self):
        self._seed_engine("eng-s", fresh_port(), ["stub-model"])
        rev = config.read_profiles(self.gw.root)["revision"]
        config.write_profiles(self.gw.root, {
            "p-sec": {**PROF, "credential_ref": "upstreams/p-sec"}}, rev)
        bnd = config.read_bindings(self.gw.root)
        config.write_bindings(self.gw.root, {
            **bnd["bindings"],
            "p-sec": {"openai_base_url": "https://host.example/sec"}},
            bnd["revision"])
        config.write_secret(self.gw.root, "upstreams/p-sec", self.SENTINEL)
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-sec": {"enabled": True,
                             "openai_base": "https://host.example/cs",
                             "anthropic_base": None,
                             "enabled_models": ["canon-sec"],
                             "model_specs": {}, "aliases": {},
                             "key_env_var": "ATLASFABRIC_SENTINEL_Q37"}},
            "retired_aliases": {}}, 0)
        cloud_mod.secrets_set(self.gw.root, "ATLASFABRIC_SENTINEL_Q37",
                              self.SENTINEL)
        for name in ("stub-model", "canon-sec"):
            code, out = self._explain(name)
            self.assertEqual(code, 200, f"{name}: {out}")  # 先证面在，再扫哨兵
            self.assertNotIn(self.SENTINEL, json.dumps(out), name)
        code, out = self._explain("fabric-nope")  # 404 错误体同样不得泄密
        self.assertEqual(code, 404, out)
        self.assertNotIn(self.SENTINEL, json.dumps(out))


class ExplainGenerationBarrierTest(_ExplainBase):
    """Q37-1 并发修改屏障（配置域）：解释读过程中池配置被改——每个响应
    只反映完整旧代或完整新代（决策表不混代）。"""

    def test_pool_mutation_during_reads_is_generation_complete(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-g": {"enabled": True,
                           "openai_base": "https://host.example/g",
                           "anthropic_base": None,
                           "enabled_models": ["stub-model"],
                           "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

        def pools_body(cands):
            code, out = call(f"{self.gw.base_url}/admin/pools", "GET")
            self.assertEqual(code, 200, out)
            return code, out, cands

        call(f"{self.gw.base_url}/admin/pools", "PUT",
             {"expected_revision": 0,
              "pools": {"fabric-g": _pool(candidates=[
                  _cloud("c1", 1, "prov-g", "stub-model")])}})
        stop = threading.Event()
        errors = []

        def mutator():
            add = False
            while not stop.is_set():
                try:
                    code, cur = call(f"{self.gw.base_url}/admin/pools", "GET")
                    if code != 200:
                        continue
                    cands = [_cloud("c1", 1, "prov-g", "stub-model")]
                    if add:
                        cands.append(_cloud("c2", 2, "prov-g", "stub-model"))
                    call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": cur["revision"],
                          "pools": {"fabric-g": _pool(candidates=cands)}})
                    add = not add
                except Exception as exc:  # noqa: BLE001 — 屏障测容忍瞬时
                    errors.append(repr(exc))
                    time.sleep(0.01)

        t = threading.Thread(target=mutator, daemon=True)
        t.start()
        seen_gens = set()
        try:
            for _ in range(60):
                code, out = self._explain("fabric-g")
                self.assertEqual(code, 200, out)
                entry = out["pools"]["fabric-g"]
                ids = tuple(d["candidate_id"] for d in entry["decisions"])
                # 完整旧代 (c1,) 或完整新代 (c1,c2)——混代/截断即违例
                self.assertIn(ids, (("c1",), ("c1", "c2")), ids)
                seen_gens.add(ids)
        finally:
            stop.set()
            t.join(timeout=5)
        self.assertGreaterEqual(len(seen_gens), 1)


if __name__ == "__main__":
    unittest.main()
