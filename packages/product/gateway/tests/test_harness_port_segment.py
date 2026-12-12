# -*- coding: utf-8 -*-
"""fresh_port 派生段门禁（Errno 98 flake 根因回归钉）。

根因（块12 O6 实施期实证，4/5 轮复现）：旧式
`28900 + (pid % 2000) * 3` 派生段可达 ~36400，与内核临时端口段
32768-60999 重叠（实机 ip_local_port_range 实测）——测试自身的活跃
回环连接可占住 stub 引擎待绑端口 → `OSError: [Errno 98] Address
already in use`，失败用例逐轮漂移、隔离复跑恒绿。

本文件钉两条不变量：
1. 任意 pid 派生值恒在临时段下方（< 32768）；
2. 派生段保跨套件分散（不同 pid 不同段起点，降低撞段概率）。
"""
import os
import unittest

from tests import _harness


class PortSegmentTest(unittest.TestCase):
    def test_port_base_below_ephemeral_zone_for_any_pid(self):
        # 内核临时端口段 32768-60999：派生段必须恒在其下方
        for pid in (0, 1, 2, 32767, 32768, 65535, 1 << 20, (1 << 31) + 7,
                    123456789, 2 ** 63 - 1, os.getpid()):
            with self.subTest(pid=pid):
                self.assertLess(_harness.port_base_for(pid), 32768)

    def test_imported_base_below_ephemeral_zone(self):
        self.assertLess(_harness._PORT_BASE, 32768)

    def test_segment_keeps_cross_suite_spread(self):
        # 抽样 pid 派生值分散（不同套件不同段起点，降低跨套件撞段概率）
        bases = {_harness.port_base_for(0), _harness.port_base_for(1),
                 _harness.port_base_for(8000), _harness.port_base_for(9)}
        self.assertGreaterEqual(len(bases), 3)


if __name__ == "__main__":
    unittest.main()
