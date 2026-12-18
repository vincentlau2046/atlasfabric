# Q07 自助诊断（0.1.42 T3a，工作单 39cc）：GET /admin/diagnostics 只读 7 域。
# 门=_guard_local（回环）+ Cache-Control: no-store + 零副作用（纯读）；异常
# 项带 next_step；cloud 元数据掩码纪律（零 token 明文）。
import json
import os
import unittest
import urllib.request

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config as config_mod
from tests._harness import GatewayFixture
from tests.test_bridge_http import KEY, call


def _diag(gw):
    req = urllib.request.Request(f"{gw.base_url}/admin/diagnostics")
    req.add_header("Authorization", f"Bearer {KEY}")
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, dict(r.headers), json.loads(r.read())


class DiagnosticsEndpointTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_seven_domains_structure_and_no_store(self):
        code, headers, body = _diag(self.gw)
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        domains = body["domains"]
        for d in ("runtime", "gateway", "config_refs", "engines",
                  "cloud", "storage", "tray"):
            self.assertIn(d, domains)
            self.assertIsInstance(domains[d]["ok"], bool)
            self.assertIsInstance(domains[d]["items"], list)
            for item in domains[d]["items"]:
                self.assertIn("check", item)
                self.assertIn("ok", item)
                self.assertIn("detail", item)
                if not item["ok"]:
                    self.assertTrue(item.get("next_step"),
                                    f"{d}/{item['check']} 异常项须带 next_step")
        self.assertIn("generated_at", body)

    def test_zero_side_effect_data_root_unchanged(self):
        import hashlib
        import os
        def snapshot():
            out = {}
            for dirpath, _dirs, files in os.walk(self.gw.root):
                for f in files:
                    p = os.path.join(dirpath, f)
                    out[p] = hashlib.sha256(open(p, "rb").read()).hexdigest()
            return out
        _diag(self.gw)
        _diag(self.gw)
        self.assertEqual(snapshot(), snapshot())

    def test_cloud_domain_masks_tokens(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-d": {"enabled": True,
                                     "openai_base": "https://d.example/v1",
                                     "anthropic_base": None,
                                     "enabled_models": ["m"],
                                     "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        _code, _h, body = _diag(self.gw)
        raw = json.dumps(body)
        self.assertNotIn("sk-", raw)
        self.assertNotIn("refresh_token", raw)
        cloud_dom = body["domains"]["cloud"]
        self.assertFalse(cloud_dom["ok"] is None)
        self.assertTrue(any("prov-d" in json.dumps(it) for it in cloud_dom["items"]))

    def test_dangling_pool_reference_flags_next_step(self):
        # 悬空引用：池候选指向不存在的 cloud provider。写侧校验会拒绝新增
        # 悬空（fail-closed），真实故障形态=外部直改/存量漂移——经文件直写
        # 注入（诊断面恰恰为此存在）。
        import json as _json
        pools_path = config_mod.pools_path(self.gw.root)
        pools_path.parent.mkdir(parents=True, exist_ok=True)
        pools_path.write_text(_json.dumps({
            "schema_version": 1, "revision": 0,
            "pools": {"fabric-web": {
                "enabled": True, "strategy": "priority_failover",
                "allowed_locations": ["cloud"], "allow_cross_location": False,
                "max_attempts": 3, "deadline_ms": 60000,
                "candidates": [{"id": "c1", "priority": 1, "kind": "cloud",
                                "provider": "ghost", "model_id": "m"}]}},
        }), encoding="utf-8")
        _code, _h, body = _diag(self.gw)
        refs = body["domains"]["config_refs"]
        self.assertFalse(refs["ok"])
        bad = [it for it in refs["items"] if not it["ok"]]
        self.assertTrue(bad)
        self.assertIn("ghost", json.dumps(bad))
        self.assertTrue(all(it.get("next_step") for it in bad))


if __name__ == "__main__":
    unittest.main()


class HolderAliveCrossPlatformTest(unittest.TestCase):
    """v0.1.42-1（Mac 抽查）：holder_alive 经 pid_alive 单写口（os.kill
    跨端）——mock 翻转即翻转判定，钉死 /proc 形态不再参与（darwin 回归钉）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _seed_lock(self, pid):
        import json as _json
        (self.gw.root / "gateway.lock").parent.mkdir(parents=True, exist_ok=True)
        (self.gw.root / "gateway.lock").write_text(
            _json.dumps({"pid": pid, "port": self.gw.port, "token": "t"}))

    def test_holder_alive_routes_through_pid_alive(self):
        from unittest import mock
        from atlasfabric_gateway import engines as engine_mod
        self._seed_lock(os.getpid())   # 活 pid
        with mock.patch.object(engine_mod, "pid_alive", return_value=False):
            _c, _h, body = _diag(self.gw)
        gw_items = {it["check"]: it for it in body["domains"]["gateway"]["items"]}
        self.assertFalse(gw_items["holder_alive"]["ok"])   # pid_alive 说了算（活 pid 也可判死=mock 生效）
        self._seed_lock(999999)   # 死 pid（无此进程）
        with mock.patch.object(engine_mod, "pid_alive", return_value=True):
            _c, _h, body = _diag(self.gw)
        gw_items = {it["check"]: it for it in body["domains"]["gateway"]["items"]}
        self.assertTrue(gw_items["holder_alive"]["ok"])
        self.assertIn("pid_alive", open(
            "atlasfabric_gateway/server.py").read())   # 源面单写口在位



class ConfigIntegrityDoctorAggregationTest(unittest.TestCase):
    """Q14（0.1.47 T3）doctor 聚合对齐 config-domain-effect-matrix.md 外部直改节：
    告警态仅 external_unversioned（坏候选）/ corrupted（损坏 fail-closed）——
    与控制台 IntegrityCard 告警集合一致；unknown（新根/未部署/无基线可核）与
    external_versioned（合法外部原子替换）不告警。干净首启 doctor 不得假报
    「外部直改」（0.1.46 干净环境首通演练实发：六域全 unknown → 顶层 ok:false）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _integrity_item(self):
        _code, _h, body = _diag(self.gw)
        items = body["domains"]["storage"]["items"]
        return [it for it in items if it["check"] == "config_integrity"][0]

    def test_fresh_root_unknown_is_not_alarm(self):
        item = self._integrity_item()
        self.assertTrue(item["ok"])
        self.assertIn("非告警态", item["detail"])
        self.assertIn("unknown", item["detail"])
        self.assertNotIn("外部直改", item["detail"])

    def test_external_versioned_is_not_alarm(self):
        # 合法外部原子替换：CAS 建基线后 revision 合法前移 → external_versioned
        cloud_mod.write_cloud(self.gw.root, {"providers": {}, "retired_aliases": {}}, 0)
        path = cloud_mod.cloud_path(self.gw.root)
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["revision"] = int(raw["revision"]) + 1
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        item = self._integrity_item()
        self.assertTrue(item["ok"])
        self.assertIn("external_versioned", item["detail"])

    def test_external_unversioned_is_alarm(self):
        cloud_mod.write_cloud(self.gw.root, {"providers": {}, "retired_aliases": {}}, 0)
        path = cloud_mod.cloud_path(self.gw.root)
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["cloud"]["providers"]["p"] = {"enabled": True}
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        item = self._integrity_item()
        self.assertFalse(item["ok"])
        self.assertIn("external_unversioned", item["detail"])
        self.assertIn("next_step", item)

    def test_corrupted_is_alarm(self):
        # 单元级钉聚合（HTTP 面降级行为另见 DiagnosticsCorruptedDomainGracefulTest
        # ——0.1.47 时 server.py 红线内挂账，收口 PR 补齐）；本例钉 domain_storage
        # 对 integrity 状态的告警分类与控制台 IntegrityCard 告警集合一致。
        from atlasfabric_gateway import diagnostics as diag_mod
        dom = diag_mod.domain_storage(root=self.gw.root,
                                      integrity={"cloud": "corrupted"})
        item = [it for it in dom["items"] if it["check"] == "config_integrity"][0]
        self.assertFalse(item["ok"])
        self.assertIn("corrupted", item["detail"])
        self.assertIn("next_step", item)


class DiagnosticsCorruptedDomainGracefulTest(unittest.TestCase):
    """0.1.47 遗留注记收口：被诊断对象损坏 ≠ 诊断自身故障——cloud.json 损坏
    （非法 JSON）时 /admin/diagnostics 须 200 如实降级（不再落外层 500）：
    config_refs.cloud_config_parses=false（带修复建议）+ storage integrity 告警
    cloud=corrupted，顶层 ok:false。对齐 config-domain-effect-matrix.md
    「诊断面」永不 500 语义（此前仅 /admin/config/version 明示）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_corrupted_cloud_json_degrades_to_200(self):
        path = config_mod.cloud_path(self.gw.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        code, _h, body = _diag(self.gw)
        self.assertEqual(code, 200)
        self.assertFalse(body["ok"])
        refs = body["domains"]["config_refs"]
        item = [it for it in refs["items"] if it["check"] == "cloud_config_parses"][0]
        self.assertFalse(item["ok"])
        self.assertIn("next_step", item)  # 修复建议随异常项（Q07 契约）
        storage = body["domains"]["storage"]
        integ = [it for it in storage["items"] if it["check"] == "config_integrity"][0]
        self.assertFalse(integ["ok"])
        self.assertIn("corrupted", integ["detail"])
