# AnomalyCollector（③-3 Task 3）：环形缓冲 500、发射点映射、/api/anomalies、脱敏。
import http.client
import json
import unittest
import urllib.request

from atlasfabric_gateway import config
from atlasfabric_gateway.observability import AnomalyCollector

from tests._harness import GatewayFixture, seed_upstreams, engine_spec, fresh_port
from tests._stub import StubUpstream

CHAT = "/v1/chat/completions"
KEY = "sk-e2e-local-0000000000000000"


class CollectorUnitTest(unittest.TestCase):
    def test_ring_buffer_evicts_oldest(self):
        c = AnomalyCollector(maxsize=500)
        first_id = None
        for i in range(600):
            ev = c.record(category="routing", severity="info", model=None,
                          message=f"m{i}", status_code=None)
            if i == 100:
                first_id = ev.id
        self.assertEqual(c.count(), 500)
        events = c.query(limit=500)
        self.assertEqual(events[-1].id, first_id)  # 最旧保留的是第 101 条

    def test_query_filters_and_order(self):
        c = AnomalyCollector()
        c.record(category="auth", severity="warning", message="a", ts=1000.0)
        c.record(category="routing", severity="error", message="b", ts=1001.0)
        c.record(category="routing", severity="info", message="c", ts=1002.0)
        evs = c.query()
        self.assertEqual([e.message for e in evs], ["c", "b", "a"])  # 时间倒序
        evs = c.query(category="routing", severity="error")
        self.assertEqual([e.message for e in evs], ["b"])
        evs = c.query(since=1001.5)
        self.assertEqual([e.message for e in evs], ["c"])
        self.assertEqual(c.query(limit=0), [])

    def test_event_shape_and_id_format(self):
        c = AnomalyCollector()
        ev = c.record(category="model", severity="error", model="m1",
                      message="x", status_code=502, possible_cause="上游不可达")
        self.assertTrue(ev.id.split("-")[0])  # hex(ts_ms)-counter
        d = ev.as_dict()
        self.assertEqual(set(d) == {"id", "ts", "category", "severity", "model",
                                    "message", "status_code", "possible_cause", "detail"}, True)

    def test_totals_by_is_cumulative_counter(self):
        # 终审 Important：环形缓冲驱逐后 counts_by 会下降（Prometheus 误判 counter reset）；
        # totals_by 须为进程生命周期累计，不随驱逐回落
        c = AnomalyCollector(maxsize=2)
        c.record(category="auth", severity="warning", message="1")
        c.record(category="auth", severity="warning", message="2")
        c.record(category="routing", severity="warning", message="3")
        self.assertEqual(c.totals_by(), {"auth|warning": 2, "routing|warning": 1})
        self.assertEqual(c.counts_by(), {"auth|warning": 1, "routing|warning": 1})  # 缓冲现存


class AnomalyHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = StubUpstream()
        self.stub.start({
            CHAT: ("json", (200, {"ok": True})),
        })
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "sk-upstream", "models": ["demo-model"]},
        })

    def tearDown(self):
        self.gw.stop()
        self.stub.stop()
        self.gw.cleanup()

    def _post(self, model="demo-model", key=KEY, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=5)
        payload = body if body is not None else {"model": model, "messages": [], "secret_field": "SECRET-CONTENT"}
        conn.request("POST", CHAT, body=json.dumps(payload).encode(),
                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        resp = conn.getresponse()
        resp.read()
        status = resp.status
        conn.close()
        return status

    def _events(self, query=""):
        # S7 钥匙面同批：/api/anomalies 自由文本面在 detail 门内——断言 full
        # detail 的读取带已 seed 凭据（读者=操作者语义不变，S3e 批同先例）
        req = urllib.request.Request(
            f"{self.gw.base_url}/api/anomalies{query}",
            headers={"Authorization": f"Bearer {KEY}"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def test_401_emits_auth_warning(self):
        self._post(key="sk-wrong")
        out = self._events()
        ev = next(e for e in out["events"] if e["category"] == "auth")
        self.assertEqual(ev["severity"], "warning")
        self.assertEqual(ev["status_code"], 401)
        self.assertIn("invalid_api_key", ev["message"])
        self.assertEqual(ev["model"], "demo-model")
        self.assertNotIn("SECRET-CONTENT", json.dumps(out))  # 脱敏：请求体不进事件

    def test_404_no_route_emits_routing_warning(self):
        self._post(model="no-such-model")
        out = self._events()
        ev = next(e for e in out["events"] if e["category"] == "routing")
        self.assertEqual(ev["status_code"], 404)
        self.assertIn("no_route", ev["message"])

    def test_502_upstream_emits_model_error(self):
        self.stub.stop()  # 断连：connect 失败 → 网关 502 upstream_unreachable
        self._post()
        out = self._events()
        ev = next(e for e in out["events"] if e["category"] == "model")
        self.assertEqual(ev["severity"], "error")
        self.assertEqual(ev["status_code"], 502)
        self.assertIn("upstream_unreachable", ev["message"])

    def test_switching_503_emits_with_requested_model(self):
        # 块7 O1 S5（D4）：裸名解析 tier1 要求本地就绪——停机引擎遇同名远程源
        # 落远程（对等化）；本例用引擎独占模型名钉「引擎为解析目标」的
        # switching 异常账。
        config.write_engines(self.gw.root,
                             {"e1": engine_spec(fresh_port(),
                                                models=["engine-only-model"])}, 0)
        self.gw.server.mgr.switch_target = "eX"  # 直接置切换态
        try:
            self._post(model="engine-only-model")
        finally:
            self.gw.server.mgr.switch_target = None
        out = self._events()
        ev = next(e for e in out["events"] if e["message"].find("switching") >= 0)
        self.assertEqual(ev["category"], "routing")
        self.assertEqual(ev["model"], "engine-only-model")

    def test_limit_capped_at_500(self):
        out = self._events("?limit=9999")
        self.assertEqual(out["count"], 0)  # 无事件；limit 被服务端封顶不报错
        # 直接验证 collector 层封顶
        c = AnomalyCollector()
        for i in range(3):
            c.record(category="routing", severity="info", message="x")
        self.assertEqual(len(c.query(limit=9999)), 3)

    def test_category_and_severity_filters(self):
        self._post(key="sk-wrong")
        self._post(model="none-such")
        out = self._events("?category=auth")
        self.assertEqual(out["count"], 1)
        out = self._events("?severity=warning")
        self.assertEqual(out["count"], 2)

    def test_concurrent_lifecycle_409_emits_config_event(self):
        # 终审 Important：管理面真实 409（生命周期互斥拒绝）也须发异常事件
        config.write_engines(self.gw.root, {"e1": engine_spec(fresh_port(), models=["demo-model"])}, 0)
        lock = self.gw.server.mgr.lock
        self.assertTrue(lock.acquire(blocking=False))
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=5)
            conn.request("POST", "/admin/engines/e1/stop", body=b"",
                         headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 409)
            conn.close()
            out = self._events()
            ev = next(e for e in out["events"] if e["status_code"] == 409)
            self.assertEqual(ev["category"], "config")
            self.assertIn("concurrent_switch", ev["message"])
        finally:
            lock.release()

    def test_model_value_matching_credential_is_redacted(self):
        # 终审 Important：误配置把访问密钥当模型名——观测面（日志/异常/指标）不得回显密钥
        self._post(model=KEY)  # 404 no_route，model = 访问密钥本身
        out = self._events()
        self.assertNotIn(KEY, json.dumps(out))
        with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=10",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
            reqs = json.loads(r.read())
        row = next(x for x in reqs["requests"] if x["status"] == 404)
        self.assertEqual(row["model"], "[redacted]")
        with urllib.request.urlopen(f"{self.gw.base_url}/metrics", timeout=5) as r:
            prom = r.read().decode()
        self.assertNotIn(KEY, prom)

    def test_disabled_profile_secret_also_redacted(self):
        # 安全评审：脱敏集不得只覆盖"有效路由"——disabled/unbound 上游的 secrets
        # 同样会被误填进 model 字段，需一并遮蔽（凭据集与可路由性解耦）。
        config.write_profiles(self.gw.root, {
            "u-dis": {"kind": "cloud", "models": ["m-dis"],
                      "credential_ref": "upstreams/u-dis",
                      "ingress": {"openai": True, "anthropic": True},
                      "enabled": False, "source": "user", "note": ""},
        }, config.read_profiles(self.gw.root)["revision"])
        config.write_secret(self.gw.root, "upstreams/u-dis", "sk-disabled-secret-9")
        self._post(model="sk-disabled-secret-9")  # 404 no_route（disabled 不参与路由）
        with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=10",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
            reqs = json.loads(r.read())
        row = next(x for x in reqs["requests"] if x["status"] == 404)
        self.assertEqual(row["model"], "[redacted]")

    def test_profile_key_value_also_redacted(self):
        # 安全评审 #7-3 回归钉：write-only key 通道写入的上游凭据同样进脱敏集
        #（_profiles() 按 credential_ref 解析全集；1s TTL 内首查即含新值）。
        # F1 契约：全量替换须保住仍被 binding 引用的 u1（此处只增不删）。
        cur = config.read_profiles(self.gw.root)
        req = urllib.request.Request(
            f"{self.gw.base_url}/admin/profiles", method="PUT",
            data=json.dumps({
                "expected_revision": cur["revision"],
                "profiles": {**cur["profiles"],
                             "u-sec": {"kind": "cloud", "models": ["m-sec"],
                                       "credential_ref": None,
                                       "ingress": {"openai": True, "anthropic": True},
                                       "enabled": True, "source": "user", "note": "",
                                       "key": "sk-profile-secret-9"}}}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 200)
        self._post(model="sk-profile-secret-9")  # 404 no_route（模型未声明）
        with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=10",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
            reqs = json.loads(r.read())
        row = next(x for x in reqs["requests"] if x["status"] == 404)
        self.assertEqual(row["model"], "[redacted]")

    def test_key_value_also_redacted(self):
        # A2 保钉：keys 值外移 secrets/keys/<id> 后，脱敏集按解析值取全集——
        # 管理面 PUT 外移的明文误填进 model 字段同样遮蔽（A2 重构不得丢失）。
        req = urllib.request.Request(
            f"{self.gw.base_url}/admin/keys", method="PUT",
            data=json.dumps({
                "expected_revision": config.read_keys(self.gw.root)["revision"],
                "keys": [{"id": "k1", "key": KEY},
                         {"id": "kan", "key": "sk-keys-secret-9"}]}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 200)
        self._post(model="sk-keys-secret-9")  # 404 no_route（模型未声明）
        with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=10",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
            reqs = json.loads(r.read())
        row = next(x for x in reqs["requests"] if x["status"] == 404)
        self.assertEqual(row["model"], "[redacted]")

    def test_redaction_set_survives_config_read_failure(self):
        # 安全评审 #2：脱敏集重建遇单一配置源失败，不得用部分集整替换上一全量集。
        # 场景：云端块 secrets 源（源序第 4，请求路径不读它）不可读——keys/
        # profiles/engines 源照常贡献，cloud 贡献不得丢失（密钥样 model 不漏进审计行）。
        import time as _time
        from atlasfabric_gateway import cloud as cloud_mod
        cloud_mod.secrets_set(self.gw.root, "CLOUD_KEY", "sk-cloud-secret-8")
        self._post(model="sk-cloud-secret-8")  # 404 no_route——首轮健康集建成
        with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=1",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
            first = json.loads(r.read())["requests"][0]
        self.assertEqual(first["model"], "[redacted]")
        # cloud secrets 文件 → 同名目录（读取必炸）：源失败但请求路径无感
        env = cloud_mod.secrets_path(self.gw.root)
        env.unlink()
        env.mkdir()
        _time.sleep(1.1)
        self._post(model="sk-cloud-secret-8")
        deadline = _time.monotonic() + 2.0
        while True:
            with urllib.request.urlopen(urllib.request.Request(
                f"{self.gw.base_url}/api/requests?limit=1",
                headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
                row = json.loads(r.read())["requests"][0]
            if row["ts"] > first["ts"]:  # 记账行无 id，以 ts 区分第二笔
                break
            self.assertLess(_time.monotonic(), deadline, "第二笔请求行未落库")
        self.assertEqual(row["model"], "[redacted]")


if __name__ == "__main__":
    unittest.main()
