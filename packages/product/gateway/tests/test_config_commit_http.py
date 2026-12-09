# 块1 T2/T4 RED：多域同代提交（PUT /admin/config）+ 有效代一致性。
# 契约（定稿路线图 §1.2 块1）：
#   - 一次用户操作涉及的多域改动 = 一个受校验的提交；校验失败零部分写入；
#   - 保留各域 CAS（expected 按域）；旧单域 PUT 语义不变；
#   - 管理读与新请求同一有效代；在途请求保持原目标（不换 stub、不换凭据）；
#   - 不透明版本令牌（实例标识 + 变更域，不含秘密）。
# 全部端点/凭据合成（sk-test 前缀、回环 stub），脱敏红线。
import http.client
import json
import threading
import time
import unittest
import unittest.mock

from atlasfabric_gateway import config

from tests._harness import GatewayFixture, http_call, seed_upstreams
from tests._stub import StubUpstream

CHAT = "/v1/chat/completions"
KEY_A = "sk-test-inbound-a-000000000001"
KEY_B = "sk-test-inbound-b-000000000001"


def _revisions(base_url: str) -> dict:
    """三位 revision 快照（编辑者基线 / 冲突回执断言用）。"""
    out = {}
    for dom, path in (("profiles", "/admin/profiles"), ("bindings", "/admin/bindings"),
                      ("keys", "/admin/keys")):
        _c, view = http_call(base_url, "GET", path)
        out[dom] = view["revision"]
    return out


def _profile_candidate(key: str | None = None, model: str = "demo-model") -> dict:
    p = {"kind": "cloud", "models": [model], "credential_ref": None,
         "ingress": {"openai": True, "anthropic": True}, "enabled": True,
         "source": "user", "note": ""}
    if key is not None:
        p["key"] = key  # write-only 通道：明文进，落盘只存 ref
    return p


def _binding_candidate(base_url: str) -> dict:
    return {"openai_base_url": base_url, "host_scope": "this-host"}


def _commit(base_url: str, expected: dict, *, profiles=None, bindings=None, keys=None):
    body: dict = {"expected": expected}
    if profiles is not None:
        body["profiles"] = profiles
    if bindings is not None:
        body["bindings"] = bindings
    if keys is not None:
        body["keys"] = keys
    return http_call(base_url, "PUT", "/admin/config", body)


class CommitTestBase(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.stub_a = StubUpstream({CHAT: ("json", (200, {"id": "from-a", "choices": []}))})
        self.stub_b = StubUpstream({CHAT: ("json", (200, {"id": "from-b", "choices": []}))})
        self.stub_a.start()
        self.stub_b.start()
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY_A}], 0)
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub_a.base_url, "api_key": "sk-test-upstream-a",
                   "models": ["demo-model"]},
        })

    def tearDown(self):
        self.gw.stop()
        self.stub_a.stop()
        self.stub_b.stop()
        self.gw.cleanup()

    def post_chat(self, key: str) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=5)
        conn.request("POST", CHAT, body=json.dumps(
            {"model": "demo-model", "messages": []}).encode(), headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {key}",
        })
        resp = conn.getresponse()
        body = json.loads(resp.read())
        status = resp.status
        conn.close()
        return status, body

    def switch_to_b(self):
        """编辑者 1：u1 → stubB + 轮换上游凭据 + 轮换入场密钥（三域一次提交）。"""
        exp = _revisions(self.gw.base_url)
        status, out = _commit(
            self.gw.base_url, exp,
            profiles={"u1": _profile_candidate(key="sk-test-upstream-b")},
            bindings={"u1": _binding_candidate(self.stub_b.base_url)},
            keys=[{"id": "k1", "key": KEY_B}],
        )
        self.assertEqual(status, 200, out)
        return out


class CommitRouteAndRotateTest(CommitTestBase):
    def test_r1_route_switch_rotates_credentials_inflight_keeps_target(self):
        """R1 改路由并轮转测试凭据：保存后首个新请求命中新 stub（新凭据、新入场
        密钥），旧在途请求保持原目标与原凭据；旧入场密钥不再入场。"""
        # 在途请求：路由已在提交前读定（stubA 已收到头 = 快照已取）
        inflight_result: dict = {}

        def _bg():
            inflight_result["resp"] = self.post_chat(KEY_A)

        t = threading.Thread(target=_bg)
        t.start()
        deadline = time.monotonic() + 5
        while self.stub_a.hits(CHAT) < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(self.stub_a.hits(CHAT), 1)  # 在途请求已按旧代路由

        out = self.switch_to_b()

        t.join(timeout=5)
        self.assertEqual(inflight_result["resp"][0], 200)  # 在途按旧语义完成
        self.assertEqual(inflight_result["resp"][1]["id"], "from-a")
        # 在途请求转发用旧上游凭据（快照时代），不换目标不换凭据
        self.assertEqual(self.stub_a.header_of(CHAT, "authorization"), "Bearer sk-test-upstream-a")

        # 提交后首个新请求：新 stub + 新上游凭据 + 新入场密钥
        status, body = self.post_chat(KEY_B)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["id"], "from-b")
        self.assertEqual(self.stub_b.header_of(CHAT, "authorization"), "Bearer sk-test-upstream-b")
        # 旧入场密钥对新请求失效（吊销管入场），且不转发
        hits_before = self.stub_b.hits(CHAT)
        status, body = self.post_chat(KEY_A)
        self.assertEqual(status, 401)
        self.assertEqual(self.stub_b.hits(CHAT), hits_before)
        # 版本令牌：含实例标识，不含秘密
        self.assertTrue(out["config_version"].startswith(f"cfg-{out['instance']}-"))
        self.assertNotIn("sk-test", json.dumps(out))

    def test_r2_two_editors_same_generation_only_one_wins(self):
        """两位编辑者基于同一代竞争：后到者 409 零写入，有效路由不被旧草稿覆盖。"""
        exp = _revisions(self.gw.base_url)  # 两位编辑者读到同一代
        s1, _o1 = _commit(self.gw.base_url, exp,
                          bindings={"u1": _binding_candidate(self.stub_b.base_url)})
        self.assertEqual(s1, 200)
        # 编辑者 2 拿同一代基线提交自己的草稿（u1 → stubC 语义，用 stub_a 端点替代：
        # 草稿目标是"旧端点回写"——正是审计 B5 丢写形状）
        stale = _binding_candidate(self.stub_a.base_url)
        s2, o2 = _commit(self.gw.base_url, exp, bindings={"u1": stale})
        self.assertEqual(s2, 409)
        self.assertIn("current", o2)
        self.assertEqual(o2["current"]["bindings"], exp["bindings"] + 1)
        # 零部分写入：有效路由仍是编辑者 1 的落点（B），草稿从未生效
        self.stub_a.behavior = {CHAT: ("json", (200, {"id": "should-not-route-here"}))}
        status, body = self.post_chat(KEY_A)
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], "from-b")
        self.assertEqual(self.stub_b.hits(CHAT), 1)
        _c, view = http_call(self.gw.base_url, "GET", "/admin/bindings")
        self.assertEqual(view["bindings"]["u1"]["openai_base_url"], self.stub_b.base_url)

    def test_r3_second_domain_invalid_zero_partial_write(self):
        """第二域校验失败：整笔提交 400，第一域改动不得落盘（无半代）。"""
        exp = _revisions(self.gw.base_url)
        profs = {"u1": _profile_candidate(key="sk-test-upstream-b")}
        bad_bindings = {"u1": {"host_scope": "this-host"}}  # 缺 openai_base_url
        status, out = _commit(self.gw.base_url, exp, profiles=profs, bindings=bad_bindings)
        self.assertEqual(status, 400)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(out["issues"])
        # 零部分写入：profiles revision 未动、凭据未轮换、有效视图仍旧代
        _c, pview = http_call(self.gw.base_url, "GET", "/admin/profiles")
        self.assertEqual(pview["revision"], exp["profiles"])
        status, body = self.post_chat(KEY_A)
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], "from-a")
        self.assertEqual(self.stub_a.header_of(CHAT, "authorization"), "Bearer sk-test-upstream-a")

    def test_r3b_cross_domain_dangling_binding_rejected(self):
        """跨域校验：candidate bindings 引用 candidate/current profiles 之外的 id → 拒。"""
        exp = _revisions(self.gw.base_url)
        status, out = _commit(
            self.gw.base_url, exp,
            profiles={"u1": _profile_candidate()},
            bindings={"u1": _binding_candidate(self.stub_b.base_url),
                      "ghost": _binding_candidate(self.stub_a.base_url)},
        )
        self.assertEqual(status, 400)
        self.assertEqual(out["error"], "invalid_config")
        _c, pview = http_call(self.gw.base_url, "GET", "/admin/profiles")
        self.assertEqual(pview["revision"], exp["profiles"])  # 零写入

    def test_r4_admin_reads_share_generation_with_commit(self):
        """管理读与新请求同一有效代：提交回执、三个域 GET、版本端点同 config_version。"""
        out = self.switch_to_b()
        cv = out["config_version"]
        _c, pview = http_call(self.gw.base_url, "GET", "/admin/profiles")
        _c, bview = http_call(self.gw.base_url, "GET", "/admin/bindings")
        _c, kview = http_call(self.gw.base_url, "GET", "/admin/keys")
        self.assertEqual(pview["config_version"], cv)
        self.assertEqual(bview["config_version"], cv)
        self.assertEqual(kview["config_version"], cv)
        status, meta = http_call(self.gw.base_url, "GET", "/admin/config/version")
        self.assertEqual(status, 200)
        self.assertEqual(meta["config_version"], cv)
        self.assertEqual(meta["instance"], out["instance"])
        # 未提交时令牌不变（轻量轮询基础：版本没变不取正文）
        status, meta2 = http_call(self.gw.base_url, "GET", "/admin/config/version")
        self.assertEqual(meta2["config_version"], cv)

    def test_r5_old_single_domain_puts_unchanged_and_subset_commit(self):
        """旧 API 兼容：单域 PUT 语义不变；组合提交允许子集（只换 keys，
        expected 也只带该域——未提交域不受他人无关变更牵连）。"""
        exp = _revisions(self.gw.base_url)
        # 单域 PUT（旧形）：bindings 全量替换照常可用
        status, _o = http_call(self.gw.base_url, "PUT", "/admin/bindings",
                               {"expected_revision": exp["bindings"],
                                "bindings": {"u1": _binding_candidate(self.stub_b.base_url)}})
        self.assertEqual(status, 200)
        # 子集组合提交：只换 keys（入场凭据轮换），不带 profiles/bindings
        status, out = _commit(self.gw.base_url, {"keys": exp["keys"]},
                              keys=[{"id": "k1", "key": KEY_B}])
        self.assertEqual(status, 200, out)
        self.assertEqual(out["revisions"]["bindings"], exp["bindings"] + 1)
        status, body = self.post_chat(KEY_B)
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], "from-b")  # 端点 = 前面单域 PUT 的落点（stubB）
        self.assertEqual(self.stub_b.header_of(CHAT, "authorization"), "Bearer sk-test-upstream-a")
        # 旧入场密钥对新请求失效
        status, _b = self.post_chat(KEY_A)
        self.assertEqual(status, 401)

    def test_r6_per_domain_cas_in_multi_domain_commit(self):
        """保留各域 CAS：多域提交中只有 bindings 域 stale → 409 且 profiles
        域改动同样不落盘（零写入），凭据未轮换。"""
        exp = _revisions(self.gw.base_url)
        # 编辑者 1：只换端点（u1 → stubB）
        status, _o = _commit(self.gw.base_url,
                             {"bindings": exp["bindings"]},
                             bindings={"u1": _binding_candidate(self.stub_b.base_url)})
        self.assertEqual(status, 200)
        # 编辑者 2 拿旧代提交 profiles（轮换凭据）+ bindings（回写旧端点草稿）
        status, out = _commit(
            self.gw.base_url, exp,
            profiles={"u1": _profile_candidate(key="sk-test-upstream-b")},
            bindings={"u1": _binding_candidate(self.stub_a.base_url)},
        )
        self.assertEqual(status, 409)
        self.assertEqual(out["current"]["bindings"], exp["bindings"] + 1)
        # 零写入：profiles revision 未动、凭据未轮换（旧凭据照旧转发）
        _c, pview = http_call(self.gw.base_url, "GET", "/admin/profiles")
        self.assertEqual(pview["revision"], exp["profiles"])
        status, body = self.post_chat(KEY_A)
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], "from-b")
        self.assertEqual(self.stub_b.header_of(CHAT, "authorization"), "Bearer sk-test-upstream-a")

    def test_r7_deleted_profile_rejects_dangling_binding(self):
        """评审收紧（T2-c 终审）：profiles 全量替换语义下 candidate 里没有的
        id = 删除——bindings 不得再引用被删 profile（current∪candidate 并集
        语义会放过此形态并留下悬挂 binding）。整笔 400 零写入；同时摘除
        binding 的合法形态照常 200。"""
        # 先同代提交加入 u2（profiles+bindings）
        exp = _revisions(self.gw.base_url)
        status, _o = _commit(
            self.gw.base_url, exp,
            profiles={"u1": _profile_candidate(),
                      "u2": _profile_candidate(model="demo-model-u2")},
            bindings={"u1": _binding_candidate(self.stub_a.base_url),
                      "u2": _binding_candidate(self.stub_b.base_url)},
        )
        self.assertEqual(status, 200)
        # 删除 u2（profiles 不含 u2）而 bindings 仍引用 → 400 零写入
        exp2 = _revisions(self.gw.base_url)
        status, out = _commit(
            self.gw.base_url, exp2,
            profiles={"u1": _profile_candidate()},
            bindings={"u1": _binding_candidate(self.stub_a.base_url),
                      "u2": _binding_candidate(self.stub_b.base_url)},
        )
        self.assertEqual(status, 400)
        self.assertTrue(any("u2" in i for i in out["issues"]))
        self.assertEqual(_revisions(self.gw.base_url), exp2)  # 零写入
        # 合法对照：删除 u2 且同代摘除其 binding → 200
        exp3 = _revisions(self.gw.base_url)
        status, _o = _commit(
            self.gw.base_url, exp3,
            profiles={"u1": _profile_candidate()},
            bindings={"u1": _binding_candidate(self.stub_a.base_url)},
        )
        self.assertEqual(status, 200)
        _c, bview = http_call(self.gw.base_url, "GET", "/admin/bindings")
        self.assertNotIn("u2", bview["bindings"])


class SecurityReviewFollowupsTest(CommitTestBase):
    """安全评审追补（块1 T2 复审两项）：
    F1 引用完整性——bindings 未提交的 profiles 删除同样不得留悬挂 binding
    （现行实现只在 bindings 提交时终审，docstring 承诺与实现不符），
    单域 profiles PUT 同则；F2 半代——外部直改令后续域 CAS 冲突时，
    已写域回滚、整笔仍零痕迹（409 声称整笔作废就必须真的零写入）。"""

    def _add_u2(self):
        exp = _revisions(self.gw.base_url)
        status, out = _commit(
            self.gw.base_url, exp,
            profiles={"u1": _profile_candidate(),
                      "u2": _profile_candidate(model="demo-model-u2")},
            bindings={"u1": _binding_candidate(self.stub_a.base_url),
                      "u2": _binding_candidate(self.stub_b.base_url)},
        )
        self.assertEqual(status, 200, out)

    def test_f1_profiles_only_delete_rejects_when_bindings_remain(self):
        """F1：bindings 未提交而 profiles 提交删除仍被现有 bindings 引用的
        profile → 400 零写入（现行实现返回 200 留悬挂 binding）。"""
        self._add_u2()
        exp = _revisions(self.gw.base_url)
        status, out = _commit(
            self.gw.base_url, exp,
            profiles={"u1": _profile_candidate()},  # 删除 u2；bindings 未提交
        )
        self.assertEqual(status, 400, out)
        self.assertTrue(any("u2" in i for i in out["issues"]))
        self.assertEqual(_revisions(self.gw.base_url), exp)  # 零写入

    def test_f1b_single_domain_profiles_delete_rejects_when_bindings_remain(self):
        """F1 同则（旧 API）：PUT /admin/profiles 全量替换删除仍被 bindings
        引用的 profile → 400 零写入（删除须先摘 binding，或改用组合提交
        同代完成）。"""
        self._add_u2()
        exp = _revisions(self.gw.base_url)
        status, out = http_call(
            self.gw.base_url, "PUT", "/admin/profiles",
            {"expected_revision": exp["profiles"],
             "profiles": {"u1": _profile_candidate()}})
        self.assertEqual(status, 400, out)
        self.assertTrue(any("u2" in i for i in out["issues"]))
        self.assertEqual(_revisions(self.gw.base_url), exp)  # 零写入

    def test_f2_late_domain_conflict_rolls_back_written_domains(self):
        """F2：三域提交中途被外部直改抢先（bindings 合法外部改动令处理器
        CAS 冲突）→ 整笔作废且已写域回滚，零半代痕迹：profiles/keys 回到
        提交前 revision，外部 bindings 改动保留，路由与凭据不变。
        （F2 前写序 keys→profiles→bindings 下 keys/profiles 已落盘且无回滚
        → RED。）"""
        self._add_u2()
        pre = _revisions(self.gw.base_url)
        _c, pre_prof = http_call(self.gw.base_url, "GET", "/admin/profiles")
        real_wb = config.write_bindings

        def racing(root, bindings, expected):
            # 外部编辑者在预检后、bindings 落笔前抢先：合法 no-op 改动 bump revision
            real_wb(root, {"u1": _binding_candidate(self.stub_a.base_url),
                           "u2": _binding_candidate(self.stub_b.base_url)}, expected)
            return real_wb(root, bindings, expected)  # stale → RevisionConflict

        with unittest.mock.patch.object(config, "write_bindings", racing):
            status, out = _commit(
                self.gw.base_url, pre,
                profiles={"u1": _profile_candidate(key="sk-test-upstream-b")},
                bindings={"u1": _binding_candidate(self.stub_b.base_url)},
                keys=[{"id": "k1", "key": KEY_B}],
            )
        self.assertEqual(status, 409, out)
        post = _revisions(self.gw.base_url)
        _c, post_prof = http_call(self.gw.base_url, "GET", "/admin/profiles")
        # 已写域内容回滚（回滚是 CAS 写，revision 合法前进——消耗过的代不可复用）
        self.assertEqual(post_prof["profiles"], pre_prof["profiles"])
        self.assertEqual(post["keys"], pre["keys"])  # 未写域原位
        self.assertEqual(post["bindings"], pre["bindings"] + 1)  # 外部改动保留
        # 凭据与路由零半代痕迹：k1 明文仍 KEY_A，路由仍 stubA
        st, body = self.post_chat(KEY_A)
        self.assertEqual(st, 200)
        self.assertEqual(body["id"], "from-a")


if __name__ == "__main__":
    unittest.main()
