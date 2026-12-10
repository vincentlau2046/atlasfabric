# 块7 O1 S5 RED：D4 对等模型源视图与寻址（#92 §2.2.2 + D4 裁决行；ledger S5）。
# 钉住的契约：
#   1) 跨源同名物理模型硬写禁解除（仅声明校验层，F-3 点名两处）：engine×profile、
#      跨 profile 同名写入 200（原 400）；fabric- 前缀写禁保留（既有测试不动）。
#   2) <source>/<model> 显式寻址：local/<m> 精确命中本地引擎；<profile>/<m>、
#      <provider>/<m> 命中对应远程源；寻址只影响转发目标选择，不写任何配置域。
#   3) 裸名确定性解析：本地就绪引擎（owned ∧ healthy，A-ENG2 门）> 显式
#      default_route 启用远程源 > 字典序首启用源；无命中 → 既有 404 no_route。
#   4) profiles 进池候选：/admin/pools/catalog、validate、select、forward；
#      候选 fingerprint = profile:<id>（S3 双指纹衔接，404 目标级隔离同形）。
#   5) /v1/models 合并视图：<source>/ 前缀消歧条目（裸名与带前缀并存，裸名
#      唯一时省略前缀——既有消费方兼容）。
#   6) S4 自动安全评审四项（同 commit 处置）：client model 入账前净化（sk- 形/
#      超长/畸形 Unicode 不进 telemetry；SQLite 行与 /api/requests 双面回归钉）、
#      /pool 入口 route 列固定模板、可信记账维 = 解析后物理目标、客户端原
#      model 只作净化展示字段（pool_summary.requested_model）。
# fixture 脱敏：全部合成模型名/源名。
import json
import sqlite3
import time
import unittest
import urllib.error
import urllib.request

from atlasfabric_gateway import cloud as cloud_mod
from tests._harness import GatewayFixture, engine_spec, fresh_port, seed_upstreams
from tests.test_bridge_http import CHAT, KEY, MSG, BodyStub, call
from tests.test_pools_config import _pool


def _profile_cand(cid, priority, profile, model):
    return {"id": cid, "priority": priority, "kind": "profile",
            "profile": profile, "model": model}


_OPENAI_OK = {"id": "chatcmpl-d4", "model": "x",
              "choices": [{"finish_reason": "stop",
                           "message": {"role": "assistant",
                                       "content": "d4-ok"}}],
              "usage": {"prompt_tokens": 3, "completion_tokens": 1}}


def _latest_row(tc, gw):
    deadline = time.time() + 2.0
    while True:
        code, out = call(f"{gw.base_url}/api/requests?limit=1")
        rows = out.get("requests") or []
        if rows:
            return rows[0]
        if time.time() >= deadline:
            tc.fail("记账行 2s 内未出现")
        time.sleep(0.05)


def _sqlite_model(tc, gw):
    """请求账 SQLite 行（最新一条 model 列）——/api/requests 之外的直读面。"""
    dbp = gw.root / "data" / "requests.db"
    con = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT model FROM requests ORDER BY ts DESC, id DESC LIMIT 1").fetchone()
    finally:
        con.close()
    return None if row is None else row[0]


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


# ---------- 1) 跨源同名硬写禁解除（F-3 两处校验器） ----------

class CrossSourceSameNameTest(_GwBase):
    """D4：跨源同名物理模型不再 400（仅声明校验层；fabric- 写禁另测不变）。"""

    def test_profiles_put_cross_profile_same_name_accepted(self):
        """原 D6：两 profile 同名模型 400 → D4 后 200（<profile>/<m> 寻址消解）。"""
        body = {"expected_revision": 0, "profiles": {
            "pa": {"kind": "cloud", "models": ["demo-shared"], "credential_ref": None,
                   "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                   "source": "user", "note": ""},
            "pb": {"kind": "cloud", "models": ["demo-shared"], "credential_ref": None,
                   "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                   "source": "user", "note": ""}}}
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT", body)
        self.assertEqual(code, 200, out)

    def test_engines_put_engine_profile_same_name_accepted(self):
        """原 R1：engine×profile 同名 400 → D4 后 200（local/<m> 寻址消解）。"""
        seed_upstreams(self.gw.root, {
            "pa": {"base_url": "http://127.0.0.1:1/v1", "api_key": "x",
                   "models": ["demo-shared"]}})
        spec = engine_spec(fresh_port(), models=["demo-shared"])
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 200, out)

    def test_admin_config_same_generation_cross_source_accepted(self):
        """/admin/config 同代提交（profiles 撞既有 engine 声明）→ 200（原 400）。"""
        spec = engine_spec(fresh_port())
        spec["models"] = ["demo-shared"]
        call(f"{self.gw.base_url}/admin/engines", "PUT",
             {"expected_revision": 0, "engines": {"e1": spec}})
        _, pview = call(f"{self.gw.base_url}/admin/profiles")
        _, bview = call(f"{self.gw.base_url}/admin/bindings")
        code, out = call(f"{self.gw.base_url}/admin/config", "PUT", {
            "expected": {
                "profiles": pview["revision"],
                "bindings": bview["revision"]},
            "profiles": {"pa": {"kind": "cloud", "models": ["demo-shared"],
                                "credential_ref": None,
                                "ingress": {"openai": True, "anthropic": True},
                                "enabled": True, "source": "user", "note": ""}},
            "bindings": {"pa": {"openai_base_url": "https://prov-a.example/openai",
                                "host_scope": "this-host"}}})
        self.assertEqual(code, 200, out)


# ---------- 2) <source>/<model> 显式寻址 ----------

class SourceAddressingTest(_GwBase):
    def setUp(self):
        super().setUp()
        # 远程源 stub（profile 形态 = openai 形端点；provider 形态 = cloud 域）
        self.stub_prof = BodyStub({CHAT: ("json", (200, _OPENAI_OK))})
        self.stub_prof.start()
        seed_upstreams(self.gw.root, {
            "prof-a": {"base_url": self.stub_prof.base_url, "api_key": "pk",
                       "models": ["prof-only", "demo-shared"]}})
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-x": {"enabled": True,
                                     # 云 base = API 根（含 /v1，IF 约定）
                                     "openai_base": self.stub_prof.base_url + "/v1",
                                     "anthropic_base": None,
                                     "enabled_models": ["cloud-only", "demo-shared"],
                                     "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub_prof.stop()
        super().tearDown()

    def _post(self, model):
        return call(f"{self.gw.base_url}{CHAT}", "POST",
                    {"model": model, "messages": [{"role": "user", "content": "hi"}]})

    def test_local_addressing_hits_engine_over_remote(self):
        """local/<m> 精确本地引擎——即便远程源也声明同名（原硬写禁下不可共存）；
        记账 model 列保留客户端请求名（云别名「记账用原名」同则）。"""
        self._seed_and_start_engine("demo-shared")
        code, out = self._post("local/demo-shared")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub_prof.received), 0)   # 远程未触达
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "local/demo-shared")
        self.assertEqual(row["upstream"], "e1")

    def test_profile_addressing_hits_profile_over_engine(self):
        """<profile>/<m> 精确远程源——即便本地就绪引擎同名。"""
        self._seed_and_start_engine("demo-shared")
        code, out = self._post("prof-a/demo-shared")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub_prof.received), 1)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "prof-a")

    def test_local_addressing_unknown_model_no_route(self):
        code, out = self._post("local/ghost-model")
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "no_route")

    def test_unknown_profile_addressing_no_route(self):
        code, out = self._post("nope-prof/demo-shared")
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "no_route")

    def test_provider_addressing_hits_cloud(self):
        """<provider>/<m>（provider 形态）命中对应云端源。"""
        code, out = self._post("prov-x/cloud-only")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub_prof.received), 1)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "prov-x/cloud-only")   # 云物理目标（provider/model）
        self.assertEqual(row["upstream"], "cloud:prov-x")

    def _seed_and_start_engine(self, model):
        spec = engine_spec(fresh_port(), models=[model])
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200, out)


# ---------- 3) 裸名确定性解析 ----------

class BareNameDeterminismTest(_GwBase):
    def setUp(self):
        super().setUp()
        self.stub_a = BodyStub({CHAT: ("json", (200, _OPENAI_OK))})
        self.stub_z = BodyStub({CHAT: ("json", (200, _OPENAI_OK))})
        self.stub_a.start()
        self.stub_z.start()

    def tearDown(self):
        self.stub_a.stop()
        self.stub_z.stop()
        super().tearDown()

    def _seed(self, default_route_a=False, default_route_z=False):
        seed_upstreams(self.gw.root, {
            "alpha-prof": {"base_url": self.stub_a.base_url, "api_key": "ka",
                           "models": ["demo-shared"],
                           "default_route": default_route_a},
            "zeta-prof": {"base_url": self.stub_z.base_url, "api_key": "kz",
                          "models": ["demo-shared"],
                          "default_route": default_route_z}})

    def _post(self, model="demo-shared"):
        return call(f"{self.gw.base_url}{CHAT}", "POST",
                    {"model": model, "messages": [{"role": "user", "content": "hi"}]})

    def _hit(self):
        if self.stub_a.received:
            return "alpha-prof"
        if self.stub_z.received:
            return "zeta-prof"
        return None

    def test_ready_engine_beats_default_route_profile(self):
        self._seed(default_route_z=True)
        spec = engine_spec(fresh_port(), models=["demo-shared"])
        call(f"{self.gw.base_url}/admin/engines", "PUT",
             {"expected_revision": 0, "engines": {"e1": spec}})
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200, out)
        code, out = self._post()
        self.assertEqual(code, 200, out)
        self.assertIsNone(self._hit())            # 远程未触达
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "e1")

    def test_default_route_profile_beats_lexicographic(self):
        """tier2：显式 default_route 启用远程源胜字典序首源（zeta > alpha）。"""
        self._seed(default_route_z=True)
        code, out = self._post()
        self.assertEqual(code, 200, out)
        self.assertEqual(self._hit(), "zeta-prof")

    def test_lexicographic_first_enabled_source(self):
        """tier3：无 default_route → 字典序首启用源（alpha < zeta）。"""
        self._seed()
        code, out = self._post()
        self.assertEqual(code, 200, out)
        self.assertEqual(self._hit(), "alpha-prof")

    def test_stalled_engine_falls_to_remote_source(self):
        """tier1 未就绪（引擎停机）→ 落远程源（D4 对等化；原 503 engine_unavailable）。"""
        self._seed()
        spec = engine_spec(fresh_port(), models=["demo-shared"])
        call(f"{self.gw.base_url}/admin/engines", "PUT",
             {"expected_revision": 0, "engines": {"e1": spec}})   # 不启动
        code, out = self._post()
        self.assertEqual(code, 200, out)
        self.assertEqual(self._hit(), "alpha-prof")

    def test_engine_only_stalled_keeps_engine_error(self):
        """仅停机引擎声明、无远程源 → 既有引擎态错误语义保留（503）。"""
        spec = engine_spec(fresh_port(), models=["demo-shared"])
        call(f"{self.gw.base_url}/admin/engines", "PUT",
             {"expected_revision": 0, "engines": {"e1": spec}})
        code, out = self._post()
        self.assertEqual(code, 503)
        self.assertEqual(out["error"], "engine_unavailable")

    def test_unknown_bare_name_no_route(self):
        code, out = self._post("ghost-model")
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "no_route")


# ---------- 4) profiles 进池候选 ----------

class PoolProfileCandidateTest(_GwBase):
    def setUp(self):
        super().setUp()
        self.stub = BodyStub({CHAT: ("json", (200, _OPENAI_OK))})
        self.stub.start()
        seed_upstreams(self.gw.root, {
            "prof-a": {"base_url": self.stub.base_url, "api_key": "pk",
                       "models": ["prof-model", "demo-shared"]}})

    def tearDown(self):
        self.stub.stop()
        super().tearDown()

    def _put_pool(self, candidates, **over):
        body = _pool(candidates=candidates, **over)
        return call(f"{self.gw.base_url}/admin/pools", "PUT",
                    {"expected_revision": 0, "pools": {"fabric-web": body}})

    def test_catalog_lists_profiles(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/catalog")
        self.assertEqual(code, 200, out)
        self.assertIn("profiles", out)
        entry = next(p for p in out["profiles"] if p["id"] == "prof-a")
        self.assertTrue(entry["enabled"])
        self.assertIn("prof-model", entry["models"])

    def test_pool_profile_candidate_accepted_and_forwarded(self):
        """profile 候选写入 200 + 选择转发：上游收到候选声明模型名。"""
        code, out = self._put_pool([_profile_cand("p1", 1, "prof-a", "prof-model")])
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 1)
        self.assertEqual(json.loads(self.stub.received[0]["body"]).get("model"),
                         "prof-model")
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "pool:p1")
        self.assertEqual(row["model"], "prof-model")

    def test_pool_profile_candidate_missing_model_not_ready(self):
        """候选模型不在 profile 声明内 → 不可就绪（no_ready_target）。"""
        code, out = self._put_pool([_profile_cand("p1", 1, "prof-a", "ghost")])
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["status"], "no_ready_target")

    def test_pool_profile_candidate_404_quarantines_target_fingerprint(self):
        """S3 双指纹衔接：profile 候选 404 → 仅 profile:<id>/<model> 目标键隔离，
        不连坐；下一请求冷却（cooldown）而非再打同一目标。"""
        stub404 = BodyStub({CHAT: ("json", (404, {"error": {"message": "nf"}}))})
        stub404.start()
        try:
            seed_upstreams(self.gw.root, {
                "prof-b": {"base_url": stub404.base_url, "api_key": "k",
                           "models": ["prof-model"]}})
            code, out = self._put_pool([_profile_cand("p1", 1, "prof-b", "prof-model")])
            self.assertEqual(code, 200, out)
            code, _ = call(f"{self.gw.base_url}{CHAT}", "POST",
                           {"model": "fabric-web", "messages": []})
            self.assertEqual(code, 404)
            code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                             {"model": "fabric-web", "messages": []})
            self.assertEqual(code, 503)
            self.assertEqual(out["status"], "no_ready_target")
            _, dry = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                          {"pool": "fabric-web", "protocol": "openai"})
            self.assertEqual(dry["decisions"][0]["reason"], "cooldown")
        finally:
            stub404.stop()

    def test_pool_profile_candidate_anthropic_via_bridge(self):
        """profile 候选 anthropic 入站 → openai 形端点经既有桥（直路由同判）。"""
        code, out = self._put_pool([_profile_cand("p1", 1, "prof-a", "prof-model")])
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}{MSG}", "POST",
                         {"model": "fabric-web", "messages": [], "max_tokens": 8})
        self.assertEqual(code, 200, out)
        self.assertEqual(self.stub.received[0]["path"], CHAT)


# ---------- 5) /v1/models 前缀消歧视图 ----------

class ModelsViewPrefixTest(_GwBase):
    def setUp(self):
        super().setUp()
        self.stub = BodyStub({CHAT: ("json", (200, _OPENAI_OK))})
        self.stub.start()
        seed_upstreams(self.gw.root, {
            "prof-a": {"base_url": self.stub.base_url, "api_key": "pk",
                       "models": ["demo-shared", "prof-only"]}})

    def tearDown(self):
        self.stub.stop()
        super().tearDown()

    def test_ambiguous_model_gets_prefixed_entries(self):
        """跨源同名（engine 声明 + profile 声明）：裸名 + <source>/ 前缀条目并存。"""
        spec = engine_spec(fresh_port(), models=["demo-shared"])
        call(f"{self.gw.base_url}/admin/engines", "PUT",
             {"expected_revision": 0, "engines": {"e1": spec}})
        code, out = call(f"{self.gw.base_url}/v1/models")
        self.assertEqual(code, 200, out)
        ids = {e["id"]: e for e in out["data"]}
        self.assertIn("demo-shared", ids)                     # 裸名保留（兼容）
        self.assertEqual(sorted(ids["demo-shared"]["sources"]),
                         ["engine", "profile"])
        self.assertIn("local/demo-shared", ids)               # 前缀消歧条目
        self.assertEqual(ids["local/demo-shared"]["sources"], ["engine"])
        self.assertIn("prof-a/demo-shared", ids)
        self.assertEqual(ids["prof-a/demo-shared"]["sources"], ["profile"])

    def test_unique_model_omits_prefix(self):
        """裸名唯一 → 省略前缀条目（既有消费方视图不膨胀）。"""
        code, out = call(f"{self.gw.base_url}/v1/models")
        self.assertEqual(code, 200, out)
        ids = {e["id"] for e in out["data"]}
        self.assertIn("prof-only", ids)
        self.assertNotIn("prof-a/prof-only", ids)


# ---------- 6) S4 安全评审四项（同 commit 处置） ----------

class AccountingSafetyTest(_GwBase):
    """client-supplied model 入账净化 + route 固定模板 + 可信记账维。

    回归钉双面：/api/requests 响应 与 requests.db SQLite 行。"""

    def setUp(self):
        super().setUp()
        self.stub = BodyStub({CHAT: ("json", (200, _OPENAI_OK))})
        self.stub.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-x": {"enabled": True,
                                     "openai_base": self.stub.base_url,
                                     "anthropic_base": None,
                                     "enabled_models": ["cloud-model"],
                                     "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub.stop()
        super().tearDown()

    def _post(self, model):
        return call(f"{self.gw.base_url}{CHAT}", "POST",
                    {"model": model, "messages": [{"role": "user", "content": "hi"}]})

    def test_sk_shaped_model_redacted_both_faces(self):
        """凭证形态 model（sk- 形）不进 telemetry：[redacted] 双面（API + SQLite）。"""
        code, _ = self._post("sk-probe9999999999")
        self.assertEqual(code, 404)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "[redacted]")
        self.assertEqual(_sqlite_model(self, self.gw), "[redacted]")

    def test_oversize_model_bounded_both_faces(self):
        """异常长 model 不进 telemetry：占位（DB 无超长值）双面。"""
        code, _ = self._post("m" * 4096)
        self.assertEqual(code, 404)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "[oversize_model]")
        self.assertEqual(_sqlite_model(self, self.gw), "[oversize_model]")

    def test_malformed_unicode_model_no_crash(self):
        """畸形 Unicode（孤代理）model：请求正常 404 收场、入账占位（不 500
        不阻断）；响应体可解析。"""
        code, out = self._post("\ud800bad")
        self.assertEqual(code, 404, out)
        self.assertEqual(out["error"], "no_route")
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "[invalid_model]")

    def test_pool_entry_route_template_and_trusted_model_column(self):
        """/pool 入口：route 列 = 固定模板（不带实际池名）；model 列 = 可信
        物理目标（final_target 同维）；客户端原 model 只作净化展示字段。"""
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0, "pools": {"fabric-web": _pool(
                             candidates=[{"id": "c1", "priority": 1, "kind": "cloud",
                                          "provider": "prov-x",
                                          "model_id": "cloud-model"}])}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/pool/web/v1/chat/completions",
                         "POST", {"model": "hardcoded-client-model", "messages": []})
        self.assertEqual(code, 200, out)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["route"], "/pool/{name}/v1/chat/completions")
        self.assertEqual(row["model"], "prov-x/cloud-model")   # 可信维=物理目标
        self.assertEqual(_sqlite_model(self, self.gw), "prov-x/cloud-model")
        s = row.get("pool_summary") or {}
        self.assertEqual(s.get("requested_model"), "hardcoded-client-model")
        self.assertEqual((s.get("final_target") or {}).get("provider"), "prov-x")

    def test_pool_entry_unknown_pool_no_client_model_in_column(self):
        """未知池：无已解析目标 → model 列 = 服务端派生池名，非客户端原串；
        route 列恒固定模板。"""
        code, out = call(f"{self.gw.base_url}/pool/nope/v1/chat/completions",
                         "POST", {"model": "spoofed-origin-model", "messages": []})
        self.assertEqual(code, 400)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["route"], "/pool/{name}/v1/chat/completions")
        self.assertEqual(row["model"], "fabric-nope")

    def test_pool_models_view_guard_uses_fixed_template(self):
        """GET /pool/<raw>/v1/models 401 异常账 model = 固定模板（不落原始名）。"""
        req = urllib.request.Request(
            f"{self.gw.base_url}/pool/secretname/v1/models")   # 无凭据
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                code = r.status
        except urllib.error.HTTPError as e:
            code = e.code
        self.assertEqual(code, 401)
        code, out = call(f"{self.gw.base_url}/api/anomalies?limit=10")
        models = [e.get("model") for e in out.get("events", [])]
        self.assertIn("/pool/{name}/v1/models", models)
        self.assertNotIn("/pool/secretname/v1/models", models)
