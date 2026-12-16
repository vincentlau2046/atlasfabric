# 块7 O1 S5b：安全评审 7 项修复（3 HIGH + 4 MEDIUM）——逐项 RED→GREEN 回归钉。
#   1 [HIGH] 池候选绕过 profile ingress 策略：抽共享 ingress 判定函数，直路与
#            池候选转发同用；被拒 profile 在两个池入口（native+bridged）均无出站。
#   2 [HIGH] 池数据面配置快照竞态：readiness→候选构造→传输同一事务锁一次快照，
#            候选与凭据同代（monkeypatch 写路径在两读之间翻转验证）。
#   3 [HIGH] 发现与路由目的地分歧：字面 ID 与 <source>/<model> 寻址串碰撞——
#            路由解析先精确字面再寻址；碰撞字面 ID 在 /v1/models 只以 source
#            限定形发布；存量含斜杠 ID（无碰撞）不静默改道。
#   4 [MEDIUM] 凭据重导入保留 gateway 自有 default_route（同 enabled/ingress）。
#   5 [MEDIUM] unknown_pool 遥测：upstream 列固定占位（不把未验证路径段当已
#            验证标识）、回显净化后才序列化。
#   6 [MEDIUM] 请求时 readiness 单一 monotonic 截止（classify+TCP+HTTP 合计
#            有总预算；超时=未就绪）。
#   7 [MEDIUM] 导入不静默改派裸名路由胜者：preview 点名前后有效目的地变化，
#            apply fail-closed（overwrite=显式接受）。
# fixture 脱敏：全部合成模型名/源名/凭据。
import json
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from atlasfabric_gateway import config, engines as engine_mod, importer
from tests._harness import (GatewayFixture, STUB_ENGINE, engine_spec,
                            fresh_port, seed_upstreams)
from tests.test_bridge_http import CHAT, KEY, MSG, BodyStub, call
from tests.test_d4_source_addressing import _latest_row, _sqlite_model
from tests.test_pools_config import _pool


def _profile_cand(cid, priority, profile, model):
    return {"id": cid, "priority": priority, "kind": "profile",
            "profile": profile, "model": model}


def _bare_name_winner(view, model):
    """server._resolve_direct_target tier2/tier3 同序的裸名胜者（测试断言用）。"""
    pids = [uid for uid, spec in view.items()
            if model in (spec.get("models") or [])]
    if not pids:
        return None
    return min(pids, key=lambda uid: (not view[uid].get("default_route", False),
                                      uid))


_OPENAI_OK = {"id": "chatcmpl-s5b", "model": "x",
              "choices": [{"finish_reason": "stop",
                           "message": {"role": "assistant",
                                       "content": "s5b-ok"}}],
              "usage": {"prompt_tokens": 3, "completion_tokens": 1}}

_ANTHROPIC_OK = {"id": "msg-s5b", "type": "message", "role": "assistant",
                 "model": "x", "content": [{"type": "text", "text": "s5b-ok"}],
                 "stop_reason": "end_turn",
                 "usage": {"input_tokens": 3, "output_tokens": 1}}

_STUB_BEHAVIOR = {CHAT: ("json", (200, _OPENAI_OK)),
                  MSG: ("json", (200, _ANTHROPIC_OK))}


class _GwBase(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _put_pool(self, candidates, name="fabric-web"):
        return call(f"{self.gw.base_url}/admin/pools", "PUT",
                    {"expected_revision": 0, "pools": {name: _pool(
                        candidates=candidates)}})


# ---------- 1) [HIGH] 池候选共享 ingress 门 ----------

class PoolProfileIngressGateTest(_GwBase):
    """#1：ingress 关闭的 profile 经池不得出站（直路由拒绝的候选不可绕过）。
    覆盖两个池入口（fabric-* 裸名入口 + /pool/<name>/ 路径入口）× 两种传输形
    （anthropic 原生直通 / 仅 openai 端点经桥）；桩计数证零出站。"""

    def setUp(self):
        super().setUp()
        self.stub = BodyStub(_STUB_BEHAVIOR)
        self.stub.start()

    def tearDown(self):
        self.stub.stop()
        super().tearDown()

    def _seed(self, pid, ingress):
        seed_upstreams(self.gw.root, {
            pid: {"base_url": self.stub.base_url, "api_key": "pk",
                  "models": ["prof-model"], "ingress": ingress,
                  "anthropic_base_url": self.stub.base_url}})

    def _assert_no_outbound_both_entries(self, model):
        # 两个池入口均 anthropic 入站（/v1/messages 与 /pool/<name>/v1/messages）
        for path in (MSG, "/pool/web/v1/messages"):
            code, out = call(f"{self.gw.base_url}{path}", "POST",
                             {"model": model, "messages": [], "max_tokens": 8})
            self.assertEqual(code, 503, out)      # 全候选未准入 → 池不可用
            # anthropic 信封无 status 列；固定文案 + overloaded_error 形
            self.assertEqual(out["error"]["type"], "overloaded_error", out)
            self.assertIn("All targets failed", out["error"]["message"])
        self.assertEqual(len(self.stub.received), 0)   # 桩计数证：零出站

    def test_anthropic_ingress_closed_native_form_no_outbound(self):
        """ingress.anthropic=false + 双端点（原生直通形态）：两入口零出站。"""
        self._seed("pa", {"openai": True, "anthropic": False})
        code, out = self._put_pool([_profile_cand("p1", 1, "pa", "prof-model")])
        self.assertEqual(code, 200, out)
        self._assert_no_outbound_both_entries("fabric-web")

    def test_anthropic_ingress_closed_bridged_form_no_outbound(self):
        """ingress.anthropic=false + 仅 openai 端点（经桥形态）：两入口零出站。"""
        seed_upstreams(self.gw.root, {
            "pb": {"base_url": self.stub.base_url, "api_key": "pk",
                   "models": ["prof-model"],
                   "ingress": {"openai": True, "anthropic": False}}})
        code, out = self._put_pool([_profile_cand("p1", 1, "pb", "prof-model")])
        self.assertEqual(code, 200, out)
        self._assert_no_outbound_both_entries("fabric-web")

    def test_openai_ingress_closed_no_outbound(self):
        """ingress.openai=false：openai 入口（两形态）零出站（对称门）。"""
        seed_upstreams(self.gw.root, {
            "pc": {"base_url": self.stub.base_url, "api_key": "pk",
                   "models": ["prof-model"],
                   "ingress": {"openai": False, "anthropic": True}}})
        code, out = self._put_pool([_profile_cand("p1", 1, "pc", "prof-model")])
        self.assertEqual(code, 200, out)
        for path in (CHAT, "/pool/web/v1/chat/completions"):
            code, out = call(f"{self.gw.base_url}{path}", "POST",
                             {"model": "fabric-web", "messages": []})
            self.assertEqual(code, 503, out)
            self.assertEqual(out.get("status"), "pool_unavailable", out)
        self.assertEqual(len(self.stub.received), 0)

    def test_direct_route_same_gate_semantics(self):
        """共享判定函数：直路由 anthropic 门语义保持（404）、openai 门对称补齐
        （404 openai_ingress_disabled）；池面同判（无旁路面）。"""
        seed_upstreams(self.gw.root, {
            "pa": {"base_url": self.stub.base_url, "api_key": "pk",
                   "models": ["anth-model"],
                   "ingress": {"openai": True, "anthropic": False}},
            "pc": {"base_url": self.stub.base_url, "api_key": "pk",
                   "models": ["openai-model"],
                   "ingress": {"openai": False, "anthropic": True}}})
        code, out = call(f"{self.gw.base_url}{MSG}", "POST",
                         {"model": "anth-model", "messages": [],
                          "max_tokens": 8})
        self.assertEqual(code, 404, out)
        self.assertEqual(out["error"], "anthropic_ingress_disabled")
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "openai-model", "messages": []})
        self.assertEqual(code, 404, out)
        self.assertEqual(out["error"], "openai_ingress_disabled")
        self.assertEqual(len(self.stub.received), 0)

    def test_ingress_open_profile_still_forwards(self):
        """门开（两布尔 true）→ 池转发不受影响（既有 D4 行为不回退）。"""
        seed_upstreams(self.gw.root, {
            "pd": {"base_url": self.stub.base_url, "api_key": "pk",
                   "models": ["prof-model"]}})   # 缺省 ingress 双 true
        code, out = self._put_pool([_profile_cand("p1", 1, "pd", "prof-model")])
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 1)


# ---------- 2) [HIGH] 池数据面单一事务快照 ----------

class PoolSnapshotConsistencyTest(_GwBase):
    """#2：readiness→候选构造→传输同代——管理写在两读之间提交不得产出
    「gen1 候选 × gen2 凭据/端点」混合代出站。monkeypatch
    read_effective_upstreams 在第 4 次读前翻转磁盘（旧实现读序：
    派发鉴权①→runtime②→候选视图③→upstreams_cfg④；修复后仅①②——
    翻转点不再落在请求路径内，全请求同代）。"""

    def setUp(self):
        super().setUp()
        self.stub1 = BodyStub(_STUB_BEHAVIOR)
        self.stub2 = BodyStub(_STUB_BEHAVIOR)
        self.stub1.start()
        self.stub2.start()

    def tearDown(self):
        self.stub1.stop()
        self.stub2.stop()
        super().tearDown()

    def test_candidates_and_credentials_same_generation(self):
        seed_upstreams(self.gw.root, {
            "pa": {"base_url": self.stub1.base_url, "api_key": "pk-gen1",
                   "models": ["prof-model"]}})
        code, out = self._put_pool(
            [_profile_cand("p1", 1, "pa", "prof-model")])
        self.assertEqual(code, 200, out)

        real = config.read_effective_upstreams
        state = {"n": 0}

        def _in_request_path() -> bool:
            # Q37R follow-up 鲁棒性（0.1.38 发布三连实证 flake 源）：计数器
            # 只计网关请求分派栈内的读（do_POST/do_GET 帧）——健康探针等
            # 后台线程的游离读（lsof 窗口/周期采集）不再误入计数与翻转点。
            import traceback
            return any("do_POST" in f or "do_GET" in f or "do_PUT" in f
                       for f in traceback.format_stack())

        def wrapped(root):
            if _in_request_path():
                state["n"] += 1
                if state["n"] == 4:
                    # 模拟管理写恰在旧实现第③/④读之间提交：换端点+换密钥+撤模型
                    seed_upstreams(self.gw.root, {
                        "pa": {"base_url": self.stub2.base_url,
                               "api_key": "pk-gen2",
                               "models": ["other-model"]}})
            return real(root)

        with unittest.mock.patch.object(config, "read_effective_upstreams",
                                        wrapped):
            code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                             {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 200, out)
        # 同代出站：候选准入代（gen1）的端点与凭据，非另一代
        self.assertEqual(len(self.stub1.received), 1)
        self.assertEqual(len(self.stub2.received), 0,
                         "候选与凭据跨代混合出站（TOCTOU）")
        self.assertEqual(self.stub1.received[0]["headers"].get("authorization"),
                         "Bearer pk-gen1")
        self.assertEqual(json.loads(self.stub1.received[0]["body"])["model"],
                         "prof-model")
        # 修复后请求路径内有效上游读取恰两次（派发鉴权 + 处理器单一快照）；
        # 第 4 次读（旧实现混合代形态）不再存在
        self.assertEqual(state["n"], 2)


# ---------- 3) [HIGH] 字面 ID 与寻址串碰撞 ----------

class SlashLiteralCollisionTest(_GwBase):
    """#3：字面 ID 含 '/' 且与 <source>/<model> 寻址串碰撞——路由先精确字面，
    发现面碰撞字面只以 source 限定形发布（两面对同一序，不再各说各话）。"""

    def setUp(self):
        super().setUp()
        self.stub = BodyStub(_STUB_BEHAVIOR)
        self.stub.start()
        seed_upstreams(self.gw.root, {
            "org": {"base_url": self.stub.base_url, "api_key": "pk",
                    "models": ["demo-m"]}})
        spec = engine_spec(fresh_port(), models=["org/demo-m"])
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.stub.stop()
        super().tearDown()

    def _post(self, model):
        return call(f"{self.gw.base_url}{CHAT}", "POST",
                    {"model": model, "messages": [{"role": "user",
                                                   "content": "hi"}]})

    def test_collision_routes_literal_first(self):
        """裸碰撞串路由 = 精确字面（引擎），非寻址改道（与发现面同序）。"""
        code, out = self._post("org/demo-m")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 0)   # 寻址未触达远程
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "e1")
        self.assertEqual(row["model"], "org/demo-m")

    def test_collision_discovery_publishes_literal_qualified_only(self):
        """/v1/models：碰撞字面裸键撤下，只以 source 限定形发布；寻址形前缀
        条目不占用碰撞裸键（视图与路由同序）。"""
        code, out = call(f"{self.gw.base_url}/v1/models")
        self.assertEqual(code, 200, out)
        ids = {e["id"]: e for e in out["data"]}
        self.assertNotIn("org/demo-m", ids)                # 碰撞裸键不放字面
        self.assertIn("local/org/demo-m", ids)             # 限定形发布
        self.assertEqual(ids["local/org/demo-m"]["sources"], ["engine"])
        self.assertIn("demo-m", ids)                       # profile 模型裸名仍在
        self.assertEqual(ids["demo-m"]["sources"], ["profile"])

    def test_qualified_literal_form_is_routable(self):
        """限定形可路由：<source>/<字面> 寻址命中声明引擎（转发改写声明形）。"""
        code, out = self._post("local/org/demo-m")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 0)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "e1")
        self.assertEqual(row["model"], "local/org/demo-m")   # 记账用请求名

    def test_profile_model_still_reachable_by_bare_name(self):
        """profile 源模型裸名可达（tier3）：字面优先不遮蔽不同名模型。"""
        code, out = self._post("demo-m")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 1)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "org")


class SlashLiteralStockPinsTest(_GwBase):
    """#3 回归钉：存量含斜杠 ID 不静默改道（无碰撞字面/寻址行为保持）。"""

    def setUp(self):
        super().setUp()
        self.stub = BodyStub(_STUB_BEHAVIOR)
        self.stub.start()

    def tearDown(self):
        self.stub.stop()
        super().tearDown()

    def _post(self, model):
        return call(f"{self.gw.base_url}{CHAT}", "POST",
                    {"model": model, "messages": [{"role": "user",
                                                   "content": "hi"}]})

    def test_noncolliding_cloud_slash_literal_unchanged(self):
        """云端多段字面（无同名源）：路由与裸发布均保持原样。"""
        from atlasfabric_gateway import cloud as cloud_mod
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-x": {"enabled": True,
                                     "openai_base": self.stub.base_url + "/v1",
                                     "anthropic_base": None,
                                     "enabled_models": ["team/curated-model"],
                                     "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = self._post("team/curated-model")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 1)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "cloud:prov-x")
        code, out = call(f"{self.gw.base_url}/v1/models")
        ids = {e["id"] for e in out["data"]}
        self.assertIn("team/curated-model", ids)      # 无碰撞 → 裸发布保留
        self.assertNotIn("prov-x/team/curated-model", ids)

    def test_addressing_on_literal_miss_unchanged(self):
        """寻址（字面未命中）语义保持：<profile>/<m> 命中远程源。"""
        seed_upstreams(self.gw.root, {
            "prof-a": {"base_url": self.stub.base_url, "api_key": "pk",
                       "models": ["prof-only"]}})
        code, out = self._post("prof-a/prof-only")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 1)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "prof-a")

    def test_multisegment_addressing_hits_profile_declared_slash_model(self):
        """<profile>/<含斜杠模型>：限定形寻址覆盖声明名含 '/' 的远程模型。"""
        seed_upstreams(self.gw.root, {
            "prof-a": {"base_url": self.stub.base_url, "api_key": "pk",
                       "models": ["x/y"]}})
        code, out = self._post("prof-a/x/y")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 1)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "prof-a")


# ---------- 4) [MEDIUM] 重导入保留 default_route ----------

class ReimportPreservesDefaultRouteTest(unittest.TestCase):
    """#4：凭据重导入像 enabled/ingress 一样保留 gateway 自有 default_route
    （否则两 profile 同模型时裸名胜者被导入静默翻转）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)
        seed_upstreams(self.root, {
            "pa": {"base_url": "https://pa.example/v1", "api_key": "k-pa",
                   "models": ["demo-m"]},
            "pz": {"base_url": "https://pz.example/v1", "api_key": "k-pz",
                   "models": ["demo-m"], "default_route": True}})
        self.src = Path(self._tmp.name) / "ifroot"
        self.src.mkdir()
        (self.src / "cloud_provider.yaml").write_text(
            "# IF 导出快照（合成数据）\n"
            "providers:\n"
            "  pz:\n"
            "    openai_base: https://pz.example/v1\n"
            "    api_key: sk-if-synthetic-rotated\n"
            "    enabled_models:\n"
            "      - demo-m\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_reimport_keeps_default_route_and_winner(self):
        out = importer.apply(self.root, self.src, confirmed=True,
                             overwrite=True)
        self.assertEqual(out["status"], "applied", out)
        prof = config.read_profiles(self.root)["profiles"]["pz"]
        self.assertIs(prof.get("default_route"), True)   # 管理员旗标不丢
        self.assertEqual(prof.get("enabled"), True)
        view = config.read_effective_upstreams(self.root)["upstreams"]
        self.assertEqual(view["pz"]["api_key"], "sk-if-synthetic-rotated")
        # 裸名胜者保持 incumbent（default_route tier2），不被导入翻转
        self.assertEqual(_bare_name_winner(view, "demo-m"), "pz")


# ---------- 5) [MEDIUM] unknown_pool 遥测固定占位 ----------

class UnknownPoolTelemetryTest(_GwBase):
    """#5：未知池 400 路径 upstream 列固定占位（未验证路径段不当已验证标识）、
    回显净化后才序列化（超长/凭证形不进遥测与响应体）。"""

    def test_unknown_pool_upstream_is_fixed_placeholder(self):
        code, out = call(f"{self.gw.base_url}/pool/nope/v1/chat/completions",
                         "POST", {"model": "spoofed-origin-model",
                                  "messages": []})
        self.assertEqual(code, 400, out)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["route"], "/pool/{name}/v1/chat/completions")
        self.assertEqual(row["model"], "fabric-nope")   # 服务端派生池名（S4 契约）
        self.assertEqual(row["upstream"], "pool:unknown")   # 固定占位
        self.assertEqual(_sqlite_model(self, self.gw), "fabric-nope")

    def test_unknown_pool_oversize_name_bounded_everywhere(self):
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-" + "x" * 4096, "messages": []})
        self.assertEqual(code, 400, out)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "[oversize_model]")
        self.assertEqual(row["upstream"], "pool:unknown")
        self.assertNotIn("x" * 100, json.dumps(out))    # 响应体不回显超长串


# ---------- 6) [MEDIUM] readiness 单一 monotonic 截止 ----------

class RouteReadySingleDeadlineTest(_GwBase):
    """#6：classify+TCP+HTTP 探测合计受单一 monotonic 截止约束——慢分类探针
    放大后仍不拖穿总预算（超时=未就绪，落远程源）。"""

    def setUp(self):
        super().setUp()
        self.stub = BodyStub(_STUB_BEHAVIOR)
        self.stub.start()
        seed_upstreams(self.gw.root, {
            "pa": {"base_url": self.stub.base_url, "api_key": "pk",
                   "models": ["demo-m"]}})
        # 真实 stub 引擎（/health 慢 5s）+ 账本登记 owned（绕过 start 就绪门——
        # start 会因探测超时回滚，复现的正是「请求时探测」路径）
        self.eng_port = fresh_port()
        self.eng_proc = subprocess.Popen(
            [sys.executable, STUB_ENGINE, str(self.eng_port), "slow-health",
             "5"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                import socket as _s
                with _s.create_connection(("127.0.0.1", self.eng_port), 0.2):
                    break
            except OSError:
                time.sleep(0.05)
        engine_mod.StateStore(self.gw.root).set_engine("e1", {
            "pid": self.eng_proc.pid, "port": self.eng_port,
            "started_at": "2026-12-10T00:00:00Z"})
        spec = engine_spec(self.eng_port, models=["demo-m"])
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.eng_proc.kill()
        self.eng_proc.wait(timeout=5)
        self.stub.stop()
        super().tearDown()

    def test_readiness_within_single_deadline_falls_to_remote(self):
        real_classify = engine_mod.EngineManager.classify

        def slow_classify(self_mgr, eid, es):
            time.sleep(1.2)   # 放大 classify 段（/proc 慢形态）
            return real_classify(self_mgr, eid, es)

        with unittest.mock.patch.object(engine_mod.EngineManager, "classify",
                                        slow_classify):
            t0 = time.monotonic()
            code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                             {"model": "demo-m", "messages": []})
            elapsed = time.monotonic() - t0
        self.assertEqual(code, 200, out)                 # 落远程源
        self.assertEqual(len(self.stub.received), 1)
        # 单一截止（1.0s 总预算）：分类段耗尽后不再支付全探测预算；
        # 旧实现 classify(1.2s)+探测预算(1.0s) 合计 ~2.2s
        self.assertLess(elapsed, 1.9,
                        f"readiness 未受单一截止约束（{elapsed:.2f}s）")


# ---------- 7) [MEDIUM] 导入不静默改派裸名路由胜者 ----------

class ImportRouteWinnerGuardTest(unittest.TestCase):
    """#7：跨 profile 同名合法化后，导入不得静默改变裸名路由胜者——preview
    点名前后有效目的地变化；apply fail-closed（overwrite=显式接受改派）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)
        # incumbent：pa（无 default_route，字典序胜者）；导入源带入 aa（更早
        # 字典序、同模型）→ 有效目的地 pa → aa（静默接管形态）
        seed_upstreams(self.root, {
            "pa": {"base_url": "https://pa.example/v1", "api_key": "k-pa",
                   "models": ["demo-m"]}})
        self.src = Path(self._tmp.name) / "ifroot"
        self.src.mkdir()
        (self.src / "cloud_provider.yaml").write_text(
            "# IF 导出快照（合成数据）\n"
            "providers:\n"
            "  aa:\n"
            "    openai_base: https://aa.example/v1\n"
            "    api_key: sk-if-synthetic-0007\n"
            "    enabled_models:\n"
            "      - demo-m\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_preview_names_route_winner_change(self):
        p = importer.preview(self.root, self.src)
        route = [c for c in p["conflicts"] if c["kind"] == "route"]
        self.assertEqual(len(route), 1, p["conflicts"])
        self.assertEqual(route[0]["name"], "demo-m")
        self.assertIn("pa", route[0]["reason"])
        self.assertIn("aa", route[0]["reason"])

    def test_apply_route_takeover_fail_closed_zero_write(self):
        with self.assertRaises(importer.ImportConflict) as ctx:
            importer.apply(self.root, self.src, confirmed=True)
        self.assertTrue(any(c["kind"] == "route"
                            for c in ctx.exception.conflicts))
        # 零写入：incumbent 独占如旧
        self.assertNotIn("aa", config.read_profiles(self.root)["profiles"])

    def test_apply_overwrite_is_explicit_reassignment(self):
        out = importer.apply(self.root, self.src, confirmed=True,
                             overwrite=True)
        self.assertEqual(out["status"], "applied", out)
        view = config.read_effective_upstreams(self.root)["upstreams"]
        self.assertIn("aa", view)   # 显式接受后的新胜者（字典序 aa < pa）

    def test_winner_stable_import_still_applies(self):
        """胜者不变（default_route 锚定 / 无更早源）→ 导入照常（不误伤）。"""
        seed_upstreams(self.root, {
            "pz": {"base_url": "https://pz.example/v1", "api_key": "k-pz",
                   "models": ["demo-m"], "default_route": True}})
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "applied", out)
        view = config.read_effective_upstreams(self.root)["upstreams"]
        self.assertIn("aa", view)
        self.assertEqual(_bare_name_winner(view, "demo-m"), "pz")   # incumbent 保持
