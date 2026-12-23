# 请求日志契约（实施计划 Task 3）：元数据行、无请求体/无密钥、状态计数。
import http.client
import json
import os
import shutil
import tempfile
import unittest
import urllib.request
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway.requestlog import RequestLog

from tests._harness import GatewayFixture, seed_upstreams
from tests._stub import StubUpstream

CHAT = "/v1/chat/completions"
KEY = "sk-e2e-local-0000000000000000"


class RequestLogTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = StubUpstream()
        self.stub.start({CHAT: ("json", (200, {"ok": True}))})
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "sk-upstream", "models": ["demo-model"]},
        })

    def tearDown(self):
        self.gw.stop()
        self.stub.stop()
        self.gw.cleanup()

    def _post(self, model="demo-model", key=KEY):
        conn = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=5)
        conn.request("POST", CHAT, body=json.dumps({"model": model, "messages": []}).encode(),
                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        resp = conn.getresponse()
        resp.read()
        status = resp.status
        conn.close()
        return status

    def test_rows_recorded_without_bodies(self):
        self._post()
        self._post()
        self._post(model="other-model")  # 404 也入账
        self._post(key="sk-wrong")  # 401 也入账
        with urllib.request.urlopen(f"{self.gw.base_url}/api/requests?limit=50", timeout=5) as r:
            out = json.loads(r.read())
        rows = out["requests"]
        self.assertGreaterEqual(len(rows), 4)
        allowed = {"ts", "route", "model", "upstream", "status", "duration_ms", "request_bytes", "response_bytes", "error",
                   "ttft_ms", "tokens_in", "tokens_in_cached", "tokens_out",
                   "key_name",  # v4（P2 D5）：审计列——标识名/ID，绝非 key 明文
                   "pool_summary",  # v5（块4 T5/N7）：池摘要（C1 固定码，无上游原文）
                   "provider",  # v6（块10 O4 S6）：provider 归属列（云端转发记账）
                   "direction",  # v7（0.1.41 T3/Q38-7）：记账 direction 枚举列
                   "id"}  # v8 面（0.1.56 R3）：行 id（关联号）——跳转主键，非身份字段
        for row in rows:
            self.assertTrue(set(row) <= allowed)
            self.assertNotIn("body", row)
            self.assertNotIn("key", row)
        self.assertEqual(rows[0]["route"], CHAT)
        statuses = {row["status"] for row in rows}
        self.assertTrue({200, 404, 401} <= statuses)
        with urllib.request.urlopen(f"{self.gw.base_url}/api/status", timeout=5) as r:
            status_view = json.loads(r.read())
        self.assertGreaterEqual(status_view["requests_total"], 4)


class RequestLogPermsTest(unittest.TestCase):
    """加固（0.1.10 ③）：requests.db 文件本体 0600（sqlite 以 umask 落 0644）、
    自建父目录 0700；与 data/ 同隐私类的纵深防御——既有库二次打开自愈、写入后不回退。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="af-rl-perms-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_db_0600_and_fresh_parent_0700(self):
        old = os.umask(0o022)
        try:
            db = Path(self.tmp) / "data" / "requests.db"
            RequestLog(db)
            self.assertEqual(db.stat().st_mode & 0o777, 0o600, "requests.db 应为 0600")
            self.assertEqual(db.parent.stat().st_mode & 0o777, 0o700, "自建父目录应为 0700")
        finally:
            os.umask(old)

    def test_existing_db_self_heals_and_survives_writes(self):
        old = os.umask(0o022)
        try:
            db = Path(self.tmp) / "requests.db"
            RequestLog(db)
            os.chmod(db, 0o644)  # 模拟存量 0.1.9 库（umask 落 0644）
            rl = RequestLog(db)
            self.assertEqual(db.stat().st_mode & 0o777, 0o600, "二次打开应自愈到 0600")
            rl.record("/v1/chat/completions", None, None, 200, 1, 0, 0)
            self.assertEqual(db.stat().st_mode & 0o777, 0o600, "写入后仍 0600")
            self.assertEqual(rl.total(), 1)
        finally:
            os.umask(old)


class LegacySchemaMigrationTest(unittest.TestCase):
    """T8 e2e 暴露（原 0.1.8 起潜伏）：v0 夹具库（9 列无 id）经启动迁移后
    recent()/window_rows() 的 ORDER BY id 崩——id 列从不被迁移补齐。
    rowid 语义对两种表形一致（id INTEGER PRIMARY KEY 即 rowid 别名；
    无显式 id 时隐式 rowid 仍单调），读路径改 rowid 修复。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="af-reqlog-legacy-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _legacy_db(self):
        import sqlite3
        db = Path(self.tmp) / "requests.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE requests (ts TEXT, route TEXT, model TEXT,"
                    " upstream TEXT, status INTEGER, duration_ms INTEGER,"
                    " request_bytes INTEGER, response_bytes INTEGER, error TEXT)")
        con.execute("INSERT INTO requests VALUES ('2026-12-01T00:00:00Z',"
                    "'/v1/chat','if-model-a','u-a',200,10,10,10,NULL)")
        con.execute("PRAGMA user_version = 0")
        con.commit()
        con.close()
        return db

    def test_recent_on_migrated_legacy_db(self):
        rl = RequestLog(self._legacy_db())
        rl.record("/v1/chat/completions", "fabric-x", "pool:c1", 200, 1, 0, 0,
                  pool_summary={"v": 1, "pool": "fabric-x"})
        rows = rl.recent(limit=10)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["upstream"], "pool:c1")  # 最新在前
        self.assertEqual(rows[1]["model"], "if-model-a")  # 迁移旧行在列
        self.assertIsNone(rows[1]["pool_summary"])

    def test_window_rows_on_migrated_legacy_db(self):
        rl = RequestLog(self._legacy_db())
        rl.record("/v1/chat/completions", None, None, 200, 1, 0, 0)
        rows = rl.window_rows(None)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["model"], None)  # 新行在尾（ASC）

    def test_window_rows_with_from_ts_on_migrated_legacy_db(self):
        """安全评审补充：带时间窗分支同崩（WHERE ts >= ? ORDER BY id）。"""
        rl = RequestLog(self._legacy_db())
        rl.record("/v1/chat/completions", None, None, 200, 1, 0, 0)
        rows = rl.window_rows("2026-12-01T00:00:00Z")
        self.assertEqual(len(rows), 2)
        rows = rl.window_rows("2030-01-01T00:00:00Z")
        self.assertEqual(rows, [])


class RequestAttemptsMeteringTest(unittest.TestCase):
    """C1 · T-18 计量面（FR-18/AC-18，0.1.57）：每次真实发送一条计量事件——
    以 request_id+ordinal 去重（UNIQUE+INSERT OR IGNORE，幂等=同投影重放）；
    候选跳过不计费；已发送失败尝试保留上游用量；流中断缺尾包与旧行缺证据
    =unknown（区分已知零）；直连按一次尝试（ordinal 钉 1）；缓存分列
    cache_read/cache_creation（评审 C1-1：Anthropic 写价与读价不得压扁）；
    摘要截断标注覆盖不全；清理联动同事务（删行后明细零残留）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="af-rl-metering-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _tmp_path(self):
        return Path(self.tmp) / "requests.db"

    def _summary(self, *, attempts, truncated=False):
        return {
            "v": 1, "pool": "fabric-m", "protocol": "openai",
            "config_revision": 3, "requested_model": "fabric-m",
            "first_attempted": None, "final_target": None,
            "attempt_count": len([a for a in attempts if a.get("admitted")]),
            "retry_count": 0, "fallback_count": 0, "outcome": "ok",
            "candidate_order": [], "truncated": truncated,
            "attempts_total": len(attempts), "attempts": attempts,
        }

    def _pool_row(self, rl, summary):
        rl.record("chat", "fabric-m", "pool:fabric-m", 200, 10, 5, 10,
                  pool_summary=summary)
        rows = rl.recent(limit=1)
        return rows[0]

    def test_ac18_skip_failed_with_usage_success_replay_idempotent(self):
        """AC-18 主例：跳过一次、失败一次有用量、成功一次有用量——计量恰
        两条真实发送；重复提交（同投影重放）金额不叠加。"""
        rl = RequestLog(self._tmp_path())
        summary = self._summary(attempts=[
            {"ordinal": 1, "candidate_id": "c1", "status": None,
             "error": "cooldown_admission", "admitted": False},
            {"ordinal": 2, "candidate_id": "c2", "status": 502,
             "error": "upstream_502", "admitted": True, "ok": False,
             "committed": False, "tokens_in": 120, "cache_read": 20,
             "cache_creation": 0, "tokens_out": 5, "usage_known": True,
             "provider": "prov-a", "physical_model": "model-a"},
            {"ordinal": 3, "candidate_id": "c3", "status": 200,
             "error": None, "admitted": True, "ok": True, "committed": True,
             "tokens_in": 300, "cache_read": 100, "cache_creation": 40,
             "tokens_out": 50, "usage_known": True,
             "provider": "prov-b", "physical_model": "model-b"},
        ])
        row = self._pool_row(rl, summary)
        rid = row["id"]
        meter = rl.attempts_of(rid)
        self.assertEqual([m["ordinal"] for m in meter], [2, 3])  # 跳过不计费
        self.assertEqual(meter[0]["tokens_in"], 120)
        self.assertEqual(meter[1]["tokens_in"], 300)
        # 幂等：同投影重放（迁移回填/写重试形）金额不叠加
        rl.reproject_attempts(rid, summary)
        self.assertEqual(len(rl.attempts_of(rid)), 2)
        self.assertEqual(rl.attempts_of(rid)[0]["tokens_in"], 120)

    def test_ac18_stream_missing_tail_and_legacy_unknown_vs_known_zero(self):
        """AC-18：流中断缺尾包=unknown；旧行缺证据=unknown（列缺省 0 非证据）；
        明确报告零用量的记录=已知零（usage_known=1 + tokens 全 0）。"""
        rl = RequestLog(self._tmp_path())
        summary = self._summary(attempts=[
            {"ordinal": 1, "candidate_id": "c1", "status": 200,
             "error": "premature_eof", "admitted": True, "ok": False,
             "committed": True, "usage_known": False,
             "provider": "prov-a", "physical_model": "model-a"},
            {"ordinal": 2, "candidate_id": "c2", "status": 200,
             "error": None, "admitted": True, "ok": True, "committed": True,
             "tokens_in": 0, "cache_read": 0, "cache_creation": 0,
             "tokens_out": 0, "usage_known": True,
             "provider": "prov-a", "physical_model": "model-a"},
        ])
        row = self._pool_row(rl, summary)
        meter = rl.attempts_of(row["id"])
        self.assertEqual(meter[0]["usage_known"], 0)
        self.assertEqual(meter[0]["unknown_reason"], "stream_no_tail")
        self.assertIsNone(meter[0]["tokens_in"])
        self.assertEqual(meter[1]["usage_known"], 1)     # 已知零
        self.assertEqual(meter[1]["tokens_in"], 0)
        self.assertIsNone(meter[1]["unknown_reason"])
        # 旧行（v7 时代）无明细 → 计量面 unknown，不回填不冒认
        rl.record("chat", "m", "eng:e", 200, 5, 1, 2, pool_summary=None)
        legacy = rl.recent(limit=1)[0]
        self.assertEqual(rl.attempts_of(legacy["id"]), [])
        self.assertIsNone(rl.metering_coverage(legacy["id"])["known"])

    def test_direct_route_single_attempt_ordinal_one(self):
        """直连按一次尝试处理：ordinal 钉 1；provider/model 取行身份。
        无 token 证据（未达上游的 401/无用量错误体）→ 不投影计量行
        （未实发不冒认事件；聚合面 coverage=None=未知，诚实缺省）。"""
        rl = RequestLog(self._tmp_path())
        rl.record("chat", "prov-x/model-x", "cloud:prov-x", 200, 5, 1, 2,
                  tokens_in=120, tokens_out=8, provider="prov-x")
        row = rl.recent(limit=1)[0]
        meter = rl.attempts_of(row["id"])
        self.assertEqual([m["ordinal"] for m in meter], [1])
        self.assertEqual(meter[0]["tokens_in"], 120)
        self.assertEqual(meter[0]["tokens_out"], 8)
        self.assertEqual(meter[0]["provider"], "prov-x")
        self.assertEqual(meter[0]["usage_known"], 1)
        # 无证据直连行（401 未实发）→ 零计量行 + coverage 未知
        rl.record("chat", "prov-x/model-x", "cloud:prov-x", 401, 5, 1, 2,
                  tokens_in=0, tokens_out=0, provider="prov-x")
        row2 = rl.recent(limit=1)[0]
        self.assertEqual(rl.attempts_of(row2["id"]), [])
        self.assertIsNone(rl.metering_coverage(row2["id"])["known"])

    def test_truncated_summary_marked_partial_coverage(self):
        """摘要截断 → 计量行 truncated=1（覆盖不全标注，防伪完整）。"""
        rl = RequestLog(self._tmp_path())
        summary = self._summary(
            attempts=[{"ordinal": 1, "candidate_id": "c1", "status": 200,
                       "admitted": True, "ok": True, "committed": True,
                       "tokens_in": 10, "tokens_out": 2, "usage_known": True,
                       "provider": "prov", "physical_model": "m"}],
            truncated=True)
        row = self._pool_row(rl, summary)
        meter = rl.attempts_of(row["id"])
        self.assertEqual(meter[0]["truncated"], 1)

    def test_malformed_ordinal_dropped_not_renumbered(self):
        """钉 B（Mac 交接面终审）：序号缺失/畸形行丢弃不入账、不重编号——
        去重键语义=摘要尝试序，重编号会伪造键（聚合面按未知缺省）。"""
        rl = RequestLog(self._tmp_path())
        summary = self._summary(attempts=[
            {"candidate_id": "cx", "status": 200, "admitted": True,
             "ok": True, "committed": True, "tokens_in": 10,
             "tokens_out": 1, "usage_known": True,
             "provider": "prov", "physical_model": "m"},
            {"ordinal": 2, "candidate_id": "c2", "status": 200,
             "admitted": True, "ok": True, "committed": True,
             "tokens_in": 20, "tokens_out": 2, "usage_known": True,
             "provider": "prov", "physical_model": "m"}])
        row = self._pool_row(rl, summary)
        meter = rl.attempts_of(row["id"])
        self.assertEqual([m["ordinal"] for m in meter], [2])  # cx 无序号→弃

    def test_forget_removes_metering_rows_same_transaction(self):
        """清理联动：删行后明细零残留（同事务，不启用 FK 手工删——仓内惯例）。"""
        rl = RequestLog(self._tmp_path())
        summary = self._summary(attempts=[
            {"ordinal": 1, "candidate_id": "c1", "status": 200,
             "admitted": True, "ok": True, "committed": True,
             "tokens_in": 10, "tokens_out": 2, "usage_known": True,
             "provider": "prov", "physical_model": "m"}])
        row = self._pool_row(rl, summary)
        rid = row["id"]
        self.assertEqual(len(rl.attempts_of(rid)), 1)
        rl.forget(rid)
        self.assertIsNone(rl.get(rid))
        self.assertEqual(rl.attempts_of(rid), [])

    def test_metering_read_shape_whitelist(self):
        """读沿白名单：越形键不外泄（手改 DB/漂移防线同纪律）。"""
        rl = RequestLog(self._tmp_path())
        summary = self._summary(attempts=[
            {"ordinal": 1, "candidate_id": "c1", "status": 200,
             "admitted": True, "ok": True, "committed": True,
             "tokens_in": 10, "tokens_out": 2, "usage_known": True,
             "provider": "prov", "physical_model": "m"}])
        row = self._pool_row(rl, summary)
        with rl._write_lock:
            rl._conn.execute(
                "UPDATE request_attempts SET provider=? WHERE request_id=?",
                ("x\"; DROP TABLE requests;--", row["id"]))
            rl._conn.commit()
        meter = rl.attempts_of(row["id"])
        self.assertEqual(set(meter[0]) <= {
            "request_id", "ordinal", "ts", "provider", "actual_model",
            "tokens_in", "cache_read", "cache_creation", "tokens_out",
            "usage_known", "unknown_reason", "truncated"}, True)


    def test_ac18_http_end_to_end_metering_chain(self):
        """AC-18 全链（真网关）：停用候选（跳过不计费）+ 失败有用量（401 带
        usage 体——401 动作表即切无同目标重试）+ 成功有用量——/api/requests 行的计量恰两条真实发送；
        金额不叠加父记录；跳过候选零计量行。"""
        import time as _t
        import uuid
        from atlasfabric_gateway import cloud as cloud_mod
        from tests._harness import GatewayFixture
        from tests.test_bridge_http import CHAT, KEY, BodyStub, call
        gw = GatewayFixture()
        try:
            code, _ = call(f"{gw.base_url}/admin/keys", "PUT",
                           {"expected_revision": 0,
                            "keys": [{"id": "t", "key": KEY}]})
            self.assertEqual(code, 200)
            sfx = uuid.uuid4().hex[:6]
            fail_body = {"error": {"message": "boom"},
                         "usage": {"prompt_tokens": 120,
                                   "prompt_tokens_details": {"cached_tokens": 20},
                                   "completion_tokens": 5}}
            ok_body = {"usage": {"input_tokens": 300,
                                 "cache_read_input_tokens": 100,
                                 "cache_creation_input_tokens": 40,
                                 "output_tokens": 50}}
            stub = BodyStub({CHAT: ("json", (200, ok_body))})
            stub401 = BodyStub({CHAT: ("json", (401, fail_body))})
            stub.start()
            stub401.start()
            self.addCleanup(stub.stop)
            self.addCleanup(stub401.stop)
            cloud_mod.write_cloud(gw.root, {
                "providers": {
                    f"prov-ok-{sfx}": {"enabled": True,
                                       "openai_base": stub.base_url,
                                       "anthropic_base": None,
                                       "enabled_models": ["cloud-model"],
                                       "model_specs": {}, "aliases": {}},
                    f"prov-fail-{sfx}": {"enabled": True,
                                         "openai_base": stub401.base_url,
                                         "anthropic_base": None,
                                         "enabled_models": ["cloud-model"],
                                         "model_specs": {}, "aliases": {}}},
                "retired_aliases": {}}, 0)
            code, out = call(f"{gw.base_url}/admin/pools", "PUT",
                             {"expected_revision": 0,
                              "pools": {"fabric-m18": {
                                  "enabled": True,
                                  "strategy": "priority_failover",
                                  "allowed_locations": ["cloud"],
                                  "allow_cross_location": False,
                                  "max_attempts": 3, "deadline_ms": 60000,
                                  "candidates": [
                                      {"id": "c0", "priority": 1, "kind": "cloud",
                                       "provider": f"prov-fail-{sfx}",
                                       "model_id": "cloud-model",
                                       "enabled": False},
                                      {"id": "c1", "priority": 2, "kind": "cloud",
                                       "provider": f"prov-fail-{sfx}",
                                       "model_id": "cloud-model"},
                                      {"id": "c2", "priority": 3, "kind": "cloud",
                                       "provider": f"prov-ok-{sfx}",
                                       "model_id": "cloud-model"}]}}})
            self.assertEqual(code, 200, out)
            code, out = call(f"{gw.base_url}{CHAT}", "POST",
                             {"model": "fabric-m18", "messages": []})
            self.assertEqual(code, 200, out)
            deadline = _t.time() + 3.0
            ps = None
            while ps is None and _t.time() < deadline:
                code, rows = call(f"{gw.base_url}/api/requests?limit=3")
                for r in rows.get("requests") or []:
                    if (r.get("pool_summary") or {}).get("pool") == "fabric-m18":
                        ps = r["pool_summary"]
                        rid = r["id"]
                        break
                _t.sleep(0.05)
            self.assertIsNotNone(ps, "池记账行 3s 内未出现")
            # 摘要逐尝试随行：c1 失败有用量（401 体带 usage，缓存分列 OpenAI 形）、c2 成功
            fails = [a for a in ps["attempts"] if a["candidate_id"] == "c1"]
            oks = [a for a in ps["attempts"] if a["candidate_id"] == "c2"]
            self.assertEqual(fails[0]["tokens_in"], 120)
            self.assertEqual(fails[0]["cache_read"], 20)
            self.assertEqual(fails[0]["cache_creation"], 0)   # OpenAI 形无写缓存
            self.assertTrue(fails[0]["usage_known"])
            self.assertEqual(oks[0]["cache_creation"], 40)    # Anthropic 形分列
            self.assertEqual(oks[0]["cache_read"], 100)
            self.assertEqual(oks[0]["tokens_in"], 440)        # 总输入=300+100+40
            self.assertEqual(oks[0]["provider"], f"prov-ok-{sfx}")
            self.assertEqual(oks[0]["physical_model"], "cloud-model")
            rl_mod = self  # noqa: F841 — 命名对齐（无实际用途，占位读）
            # 网关内库计量面：经 HTTP 不可直查——以摘要投影等价断言（同函数）
            from atlasfabric_gateway.requestlog import _metering_rows_for
            meter = _metering_rows_for(rid, ps.get("pool") or "", ps)
            self.assertEqual([m["ordinal"] for m in meter], [1, 2])  # c0 停用不计费（无记录无计量）
            self.assertEqual(meter[0]["tokens_in"], 120)
            self.assertEqual(meter[1]["cache_creation"], 40)
        finally:
            gw.stop()
            gw.cleanup()


if __name__ == "__main__":
    unittest.main()
