# 块7 O1 S4 RED：模型池同端口双入口（#92 §2.1.3）——/pool/<name>/v1/... 路径
# 前缀入口。钉住的契约：
#   1) <name> 归一 fabric-<name>（路由归一不是写——fabric- 前缀写禁仍指
#      admin 写面）；字面归一不剥前缀（/pool/fabric-x → fabric-fabric-x
#      未知池）。
#   2) 请求体写死 model 名不参与路由（即便写 fabric-* 也不改道），强制进
#      对应池选路；转发到上游候选改写为候选目标模型名。
#   3) requests.db 记账保留原请求 model 名（model 列；route 列 = /pool 原始
#      入站路径）；物理落点仍由 pool_summary.final_target / upstream=pool:<候选>
#      承载（S3 已有形态）。
#   4) 错误语义对齐既有池面：未知池 → unknown_pool 400（A-PS1 双协议信封）；
#      池 503/冷却面复用既有语义（Retry-After: 10）。
#   5) GET /pool/<name>/v1/models = 既有 /v1/models 四源合并的池过滤投影；
#      池不可用 → 既有池错误归位语义；鉴权与 /v1 面同 key 门禁（401
#      invalid_api_key）。
import json
import time
import unittest
import urllib.error
import urllib.request

from atlasfabric_gateway import cloud as cloud_mod
from tests._harness import GatewayFixture
from tests.test_bridge_http import CHAT, KEY, MSG, BodyStub, call
from tests.test_pools_config import _pool


def _cloud(cid, priority, provider, model_id="cloud-model"):
    return {"id": cid, "priority": priority, "kind": "cloud",
            "provider": provider, "model_id": model_id}


def _latest_row(tc, gw):
    """最新记账行（2s 轮询；test_pools_dataplane 同款）。"""
    deadline = time.time() + 2.0
    while True:
        code, out = call(f"{gw.base_url}/api/requests?limit=1")
        rows = out.get("requests") or []
        if rows:
            return rows[0]
        if time.time() >= deadline:
            tc.fail("记账行 2s 内未出现")
        time.sleep(0.05)


def _post_raw(url, body, headers=None):
    """不带默认鉴权头的原始 POST（401 契约用）。"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST")
    if data:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _post_hdrs(url, body):
    """带响应头的池入口 POST（Retry-After 断言用）。"""
    status, out, headers = None, None, {}
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {KEY}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            status, out, headers = r.status, json.loads(r.read()), dict(r.headers)
    except urllib.error.HTTPError as e:
        status, out, headers = e.code, json.loads(e.read()), dict(e.headers)
    return status, out, headers


def _get_hdrs(url):
    """带响应头的池视图 GET（Retry-After 断言用）。"""
    req = urllib.request.Request(url)
    req.add_header("Authorization", f"Bearer {KEY}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read()), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), dict(e.headers)


_UPSTREAM_OK = {"id": "chatcmpl-poolpath", "model": "cloud-model",
                "choices": [{"finish_reason": "stop",
                             "message": {"role": "assistant",
                                         "content": "pool-ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2}}


class PoolPathEntryTest(unittest.TestCase):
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
                # S3 起熔断 streak 进程级共享——各用例独立 provider 指纹不串扰
                "ppath-ok": {"enabled": True,
                             "openai_base": self.stub.base_url,
                             "anthropic_base": None,
                             "enabled_models": ["cloud-model"],
                             "model_specs": {}, "aliases": {}},
                "ppath-dead": {"enabled": True,
                               "openai_base": "http://127.0.0.1:1",
                               "anthropic_base": None,
                               "enabled_models": ["cloud-model"],
                               "model_specs": {}, "aliases": {}},
            }, "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, pools, expected_revision=0):
        return call(f"{self.gw.base_url}/admin/pools", "PUT",
                    {"expected_revision": expected_revision, "pools": pools})

    def test_path_entry_forces_pool_and_rewrites_model(self):
        """S4 主钉：/pool/web 路径锁定池——请求体写死 model 名（未声明于
        任何路由）不改道、强制进池；上游收到候选目标模型名（写死名不出网）；
        记账 model 列 = 可信物理目标（S4 安全评审收口：final_target 同维，
        客户端原请求名只作净化展示字段进 pool_summary.requested_model）、
        route 列 = 固定路由模板（不带实际池名）；pool_summary = S3 形态
        （pool=归一池名 / requested_model=原请求名 / final_target=物理落点）。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "ppath-ok", "cloud-model")])})
        code, out = call(f"{self.gw.base_url}/pool/web/v1/chat/completions",
                         "POST",
                         {"model": "hardcoded-client-model",
                          "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["choices"][0]["message"]["content"], "pool-ok")
        # 转发改写：上游收到候选目标模型名
        self.assertEqual(len(self.stub.received), 1)
        self.assertEqual(self.stub.received[0]["path"], CHAT)
        self.assertEqual(
            json.loads(self.stub.received[0]["body"]).get("model"),
            "cloud-model")
        # 记账：可信物理目标 + 固定路由模板 + 原请求名在池列
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "ppath-ok/cloud-model")
        self.assertEqual(row["route"], "/pool/{name}/v1/chat/completions")
        self.assertEqual(row["upstream"], "pool:c1")
        self.assertEqual(row["status"], 200)
        s = row.get("pool_summary") or {}
        self.assertEqual(s.get("pool"), "fabric-web")
        self.assertEqual(s.get("requested_model"), "hardcoded-client-model")
        self.assertEqual(s.get("protocol"), "openai")
        self.assertEqual(s.get("outcome"), "ok")
        self.assertEqual((s.get("final_target") or {}).get("provider"),
                         "ppath-ok")
        self.assertEqual((s.get("final_target") or {}).get("actual_model_id"),
                         "cloud-model")

    def test_path_entry_messages_anthropic_protocol(self):
        """anthropic 入站（/pool/web/v1/messages）：经既有桥语义转 OpenAI 形
        上游，目标模型名同样改写；记账 protocol=anthropic、model 列 = 可信
        物理目标、route 列 = 固定模板。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "ppath-ok", "cloud-model")])})
        code, out = call(f"{self.gw.base_url}/pool/web{MSG}", "POST",
                         {"model": "hardcoded-client-model",
                          "messages": [{"role": "user", "content": "hi"}],
                          "max_tokens": 16})
        self.assertEqual(code, 200, out)
        self.assertIn("pool-ok", json.dumps(out))
        self.assertEqual(
            json.loads(self.stub.received[0]["body"]).get("model"),
            "cloud-model")
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "ppath-ok/cloud-model")
        self.assertEqual(row["route"], "/pool/{name}/v1/messages")
        s = row.get("pool_summary") or {}
        self.assertEqual(s.get("protocol"), "anthropic")

    def test_path_entry_body_fabric_model_ignored(self):
        """请求体写死 fabric-decoy（另一池，指向死端点）——路径入口下绝不
        改道：仍命中 /pool/web 的候选（路径是路由唯一事实源）；记账 model 列
        = 可信物理目标（写死名只作展示字段）。"""
        self._put({
            "fabric-web": _pool(candidates=[_cloud("c1", 1, "ppath-ok")]),
            "fabric-decoy": _pool(candidates=[
                _cloud("z9", 1, "ppath-dead", "cloud-model")])})
        code, out = call(f"{self.gw.base_url}/pool/web/v1/chat/completions",
                         "POST", {"model": "fabric-decoy", "messages": []})
        self.assertEqual(code, 200, out)
        row = _latest_row(self, self.gw)
        self.assertEqual(row["upstream"], "pool:c1")      # web 的候选（非 z9）
        self.assertEqual(row["model"], "ppath-ok/cloud-model")

    def test_path_entry_unknown_pool_openai_form(self):
        """未知池 → 与 fabric-<未知> 同形：400 unknown_pool（openai 形信封）；
        记账 model 列 = 服务端派生池名（无已解析目标，不记客户端原串）、
        route 列 = 固定模板、upstream = 固定占位 pool:unknown（S5b 安全评审
        #5：未验证路径段不当已验证标识序列化，不回显原始池名）。"""
        code, out = call(f"{self.gw.base_url}/pool/nope/v1/chat/completions",
                         "POST", {"model": "m", "messages": []})
        self.assertEqual(code, 400)
        self.assertEqual(out["status"], "unknown_pool")
        row = _latest_row(self, self.gw)
        self.assertEqual(row["error"], "unknown_pool")
        self.assertEqual(row["model"], "fabric-nope")
        self.assertEqual(row["route"], "/pool/{name}/v1/chat/completions")
        self.assertEqual(row["upstream"], "pool:unknown")

    def test_path_entry_unknown_pool_anthropic_envelope(self):
        """未知池 anthropic 入站 → A-PS1 双协议信封（not_found_error）。"""
        code, out = call(f"{self.gw.base_url}/pool/nope{MSG}", "POST",
                         {"model": "m", "messages": [], "max_tokens": 8})
        self.assertEqual(code, 400)
        self.assertEqual(out["type"], "error")
        self.assertEqual(out["error"]["type"], "not_found_error")

    def test_path_entry_pool_disabled_503_retry_after(self):
        """池 503 面复用既有语义：pool_disabled 503 + Retry-After: 10；
        记账 model 列保留原请求名。"""
        self._put({"fabric-off": _pool(enabled=False, candidates=[
            _cloud("c1", 1, "ppath-ok")])})
        status, out, headers = _post_hdrs(
            f"{self.gw.base_url}/pool/off/v1/chat/completions",
            {"model": "hardcoded", "messages": []})
        self.assertEqual(status, 503)
        self.assertEqual(out["status"], "pool_disabled")
        self.assertEqual(headers.get("Retry-After"), "10")
        row = _latest_row(self, self.gw)
        self.assertEqual(row["model"], "fabric-off")
        self.assertEqual(row["route"], "/pool/{name}/v1/chat/completions")

    def test_path_entry_no_ready_target_503(self):
        """候选模型不在 provider 启用清单 → no_ready_target 503（与 /v1 面
        同判）。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "ppath-ok", model_id="not-enabled")])})
        status, out, _ = _post_hdrs(
            f"{self.gw.base_url}/pool/web/v1/chat/completions",
            {"model": "hardcoded", "messages": []})
        self.assertEqual(status, 503)
        self.assertEqual(out["status"], "no_ready_target")

    def test_path_entry_requires_valid_key(self):
        """鉴权与 /v1 面同 key 门禁：缺失/错误 key → 401 invalid_api_key。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "ppath-ok")])})
        code, out = _post_raw(f"{self.gw.base_url}/pool/web/v1/chat/completions",
                              {"model": "m", "messages": []})
        self.assertEqual(code, 401)
        self.assertEqual(out["error"], "invalid_api_key")
        code, out = _post_raw(f"{self.gw.base_url}/pool/web/v1/chat/completions",
                              {"model": "m", "messages": []},
                              {"Authorization": "Bearer sk-wrong"})
        self.assertEqual(code, 401)

    def test_path_entry_double_prefix_stays_unknown(self):
        """字面归一不剥前缀：/pool/fabric-web → fabric-fabric-web（未知池
        400）——路由归一是机械映射，不做二次猜名。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "ppath-ok")])})
        code, out = call(
            f"{self.gw.base_url}/pool/fabric-web/v1/chat/completions",
            "POST", {"model": "m", "messages": []})
        self.assertEqual(code, 400)
        self.assertEqual(out["status"], "unknown_pool")

    def test_path_entry_unmatched_suffix_or_method_404(self):
        """未列后缀/方法错配 → 既有 404 not_found（不误入池面）。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "ppath-ok")])})
        code, out = call(f"{self.gw.base_url}/pool/web/v1/models", "POST",
                         {"model": "m"})
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "not_found")
        code, out = call(f"{self.gw.base_url}/pool/web/v1/other", "POST",
                         {"model": "m"})
        self.assertEqual(code, 404)
        code, out = call(f"{self.gw.base_url}/pool/web/v1/chat/completions")
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "not_found")

    def test_path_entry_models_view_pool_projection(self):
        """/pool/<name>/v1/models = 四源合并的池过滤投影：只列该池当前
        可服务候选的物理模型（未启用候选不列），sources 沿合并视图原值，
        protocols 为池选择逐协议判定。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "ppath-ok", "cloud-model"),
            _cloud("c2", 2, "ppath-ok", "not-enabled")])})
        code, out = call(f"{self.gw.base_url}/pool/web/v1/models")
        self.assertEqual(code, 200)
        self.assertEqual(out["object"], "list")
        self.assertEqual(out["data"], [
            {"id": "cloud-model", "object": "model",
             "protocols": ["anthropic", "openai"], "sources": ["cloud"]}])

    def test_pool_models_unknown_pool_400(self):
        code, out = call(f"{self.gw.base_url}/pool/nope/v1/models")
        self.assertEqual(code, 400)
        self.assertEqual(out["status"], "unknown_pool")

    def test_pool_models_disabled_503_retry_after(self):
        """池不可用 → 既有池错误归位（pool_disabled 503 + Retry-After）。"""
        self._put({"fabric-off": _pool(enabled=False, candidates=[
            _cloud("c1", 1, "ppath-ok")])})
        status, out, headers = _get_hdrs(
            f"{self.gw.base_url}/pool/off/v1/models")
        self.assertEqual(status, 503)
        self.assertEqual(out["status"], "pool_disabled")
        self.assertEqual(headers.get("Retry-After"), "10")

    def test_pool_models_requires_valid_key(self):
        """池模型视图与 /v1/models 同 key 门禁（401 invalid_api_key）。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "ppath-ok")])})
        req = urllib.request.Request(f"{self.gw.base_url}/pool/web/v1/models")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                code, out = r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            code, out = e.code, json.loads(e.read())
        self.assertEqual(code, 401)
        self.assertEqual(out["error"], "invalid_api_key")


if __name__ == "__main__":
    unittest.main()
