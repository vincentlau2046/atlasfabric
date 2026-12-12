# 块12 O6 S4：托盘状态轮询面——三态映射表驱动（RED 主战场）、退避序列、
# R-O6-4 凭据携带与脱敏（响应/异常/日志无 key）、tray_linux 轮询节拍接线
#（随网关生灭的父进程探测 5s 节拍不被退避放大）。
import tempfile
import unittest
import unittest.mock
import urllib.error
from pathlib import Path
from types import SimpleNamespace

from atlasfabric_gateway import config, tray_state
from atlasfabric_gateway.tray_linux import run as tray_run

GW_OK = {"name": "atlasfabric", "version": "0.1.22", "started_at": "x",
         "root": "/r", "upstreams": 0, "requests_total": 0,
         "capabilities": {}, "upstreams_health": {}, "health_probe": {}}


def _pool(error=None, reasons=()):
    return {"openai": {"pool": "p", "decisions":
                       [{"candidate_id": "c", "included": False,
                         "reason": r} for r in reasons],
                       "chosen": None, "error": error, "ordered": [],
                       "compatible_count": 0},
            "anthropic": {"pool": "p", "decisions": [], "chosen": None,
                          "error": None, "ordered": [], "compatible_count": 0}}


class MapStateTest(unittest.TestCase):
    """三态判定表驱动：运行中/池降级/已停止 + 词表边界。"""

    def _row(self, gateway, pools, expected):
        self.assertEqual(tray_state.map_state(gateway, pools), expected)

    def test_table(self):
        rows = [
            # 网关不可达 → 已停止（pools 形态无关）
            (None, {"pools": {}}, tray_state.STATE_STOPPED),
            (None, None, tray_state.STATE_STOPPED),
            # 非本产品响应（name 不符/畸形）→ 已停止
            ({"name": "other"}, {"pools": {}}, tray_state.STATE_STOPPED),
            ("garbage", {"pools": {}}, tray_state.STATE_STOPPED),
            # 网关 ok + 池面不可得 → 降级（保守，下一拍自愈）
            (GW_OK, None, tray_state.STATE_DEGRADED),
            (GW_OK, {"no": "pools"}, tray_state.STATE_DEGRADED),
            (GW_OK, {"pools": "garbage"}, tray_state.STATE_DEGRADED),
            # 网关 ok + 零池/全绿 → 运行中
            (GW_OK, {"pools": {}}, tray_state.STATE_RUNNING),
            (GW_OK, {"pools": {"p1": _pool()}}, tray_state.STATE_RUNNING),
            # 瞬态回退位形（fallback）→ 降级
            (GW_OK, {"pools": {"p1": _pool(reasons=["cooldown"])}},
             tray_state.STATE_DEGRADED),
            (GW_OK, {"pools": {"p1": _pool(reasons=["local_not_ready"])}},
             tray_state.STATE_DEGRADED),
            # 池无可用落点 → 降级
            (GW_OK, {"pools": {"p1": _pool(error="no_ready_target")}},
             tray_state.STATE_DEGRADED),
            (GW_OK, {"pools": {"p1": _pool(error="fallback_disabled")}},
             tray_state.STATE_DEGRADED),
            (GW_OK, {"pools": {"p1": _pool(error="no_compatible_target")}},
             tray_state.STATE_DEGRADED),
            # anthropic 侧降级同判
            (GW_OK, {"pools": {"p1": {"openai": _pool()["openai"],
                                      "anthropic": dict(_pool()["anthropic"],
                                                        error="no_ready_target")}}},
             tray_state.STATE_DEGRADED),
            # 配置形状不计降级
            (GW_OK, {"pools": {"p1": _pool(error="pool_disabled")}},
             tray_state.STATE_RUNNING),
            (GW_OK, {"pools": {"p1": _pool(reasons=["location_not_allowed"])}},
             tray_state.STATE_RUNNING),
            (GW_OK, {"pools": {"p1": _pool(reasons=["no_evidence"])}},
             tray_state.STATE_RUNNING),
            (GW_OK, {"pools": {"p1": _pool(reasons=["cloud_model_missing"])}},
             tray_state.STATE_RUNNING),
            (GW_OK, {"pools": {"p1": _pool(reasons=["profile_model_missing"])}},
             tray_state.STATE_RUNNING),
            (GW_OK, {"pools": {"p1": _pool(reasons=["cross_location_disabled"])}},
             tray_state.STATE_RUNNING),
        ]
        for gateway, pools, expected in rows:
            with self.subTest(expected=expected, gateway=gateway,
                              pools=pools):
                self._row(gateway, pools, expected)

    def test_malformed_pool_entry_not_degraded(self):
        self.assertFalse(tray_state.pool_degraded(None))
        self.assertFalse(tray_state.pool_degraded("garbage"))
        self.assertFalse(tray_state.pool_degraded({"openai": "garbage"}))


class PollSchedulerTest(unittest.TestCase):
    def test_constants_are_pinned(self):
        # 规划钉值：轮询间隔常量 5s、失败退避封顶 60s
        self.assertEqual(tray_state.POLL_INTERVAL_S, 5)
        self.assertEqual(tray_state.POLL_BACKOFF_CAP_S, 60)

    def test_backoff_sequence_doubles_capped(self):
        s = tray_state.PollScheduler()
        self.assertEqual([s.next_interval(False) for _ in range(6)],
                         [10, 20, 40, 60, 60, 60])

    def test_success_resets_to_base(self):
        s = tray_state.PollScheduler()
        for _ in range(3):
            s.next_interval(False)
        self.assertEqual(s.next_interval(True), 5)
        self.assertEqual(s.current, 5)

    def test_custom_interval(self):
        s = tray_state.PollScheduler(interval_s=2, cap_s=7)
        self.assertEqual([s.next_interval(False) for _ in range(4)],
                         [4, 7, 7, 7])

    def test_validation(self):
        with self.assertRaises(ValueError):
            tray_state.PollScheduler(interval_s=0)
        with self.assertRaises(ValueError):
            tray_state.PollScheduler(interval_s=10, cap_s=5)


class BearerKeyTest(unittest.TestCase):
    KEY = "sk-af-test-key-3f9a2b7c"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _seed_key(self):
        config.write_keys(root=self.root,
                          keys=[{"id": "kid1", "name": "default",
                                 "ref": "keys/kid1",
                                 "created_at": config.now_iso()}],
                          expected_revision=0)
        config.write_secret(self.root, "keys/kid1", self.KEY)

    def test_off_policy_carries_nothing(self):
        self._seed_key()
        config.write_security(self.root, {"policy": "off"}, 0)
        self.assertIsNone(tray_state.read_bearer_key(self.root))

    def test_enforced_policy_carries_local_key(self):
        self._seed_key()
        config.write_security(self.root, {"policy": "all"}, 0)
        self.assertEqual(tray_state.read_bearer_key(self.root), self.KEY)

    def test_no_security_domain_defaults_to_carry(self):
        # 无 security.json：policy=None（数据面 fail-closed 非 off）→ 携带
        self._seed_key()
        self.assertEqual(tray_state.read_bearer_key(self.root), self.KEY)

    def test_no_keys_returns_none(self):
        self.assertIsNone(tray_state.read_bearer_key(self.root))

    def test_disabled_key_skipped(self):
        config.write_keys(root=self.root,
                          keys=[{"id": "kid1", "name": "default",
                                 "ref": "keys/kid1", "enabled": False,
                                 "created_at": config.now_iso()}],
                          expected_revision=0)
        config.write_secret(self.root, "keys/kid1", self.KEY)
        self.assertIsNone(tray_state.read_bearer_key(self.root))

    def test_corrupt_security_domain_no_crash(self):
        self._seed_key()
        (self.root / "config" / "security.json").write_text(
            "{corrupt", encoding="utf-8")
        self.assertIsNone(tray_state.read_bearer_key(self.root))


class _Resp:
    def __init__(self, body=b"{}", status=200):
        self._body, self.status = body, status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        if size is None or size < 0:
            out, self._body = self._body, b""
        else:
            out, self._body = self._body[:size], self._body[size:]
        return out


class FetchTest(unittest.TestCase):
    def test_poll_gateway_ok(self):
        body = '{"name": "atlasfabric", "version": "0.1.22"}'
        opener = lambda req, timeout=None: _Resp(body.encode())  # noqa: E731
        data = tray_state.poll_gateway("http://127.0.0.1:9200", opener=opener)
        self.assertEqual(data["name"], "atlasfabric")

    def test_poll_gateway_wrong_name_is_none(self):
        opener = lambda req, timeout=None: _Resp(b'{"name": "other"}')  # noqa: E731
        self.assertIsNone(
            tray_state.poll_gateway("http://127.0.0.1:9200", opener=opener))

    def test_unreachable_is_none(self):
        def opener(req, timeout=None):
            raise urllib.error.URLError("connection refused")
        self.assertIsNone(
            tray_state.poll_gateway("http://127.0.0.1:9200", opener=opener))
        self.assertIsNone(
            tray_state.poll_pools("http://127.0.0.1:9200", opener=opener))

    def test_non_200_is_none(self):
        opener = lambda req, timeout=None: _Resp(b"{}", status=404)  # noqa: E731
        self.assertIsNone(
            tray_state.poll_pools("http://127.0.0.1:9200", opener=opener))

    def test_bad_json_is_none(self):
        opener = lambda req, timeout=None: _Resp(b"{corrupt")  # noqa: E731
        self.assertIsNone(
            tray_state.poll_pools("http://127.0.0.1:9200", opener=opener))

    def test_status_requests_carry_no_authorization(self):
        # S4b-1：状态读面零凭据（原「携带」断言随安全评审第十批撤回）
        seen = {}

        def opener(req, timeout=None):
            seen["auth"] = req.get_header("Authorization")
            return _Resp(b'{"pools": {}}')

        tray_state.poll_pools("http://127.0.0.1:9200", opener=opener)
        self.assertIsNone(seen["auth"])


class AuthRejectedSentinelTest(unittest.TestCase):
    """REV-O6-2（Mac 方案评审）：401/403 ≠ 不可达——HTTPError 单独分型，
    auth-rejected 哨兵 → degraded（无法确认全绿即亮警示）；其余 HTTP
    错误码与连接不可达仍 None（=「已停止」证据）。"""

    @staticmethod
    def _http_error_opener(code):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(
                "http://127.0.0.1:9200/x", code, "err", None, None)
        return opener

    def test_401_403_return_sentinel(self):
        for code in (401, 403):
            with self.subTest(code=code):
                self.assertEqual(
                    tray_state._fetch_json("http://127.0.0.1:9200/x",
                                           opener=self._http_error_opener(code)),
                    tray_state.AUTH_REJECTED)

    def test_other_http_errors_stay_none(self):
        for code in (404, 429, 500, 503):
            with self.subTest(code=code):
                self.assertIsNone(
                    tray_state._fetch_json("http://127.0.0.1:9200/x",
                                           opener=self._http_error_opener(code)))

    def test_sentinel_propagates_through_pollers(self):
        self.assertEqual(
            tray_state.poll_gateway("http://127.0.0.1:9200",
                                    opener=self._http_error_opener(401)),
            tray_state.AUTH_REJECTED)
        self.assertEqual(
            tray_state.poll_pools("http://127.0.0.1:9200",
                                  opener=self._http_error_opener(403)),
            tray_state.AUTH_REJECTED)

    def test_map_state_sentinel_is_degraded(self):
        # 网关应答 401=进程活着但读面被门控 → 降级（不是「已停止」）
        self.assertEqual(
            tray_state.map_state(tray_state.AUTH_REJECTED, None),
            tray_state.STATE_DEGRADED)
        self.assertEqual(
            tray_state.map_state({"name": "atlasfabric"},
                                 tray_state.AUTH_REJECTED),
            tray_state.STATE_DEGRADED)

    def test_poller_end_to_end_401_is_degraded(self):
        poller = tray_state.make_state_poller(
            Path("/nonexistent"), 9200, opener=self._http_error_opener(401))
        self.assertEqual(poller(), tray_state.STATE_DEGRADED)


class RedactionTest(unittest.TestCase):
    """R-O6-4 脱敏（S4b-1 收紧）：key 不进请求头，绝不进响应/状态/异常文本。"""

    KEY = "sk-af-redact-check-9be4c1d0"

    def test_poller_crash_text_never_escapes(self):
        # opener 奇异崩溃（异常文本夹带 key 形态）→ 收敛为「已停止」，零外泄
        def opener(req, timeout=None):
            raise RuntimeError(f"boom Authorization: Bearer {self.KEY}")

        root = Path(tempfile.mkdtemp()) / "afroot"
        config.load_root(root)
        poller = tray_state.make_state_poller(root, 9200, opener=opener)
        state = poller()
        self.assertEqual(state, tray_state.STATE_STOPPED)
        self.assertNotIn(self.KEY, str(state))

    def test_fetch_failure_returns_none_not_error_object(self):
        def opener(req, timeout=None):
            raise urllib.error.URLError(f"refused while sending {self.KEY}")
        self.assertIsNone(
            tray_state.poll_gateway("http://127.0.0.1:9200", opener=opener))

    def test_state_output_carries_no_key(self):
        # 全链路（S4b-1）：本地 key 在场（policy=all）也不进请求头；
        # 三态结果与一切返回值不含 key
        root = Path(tempfile.mkdtemp()) / "afroot"
        config.load_root(root)
        config.write_security(root, {"policy": "all"}, 0)
        config.write_keys(root=root,
                          keys=[{"id": "kid1", "name": "default",
                                 "ref": "keys/kid1",
                                 "created_at": config.now_iso()}],
                          expected_revision=0)
        config.write_secret(root, "keys/kid1", self.KEY)
        seen = {}

        def opener(req, timeout=None):
            seen.setdefault("auths", []).append(req.get_header("Authorization"))
            path = req.full_url.rsplit("/", 1)[-1]
            if path == "status" and req.full_url.endswith("/api/status"):
                return _Resp(b'{"name": "atlasfabric"}')
            return _Resp(b'{"pools": {}}')

        poller = tray_state.make_state_poller(root, 9200, opener=opener)
        state = poller()
        self.assertEqual(state, tray_state.STATE_RUNNING)
        self.assertEqual(seen["auths"], [None, None])
        self.assertNotIn(self.KEY, state)


class MakeStatePollerTest(unittest.TestCase):
    def test_end_to_end_degraded(self):
        root = Path(tempfile.mkdtemp()) / "afroot"
        config.load_root(root)

        def opener(req, timeout=None):
            url = req.full_url
            if url.endswith("/api/status"):
                return _Resp(b'{"name": "atlasfabric"}')
            body = (b'{"pools": {"p1": {"openai": {"decisions": [], '
                    b'"error": "no_ready_target"}, '
                    b'"anthropic": {"decisions": [], "error": null}}}}')
            return _Resp(body)

        poller = tray_state.make_state_poller(root, 9200, opener=opener)
        self.assertEqual(poller(), tray_state.STATE_DEGRADED)

    def test_end_to_end_stopped(self):
        root = Path(tempfile.mkdtemp()) / "afroot"
        config.load_root(root)

        def opener(req, timeout=None):
            raise urllib.error.URLError("refused")

        poller = tray_state.make_state_poller(root, 9200, opener=opener)
        self.assertEqual(poller(), tray_state.STATE_STOPPED)


class _Recorder:
    def __init__(self):
        self.intervals = []

    def __call__(self, seconds):
        self.intervals.append(seconds)


class TrayPacingTest(unittest.TestCase):
    """tray_linux 轮询节拍接线：退避来自 PollScheduler（S4 对源）。"""

    def _run(self, poller, max_ticks, parent_pid=None):
        rec = _Recorder()
        code = tray_run(root="/tmp/x", port=9200, runner=lambda argv: SimpleNamespace(returncode=0, stdout="(true,)", stderr=""),
                        env={"DISPLAY": ":0"}, state_poller=poller,
                        sleep=rec, max_ticks=max_ticks,
                        pid_alive=lambda pid: True,
                        parent_pid=parent_pid)
        self.assertEqual(code, 0)
        return rec.intervals

    def test_standalone_backoff_grows(self):
        seq = iter(["stopped", "stopped", "stopped"])
        intervals = self._run(lambda: next(seq), 3)
        self.assertEqual(intervals, [10, 20, 40])

    def test_recovery_resets(self):
        seq = iter(["stopped", "stopped", "running", "running"])
        intervals = self._run(lambda: next(seq), 4)
        self.assertEqual(intervals, [10, 20, 5, 5])

    def test_child_mode_backoff_capped_at_base(self):
        # 随网关生灭：父进程存活探测保持 5s 节拍，退避不放大孤儿窗口
        seq = iter(["stopped", "stopped", "stopped"])
        intervals = self._run(lambda: next(seq), 3, parent_pid=4242)
        self.assertEqual(intervals, [5, 5, 5])

    def test_default_poller_wired_to_tray_state(self):
        # 缺省状态器 = tray_state.make_state_poller（root/port 组装）
        with unittest.mock.patch(
                "atlasfabric_gateway.tray_state.make_state_poller",
                return_value=lambda: "running") as mk:
            spy = unittest.mock.Mock(return_value="running")
            mk.return_value = spy
            code = tray_run(root="/tmp/x", port=9200,
                            runner=lambda argv: SimpleNamespace(returncode=0, stdout="(true,)", stderr=""),
                            env={"DISPLAY": ":0"}, sleep=_Recorder(),
                            max_ticks=1, pid_alive=lambda pid: True)
        self.assertEqual(code, 0)
        mk.assert_called_once_with("/tmp/x", 9200)
        self.assertEqual(spy.call_count, 1)


if __name__ == "__main__":
    unittest.main()
