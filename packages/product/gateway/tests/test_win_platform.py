# Phase 7 WIN2 单元测试：Windows 身份核验、锁与互斥、命名管道控制协议引擎、网关排空状态机。
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from atlasfabric_gateway import locking, server, win_platform


class WinPlatformIdentityTests(unittest.TestCase):
    def test_mutex_and_pipe_names_isolated_by_sid_and_root(self):
        m1 = win_platform.mutex_name("S-1-5-21-1000", "/tmp/root-a")
        m2 = win_platform.mutex_name("S-1-5-21-1001", "/tmp/root-a")
        m3 = win_platform.mutex_name("S-1-5-21-1000", "/tmp/root-b")
        self.assertNotEqual(m1, m2)
        self.assertNotEqual(m1, m3)
        self.assertTrue(m1.startswith("Local\\AtlasFabric-gw-"))

        p1 = win_platform.pipe_name("S-1-5-21-1000", "/tmp/root-a")
        p2 = win_platform.pipe_name("S-1-5-21-1001", "/tmp/root-a")
        self.assertNotEqual(p1, p2)
        self.assertTrue(p1.startswith("\\\\.\\pipe\\atlasfabric-gw-"))

    def test_identity_matches_strict_four_tuple(self):
        base = {
            "state": "alive",
            "pid": 4242,
            "creation_time": "134433390676053530",
            "sid": "S-1-5-21-111-222-333-1001",
            "exe_path": "C:\\Users\\vince\\AppData\\Local\\AtlasFabric\\runtime\\versions\\0.1.82-abc\\python\\python.exe",
        }
        self.assertEqual(win_platform.identity_matches(base, base), (True, "match"))

        # 创建时间不符（含 64 位 FILETIME 末位 1 tick 差异，防止 JS 53 位截断）
        bad_ct = {**base, "creation_time": "134433390676053531"}
        ok, reason = win_platform.identity_matches(bad_ct, base)
        self.assertFalse(ok)
        self.assertEqual(reason, "creation_time_mismatch")

        # SID 不符（跨账户）
        bad_sid = {**base, "sid": "S-1-5-21-111-222-333-1002"}
        ok, reason = win_platform.identity_matches(bad_sid, base)
        self.assertFalse(ok)
        self.assertEqual(reason, "sid_mismatch")

        # 可执行路径不符（伪装哨兵）
        bad_exe = {**base, "exe_path": "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"}
        ok, reason = win_platform.identity_matches(bad_exe, base)
        self.assertFalse(ok)
        self.assertEqual(reason, "exe_path_mismatch")

        # 拒绝访问 → unknown
        ok, reason = win_platform.identity_matches({"state": "unknown", "reason": "access_denied", "pid": 4242}, base)
        self.assertFalse(ok)
        self.assertIn("not_alive", reason)

    def test_terminate_verified_refuses_unknown_and_mismatch(self):
        expected = {
            "pid": 9999,
            "creation_time": 123456789,
            "sid": "S-1-5-21-1001",
            "exe_path": "/fake/python.exe",
        }
        r_unknown = win_platform.terminate_verified_process(
            9999, expected,
            inspector=lambda pid: {"state": "unknown", "reason": "access_denied", "pid": pid},
        )
        self.assertFalse(r_unknown["ok"])
        self.assertEqual(r_unknown["code"], "access_denied")
        self.assertFalse(r_unknown["terminated"])

        r_mismatch = win_platform.terminate_verified_process(
            9999, expected,
            inspector=lambda pid: {
                "state": "alive", "pid": pid, "creation_time": 987654321,
                "sid": "S-1-5-21-1001", "exe_path": "/fake/powershell.exe",
            },
        )
        self.assertFalse(r_mismatch["ok"])
        self.assertEqual(r_mismatch["code"], "identity_mismatch")
        self.assertFalse(r_mismatch["terminated"])


class ControlProtocolEngineTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.actions_called: list[str] = []
        self.token = "synthetic-control-token-abcdef0123456789"
        self.sid = "S-1-5-21-1001"
        self.inst = "inst-001122334455"
        self.gen = "0.1.82-aabbccddeeff"
        self.engine = win_platform.ControlProtocolEngine(
            control_token=self.token,
            expected_sid=self.sid,
            instance_id=self.inst,
            generation_id=self.gen,
            handler=self._handle,
            clock=lambda: self.now,
        )

    def _handle(self, action: str, req: dict) -> dict:
        self.actions_called.append(action)
        return {"action_done": action, "instance_id": self.inst}

    def _signed_payload(self, challenge: str, action: str, *,
                        req_id: str = "req-1", token: str | None = None,
                        inst: str | None = None, gen: str | None = None) -> bytes:
        tok = self.token if token is None else token
        ti = self.inst if inst is None else inst
        tg = self.gen if gen is None else gen
        mac = win_platform.compute_control_mac(
            tok, challenge=challenge, request_id=req_id, action=action,
            target_instance=ti, target_generation=tg,
        )
        return json.dumps({
            "protocol_version": win_platform.PROTOCOL_VERSION,
            "challenge": challenge,
            "request_id": req_id,
            "action": action,
            "target_instance": ti,
            "target_generation": tg,
            "mac": mac,
        }).encode("utf-8")

    def test_oversize_frame_rejected_before_allocation(self):
        with self.assertRaises(win_platform.PipeProtocolError) as ctx:
            self.engine.check_frame_length(win_platform.MAX_FRAME_BYTES + 1)
        self.assertEqual(ctx.exception.code, "frame_too_large")
        with self.assertRaises(win_platform.PipeProtocolError) as ctx2:
            self.engine.check_frame_length(0)
        self.assertEqual(ctx2.exception.code, "invalid_frame_length")
        self.assertEqual(self.actions_called, [])

    def test_cross_sid_caller_rejected_without_state_change(self):
        g = self.engine.issue_challenge()
        raw = self._signed_payload(g["challenge"], "shutdown")
        res = self.engine.handle_request(
            caller_sid="S-1-5-21-9999-ACCOUNT-B",
            issued_challenge=g["challenge"],
            issued_at=g["issued_at"],
            raw_payload=raw,
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "caller_sid_mismatch")
        self.assertEqual(self.actions_called, [])

    def test_replay_old_challenge_rejected(self):
        g1 = self.engine.issue_challenge()
        raw1 = self._signed_payload(g1["challenge"], "status", req_id="r1")
        r1 = self.engine.handle_request(
            caller_sid=self.sid,
            issued_challenge=g1["challenge"],
            issued_at=g1["issued_at"],
            raw_payload=raw1,
        )
        self.assertTrue(r1["ok"])
        self.assertEqual(self.actions_called, ["status"])

        # 重放同一旧挑战（即使换了新连接或新动作）必须被拒
        g2 = self.engine.issue_challenge()
        raw_replay = self._signed_payload(g1["challenge"], "shutdown", req_id="r2")
        r2 = self.engine.handle_request(
            caller_sid=self.sid,
            issued_challenge=g2["challenge"],
            issued_at=g2["issued_at"],
            raw_payload=raw_replay,
        )
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["error"], "replay_detected")
        self.assertEqual(self.actions_called, ["status"])

    def test_forged_token_and_wrong_instance_and_unknown_action_rejected(self):
        # 伪造令牌
        g = self.engine.issue_challenge()
        res = self.engine.handle_request(
            caller_sid=self.sid,
            issued_challenge=g["challenge"],
            issued_at=g["issued_at"],
            raw_payload=self._signed_payload(g["challenge"], "shutdown", token="wrong-token"),
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "auth_failed")

        # 实例不匹配
        g2 = self.engine.issue_challenge()
        res2 = self.engine.handle_request(
            caller_sid=self.sid,
            issued_challenge=g2["challenge"],
            issued_at=g2["issued_at"],
            raw_payload=self._signed_payload(g2["challenge"], "shutdown", inst="wrong-inst"),
        )
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["error"], "instance_mismatch")

        # 运行时代不匹配
        g3 = self.engine.issue_challenge()
        res3 = self.engine.handle_request(
            caller_sid=self.sid,
            issued_challenge=g3["challenge"],
            issued_at=g3["issued_at"],
            raw_payload=self._signed_payload(g3["challenge"], "drain", gen="0.1.81-wrong"),
        )
        self.assertFalse(res3["ok"])
        self.assertEqual(res3["error"], "generation_mismatch")

        # 未知动作
        g4 = self.engine.issue_challenge()
        res4 = self.engine.handle_request(
            caller_sid=self.sid,
            issued_challenge=g4["challenge"],
            issued_at=g4["issued_at"],
            raw_payload=self._signed_payload(g4["challenge"], "exec_shell"),
        )
        self.assertFalse(res4["ok"])
        self.assertEqual(res4["error"], "unknown_action")
        self.assertEqual(self.actions_called, [])


class WindowsLockingSafetyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_windows_mutex_busy_blocks_second_instance(self):
        def busy_mutex(_root):
            raise win_platform.MutexBusy("held")

        with self.assertRaises(locking.LockBusy):
            locking.acquire(
                self.root, 9200,
                is_windows=True,
                win_mutex_acquirer=busy_mutex,
            )

    def test_windows_access_denied_holder_blocks_takeover_and_preserves_lock(self):
        lock_file = self.root / "gateway.lock"
        orig = {"pid": 5555, "token": "orig-tok", "creation_time": 111, "sid": "S-1-5-21-1", "exe_path": "C:\\py.exe"}
        lock_file.write_text(json.dumps(orig), encoding="utf-8")
        released = []

        with self.assertRaises(locking.LockBusy):
            locking.acquire(
                self.root, 9200,
                is_windows=True,
                win_mutex_acquirer=lambda _r: "fake-mutex",
                win_mutex_releaser=lambda m: released.append(m),
                win_inspector=lambda pid: {"state": "unknown", "reason": "access_denied", "pid": pid},
            )
        self.assertEqual(released, ["fake-mutex"])
        self.assertEqual(json.loads(lock_file.read_text(encoding="utf-8"))["token"], "orig-tok")

    def test_windows_forged_lock_without_identity_refuses_takeover_for_live_sentinel(self):
        lock_file = self.root / "gateway.lock"
        lock_file.write_text(json.dumps({"pid": 6666, "token": "forged"}), encoding="utf-8")
        released = []

        with self.assertRaises(locking.LockBusy):
            locking.acquire(
                self.root, 9200,
                is_windows=True,
                win_mutex_acquirer=lambda _r: "fake-mutex",
                win_mutex_releaser=lambda m: released.append(m),
                win_inspector=lambda pid: {
                    "state": "alive", "pid": pid, "creation_time": 77777,
                    "sid": "S-1-5-21-1", "exe_path": "C:\\Windows\\System32\\powershell.exe",
                },
            )
        self.assertEqual(released, ["fake-mutex"])
        self.assertEqual(json.loads(lock_file.read_text(encoding="utf-8"))["token"], "forged")

    def test_windows_pid_reuse_with_verified_mismatch_replaces_stale_lock_safely(self):
        lock_file = self.root / "gateway.lock"
        lock_file.write_text(json.dumps({
            "pid": 7777, "token": "stale-tok", "creation_time": 100001,
            "sid": "S-1-5-21-1", "exe_path": "C:\\old\\python.exe",
        }), encoding="utf-8")
        released = []
        h = locking.acquire(
            self.root, 9200,
            generation_id="0.1.82-abc123",
            is_windows=True,
            win_mutex_acquirer=lambda _r: "fake-mutex",
            win_mutex_releaser=lambda m: released.append(m),
            win_inspector=lambda pid: {
                "state": "alive", "pid": pid, "creation_time": 999999,
                "sid": "S-1-5-21-1", "exe_path": "C:\\Windows\\System32\\powershell.exe",
            },
            win_identity_fn=lambda r, instance_id="", generation_id="": {
                "pid": 8888, "creation_time": 200002, "sid": "S-1-5-21-1",
                "exe_path": "C:\\new\\python.exe", "root": str(r),
                "instance_id": instance_id, "generation_id": generation_id,
            },
        )
        try:
            data = json.loads(lock_file.read_text(encoding="utf-8"))
            self.assertEqual(data["pid"], 8888)
            self.assertEqual(data["creation_time"], "200002")
            self.assertEqual(data["generation_id"], "0.1.82-abc123")
        finally:
            locking.release(h, win_mutex_releaser=lambda m: released.append(m))
        self.assertEqual(released, ["fake-mutex"])
        self.assertFalse(lock_file.exists())


class GatewayDrainingTests(unittest.TestCase):
    def test_draining_rejects_new_posts_and_marks_healthz_503(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            srv = server.make_server(root, "127.0.0.1", 0, "tok-drain-test", None)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # 正常状态：/healthz 200
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as r:
                    self.assertEqual(r.status, 200)
                # 开启排空
                srv.begin_drain()
                with self.assertRaises(urllib.error.HTTPError) as ctx_h:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3)
                self.assertEqual(ctx_h.exception.code, 503)

                # /api/status 仍可读且显示 draining=True
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=3) as r:
                    st = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(st["draining"])

                # 新 POST 写/推理请求一律返回 503 server_draining
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/v1/chat/completions",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_p:
                    urllib.request.urlopen(req, timeout=3)
                self.assertEqual(ctx_p.exception.code, 503)
                err_body = json.loads(ctx_p.exception.read().decode("utf-8"))
                self.assertEqual(err_body["error"], "server_draining")
            finally:
                srv.shutdown()
                t.join(timeout=3)
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
