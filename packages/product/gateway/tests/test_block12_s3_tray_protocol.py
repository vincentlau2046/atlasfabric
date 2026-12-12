# -*- coding: utf-8 -*-
"""块12 O6 S3：托盘助手 JSON 行协议（darwin Swift / linux libgio C 双后端
共享的单 Python 实现面——评审钉：协议单实现，双 helper 各自装订）。

线格式（UTF-8、换行分帧）：
- Python → helper stdin：状态推送行 `{"v":1,"type":"state","state":…,
  "owned":…,"menu":[…]}`（菜单模型随状态行整体推送，helper 渲染）；
- helper → Python stdout：事件行 `{"v":1,"type":"event","action":…}`
  （动作键闭合集=菜单六动作；未知/畸形行 fail-soft 丢弃）。
"""
import json
import unittest

from atlasfabric_gateway import tray_protocol

MENU = [{"id": 1, "label": "打开 WebUI", "action": "open_webui"},
        {"id": 6, "label": "退出托盘（不杀网关）", "action": "quit_tray"}]


class EncodeStateLineTest(unittest.TestCase):
    def test_running_owned_line_shape(self):
        line = tray_protocol.encode_state_line("running", True, MENU)
        self.assertFalse(line.endswith("\n"))  # 换行由写侧追加（写者拥有分帧）
        self.assertNotIn(": ", line)  # 紧凑分隔符（线格式规范形——行协议省字节）
        obj = json.loads(line)
        self.assertEqual(obj["v"], 1)
        self.assertEqual(obj["type"], "state")
        self.assertEqual(obj["state"], "running")
        self.assertIs(obj["owned"], True)
        self.assertEqual(obj["menu"], MENU)

    def test_three_states_accepted(self):
        for state in ("running", "degraded", "stopped"):
            with self.subTest(state=state):
                obj = json.loads(tray_protocol.encode_state_line(state, False, []))
                self.assertEqual(obj["state"], state)

    def test_unknown_state_rejected(self):
        with self.assertRaises(ValueError):
            tray_protocol.encode_state_line("stopped ", False, [])
        with self.assertRaises(ValueError):
            tray_protocol.encode_state_line(None, False, [])

    def test_menu_round_trip_preserved(self):
        obj = json.loads(tray_protocol.encode_state_line("degraded", False, MENU))
        self.assertEqual(obj["menu"], MENU)  # 菜单模型逐字节保真（helper 渲染依据）


class DecodeEventLineTest(unittest.TestCase):
    def test_valid_event(self):
        self.assertEqual(
            tray_protocol.decode_event_line(
                '{"v":1,"type":"event","action":"open_webui"}'),
            {"action": "open_webui"})

    def test_extra_fields_tolerated_forward_compat(self):
        self.assertEqual(
            tray_protocol.decode_event_line(
                '{"v":1,"type":"event","action":"quit_tray","x":1}'),
            {"action": "quit_tray"})

    def test_six_actions_closed_set(self):
        for action in ("open_webui", "copy_api_base", "start_gateway",
                       "stop_gateway", "restart_gateway", "quit_tray"):
            with self.subTest(action=action):
                line = json.dumps({"v": 1, "type": "event", "action": action})
                self.assertEqual(tray_protocol.decode_event_line(line),
                                 {"action": action})

    def test_unknown_action_dropped(self):
        self.assertIsNone(tray_protocol.decode_event_line(
            json.dumps({"v": 1, "type": "event", "action": "format_disk"})))

    def test_malformed_and_foreign_lines_dropped(self):
        for line in ("not json", "", "[1,2]", '"str"', "null",
                     json.dumps({"type": "event", "action": "quit_tray"}),  # 缺 v
                     json.dumps({"v": 2, "type": "event", "action": "quit_tray"}),  # 版本不符
                     json.dumps({"v": 1, "type": "log", "action": "quit_tray"}),  # 未知 type
                     json.dumps({"v": 1, "type": "event"}),  # 缺 action
                     json.dumps({"v": 1, "type": "event", "action": 3}),  # action 非串
                     ):
            with self.subTest(line=line[:40]):
                self.assertIsNone(tray_protocol.decode_event_line(line))

    def test_oversized_line_dropped(self):
        # 行长预算（协议卫生）：超预算行不解析（防病态 helper 撑爆内存面）
        big = json.dumps({"v": 1, "type": "event", "action": "quit_tray",
                          "pad": "x" * (tray_protocol.MAX_LINE_BYTES + 1)})
        self.assertGreater(len(big.encode("utf-8")),
                           tray_protocol.MAX_LINE_BYTES)
        self.assertIsNone(tray_protocol.decode_event_line(big))


if __name__ == "__main__":
    unittest.main()
