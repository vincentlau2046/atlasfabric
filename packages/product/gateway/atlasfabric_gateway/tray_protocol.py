# -*- coding: utf-8 -*-
"""托盘助手 JSON 行协议（块12 O6 S3）——darwin Swift 助手与 linux libgio
C 助手共享的单 Python 实现面（N-O6-4 评审钉：协议单实现，双 helper 各自
装订同一线格式）。

线格式（UTF-8、换行分帧、每行一个 JSON 对象）：
- Python → helper stdin：状态推送行。菜单模型随状态行整体推送（菜单
  文案/分型归 Python 侧——R-O6-3 控制权分型、R-O6-4 菜单永不展示密钥），
  helper 保持哑渲染（收行 → 图标/菜单）。
- helper → Python stdout：事件行。动作键为闭合集（=菜单六动作）；畸形/
  越界行 fail-soft 丢弃（防病态 helper 行撑爆解析面；协议卫生行长预算）。

版本字段 v=1：不识别的版本/type 一律丢弃（前向兼容：老 Python 面对新
helper 不会误读；行为面收敛为「忽略」，不升级为故障）。
"""
from __future__ import annotations

import json
from typing import Optional

PROTOCOL_VERSION = 1

# 行长预算（协议卫生）：超预算行不解析、整行丢弃。
MAX_LINE_BYTES = 64 * 1024

STATES = ("running", "degraded", "stopped")

# 闭合动作集（= tray_linux 菜单模型六动作；helper 事件越集即弃）。
ACTIONS = frozenset({
    "open_webui", "copy_api_base", "start_gateway",
    "stop_gateway", "restart_gateway", "quit_tray",
})


def encode_state_line(state: str, owned: bool, menu: list) -> str:
    """状态推送行编码（不含行尾换行——换行由写侧追加，写者拥有分帧）。

    state 限三态闭合集（越集 ValueError——本面写者只有自家循环，写坏
    即 bug，fail-fast 于编码点）；menu 逐字段保真透传（helper 渲染依据，
    在此不解释不裁剪）。"""
    if state not in STATES:
        raise ValueError(f"state must be one of {STATES}, got {state!r}")
    return json.dumps({"v": PROTOCOL_VERSION, "type": "state",
                       "state": state, "owned": bool(owned), "menu": list(menu)},
                      ensure_ascii=False, separators=(",", ":"))


def decode_event_line(line: str) -> Optional[dict]:
    """事件行解码 → {"action": …}；畸形/越界/超预算行一律 None（fail-soft）。

    防御面（本函数是 Python 侧唯一信任边界——helper 为自家制品，但解析
    面按病态输入钉死）：非 JSON、非对象、缺/错 v、未知 type、缺 action、
    action 非串或越闭合集、行长超预算 → 丢弃。多余字段容忍（前向兼容）。"""
    if len(line.encode("utf-8", errors="replace")) > MAX_LINE_BYTES:
        return None
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    if obj.get("v") != PROTOCOL_VERSION or obj.get("type") != "event":
        return None
    action = obj.get("action")
    if not isinstance(action, str) or action not in ACTIONS:
        return None
    return {"action": action}
