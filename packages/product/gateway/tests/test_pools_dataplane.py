# 块4 T5 RED：数据面池分支——fabric-* 先于 engine/upstream/cloud 三级判定。
#   D5：unknown_pool 400（唯一数据面可观测变化）；select 错误 → 503 结构化码；
#   实发经 run_attempts 动作表（连接失败切换 / first_only 不切换）；
#   pool_summary v1 入请求账（recent() 透出）。
import email.utils
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config
from atlasfabric_gateway import proxy as proxy_mod
from atlasfabric_gateway import server as server_mod
from tests._harness import GatewayFixture, engine_spec, fresh_port
from tests.test_bridge_http import CHAT, KEY, MSG, BodyStub, call
from tests.test_pools_config import _pool


def _cloud(cid, priority, provider, model_id="cloud-model"):
    return {"id": cid, "priority": priority, "kind": "cloud",
            "provider": provider, "model_id": model_id}


def _latest_row(tc, gw):
    """最新记账行（2s 轮询；PoolDataPlaneTest/PoolLocalCandidateTest 共用）。"""
    deadline = time.time() + 2.0
    while True:
        code, out = call(f"{gw.base_url}/api/requests?limit=1")
        rows = out.get("requests") or []
        if rows:
            return rows[0]
        if time.time() >= deadline:
            tc.fail("记账行 2s 内未出现")
        time.sleep(0.05)


def _call_hdrs(url, body=None):
    """带响应头的推理调用（Retry-After 断言用）：返回 (status, obj, headers)。"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST")
    if data:
        req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {KEY}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read()), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), dict(e.headers)


class _ModelRouteStub:
    """按请求体 model 分流的桩上游（S3 404 目标隔离用）：dead_model → 404，
    其余 → 200 OK。记录收到的 model 序列供断言。"""

    def __init__(self, dead_model):
        self.dead_model = dead_model
        self.received = []
        self._srv = None

    @property
    def base_url(self):
        host, port = self._srv.server_address[:2]
        return f"http://{host}:{port}"

    def start(self):
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(
                    int(self.headers.get("Content-Length", 0) or 0))
                try:
                    model = (json.loads(body) or {}).get("model")
                except json.JSONDecodeError:
                    model = None
                outer.received.append(model)
                if model == outer.dead_model:
                    self.send_response(404)
                    payload = json.dumps(
                        {"error": {"message": "model not found"}}).encode()
                else:
                    self.send_response(200)
                    payload = json.dumps(_UPSTREAM_OK).encode()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._srv.daemon_threads = True
        threading.Thread(target=self._srv.serve_forever,
                         daemon=True).start()

    def stop(self):
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()


_UPSTREAM_OK = {"id": "chatcmpl-p1", "model": "cloud-model",
                "choices": [{"finish_reason": "stop",
                             "message": {"role": "assistant",
                                         "content": "pool-ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2}}


class PoolDataPlaneTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub.start()
        self.stub401 = BodyStub({CHAT: ("json",
                                        (401, {"error": {"message": "denied"}}))})
        self.stub401.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-401": {"enabled": True,
                             "openai_base": self.stub401.base_url,
                             "anthropic_base": None,
                             "enabled_models": ["cloud-model"],
                             "model_specs": {}, "aliases": {}},
                "prov-401b": {"enabled": True,
                              "openai_base": self.stub401.base_url,
                              "anthropic_base": None,
                              "enabled_models": ["cloud-model"],
                              "model_specs": {}, "aliases": {}},
                # S3 起连接失败计熔断 streak（进程级共享）——各用例独立指纹
                # 不串扰（prov-401b 先例同判）
                "prov-dead-failover": {"enabled": True,
                                       "openai_base": "http://127.0.0.1:1",
                                       "anthropic_base": None,
                                       "enabled_models": ["cloud-model"],
                                       "model_specs": {}, "aliases": {}},
                "prov-dead-physcol": {"enabled": True,
                                      "openai_base": "http://127.0.0.1:1",
                                      "anthropic_base": None,
                                      "enabled_models": ["cloud-model"],
                                      "model_specs": {}, "aliases": {}},
                "prov-dead-unavail": {"enabled": True,
                                      "openai_base": "http://127.0.0.1:1",
                                      "anthropic_base": None,
                                      "enabled_models": ["cloud-model"],
                                      "model_specs": {}, "aliases": {}},
                "prov-dead-firstonly": {"enabled": True,
                                        "openai_base": "http://127.0.0.1:1",
                                        "anthropic_base": None,
                                        "enabled_models": ["cloud-model"],
                                        "model_specs": {}, "aliases": {}},
                "prov-ok": {"enabled": True,
                            "openai_base": self.stub.base_url,
                            "anthropic_base": None,
                            "enabled_models": ["cloud-model"],
                            "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub.stop()
        self.stub401.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, pools, expected_revision=0):
        return call(f"{self.gw.base_url}/admin/pools", "PUT",
                    {"expected_revision": expected_revision, "pools": pools})

    def _latest(self):
        return _latest_row(self, self.gw)

    def test_dry_run_shows_cooldown_after_failure(self):
        """评审 F-1：传输失败冷却须呈现于 dry-run 决策表（此前四处调用
        未注入 cooling_fingerprints，决策表永不出现 cooldown）。"""
        self._put({"fabric-pf": _pool(candidates=[
            _cloud("c1", 1, "prov-401", "cloud-model"),
            _cloud("c2", 2, "prov-ok", "cloud-model")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-pf", "messages": []})
        self.assertEqual(code, 200, out)  # 401 冷却后按序切 c2 成功
        _, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                      {"pool": "fabric-pf", "protocol": "openai"})
        reasons = {d["candidate_id"]: d["reason"] for d in out["decisions"]}
        self.assertEqual(reasons["c1"], "cooldown")
        self.assertEqual(reasons["c2"], "ok")

    def test_first_only_cooled_head_fallback_disabled(self):
        """评审 F-1/B4-10 口径端到端：first_only 链首冷却 → 503
        fallback_disabled（此前选择层判 ok → 准入层拒绝 → pool_unavailable）。"""
        self._put({"fabric-fo": _pool(strategy="first_only", candidates=[
            _cloud("c1", 1, "prov-401b", "cloud-model")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-fo", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["status"], "pool_unavailable")  # 首请求：无冷却，尝试后失败
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-fo", "messages": []})
        self.assertEqual(code, 503)
        # 次请求：首请求 401 已给 cloud:prov-401b 上冷却 → 选择层排除链首
        #（独立指纹：CooldownStore 进程级共享，不与他用例串扰）
        self.assertEqual(out["status"], "fallback_disabled")

    def test_unknown_pool_400(self):
        """D5 RED：fabric-* 无池命中 → 400 unknown_pool（唯一数据面行为变化）。"""
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-nope", "messages": [{"role": "user",
                                                                "content": "hi"}]})
        self.assertEqual(code, 400)
        self.assertEqual(out["status"], "unknown_pool")
        row = self._latest()
        self.assertEqual(row["error"], "unknown_pool")

    def test_direct_route_unaffected(self):
        """直路由回归钉：非 fabric- 模型未声明 → 404 no_route（现状不变）。"""
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "never-declared", "messages": []})
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "no_route")

    def test_pool_disabled_503(self):
        self._put({"fabric-web": _pool(enabled=False, candidates=[
            _cloud("c1", 1, "prov-ok")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["status"], "pool_disabled")

    def test_no_ready_target_503(self):
        """候选模型不在 provider 启用清单 → cloud_model_missing → no_ready_target。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "prov-ok", model_id="not-enabled")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["status"], "no_ready_target")

    def test_first_only_fallback_disabled_distinct(self):
        """WS2（选择时）：first_only 链首候选未就绪（cloud_model_missing）→
        fallback_disabled（与 no_ready_target 可区分——「回退已关、首选不可用」
        明示）。转发期连接失败属动作表域 → pool_unavailable（IF 同口径）。"""
        self._put({"fabric-web": _pool(strategy="first_only", candidates=[
            _cloud("c1", 1, "prov-ok", model_id="not-enabled")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["status"], "fallback_disabled")

    def test_failover_hits_healthy_candidate(self):
        """实发：c1 连接失败 → 动作表切换 → c2 命中 stub；账本 upstream=池:候选，
        pool_summary v1 计数与动作表一致。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "prov-dead-failover"),
            _cloud("c2", 2, "prov-ok")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": [{"role": "user",
                                                               "content": "hi"}]})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["choices"][0]["message"]["content"], "pool-ok")
        row = self._latest()
        self.assertEqual(row["status"], 200)
        self.assertEqual(row["upstream"], "pool:c2")
        s = row.get("pool_summary") or {}
        self.assertEqual(s.get("attempt_count"), 2)
        self.assertEqual(s.get("fallback_count"), 1)
        self.assertEqual(s.get("outcome"), "ok")
        self.assertEqual(s.get("requested_model"), "fabric-web")
        # 上游错误体原文不入摘要（C1）
        self.assertNotIn("refused", str(s))

    def test_request_log_model_column_records_physical_target(self):
        """A-PS3（R-T9-2，IF 终审 #15 同构）：池请求账 model 列记物理目标——
        云候选按 provider/model_id provider 形态（AF 无独立 cloud_provider 列，
        与选择器 cloud_models 同形）、by_model 聚合与费用归属按物理模型计价；
        逻辑池名保留在 pool_summary.requested_model 与 upstream=pool:<candidate_id>
        （既有承载不动）。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "prov-dead-physcol", "cloud-model"),
            _cloud("c2", 2, "prov-ok", "cloud-model")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": [{"role": "user",
                                                               "content": "hi"}]})
        self.assertEqual(code, 200, out)
        row = self._latest()
        self.assertEqual(row["model"], "prov-ok/cloud-model")
        self.assertEqual(row["upstream"], "pool:c2")
        s = row.get("pool_summary") or {}
        self.assertEqual(s.get("requested_model"), "fabric-web")
        self.assertEqual((s.get("final_target") or {}).get("provider"), "prov-ok")

    def test_pool_unavailable_model_column_stays_logical(self):
        """A-PS3：无 admitted 候选（pool_unavailable）回落逻辑池名（IF
        _send_pool_error_* 同构——物理身份无从谈起，逻辑名即诊断主体）。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "prov-dead-unavail", "cloud-model")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        row = self._latest()
        self.assertEqual(row["model"], "fabric-web")
        self.assertEqual(row["upstream"], "pool:c1")

    def test_pool_cloud_candidate_sends_user_agent(self):
        """A-B1（块6 T9，D3-6）：池云候选同属云出口——IF forward_to_cloud
        恒带显式 UA（suppress 池模式同一组装），缺 UA 同样暴露于云入口
        边缘 CDN 客户端签名封禁。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "prov-ok", "cloud-model")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 1)
        self.assertEqual(self.stub.received[0]["headers"].get("user-agent"),
                         server_mod.CLOUD_USER_AGENT)

    def test_first_only_does_not_switch(self):
        self._put({"fabric-web": _pool(strategy="first_only", candidates=[
            _cloud("c1", 1, "prov-dead-firstonly"),
            _cloud("c2", 2, "prov-ok")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["status"], "pool_unavailable")
        self.assertEqual(self.stub.received, [])  # c2 未被尝试（不切换）


class PoolAnthropicBaseConventionTest(unittest.TestCase):
    """A-B11（块6 T9，IF forwarder.py:375-379 同构）：池云候选 anthropic base
    双约定——尾带 /v1（预设惯例）→ 拼 /messages；裸 base（用户照抄厂商文档）
    → 拼 /v1/messages（Anthropic SDK 惯例）。无条件拼 /messages 对裸 base
    拼出错误 URL（与直路同病）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub({"/messages": ("json", (200, _POOL_ANTH_MSG)),
                              "/v1/messages": ("json", (200, _POOL_ANTH_MSG))})
        self.stub.start()

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _seed_and_post(self, anthropic_base):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-ab": {"enabled": True,
                            "openai_base": None,
                            "anthropic_base": anthropic_base,
                            "enabled_models": ["cloud-model"],
                            "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-ab": _pool(candidates=[
                              _cloud("c1", 1, "prov-ab", "cloud-model")])}})
        self.assertEqual(code, 200, out)
        return call(f"{self.gw.base_url}{MSG}", "POST",
                    {"model": "fabric-ab", "max_tokens": 16,
                     "messages": [{"role": "user", "content": "hi"}]})

    def test_bare_base_appends_v1_messages(self):
        code, out = self._seed_and_post(self.stub.base_url)  # 裸 base
        self.assertEqual(code, 200, out)
        # RED：现状无条件拼 /messages——裸 base 应拼 /v1/messages
        self.assertEqual(self.stub.received[0]["path"], "/v1/messages")

    def test_v1_suffixed_base_appends_messages(self):
        code, out = self._seed_and_post(self.stub.base_url + "/v1")
        self.assertEqual(code, 200, out)
        # 线缆路径恒 /v1/messages（prefix 携带 /v1 + 拼 /messages）——钉不出现
        # /v1/v1 双前缀（test_cloud_http 同款契约）
        self.assertEqual(self.stub.received[0]["path"], "/v1/messages")


class PoolTimeoutPropagationTest(unittest.TestCase):
    """A-B2（块6 T9；IF proxy/chat_handlers.py:472-490 终审 #7 同构）：池路径
    把剩余预算传导为传输 socket 超时（pre-commit 界面），committed 后
    post-commit idle 独立（max(remaining, LOCAL_STREAM_IDLE_TIMEOUT=300)）。
    固定 610s 下池 deadline 可被单次传输超限且无解耦（D3-7 缺口本体）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-ok": {"enabled": True,
                            "openai_base": self.stub.base_url,
                            "anthropic_base": None,
                            "enabled_models": ["cloud-model"],
                            "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-pf": _pool(candidates=[
                              _cloud("c1", 1, "prov-ok", "cloud-model")])}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def test_remaining_propagates_as_socket_timeout_and_idle_relaxed(self):
        captured = {}
        orig = proxy_mod.forward

        def spy(base_url, path, body, headers, **kw):
            captured.update(kw)
            captured["path"] = path
            return orig(base_url, path, body, headers, **kw)

        proxy_mod.forward = spy
        try:
            code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                             {"model": "fabric-pf", "messages": []})
        finally:
            proxy_mod.forward = orig
        self.assertEqual(code, 200, out)
        # pre-commit：剩余预算（deadline 60s，扣除受理毫秒）作为 socket 超时下发
        self.assertIn("timeout", captured)  # RED：池转发从不传 timeout（固定 610s）
        self.assertGreater(captured["timeout"], 50.0)
        self.assertLessEqual(captured["timeout"], 60.0)
        # committed 后：post-commit idle 独立 = max(remaining, 300)
        self.assertEqual(captured.get("post_commit_idle"), 300.0)  # RED：缺参
        self.assertEqual(captured["path"], CHAT)


class PoolRetryAfterDateTest(unittest.TestCase):
    """A-B4（块6 T9，IF forwarder.py:82-105 终审 #12 同构）：HTTP-date 形
    Retry-After 正确解析——date=+120s 解析为 120s > 30s 上限 → 不等待直接切
    下一候选。date 形若被当缺失（float(int(...)) 静默丢弃）→ 默认 10s 等待后
    同目标重试：A 桩计数为 2 且耗时 ≈10s，两种劣化路径均被本断言排除。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub429 = BodyStub({CHAT: ("jsonh", (429, {"error": {"message": "quota"}},
                                                 {"Retry-After": email.utils.formatdate(
                                                     time.time() + 120, usegmt=True)}))})
        self.stub429.start()
        self.stub_ok = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub_ok.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-429date": {"enabled": True,
                                 "openai_base": self.stub429.base_url,
                                 "anthropic_base": None,
                                 "enabled_models": ["cloud-model"],
                                 "model_specs": {}, "aliases": {}},
                "prov-ok": {"enabled": True,
                            "openai_base": self.stub_ok.base_url,
                            "anthropic_base": None,
                            "enabled_models": ["cloud-model"],
                            "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-ra": _pool(candidates=[
                              _cloud("c1", 1, "prov-429date", "cloud-model"),
                              _cloud("c2", 2, "prov-ok", "cloud-model")])}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.stub429.stop()
        self.stub_ok.stop()
        self.gw.stop()
        self.gw.cleanup()

    def test_http_date_over_cap_switches_immediately(self):
        t0 = time.monotonic()
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-ra", "messages": []})
        elapsed = time.monotonic() - t0
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub429.received), 1)  # 不等待、不同目标重试
        self.assertLess(elapsed, 5.0,
                        f"耗时 {elapsed:.1f}s——date 形被当缺失走了默认 10s 等待")
        self.assertEqual(len(self.stub_ok.received), 1)  # 切至 c2 成功

    def test_http_date_beyond_clamp_still_switches(self):
        """评审 fail-open 处置：date=+2h（>3600 钳界）钳到 3600 → 仍立即切
        候选；不得折成 None 走默认 10s 同目标重试（A 桩计数 2 / 耗时 ≈10s）。"""
        self.stub429.behavior = {CHAT: ("jsonh", (429, {"error": {"message": "quota"}},
                                                {"Retry-After": email.utils.formatdate(
                                                    time.time() + 7200, usegmt=True)}))}
        t0 = time.monotonic()
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-ra", "messages": []})
        elapsed = time.monotonic() - t0
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub429.received), 1)  # 不打回限流上游
        self.assertLess(elapsed, 5.0, f"耗时 {elapsed:.1f}s——超长 date 折成了默认等待")


class PoolIncompatibleSignalTest(unittest.TestCase):
    """A-B5（块6 T9；IF dispatch.py@35aeb10:60,627-634 同构；池 SDD R4）：
    池转发收 400 且 body error.code ∈ 能力不匹配集（parallel_tool_use 类）→
    incompatible 信号 → 切下一候选、不冷却端点。其他 400（无 code / 不在集内）
    维持「终止不回退」既有语义（spec §6.2 不回退类不动）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub_ptu = BodyStub({CHAT: ("json", (400, {
            "error": {"code": "parallel_tool_use_not_supported",
                      "message": "ptu unsupported"}}))})
        self.stub_other = BodyStub({CHAT: ("json", (400, {
            "error": {"code": "context_length_exceeded",
                      "message": "ctx too long"}}))})
        self.stub_plain = BodyStub({CHAT: ("json", (400, {
            "error": {"message": "bad request without code"}}))})
        self.stub_ok = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        for s in (self.stub_ptu, self.stub_other, self.stub_plain, self.stub_ok):
            s.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-ptu": {"enabled": True,
                             "openai_base": self.stub_ptu.base_url,
                             "anthropic_base": None,
                             "enabled_models": ["cloud-model"],
                             "model_specs": {}, "aliases": {}},
                "prov-other": {"enabled": True,
                               "openai_base": self.stub_other.base_url,
                               "anthropic_base": None,
                               "enabled_models": ["cloud-model"],
                               "model_specs": {}, "aliases": {}},
                "prov-plain": {"enabled": True,
                               "openai_base": self.stub_plain.base_url,
                               "anthropic_base": None,
                               "enabled_models": ["cloud-model"],
                               "model_specs": {}, "aliases": {}},
                "prov-ok": {"enabled": True,
                            "openai_base": self.stub_ok.base_url,
                            "anthropic_base": None,
                            "enabled_models": ["cloud-model"],
                            "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        for s in (self.stub_ptu, self.stub_other, self.stub_plain, self.stub_ok):
            s.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, first_provider):
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-inc": _pool(candidates=[
                              _cloud("c1", 1, first_provider, "cloud-model"),
                              _cloud("c2", 2, "prov-ok", "cloud-model")])}})
        self.assertEqual(code, 200, out)

    def test_incompatible_400_switches_without_cooldown(self):
        self._put("prov-ptu")
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-inc", "messages": []})
        self.assertEqual(code, 200, out)  # RED：无信号 → 400 终止整池
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "pool:c2")
        s = row.get("pool_summary") or {}
        self.assertEqual(s.get("fallback_count"), 1)
        self.assertEqual(s["attempts"][0]["error"], "upstream_400")
        # 不冷却端点：dry-run 决策表 c1 仍 ok（401/403 类才会 cooldown）
        _, dry = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                      {"pool": "fabric-inc", "protocol": "openai"})
        reasons = {d["candidate_id"]: d["reason"] for d in dry["decisions"]}
        self.assertEqual(reasons["c1"], "ok")
        # 不冷却实证：第二请求仍先打 c1（再失败再切）
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-inc", "messages": []})
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub_ptu.received), 2)

    def test_other_400_code_terminates_no_fallback(self):
        """不在判定集的 error.code（context_length 类）= 真实畸形请求 → 终止。"""
        self._put("prov-other")
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-inc", "messages": []})
        self.assertEqual(code, 400)
        self.assertEqual(len(self.stub_ok.received), 0)  # 未触达 c2

    def test_400_without_error_code_terminates(self):
        self._put("prov-plain")
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-inc", "messages": []})
        self.assertEqual(code, 400)
        self.assertEqual(len(self.stub_ok.received), 0)


class PoolErrorContractTest(unittest.TestCase):
    """A-PS1/A-PS2（块6 T9；IF dispatch.py@35aeb10:47-58,249-256,373-392 同构）：
    池错误信封按入站协议成形——/v1/messages 回 Anthropic error 信封
    （{"type","error":{type,message}}）、openai 入口回 {"error","status"} 形；
    503 类（pool_disabled/no_ready_target/fallback_disabled/pool_unavailable）
    附 Retry-After: 10；no_compatible_target 归位 400（IF _ERROR_CONTRACT 同值，
    非 503——请求形状/协议对该池结构性无解）；unknown_pool AF=400 为 D5 在案
    有意差异（IF=404），信封仍按协议成形。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub_ok = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub_ok.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-ok": {"enabled": True,
                            "openai_base": self.stub_ok.base_url,
                            "anthropic_base": None,
                            "enabled_models": ["cloud-model"],
                            "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub_ok.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, pools):
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0, "pools": pools})
        self.assertEqual(code, 200, out)

    def test_anthropic_unknown_pool_envelope(self):
        status, out, hdrs = _call_hdrs(
            f"{self.gw.base_url}{MSG}",
            {"model": "fabric-nope", "max_tokens": 8,
             "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 400)  # D5 在案有意差异（IF=404）
        self.assertEqual(out, {"type": "error",
                               "error": {"type": "not_found_error",
                                         "message": "Unknown logical model: "
                                                    "fabric-nope"}})
        self.assertNotIn("Retry-After", hdrs)

    def test_openai_unknown_pool_shape(self):
        status, out, hdrs = _call_hdrs(
            f"{self.gw.base_url}{CHAT}", {"model": "fabric-nope", "messages": []})
        self.assertEqual(status, 400)
        self.assertEqual(out["status"], "unknown_pool")
        self.assertEqual(out["error"], "Unknown logical model: fabric-nope")
        self.assertNotIn("Retry-After", hdrs)

    def test_anthropic_select_error_envelope_and_retry_after(self):
        self._put({"fabric-web": _pool(enabled=False, candidates=[
            _cloud("c1", 1, "prov-ok")])})
        status, out, hdrs = _call_hdrs(
            f"{self.gw.base_url}{MSG}",
            {"model": "fabric-web", "max_tokens": 8,
             "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 503)
        self.assertEqual(out["type"], "error")
        self.assertEqual(out["error"]["type"], "overloaded_error")
        self.assertIn("No eligible target", out["error"]["message"])
        self.assertEqual(hdrs.get("Retry-After"), "10")  # A-PS2

    def test_openai_select_error_shape_and_retry_after(self):
        self._put({"fabric-web": _pool(enabled=False, candidates=[
            _cloud("c1", 1, "prov-ok")])})
        status, out, hdrs = _call_hdrs(
            f"{self.gw.base_url}{CHAT}", {"model": "fabric-web", "messages": []})
        self.assertEqual(status, 503)
        self.assertEqual(out["status"], "pool_disabled")
        self.assertIn("No eligible target", out["error"])
        self.assertEqual(hdrs.get("Retry-After"), "10")

    def test_no_compatible_target_400_both_protocols(self):
        """归位核对（audit/pools-storage #2）：no_compatible_target = 请求形状/
        协议对该池结构性无解 → 400（IF 同值），非 503、无 Retry-After。"""
        self._put({"fabric-web": _pool(
            allowed_locations=["cloud"],
            candidates=[{"id": "l1", "priority": 1, "kind": "local",
                         "model_name": "engine-model"}])})
        status, out, hdrs = _call_hdrs(
            f"{self.gw.base_url}{MSG}",
            {"model": "fabric-web", "max_tokens": 8,
             "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 400)  # RED：现状随 select 错误一律 503
        self.assertEqual(out["error"]["type"], "invalid_request_error")
        self.assertNotIn("Retry-After", hdrs)
        status, out, hdrs = _call_hdrs(
            f"{self.gw.base_url}{CHAT}", {"model": "fabric-web", "messages": []})
        self.assertEqual(status, 400)
        self.assertEqual(out["status"], "no_compatible_target")
        self.assertNotIn("Retry-After", hdrs)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["status"], 400)
        self.assertEqual(row["error"], "no_compatible_target")

    def test_no_ready_target_anthropic_envelope(self):
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "prov-ok", model_id="not-enabled")])})
        status, out, hdrs = _call_hdrs(
            f"{self.gw.base_url}{MSG}",
            {"model": "fabric-web", "max_tokens": 8,
             "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 503)
        self.assertEqual(out["error"]["type"], "overloaded_error")
        self.assertEqual(hdrs.get("Retry-After"), "10")

    def test_pool_unavailable_final_envelopes_and_retry_after(self):
        """终局未提交失败（全候选连接失败 → pool_unavailable）同契约成形：
        503 + Retry-After: 10 + 协议信封（IF _finish_outcome →
        _send_pool_error_* 同构）。"""
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                # S3：独立指纹——连接失败计熔断 streak（进程级共享不与他用例串扰）
                "prov-dead-ct": {"enabled": True,
                                 "openai_base": "http://127.0.0.1:1",
                                 "anthropic_base": None,
                                 "enabled_models": ["cloud-model"],
                                 "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 1)
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "prov-dead-ct")])})
        status, out, hdrs = _call_hdrs(
            f"{self.gw.base_url}{MSG}",
            {"model": "fabric-web", "max_tokens": 8,
             "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 503)
        self.assertEqual(out, {"type": "error",
                               "error": {"type": "overloaded_error",
                                         "message": "All targets failed for "
                                                    "fabric-web"}})
        self.assertEqual(hdrs.get("Retry-After"), "10")
        status, out, hdrs = _call_hdrs(
            f"{self.gw.base_url}{CHAT}", {"model": "fabric-web", "messages": []})
        self.assertEqual(status, 503)
        self.assertEqual(out, {"error": "All targets failed for fabric-web",
                               "status": "pool_unavailable"})
        self.assertEqual(hdrs.get("Retry-After"), "10")

    def test_terminated_upstream_error_envelopes(self):
        """动作表终态（非回退 400 终止）：固定文案回客户端，协议信封按入口
        成形（IF _finish_outcome_*：openai {"error","status":"upstream_error"} /
        anthropic _ANTHROPIC_STATUS_TYPE），上游错误体原文不回传。"""
        stub400 = BodyStub({CHAT: ("json", (400, {
            "error": {"code": "context_length_exceeded",
                      "message": "ctx too long secret-detail"}}))})
        stub400.start()
        try:
            cloud_mod.write_cloud(self.gw.root, {
                "providers": {
                    "prov-400": {"enabled": True,
                                 "openai_base": stub400.base_url,
                                 "anthropic_base": None,
                                 "enabled_models": ["cloud-model"],
                                 "model_specs": {}, "aliases": {}}},
                "retired_aliases": {}}, 1)
            self._put({"fabric-web": _pool(candidates=[
                _cloud("c1", 1, "prov-400")])})
            status, out, hdrs = _call_hdrs(
                f"{self.gw.base_url}{MSG}",
                {"model": "fabric-web", "max_tokens": 8,
                 "messages": [{"role": "user", "content": "hi"}]})
            self.assertEqual(status, 400)
            self.assertEqual(out, {"type": "error",
                                   "error": {"type": "invalid_request_error",
                                             "message": "upstream returned "
                                                        "HTTP 400"}})
            self.assertNotIn("Retry-After", hdrs)
            status, out, hdrs = _call_hdrs(
                f"{self.gw.base_url}{CHAT}",
                {"model": "fabric-web", "messages": []})
            self.assertEqual(status, 400)
            self.assertEqual(out, {"error": "upstream returned HTTP 400",
                                   "status": "upstream_error"})
            self.assertNotIn("Retry-After", hdrs)
        finally:
            stub400.stop()


class PoolMaxAttemptsStockTest(unittest.TestCase):
    """A-PS6 端到端（fabric-max 事故修复同构，IF config.py@35aeb10:298-309；
    池 SDD R1）：磁盘存量（旧版写入、未经新写侧归一）max_attempts < 候选数
    → 运行时扩展生效（后续候选可达）+ 诊断事件（IF 告警同构）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub_ok = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub_ok.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-dead-a": {"enabled": True,
                                "openai_base": "http://127.0.0.1:1",
                                "anthropic_base": None,
                                "enabled_models": ["cloud-model"],
                                "model_specs": {}, "aliases": {}},
                "prov-dead-b": {"enabled": True,
                                "openai_base": "http://127.0.0.1:2",
                                "anthropic_base": None,
                                "enabled_models": ["cloud-model"],
                                "model_specs": {}, "aliases": {}},
                "prov-ok": {"enabled": True,
                            "openai_base": self.stub_ok.base_url,
                            "anthropic_base": None,
                            "enabled_models": ["cloud-model"],
                            "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub_ok.stop()
        self.gw.stop()
        self.gw.cleanup()

    def test_disk_stock_expansion_reaches_third_candidate_with_event(self):
        # 直接 write_pools 原始体（绕过 validate_pools 写侧归一——模拟
        # 0.1.16 存量文件；max_attempts=2 < 候选数 3）
        stock = _pool(max_attempts=2, candidates=[
            _cloud("c1", 1, "prov-dead-a", "cloud-model"),
            _cloud("c2", 2, "prov-dead-b", "cloud-model"),
            _cloud("c3", 3, "prov-ok", "cloud-model")])
        config.write_pools(self.gw.root, {"fabric-web": stock}, 0)
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": [{"role": "user",
                                                               "content": "hi"}]})
        self.assertEqual(code, 200, out)  # RED：现状 2 槽位后 pool_unavailable 503
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "pool:c3")
        s = row.get("pool_summary") or {}
        self.assertEqual(s.get("attempt_count"), 3)
        # 扩展生效须有诊断事件（IF 告警同构：提示择机对齐 max_attempts）
        _, ev = call(f"{self.gw.base_url}/api/anomalies?limit=100")
        hit = [e for e in ev["events"]
               if e["category"] == "config"
               and "max_attempts" in (e.get("message") or "")]
        self.assertTrue(hit, "缺 max_attempts 扩展诊断事件")
        self.assertIn("fabric-web", hit[0].get("detail") or "")
        self.assertIn("auto-extended", hit[0]["message"])


if __name__ == "__main__":
    unittest.main()


_POOL_SSE = (b'data: {"id":"c1","choices":[{"delta":{"role":"assistant"}}]}\n\n'
             b'data: {"id":"c1","choices":[{"delta":{"content":"pool-ok"}}]}\n\n'
             b'data: {"choices":[],"usage":{"prompt_tokens":13,"completion_tokens":5,'
             b'"prompt_tokens_details":{"cached_tokens":1}}}\n\n'
             b'data: [DONE]\n\n')

_POOL_ANTH_MSG = {"id": "msg-pool-1", "type": "message", "role": "assistant",
                  "content": [{"type": "text", "text": "pool-ok"}],
                  "stop_reason": "end_turn",
                  "usage": {"input_tokens": 5, "output_tokens": 2}}


class PoolIncludeUsageTest(unittest.TestCase):
    """A-PS4（池域审计 A-4，IF dispatch.py@35aeb10:326-329 PR-G2 同构）：
    池 openai 直通分支流式注入 stream_options.include_usage——OpenAI SSE
    默认不回 usage 块，不注入则客户端未显式 opt-in 的池流式记账恒 0。
    setdefault 不覆盖客户端显式值；非流式与 Anthropic 直通不注入。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub({CHAT: ("sse", _POOL_SSE)})
        self.stub.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-ok": {"enabled": True,
                            "openai_base": self.stub.base_url,
                            "anthropic_base": None,
                            "enabled_models": ["cloud-model"],
                            "model_specs": {}, "aliases": {}},
                "prov-anth": {"enabled": True,
                              "openai_base": None,
                              "anthropic_base": self.stub.base_url,
                              "enabled_models": ["cloud-model"],
                              "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, candidates):
        return call(f"{self.gw.base_url}/admin/pools", "PUT",
                    {"expected_revision": 0,
                     "pools": {"fabric-pf": _pool(candidates=candidates)}})

    def test_openai_stream_injects_include_usage(self):
        self._put([_cloud("c1", 1, "prov-ok", "cloud-model")])
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-pf", "stream": True,
                          "messages": [{"role": "user", "content": "hi"}]})[:2]
        self.assertEqual(code, 200, out)
        sent = json.loads(self.stub.received[0]["body"])
        self.assertTrue(sent["stream_options"]["include_usage"])
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "pool:c1")
        self.assertEqual((row["tokens_in"], row["tokens_in_cached"],
                          row["tokens_out"]), (13, 1, 5))

    def test_openai_stream_client_explicit_not_overridden(self):
        self._put([_cloud("c1", 1, "prov-ok", "cloud-model")])
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-pf", "stream": True,
                          "stream_options": {"include_usage": False},
                          "messages": [{"role": "user", "content": "hi"}]})[:2]
        self.assertEqual(code, 200, out)
        sent = json.loads(self.stub.received[0]["body"])
        self.assertEqual(sent["stream_options"], {"include_usage": False})

    def test_openai_non_stream_not_injected(self):
        self.stub.behavior = {CHAT: ("json", (200, _UPSTREAM_OK))}
        self._put([_cloud("c1", 1, "prov-ok", "cloud-model")])
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-pf", "messages": []})
        self.assertEqual(code, 200, out)
        sent = json.loads(self.stub.received[0]["body"])
        self.assertNotIn("stream_options", sent)

    def test_anthropic_passthrough_not_injected(self):
        # A-B11：anthropic_base 尾带 /v1（预设惯例）→ 线缆路径 /v1/messages
        # （prefix 携 /v1 + 拼 /messages；本测试兼钉池路径 /v1 分支；裸 base
        # 分支见 PoolAnthropicBaseConventionTest）
        self.stub.behavior = {"/v1/messages": ("json", (200, _POOL_ANTH_MSG))}
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-anth": {"enabled": True,
                              "openai_base": None,
                              "anthropic_base": self.stub.base_url + "/v1",
                              "enabled_models": ["cloud-model"],
                              "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 1)
        self._put([_cloud("c1", 1, "prov-anth", "cloud-model")])
        code, out = call(f"{self.gw.base_url}{MSG}", "POST",
                         {"model": "fabric-pf", "max_tokens": 16,
                          "stream": True,
                          "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(code, 200, out)
        self.assertEqual(self.stub.received[0]["path"], "/v1/messages")
        sent = json.loads(self.stub.received[0]["body"])
        self.assertNotIn("stream_options", sent)


class PoolLocalCandidateTest(unittest.TestCase):
    """T5 步骤 4：local 候选实发（引擎运行态接线）——就绪 = classify owned
    且非 switching/sleeping/removing（方案 R3）；未启动引擎 → local_not_ready。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.engine_port = fresh_port()
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": engine_spec(
                              self.engine_port, models=["engine-m"])}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        try:
            call(f"{self.gw.base_url}/admin/ops/reset", "POST")
        except Exception:
            pass
        self.gw.stop()
        self.gw.cleanup()

    def _put_pool(self, **over):
        body = _pool(candidates=[{"id": "l1", "priority": 1, "kind": "local",
                                  "model_name": "engine-m"}],
                     allowed_locations=["local"])
        body.update(over)
        return call(f"{self.gw.base_url}/admin/pools", "PUT",
                    {"expected_revision": 0, "pools": {"fabric-loc": body}})

    def _start_engine(self):
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200, out)
        deadline = time.time() + 10.0
        while time.time() < deadline:
            code, view = call(f"{self.gw.base_url}/api/engines")
            if view["engines"].get("e1", {}).get("ownership") == "owned":
                return
            time.sleep(0.1)
        self.fail("引擎 10s 内未达 owned")

    def test_stopped_engine_excluded_no_ready_target(self):
        self._put_pool()
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-loc", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["status"], "no_ready_target")

    def test_dry_run_reflects_engine_state(self):
        self._put_pool()
        _, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                      {"pool": "fabric-loc", "protocol": "openai"})
        self.assertEqual(out["decisions"][0]["reason"], "local_not_ready")
        self._start_engine()
        _, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                      {"pool": "fabric-loc", "protocol": "openai"})
        self.assertEqual(out["decisions"][0]["reason"], "ok")
        self.assertIsNotNone(out["chosen"])

    def test_local_candidate_real_forward(self):
        self._put_pool()
        self._start_engine()
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-loc", "messages": [{"role": "user",
                                                               "content": "hi"}]})
        self.assertEqual(code, 200, out)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "pool:l1")
        self.assertEqual(row["status"], 200)
        # A-PS3（R-T9-2）：local 候选物理目标 = 引擎 model_name（无 provider 维）
        self.assertEqual(row["model"], "engine-m")


class PoolDryRunHintTest(unittest.TestCase):
    """0.1.69 Hint 首期（routing.local_not_ready）——dry-run decisions[].hint
    投影（方案 docs/sdd/architecture-hints/plan.md §2 schema 草案）：
    只解释不改变选择——同一选择函数结果的原地附加投影，仅 reason=local_not_ready
    且 included=false 的行可携带；subject/evidence 绑定本行身份与顶层时点/代次；
    字段超限按行降级（省略 hint），原决策字段照常返回（A01/A02/A04 网关面）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.engine_port = fresh_port()
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": engine_spec(
                              self.engine_port, models=["engine-m"])}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        try:
            call(f"{self.gw.base_url}/admin/ops/reset", "POST")
        except Exception:
            pass
        self.gw.stop()
        self.gw.cleanup()

    def _put_pool(self, cands, pool="fabric-loc", expected_revision=0):
        body = _pool(candidates=cands, allowed_locations=["local"])
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": expected_revision,
                          "pools": {pool: body}})
        self.assertEqual(code, 200, out)

    def _dry(self, pool="fabric-loc"):
        return call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                    {"pool": pool, "protocol": "openai"})

    def test_excluded_local_candidate_carries_hint(self):
        """A01/A02 主例：未就绪本地候选携带完整 Hint——六键闭合、逐层
        additionalProperties=false 形状、evidence 与顶层时点/代次严格相等。"""
        self._put_pool([{"id": "l1", "priority": 1, "kind": "local",
                         "model_name": "engine-m"}])
        code, out = self._dry()
        self.assertEqual(code, 200, out)
        d = out["decisions"][0]
        self.assertEqual(d["reason"], "local_not_ready")
        self.assertFalse(d["included"])
        h = d["hint"]
        self.assertEqual(set(h), {"rule_id", "severity", "subject",
                                  "evidence", "impact", "next_step"})
        self.assertEqual(h["rule_id"], "routing.local_not_ready")
        self.assertEqual(h["severity"], "warning")
        self.assertEqual(set(h["subject"]), {"kind", "id", "pool"})
        self.assertEqual(h["subject"]["kind"], "pool_candidate")
        self.assertEqual(h["subject"]["id"], "l1")
        self.assertEqual(h["subject"]["pool"], "fabric-loc")
        self.assertEqual(set(h["evidence"]),
                         {"kind", "source", "reason_code", "included",
                          "previewed_at", "pool_revision"})
        ev = h["evidence"]
        self.assertEqual(ev["kind"], "routing_preview")
        self.assertEqual(ev["source"], "pool_selector")
        self.assertEqual(ev["reason_code"], "local_not_ready")
        self.assertIs(ev["included"], False)
        self.assertEqual(ev["previewed_at"], out["previewed_at"])
        self.assertEqual(ev["pool_revision"], out["config_revision"])
        self.assertEqual(h["impact"], "候选未进入本次预览")
        self.assertEqual(h["next_step"],
                         {"action": "open_local_inference",
                          "label": "查看本地推理"})

    def test_each_row_binds_own_identity(self):
        """A01：同池两未就绪本地候选——各 decision 的 hint.subject.id 绑定
        本行 candidate_id（按行投影，不串行）。"""
        self._put_pool([
            {"id": "l1", "priority": 1, "kind": "local",
             "model_name": "engine-m"},
            {"id": "l2", "priority": 2, "kind": "local",
             "model_name": "engine-m"}])
        _, out = self._dry()
        ids = [(d["candidate_id"], d.get("hint", {}).get("subject", {}).get("id"))
               for d in out["decisions"]]
        self.assertEqual(ids, [("l1", "l1"), ("l2", "l2")])

    def test_hint_follows_renamed_row_and_pool(self):
        """A01：候选改名/跨池——身份随行（新 id/新池名入 subject），不残留
        旧身份。"""
        self._put_pool([{"id": "l9", "priority": 1, "kind": "local",
                         "model_name": "engine-m"}], pool="fabric-other")
        _, out = self._dry(pool="fabric-other")
        d = out["decisions"][0]
        self.assertEqual(d["candidate_id"], "l9")
        self.assertEqual(d["hint"]["subject"]["id"], "l9")
        self.assertEqual(d["hint"]["subject"]["pool"], "fabric-other")

    def test_oversize_identity_row_omits_hint_sibling_keeps(self):
        """A04：候选 id 超 schema 上限（128）→ 该行降级省略 hint，原字段
        照常；同池普通 id 兄弟行照常携带（按行降级，不株连整份响应）。"""
        self._put_pool([
            {"id": "l1", "priority": 1, "kind": "local",
             "model_name": "engine-m"},
            {"id": "a" * 200, "priority": 2, "kind": "local",
             "model_name": "engine-m"}])
        _, out = self._dry()
        by_id = {d["candidate_id"]: d for d in out["decisions"]}
        self.assertIn("hint", by_id["l1"])
        long_row = by_id["a" * 200]
        self.assertNotIn("hint", long_row)
        self.assertEqual(long_row["reason"], "local_not_ready")
        self.assertFalse(long_row["included"])

    def test_multibyte_id_within_budget_keeps_hint(self):
        """A04：128 字符多字节（CJK×128=384 字节）id 在 schema 上限内 →
        紧凑 UTF-8 远小于 4096 预算 → hint 保留。"""
        cid = "候" * 128
        self._put_pool([{"id": cid, "priority": 1, "kind": "local",
                         "model_name": "engine-m"}])
        _, out = self._dry()
        d = out["decisions"][0]
        self.assertEqual(d["candidate_id"], cid)
        self.assertIn("hint", d)

    def test_lone_surrogate_identity_degrades_not_500(self):
        """A04/终审修复：孤立代理身份——管理写面 _atomic_write 本身会拒
        （存量 crash，非本票范围），真实可达路径=手编配置文件（read_pools
        的 json.loads 接受转义代理）：dry-run 必须按行降级省略 hint，
        绝不 500（生产者规则 1：字段无效保留已有响应）。"""
        from pathlib import Path
        self._put_pool([{"id": "l1", "priority": 1, "kind": "local",
                         "model_name": "engine-m"}])
        pools_file = Path(self.gw.root) / "config" / "pools.json"
        data = json.loads(pools_file.read_text(encoding="utf-8"))
        data["pools"]["fabric-loc"]["candidates"][0]["id"] = "l\ud800"
        pools_file.write_text(json.dumps(data, ensure_ascii=True),
                              encoding="utf-8")
        code, out = self._dry()
        self.assertEqual(code, 200, out)
        d = out["decisions"][0]
        self.assertEqual(d["reason"], "local_not_ready")
        self.assertFalse(d["included"])
        self.assertNotIn("hint", d)

    # ── GREEN 后回归锁（投影能力就位后才有判别力的缺席/保全断言）──

    def _start_engine(self):
        code, _ = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200)
        deadline = time.time() + 10.0
        while time.time() < deadline:
            code, view = call(f"{self.gw.base_url}/api/engines")
            if view["engines"].get("e1", {}).get("ownership") == "owned":
                return
            time.sleep(0.1)
        self.fail("引擎 10s 内未达 owned")

    def test_ready_candidate_has_no_hint(self):
        """A01：就绪（reason=ok）的行不投影——首条规则只解释被排除的
        本地候选，纳入与否仍由选择器判定。"""
        self._put_pool([{"id": "l1", "priority": 1, "kind": "local",
                         "model_name": "engine-m"}])
        self._start_engine()
        _, out = self._dry()
        d = out["decisions"][0]
        self.assertEqual(d["reason"], "ok")
        self.assertTrue(d["included"])
        self.assertNotIn("hint", d)

    def test_non_local_reason_rows_have_no_hint(self):
        """A01：首期单规则——cloud_model_missing 行不投影（他理由码走既有
        展示），同池 local_not_ready 行照常携带（范围对照）。"""
        rev = cloud_mod.read_cloud(self.gw.root)["revision"]
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-x": {"enabled": True,
                                     "openai_base": "http://127.0.0.1:9",
                                     "anthropic_base": None,
                                     "enabled_models": ["m2"],
                                     "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, rev)
        body = _pool(candidates=[
            {"id": "l1", "priority": 1, "kind": "local",
             "model_name": "engine-m"},
            {"id": "c1", "priority": 2, "kind": "cloud",
             "provider": "prov-x", "model_id": "m1"}],
            allowed_locations=["local", "cloud"],
            allow_cross_location=True)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-loc": body}})
        self.assertEqual(code, 200, out)
        _, out = self._dry()
        by_id = {d["candidate_id"]: d for d in out["decisions"]}
        self.assertEqual(by_id["c1"]["reason"], "cloud_model_missing")
        self.assertNotIn("hint", by_id["c1"])
        self.assertIn("hint", by_id["l1"])

    def test_hint_preserves_response_shape_and_zero_side_effect(self):
        """A06：附加 hint 前后原响应形状保全——顶层键集、decision 原字段与
        transport 标注不动；零副作用（无记账行、两次预览决策一致）。"""
        self._put_pool([{"id": "l1", "priority": 1, "kind": "local",
                         "model_name": "engine-m"}])
        code, out = self._dry()
        self.assertEqual(code, 200)
        self.assertEqual(set(out), {"pool", "decisions", "chosen", "error",
                                    "ordered", "compatible_count",
                                    "previewed_at", "config_revision"})
        d = out["decisions"][0]
        self.assertEqual(set(d), {"candidate_id", "included", "reason",
                                  "responses_transport", "hint"})
        self.assertEqual(d["responses_transport"], "bridge")
        self.assertIsNone(out["chosen"])
        code, rows = call(f"{self.gw.base_url}/api/requests?limit=10")
        self.assertEqual(rows.get("requests"), [])
        _, out2 = self._dry()
        self.assertEqual([d["candidate_id"] for d in out2["decisions"]],
                         ["l1"])
        # 两次预览各自取 previewed_at 时点（跨秒即异）——投影稳定性比较
        # 剔除该时点字段（r15 边界 flake 实证：两次 dry-run 跨秒 hint 不等）
        h1 = json.loads(json.dumps(d["hint"]))
        h2 = json.loads(json.dumps(out2["decisions"][0]["hint"]))
        for h in (h1, h2):
            ev = h.get("evidence")
            if isinstance(ev, dict):
                ev.pop("previewed_at", None)
        self.assertEqual(h2, h1)


class HintProjectionUnitTest(unittest.TestCase):
    """Hint 投影纯函数面（pools_http._project_local_not_ready_hints）：
    修订缺源省略、非本规则行不动、4096/4097 字节预算在生产路径被消费。"""

    TS = "2026-01-01T00:00:00Z"

    def _row(self, cid="l1"):
        return {"candidate_id": cid, "included": False,
                "reason": "local_not_ready"}

    def test_revision_none_omits_only_pool_revision(self):
        """A02：config_revision 缺源 → evidence 整字段省略 pool_revision，
        其余证据与形状不变（有源则严格相等的 HTTP 面见 PoolDryRunHintTest）。"""
        from atlasfabric_gateway import pools_http
        d = self._row()
        pools_http._project_local_not_ready_hints([d], "fabric-loc",
                                                  self.TS, None)
        self.assertIn("hint", d)
        self.assertNotIn("pool_revision", d["hint"]["evidence"])
        self.assertEqual(d["hint"]["evidence"]["previewed_at"], self.TS)
        self.assertEqual(set(d["hint"]["evidence"]),
                         {"kind", "source", "reason_code", "included",
                          "previewed_at"})

    def test_non_eligible_rows_untouched(self):
        """A01：reason≠local_not_ready 或 included=true 的行不投影（首期
        单规则；其他理由码走既有展示）。"""
        from atlasfabric_gateway import pools_http
        rows = [self._row(),
                {"candidate_id": "c-ok", "included": True, "reason": "ok"},
                {"candidate_id": "c-cd", "included": False,
                 "reason": "cooldown"},
                {"candidate_id": "c-cm", "included": False,
                 "reason": "cloud_model_missing"}]
        pools_http._project_local_not_ready_hints(rows, "fabric-loc",
                                                  self.TS, 7)
        self.assertIn("hint", rows[0])
        for r in rows[1:]:
            self.assertNotIn("hint", r)

    def test_byte_budget_boundary_4096_4097(self):
        """A04：紧凑 JSON UTF-8 体积预算边界——4096 字节可承载，4097 拒绝
        （预算常量 4096；测量函数为生产路径同源）。"""
        from atlasfabric_gateway import pools_http
        self.assertEqual(pools_http.HINT_BYTE_BUDGET, 4096)
        # {"k":"…"} 紧凑序列化 = 6 + n + 2 字节：n=4088 → 4096 / n=4089 → 4097
        self.assertEqual(pools_http._hint_json_bytes({"k": "a" * 4088}), 4096)
        self.assertEqual(pools_http._hint_json_bytes({"k": "a" * 4089}), 4097)

    def test_surrogate_identity_omits_hint_at_unit_level(self):
        """A04/终审修复（纯函数面）：孤立代理 candidate_id → 投影整条省略
        （编码不可行=字段无效，不是 500）。"""
        from atlasfabric_gateway import pools_http
        d = {"candidate_id": "l\ud800", "included": False,
             "reason": "local_not_ready"}
        pools_http._project_local_not_ready_hints([d], "fabric-loc",
                                                  self.TS, 7)
        self.assertNotIn("hint", d)
        self.assertEqual(d["reason"], "local_not_ready")

    def test_byte_budget_enforced_on_production_path(self):
        """A04：预算在生产投影路径被消费——预算钳到 10 后，合法形状的行也
        整条省略 hint（超限省略可选扩展，原决策保留）。"""
        from atlasfabric_gateway import pools_http
        d = self._row()
        old = pools_http.HINT_BYTE_BUDGET
        pools_http.HINT_BYTE_BUDGET = 10
        try:
            pools_http._project_local_not_ready_hints([d], "fabric-loc",
                                                      self.TS, 7)
        finally:
            pools_http.HINT_BYTE_BUDGET = old
        self.assertNotIn("hint", d)
        self.assertEqual(d["candidate_id"], "l1")
        self.assertEqual(d["reason"], "local_not_ready")


class ParseRetryAfterOverflowTest(unittest.TestCase):
    """T9 收口（安全评审 9-12 波残留）：天文数字秒串被 float 溢出成 inf →
    非有限分支折 None → 默认 10s 同目标重试——fail-open 从超大值侧面回归。
    正向溢出=有效但超上限 → 钳 3600（与 9223ac3 语义同侧）；nan/负值仍 None。"""

    def test_huge_digit_string_clamps_not_fails_open(self):
        from atlasfabric_gateway import pools as pools_mod
        # 纯数字文法（1*DIGIT）：任意精度 int，超大=有效超上限 → 钳 3600
        self.assertEqual(pools_mod.parse_retry_after("1" * 400), 3600.0)
        self.assertEqual(pools_mod.parse_retry_after("7200"), 3600.0)
        # 非文法 float 字面量（inf/科学计数）= 畸形 → None（默认等待）
        self.assertIsNone(pools_mod.parse_retry_after("1e400"))
        self.assertIsNone(pools_mod.parse_retry_after("inf"))

    def test_nan_and_negative_stay_none(self):
        from atlasfabric_gateway import pools as pools_mod
        self.assertIsNone(pools_mod.parse_retry_after("nan"))
        self.assertIsNone(pools_mod.parse_retry_after("-5"))


class PoolDualFingerprintTest(unittest.TestCase):
    """块7 O1 S3（#92 §2.1.2）：冷却双指纹 + 阶梯短熔断（数据面）。
    404 仅隔离 <endpoint_fp>/<物理模型> 目标键——单失效模型不再连坐封全
    provider 1800s；401/403 冷却端点键（既有语义保键位不变行为）；连续
    2 次连接失败 → 15s 阶梯短熔断 + pool_breaker_open 诊断事件（pools 域
    routing 类既有事件风格）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stubs = []

    def tearDown(self):
        for s in self.stubs:
            s.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, pools, expected_revision=0):
        return call(f"{self.gw.base_url}/admin/pools", "PUT",
                    {"expected_revision": expected_revision, "pools": pools})

    def _provider(self, name, base_url, models):
        return {"enabled": True, "openai_base": base_url,
                "anthropic_base": None, "enabled_models": list(models),
                "model_specs": {}, "aliases": {}}

    def test_404_isolates_target_model_not_provider(self):
        """S3 RED：404 → 仅 target_fingerprint 隔离 1800s；同 provider 其余
        模型第二请求可达（现状 cloud:<provider> 全隔离 → 第二请求 503）。"""
        stub = _ModelRouteStub("dead-model")
        stub.start()
        self.stubs.append(stub)
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-tg": self._provider(
                "prov-tg", stub.base_url, ["dead-model", "live-model"])},
            "retired_aliases": {}}, 0)
        self._put({"fabric-tg": _pool(candidates=[
            _cloud("c1", 1, "prov-tg", "dead-model"),
            _cloud("c2", 2, "prov-tg", "live-model")])})
        code, _ = call(f"{self.gw.base_url}{CHAT}", "POST",
                       {"model": "fabric-tg", "messages": []})
        self.assertEqual(code, 404)  # 首请求：404 终止不回退（动作表不变）
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-tg", "messages": []})
        self.assertEqual(code, 200, out)  # 同端点 live-model 不连坐
        self.assertEqual(stub.received, ["dead-model", "live-model"])
        # 决策表：c1 目标级 cooldown，c2 ok
        _, dry = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                      {"pool": "fabric-tg", "protocol": "openai"})
        reasons = {d["candidate_id"]: d["reason"] for d in dry["decisions"]}
        self.assertEqual(reasons["c1"], "cooldown")
        self.assertEqual(reasons["c2"], "ok")

    def test_connect_streak_trips_breaker_with_event(self):
        """连续 2 次连接失败（跨请求）→ 15s 阶梯短熔断：dry-run 决策表呈
        cooldown、后续请求选择层直达 c2，且发 pool_breaker_open 诊断事件。"""
        stub_ok = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        stub_ok.start()
        self.stubs.append(stub_ok)
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-dead2": self._provider(
                "prov-dead2", "http://127.0.0.1:1", ["cloud-model"]),
                "prov-ok2": self._provider(
                    "prov-ok2", stub_ok.base_url, ["cloud-model"])},
            "retired_aliases": {}}, 0)
        self._put({"fabric-br": _pool(candidates=[
            _cloud("c1", 1, "prov-dead2", "cloud-model"),
            _cloud("c2", 2, "prov-ok2", "cloud-model")])})
        for _ in range(2):  # 各 1 次连接失败（c2 兜底 200）
            code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                             {"model": "fabric-br", "messages": []})
            self.assertEqual(code, 200, out)
        # 触发后：选择层排除 c1 → 第 3 请求直达 c2（单 attempt）
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-br", "messages": []})
        self.assertEqual(code, 200, out)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "pool:c2")
        self.assertEqual(len(row["pool_summary"]["attempts"]), 1)
        _, dry = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                      {"pool": "fabric-br", "protocol": "openai"})
        reasons = {d["candidate_id"]: d["reason"] for d in dry["decisions"]}
        self.assertEqual(reasons["c1"], "cooldown")
        self.assertEqual(reasons["c2"], "ok")
        # 诊断事件（pools 域 routing 既有风格；固定码入 message）
        _, ev = call(f"{self.gw.base_url}/api/anomalies?limit=50")
        self.assertTrue(any(e["category"] == "routing"
                            and e["message"] == "pool_breaker_open"
                            for e in ev["events"]), ev)


class PoolVisionSelectionTest(unittest.TestCase):
    """Q03 T4（N13 裁 a）+ Q37 翻转（2026-12-16 用户裁）：带图请求的云候选
    按**允许名单**参与——未标 supports_vision=true 一律排除（未打标=视为
    不支持；显式 false 同判；local 面不适用=D1）。元数据源=model_specs caps
    （0.1.30 起）。reason=vision_unsupported（协议兼容排除族——与
    cross_location_disabled 同族计数）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub_no = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub_yes = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub_no.start()
        self.stub_yes.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                # 显式声明无视觉：候选 c1（priority 1）——被排除才不命中
                "prov-vno": {"enabled": True,
                             "openai_base": self.stub_no.base_url,
                             "anthropic_base": None,
                             "enabled_models": ["v-model"],
                             "model_specs": {"v-model": {
                                 "model_id": "v-model",
                                 "supports_vision": False}},
                             "aliases": {}},
                # 显式声明有视觉：候选 c2
                "prov-vyes": {"enabled": True,
                              "openai_base": self.stub_yes.base_url,
                              "anthropic_base": None,
                              "enabled_models": ["v-model"],
                              "model_specs": {"v-model": {
                                  "model_id": "v-model",
                                  "supports_vision": True}},
                              "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-v": _pool(candidates=[
                              _cloud("c1", 1, "prov-vno", "v-model"),
                              _cloud("c2", 2, "prov-vyes", "v-model")])}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.stub_no.stop()
        self.stub_yes.stop()
        self.gw.stop()
        self.gw.cleanup()

    @staticmethod
    def _img_request(url):
        data = json.dumps({"model": "fabric-v", "max_tokens": 16,
                           "messages": [{"role": "user", "content": [
                               {"type": "image_url",
                                "image_url": {"url": "data:image/png;base64,AAAA"}}]}]}
                          ).encode()
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {KEY}")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_image_request_excludes_declared_no_vision(self):
        # RED：现状 c1（无视觉声明）被首选——命中 stub_no 即排除未生效
        status, out = self._img_request(f"{self.gw.base_url}/v1/chat/completions")
        self.assertEqual(status, 200, out)
        self.assertEqual(self.stub_no.received, [], "无视觉候选被带图请求命中")
        self.assertEqual(len(self.stub_yes.received), 1)

    def test_text_request_unaffected(self):
        status, out, _hdrs = _call_hdrs(f"{self.gw.base_url}/v1/chat/completions",
                                        {"model": "fabric-v", "max_tokens": 16,
                                         "messages": [{"role": "user",
                                                       "content": "hi"}]})
        self.assertEqual(status, 200, out)
        self.assertEqual(len(self.stub_no.received), 1)  # c1 照常首选

    def test_unlabeled_caps_excluded(self):
        # Q37 翻转：无 model_specs caps 的 provider=未打标 → 视为不支持
        #（带图请求排除；打标入口=console 视觉勾选/tag 动作）
        rev = cloud_mod.read_cloud(self.gw.root)["revision"]
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-unk": {"enabled": True,
                                       "openai_base": self.stub_no.base_url,
                                       "anthropic_base": None,
                                       "enabled_models": ["v-model"],
                                       "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, rev)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 1,
                          "pools": {"fabric-v": _pool(candidates=[
                              _cloud("c1", 1, "prov-unk", "v-model")])}})
        self.assertEqual(code, 200, out)
        status, out = self._img_request(f"{self.gw.base_url}/v1/chat/completions")
        self.assertEqual(status, 503, out)  # 全排除 → no_ready_target（503 族）
        self.assertEqual(len(self.stub_no.received), 0)  # 未打标者未被派发

    def test_anthropic_image_block_detected(self):
        # anthropic 形 image block 同判（/v1/messages 入站）——c2 改用
        # **已打标 yes** 的 prov-vunk（Q37 翻转后未打标者不参与）：排除生效
        # = stub_no 零命中、带图仅落允许名单内候选
        rev = cloud_mod.read_cloud(self.gw.root)["revision"]
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-vunk": {"enabled": True,
                                        "openai_base": self.stub_yes.base_url,
                                        "anthropic_base": None,
                                        "enabled_models": ["v-model"],
                                        "model_specs": {"v-model": {
                                            "model_id": "v-model",
                                            "supports_vision": True}},
                                        "aliases": {}}},
            "retired_aliases": {}}, rev)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 1,
                          "pools": {"fabric-v": _pool(candidates=[
                              _cloud("c1", 1, "prov-vno", "v-model"),
                              _cloud("c2", 2, "prov-vunk", "v-model")])}})
        self.assertEqual(code, 200, out)
        data = json.dumps({"model": "fabric-v", "max_tokens": 16,
                           "messages": [{"role": "user", "content": [
                               {"type": "image", "source": {"type": "base64",
                                                            "media_type": "image/png",
                                                            "data": "AAAA"}}]}]}).encode()
        req = urllib.request.Request(
            f"{self.gw.base_url}/pool/v/v1/messages", data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {KEY}")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
        self.assertEqual(status, 200)
        self.assertEqual(self.stub_no.received, [], "anthropic image 块未触发排除")


class PoolSlashedModelIdTest(unittest.TestCase):
    """Q03 T5 矩阵（实发/试算/请求记录 × 含斜杠 ID）：池名禁 / 但候选物理
    模型 ID 合法含 /——实发 body 逐字携带、试算零副作用、请求账物理目标列
    含 /（记账物理形态与 selector cloud_models 同形）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub.start()
        rev = cloud_mod.read_cloud(self.gw.root)["revision"]
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-slash": {"enabled": True,
                                         "openai_base": self.stub.base_url,
                                         "anthropic_base": None,
                                         "enabled_models": ["a/b-synth"],
                                         "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, rev)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-s": _pool(candidates=[
                              _cloud("c1", 1, "prov-slash", "a/b-synth")])}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def test_forward_carries_slashed_model_id_verbatim(self):
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-s", "messages": [{"role": "user",
                                                             "content": "hi"}]})
        self.assertEqual(code, 200, out)
        self.assertEqual(len(self.stub.received), 1)
        self.assertEqual(json.loads(self.stub.received[0]["body"])["model"],
                         "a/b-synth")  # 逐字携带（无改写/无剥离）

    def test_request_log_records_slashed_physical_target(self):
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-s", "messages": [{"role": "user",
                                                             "content": "hi"}]})
        self.assertEqual(code, 200, out)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "prov-slash/a/b-synth")

    def test_dry_run_slashed_id_zero_side_effect(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                         {"pool": "fabric-s", "protocol": "openai"})
        self.assertEqual(code, 200, out)
        decisions = out.get("decisions") or []
        self.assertEqual([d["candidate_id"] for d in decisions], ["c1"])
        self.assertEqual(decisions[0]["reason"], "ok")
        self.assertEqual(self.stub.received, [])  # 零上游请求


class Pool429OAuthNonLinkageTest(unittest.TestCase):
    """Q03 T5 矩阵（#7 出证→0.1.40 翻转）：池路径 429 记账=端点/目标级冷却
    （既有 O1 语义）；**OAuth 账号冷却联动（0.1.40 用户工作单收口 #7——
    R-O4-1「语义独立」裁决由用户单修订）**：池 429 携 OAuth 账号 →
    _oauth_ledger.note_429 同写口入账（TTL=Retry-After 原值或 5h 缺省），
    _cloud_oauth_pick 未冷却过滤自然跳过刚限流账号。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub()
        self.stub.start()
        self.auths = []
        outer = self

        class _AuthSnoop(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                self.rfile.read(n)
                outer.auths.append(self.headers.get("Authorization"))
                if len(outer.auths) == 1:
                    body = json.dumps({"error": {"message": "rate"}}).encode()
                    self.send_response(429)
                    self.send_header("Retry-After", "7200")
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    payload = json.dumps(_UPSTREAM_OK).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

        import threading as _th
        self._snoop_srv = ThreadingHTTPServer(("127.0.0.1", 0), _AuthSnoop)
        self._snoop_srv.daemon_threads = True
        _th.Thread(target=self._snoop_srv.serve_forever, daemon=True).start()
        from atlasfabric_gateway import oauth as oauth_mod
        from atlasfabric_gateway import cloud as cm
        self.oauth_mod = oauth_mod
        rev = cloud_mod.read_cloud(self.gw.root)["revision"]
        cm.write_cloud(self.gw.root, {
            "providers": {"prov-oa": {"enabled": True,
                                      "openai_base": f"http://127.0.0.1:{self._snoop_srv.server_address[1]}",
                                      "anthropic_base": None,
                                      "enabled_models": ["oa-model"],
                                      "model_specs": {}, "aliases": {},
                                      "key_env_var": "ATLASFABRIC_PROV_OA_KEY"}},
            "retired_aliases": {}}, rev)
        cm.secrets_set(self.gw.root, "ATLASFABRIC_PROV_OA_KEY", "synth-static")
        oauth_mod.save_account(self.gw.root, "acct-a", provider="prov-oa",
                               access_token="synthetic-oauth-a",
                               refresh_token="synthetic-refresh-a",
                               expires_at=int(time.time()) + 3600)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-oa": _pool(candidates=[
                              _cloud("c1", 1, "prov-oa", "oa-model")])}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self._snoop_srv.shutdown()
        self._snoop_srv.server_close()
        self.gw.stop()
        self.gw.cleanup()

    def test_pool_429_cools_account_linked(self):
        # 池请求 → 429（Retry-After 7200）→ 端点/目标冷却记账（池面语义）
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-oa", "messages": [{"role": "user",
                                                              "content": "hi"}]})
        self.assertEqual(code, 503, out)  # 单候选 429 → 冷却+无就绪目标
        self.assertEqual(self.auths, ["Bearer synthetic-oauth-a"])  # OAuth 注入
        # #7 收口（0.1.40）：池 429 联动账号冷却——直路同 provider 立即请求
        # 跳过被冷账号 acct-a → 回退静态 key（auths 第二条变 Bearer
        # synth-static；若未联动则仍选 oauth-a=回归）
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "oa-model", "messages": [{"role": "user",
                                                             "content": "hi"}]})
        self.assertEqual(code, 200, out)
        self.assertEqual(self.auths[-1], "Bearer synth-static")

    def test_pool_429_pool_cool_inrequest_account_cool_crossrequest(self):
        # 双层语义钉（0.1.40 翻转后）：①池 429=请求内动作（等/切），池端点
        # 冷却照常（第二请求重新实发同候选）；②账号冷却跨请求生效（被冷
        # acct-a 跳过 → 静态 key 注入）。两层独立各证。
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-oa", "messages": [{"role": "user",
                                                              "content": "hi"}]})
        self.assertEqual(code, 503, out)  # 单候选 429（7200>30s 上限）→ 切无候选 → 503
        self.assertEqual(self.auths, ["Bearer synthetic-oauth-a"])
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-oa", "messages": [{"role": "user",
                                                              "content": "hi"}]})
        self.assertEqual(code, 200, out)  # 池端点无跨请求冷却：重新实发（桩次态 200）
        self.assertEqual(len(self.auths), 2)
        # 账号冷却跨请求：第二请求跳过被冷 acct-a → 静态 key
        self.assertEqual(self.auths[-1], "Bearer synth-static")
