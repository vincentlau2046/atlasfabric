# -*- coding: utf-8 -*-
"""S3 测试用假托盘助手（经 popen 注入面装配，非真 helper 制品）。

用法：_fake_tray_helper.py <mode> <sidecar> [action]
- emit   <sidecar> <action>：收首行状态后回事件行，随后读到 EOF 退出
- garbage <sidecar> <action>：同上但先回一行畸形行（fail-soft 验证）
- die-now <sidecar>：立刻退出（helper 中途退出语义验证）
- silent <sidecar>：只收不发（静默态/超时路径）
收到的每行状态原样追加至 sidecar（测试断言线格式用）。
"""
import json
import sys

mode, sidecar = sys.argv[1], sys.argv[2]
if mode == "die-now":
    sys.exit(0)

emitted = False
for raw in sys.stdin:
    with open(sidecar, "a", encoding="utf-8") as fh:
        fh.write(raw if raw.endswith("\n") else raw + "\n")
    if not emitted and mode in ("emit", "garbage"):
        emitted = True
        if mode == "garbage":
            sys.stdout.write("garbage-not-json\n")
        sys.stdout.write(json.dumps(
            {"v": 1, "type": "event", "action": sys.argv[3]}) + "\n")
        sys.stdout.flush()
sys.exit(0)
