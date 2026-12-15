# 网关 HTTP 面（实施计划 Task 3）：管理 API（CAS）+ 双协议推理代理 + 请求日志查询。
# 语义契约：401 invalid_api_key / 404 no_route / 400 invalid_json|invalid_config /
# 409 revision_conflict / 502 upstream_unreachable；代理响应统一 close-delimited 字节透传。
from __future__ import annotations

import email.utils
import fnmatch
import json
import os
import platform
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__, config, proxy
from .config import _fabric_namespace_conflicts
from . import cloud as cloud_mod
from . import device as device_mod
from . import oauth as oauth_mod
from . import quota as quota_mod
from . import pools as pools_mod
from . import engines as engine_mod
from . import observability as obs
from . import packs as packs_mod
from . import deploy_wizard as deploy_wizard_mod
from . import health as health_mod
from . import importer as importer_mod
from . import translate as translate_mod
from . import anthropic_reverse

# 终审 C2：CAS 只序列化 JSON revision，secrets 槽位写/孤儿清理在其后——并发
# 管理写可交错出「两请求均 200、槽位值与已提交 digest 不一致」。admin 写全部
# 发生在本进程：进程内互斥把「CAS + 槽位写 + 清理」整体串行化（槽位写相对
# 其他管理写原子），恢复不变量 = 槽位值恒与最后一次成功提交的 digest 一致。
_ADMIN_WRITE_LOCK = threading.Lock()
from .observability import AnomalyCollector
from .requestlog import RequestLog
from . import upgrade

CHAT_COMPLETIONS = "/v1/chat/completions"
ANTHROPIC_MESSAGES = "/v1/messages"
RESPONSES = "/v1/responses"
INFERENCE_PATHS = (CHAT_COMPLETIONS, ANTHROPIC_MESSAGES, RESPONSES)
# S4 入口 2（#92 §2.1.3）：模型池同端口路径前缀入口——/pool/<pool_name>/v1/
# {chat/completions,messages,models}。<pool_name> 段非空且不含 '/'，派发处
# 字面归一 fabric-<pool_name>（路由归一不是写——fabric- 前缀写禁仍指 admin
# 写面，评审 I3 语义不变）。
_POOL_ENTRY_RE = re.compile(
    r"^/pool/([^/]+)/v1/(chat/completions|messages|models)$")


def _cloud_probe_model(rec: dict, payload: dict) -> str | None:
    """0.1.29 F08（#128 评审）：探针模型单写口——显式参数 > 厂家 enabled_models
    首个（别名/model_specs 短名解析到实际 model_id）> None（listing-only）。
    终点绝不落公共模型名（硬编码三处收敛于此：provider-test/provider-update/
    cloud.probe 签名）。"""
    m = payload.get("probe_model")
    if not m:
        enabled = rec.get("enabled_models") or []
        m = enabled[0] if enabled else None
    if not m:
        return None
    specs = rec.get("model_specs") or {}
    target = (rec.get("aliases") or {}).get(m, m)
    spec = specs.get(target) or {}
    return spec.get("model_id") or target

# S3e-2（安全评审六批 #2）：/api/requests 受限行显式白名单——身份字段
# （model/upstream/provider/key_name）与原始 pool_summary 留在 detail 门内；
# 保留面 = 行骨架计数（ts/route/status/耗时/字节/TTFT/tokens；error 为
# C1 固定码面，不含身份标签）。
_REQUESTS_ROW_SAFE_FIELDS = frozenset({
    "ts", "route", "status", "duration_ms", "request_bytes",
    "response_bytes", "error", "ttft_ms", "tokens_in",
    "tokens_in_cached", "tokens_out"})

# A-B1（块6 T9，bridge-packs D3-6）：云出站显式 User-Agent（IF
# forwarder.py:33-36 同构——缺 UA 被云入口边缘 CDN 判客户端签名封禁
# 403/1010，urllib/http.client 缺省不发 UA 或发解释器签名）。仅云分支携带
#（直路云分支 + 池云候选）；本地/引擎/upstream 直路不带（IF local 分支
# 无 UA 同构）。值 = 产品标识 + 版本号，不含版本号以外可识别主机信息
#（fixture 脱敏口径）。
CLOUD_USER_AGENT = f"atlasfabric-gateway/{__version__}"

# A-B3（块6 T9，R-T9-1）：直路云分支同目标重试 + 指数退避（IF
# forwarder.py:427-467 CCR 同构；裁决：3 次重试 0.5/1/2s——故障窗直路
# 延迟上限 +3.5s）。重试态 = 429/5xx/连接错（UpstreamUnreachable）；
# 429 带 Retry-After 按其等待（复用 pools.parse_retry_after，0..3600
# 钳制同源，不复制实现）。本地/引擎/upstream 直路不重试（IF 同构：本地
# 重试链是另一套，AF 已按池语义处理——池路径走 run_attempts 动作表）。
CLOUD_DIRECT_RETRIES = 3
CLOUD_BACKOFF_BASE_S = 0.5
CLOUD_BACKOFF_MAX_S = 2.0
# 直路传输预算（proxy.forward 既有缺省 610s 显式化）：块7 O1 S2 后为
# per-op 钳制预算（connect 5/回环 2、write 30、read 120 逐段 min 预算），
# committed 后 post-commit idle 取 max(610, 300)=610
# ——直路流式语义与单次尝试时代逐字节一致（A-B3 安全评审 M1 同词汇传导）。
_DIRECT_PRE_COMMIT_TIMEOUT_S = 610.0
# A-B3 安全评审 M1：直路云重试单集 pre-response 截止窗（=直路传输预算）——
# 旧实现最坏 4×610s 尝试 + 3×无界 Retry-After 等待完全不受控。
CLOUD_RETRY_WINDOW_S = 610.0
# 六波 5/七波 4：终态桥接错误体墙钟上限（字节限 64KB 见 _bridge_json_response）；
# 可取消 watchdog 到点关连，读取阻塞中亦收口。
_ERR_BODY_WALL_CLOCK_S = 5.0


# ── 0.1.19 S2 无状态 /v1/responses 入站适配（#92 §2.2.1）──────────────────
# R-O2-2：0.1.19 无原生 responses 目标（responses_native 声明字段预留）——
# 一律映射至内部 Chat Completions 调用，复用既有转发/池选/桥路面；出站按
# Responses 形还原（非流式 response 对象 / 流式 response.* 标准 SSE 事件流）。
# 状态门禁 fail-closed：网关绝不建会话状态库，非空 previous_response_id →
# 400 unsupported_stateful_response。以下为纯映射函数/转换机，接线见
# _handle_inference（路径入口）与 _bridge_json_response/_bridge_sse_pump
# （出站两形态）。


def responses_state_reject(body):
    """状态门禁：非空 previous_response_id → 拒绝消息（fail-closed）；
    缺省/None/空串 → None 放行。空白串视同非空（网关无会话状态库）。"""
    if not isinstance(body, dict):
        return None
    prev = body.get("previous_response_id")
    if prev is None or prev == "":
        return None
    return ("网关为无状态代理，不支持 previous_response_id 会话延续"
            "（unsupported_stateful_response）——请随请求携带完整 input 重放"
            "或改用 /v1/chat/completions 自管上下文")


def _responses_error_envelope(message, *, etype="invalid_request_error",
                              code=None, param=None):
    """Responses 面错误信封（OpenAI error 对象形）。"""
    return {"error": {"message": message, "type": etype, "code": code,
                      "param": param}}


def _responses_count(value):
    """usage 计数规整：非负数（非 bool）→ int，否则 0。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value) if value > 0 else 0


def _responses_positive_int(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if value > 0 else None


def _responses_image_part(part):
    """input_image 件 → chat image_url 件；无法解析 → None（跳过）。"""
    url = part.get("image_url") if isinstance(part, dict) else None
    if not isinstance(url, str) or not url:
        return None
    return {"type": "image_url", "image_url": {"url": url}}


def _responses_message_to_chat(item):
    """message 件 → chat 消息；无可用内容/角色非法 → None（跳过）。"""
    role = item.get("role")
    if role not in ("user", "assistant", "system", "developer"):
        return None
    content = item.get("content")
    if isinstance(content, str):
        return {"role": role, "content": content} if content else None
    parts = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, str):
                if part:
                    parts.append({"type": "text", "text": part})
                continue
            if not isinstance(part, dict):
                continue
            pt = part.get("type")
            if pt in ("input_text", "output_text", "text"):
                if isinstance(part.get("text"), str) and part["text"]:
                    parts.append({"type": "text", "text": part["text"]})
            elif pt == "refusal":
                if isinstance(part.get("refusal"), str) and part["refusal"]:
                    parts.append({"type": "text", "text": part["refusal"]})
            elif pt == "input_image":
                img = _responses_image_part(part)
                if img is not None:
                    parts.append(img)
            # input_file 等其余件型不映射（0.1.19 面外）
    if not parts:
        return None
    return {"role": role, "content": parts}


def responses_to_chat(body):
    """Responses 请求体 → Chat Completions 请求体（0.1.19 S2 入站映射）。

    instructions + input（字符串 / message·function_call·function_call_output·
    input_image 件）+ 扁平 function tools；reasoning.effort→reasoning_effort、
    max_output_tokens→max_tokens；stream 注入 stream_options.include_usage
    （responses 面 usage 记账与 response.completed 终态依赖）。不改动入参；
    形状非法（非 dict / 无可用 input）→ TypeError/ValueError（服务层转 400）。
    未知件型（reasoning/item_reference 等）跳过。
    """
    if not isinstance(body, dict):
        raise TypeError("body must be a dict")
    out = {"model": body.get("model")
           if isinstance(body.get("model"), str) else ""}
    messages = []
    instructions = body.get("instructions")
    if isinstance(instructions, str) and instructions:
        messages.append({"role": "system", "content": instructions})
    inp = body.get("input")
    if isinstance(inp, str):
        if inp:
            messages.append({"role": "user", "content": inp})
    elif isinstance(inp, list):
        pending_calls = []   # 连续 function_call 件合并为单条 assistant（并行调用正形）

        def _flush_calls():
            if pending_calls:
                messages.append({"role": "assistant", "content": None,
                                 "tool_calls": list(pending_calls)})
                pending_calls.clear()

        for item in inp:
            if not isinstance(item, dict):
                continue
            itype = item.get("type")
            if itype is None and item.get("role") is not None:
                itype = "message"   # EasyInputMessage（无 type 件）
            if itype == "message":
                _flush_calls()
                m = _responses_message_to_chat(item)
                if m is not None:
                    messages.append(m)
            elif itype == "function_call":
                name = item.get("name")
                if isinstance(name, str) and name:
                    pending_calls.append(
                        {"id": item.get("call_id") or "", "type": "function",
                         "function": {
                             "name": name,
                             "arguments": item.get("arguments")
                             if isinstance(item.get("arguments"), str)
                             else "{}"}})
            elif itype == "function_call_output":
                _flush_calls()
                call_id = item.get("call_id")
                out_val = item.get("output")
                if isinstance(out_val, str):
                    content = out_val
                elif out_val is None:
                    content = ""
                else:
                    content = translate_mod.canonical_json_string(out_val)
                messages.append({"role": "tool",
                                 "tool_call_id": call_id or "",
                                 "content": content})
            elif itype == "input_image":
                _flush_calls()
                img = _responses_image_part(item)
                if img is not None:
                    messages.append({"role": "user", "content": [img]})
            # reasoning / item_reference / 未知件型跳过
        _flush_calls()
    elif inp is not None:
        raise ValueError("input must be a string or an array of items")
    if not messages:
        raise ValueError("responses request carries no usable input")
    out["messages"] = messages

    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        chat_tools = []
        for t in tools:
            if not isinstance(t, dict) or t.get("type") != "function":
                continue   # 非 function 工具不转发（S1 同则）
            fn = {"name": t.get("name") or ""}
            if isinstance(t.get("description"), str):
                fn["description"] = t["description"]
            fn["parameters"] = translate_mod.clean_schema(t.get("parameters"))
            if isinstance(t.get("strict"), bool):
                fn["strict"] = t["strict"]
            chat_tools.append({"type": "function", "function": fn})
        if chat_tools:
            out["tools"] = chat_tools
            tc = body.get("tool_choice")
            if tc in ("auto", "none", "required"):
                out["tool_choice"] = tc
            elif isinstance(tc, dict) and tc.get("type") == "function" \
                    and isinstance(tc.get("name"), str) and tc["name"]:
                out["tool_choice"] = {"type": "function",
                                      "function": {"name": tc["name"]}}
            pc = body.get("parallel_tool_calls")
            if isinstance(pc, bool):
                out["parallel_tool_calls"] = pc

    for key in ("temperature", "top_p"):
        if body.get(key) is not None:
            out[key] = body[key]
    max_out = _responses_positive_int(body.get("max_output_tokens"))
    if max_out is not None:
        out["max_tokens"] = max_out
    reasoning = body.get("reasoning")
    if isinstance(reasoning, dict) \
            and isinstance(reasoning.get("effort"), str) \
            and reasoning["effort"]:
        out["reasoning_effort"] = reasoning["effort"]
    if body.get("stream"):
        out["stream"] = True
        out["stream_options"] = {"include_usage": True}
    return out


def chat_usage_to_responses(usage):
    """Chat usage → Responses usage（input/cached/output/total 细分形）。"""
    if not isinstance(usage, dict):
        usage = {}
    prompt = _responses_count(usage.get("prompt_tokens"))
    out = _responses_count(usage.get("completion_tokens"))
    details = usage.get("prompt_tokens_details")
    cached = (_responses_count(details.get("cached_tokens"))
              if isinstance(details, dict) else 0)
    cdetails = usage.get("completion_tokens_details")
    reasoning = (_responses_count(cdetails.get("reasoning_tokens"))
                 if isinstance(cdetails, dict) else 0)
    return {"input_tokens": prompt,
            "input_tokens_details": {"cached_tokens": cached},
            "output_tokens": out,
            "output_tokens_details": {"reasoning_tokens": reasoning},
            "total_tokens": (_responses_count(usage.get("total_tokens"))
                             or prompt + out)}


def _responses_status_of(finish_reason):
    """finish_reason → (response status, incomplete_details)。"""
    if finish_reason == "length":
        return "incomplete", {"reason": "max_output_tokens"}
    if finish_reason == "content_filter":
        return "incomplete", {"reason": "content_filter"}
    return "completed", None


def _new_responses_id(prefix):
    return f"{prefix}_{secrets.token_hex(12)}"


def chat_to_responses(obj, *, model=""):
    """Chat Completions 非流式响应 → Responses response 对象（0.1.19 S2）。

    choices[0].message（content / tool_calls）→ output（message /
    function_call 件）；finish_reason=length|content_filter → status
    incomplete + incomplete_details；usage → Responses usage 细分形。
    """
    if not isinstance(obj, dict):
        obj = {}
    choices = obj.get("choices")
    choices = choices if isinstance(choices, list) else []
    ch0 = choices[0] if choices and isinstance(choices[0], dict) else {}
    msg = ch0.get("message")
    msg = msg if isinstance(msg, dict) else {}
    output = []
    content = msg.get("content")
    text = ""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(p.get("text") for p in content
                         if isinstance(p, dict)
                         and isinstance(p.get("text"), str) and p["text"])
    if text:
        output.append({"type": "message", "id": _new_responses_id("msg"),
                       "status": "completed", "role": "assistant",
                       "content": [{"type": "output_text", "text": text,
                                    "annotations": []}]})
    tcs = msg.get("tool_calls")
    if isinstance(tcs, list):
        for tc in tcs:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            fn = fn if isinstance(fn, dict) else {}
            name = fn.get("name")
            if not isinstance(name, str) or not name:
                continue
            args = fn.get("arguments")
            output.append({"type": "function_call",
                           "id": _new_responses_id("fc"),
                           "status": "completed",
                           "call_id": tc.get("id") or "",
                           "name": name,
                           "arguments": args
                           if isinstance(args, str) else "{}"})
    status, incomplete = _responses_status_of(ch0.get("finish_reason"))
    return {"id": _new_responses_id("resp"), "object": "response",
            "created_at": int(time.time()), "status": status,
            "error": None, "incomplete_details": incomplete,
            "instructions": None, "model": model or obj.get("model") or "",
            "output": output, "parallel_tool_calls": True,
            "temperature": None, "top_p": None, "tool_choice": "auto",
            "tools": [], "metadata": {}, "previous_response_id": None,
            "reasoning": None, "store": False,
            "usage": chat_usage_to_responses(obj.get("usage"))}


class ChatSseToResponses:
    """chat.completion.chunk 流 → Responses 标准 SSE 事件流（0.1.19 S2）。

    事件序：response.created → response.in_progress →（逐件）
    response.output_item.added → response.content_part.added →
    response.output_text.delta*（或 response.function_call_arguments.delta*）
    → [DONE] 时 content_part.done / output_item.done → response.completed。
    无 [DONE] 哨兵（Responses 面以 completed 终态收尾）；EOF 未终态 →
    event:error 帧（不伪装成功，对齐 S1 同则）。choices 恒取 [0]
    （网关面 n=1）；delta.reasoning_content 不映射（0.1.19 面外）。
    """

    def __init__(self, model=""):
        self._model = model or ""
        self._terminal = False
        self._started = False
        self._seq = 0
        self._finish = None          # 末者胜（正向桥 I14 同则）
        self._usage = None           # usage 终块（choices=[] + usage）
        self._resp_id = _new_responses_id("resp")
        self._created = int(time.time())
        self._output = []            # 已收口件（done 形）
        self._open = None            # 在途件状态（message | tool 二选一）
        self._output_index = -1

    # ── 事件构造 ──

    def _event(self, etype, **fields):
        self._seq += 1
        return (etype, {"type": etype, "sequence_number": self._seq,
                        **fields})

    def _response_obj(self, status, incomplete, items, usage):
        return {"id": self._resp_id, "object": "response",
                "created_at": self._created, "status": status,
                "error": None, "incomplete_details": incomplete,
                "instructions": None, "model": self._model, "output": items,
                "parallel_tool_calls": True, "temperature": None,
                "top_p": None, "tool_choice": "auto", "tools": [],
                "metadata": {}, "previous_response_id": None,
                "reasoning": None, "store": False, "usage": usage}

    def _start(self):
        if self._started:
            return []
        self._started = True
        obj = self._response_obj("in_progress", None, [], None)
        return [self._event("response.created", response=obj),
                self._event("response.in_progress", response=obj)]

    def _abort_events(self, message):
        self._terminal = True
        return [self._event("error", code="stream_error", param=None,
                            message=str(message))]

    def feed(self, event):
        if self._terminal:
            return []
        if event == "[DONE]":
            return self._complete()
        if not isinstance(event, dict):
            return []
        if isinstance(event.get("error"), (dict, str)) \
                and event.get("error") is not None:
            # 内层链错误（反向桥 {"error": …} 载荷）→ error 帧，不伪装成功
            err = event["error"]
            msg = (err.get("message") if isinstance(err, dict)
                   and isinstance(err.get("message"), str) else None)
            return self._abort_events(msg or "upstream inband error")
        choices = event.get("choices")
        choices = choices if isinstance(choices, list) else []
        if not choices:
            usage = event.get("usage")
            if isinstance(usage, dict) and usage:
                self._usage = usage   # usage 终块（include_usage）
            return []
        ch0 = choices[0] if isinstance(choices[0], dict) else {}
        fr = ch0.get("finish_reason")
        if isinstance(fr, str) and fr:
            self._finish = fr
        delta = ch0.get("delta")
        delta = delta if isinstance(delta, dict) else {}
        events = []
        if isinstance(delta.get("role"), str) and delta["role"]:
            events += self._start()
        content = delta.get("content")
        if isinstance(content, str) and content:
            events += self._ensure_message_item()
            item = self._open
            item["text"] += content
            events.append(self._event("response.output_text.delta",
                                      item_id=item["id"],
                                      output_index=item["output_index"],
                                      content_index=0, delta=content,
                                      logprobs=[]))
        tcs = delta.get("tool_calls")
        if isinstance(tcs, list):
            for tc in tcs:
                if not isinstance(tc, dict):
                    continue
                events += self._feed_tool_call(tc)
        return events

    def finish(self):
        """上游 EOF：未见 [DONE] → error 帧（截断，不伪装成功）。"""
        if self._terminal:
            return []
        return self._abort_events("upstream stream ended without completion")

    def abort(self, message):
        if self._terminal:
            return []
        return self._abort_events(str(message))

    # ── 内部 ──

    def _ensure_message_item(self):
        events = self._start()
        if self._open is not None and self._open["kind"] == "message":
            return events
        self._close_open(events)
        self._output_index += 1
        self._open = {"kind": "message", "id": _new_responses_id("msg"),
                      "output_index": self._output_index, "text": ""}
        item = {"type": "message", "id": self._open["id"],
                "status": "in_progress", "role": "assistant", "content": []}
        events.append(self._event("response.output_item.added",
                                  output_index=self._output_index,
                                  item=item))
        events.append(self._event("response.content_part.added",
                                  item_id=self._open["id"],
                                  output_index=self._output_index,
                                  content_index=0,
                                  part={"type": "output_text", "text": "",
                                        "annotations": []}))
        return events

    def _feed_tool_call(self, tc):
        events = []
        fn = tc.get("function")
        fn = fn if isinstance(fn, dict) else {}
        idx = tc.get("index")
        idx = 0 if not isinstance(idx, int) or isinstance(idx, bool) else idx
        if self._open is None or self._open["kind"] != "tool" \
                or self._open["index"] != idx:
            events += self._start()
            self._close_open(events)
            self._output_index += 1
            self._open = {"kind": "tool", "index": idx,
                          "id": _new_responses_id("fc"),
                          "output_index": self._output_index,
                          "call_id": tc.get("id") or "",
                          "name": fn.get("name") or "", "arguments": ""}
            item = {"type": "function_call", "id": self._open["id"],
                    "status": "in_progress",
                    "call_id": self._open["call_id"],
                    "name": self._open["name"], "arguments": ""}
            events.append(self._event("response.output_item.added",
                                      output_index=self._output_index,
                                      item=item))
        chunk = fn.get("arguments")
        if isinstance(chunk, str) and chunk:
            self._open["arguments"] += chunk
            events.append(self._event(
                "response.function_call_arguments.delta",
                item_id=self._open["id"],
                output_index=self._open["output_index"],
                delta=chunk))
        return events

    def _close_open(self, events):
        """收口在途件：content_part.done/output_item.done 落 events。"""
        item = self._open
        if item is None:
            return
        self._open = None
        if item["kind"] == "message":
            part = {"type": "output_text", "text": item["text"],
                    "annotations": []}
            events.append(self._event("response.content_part.done",
                                      item_id=item["id"],
                                      output_index=item["output_index"],
                                      content_index=0, part=part))
            done = {"type": "message", "id": item["id"],
                    "status": "completed", "role": "assistant",
                    "content": [part]}
        else:
            done = {"type": "function_call", "id": item["id"],
                    "status": "completed", "call_id": item["call_id"],
                    "name": item["name"], "arguments": item["arguments"]}
        events.append(self._event("response.output_item.done",
                                  output_index=item["output_index"],
                                  item=done))
        self._output.append(done)

    def _complete(self):
        events = self._start()
        self._close_open(events)
        status, incomplete = _responses_status_of(self._finish)
        usage = chat_usage_to_responses(self._usage)
        obj = self._response_obj(status, incomplete, list(self._output),
                                 usage)
        events.append(self._event("response.completed", response=obj))
        self._terminal = True
        return events


class ResponsesSseChain:
    """反向桥两级链（0.1.19 S2）：内层 AnthropicSseToChat（Anthropic SSE →
    chat.completion.chunk）× 外层 ChatSseToResponses（chat chunk → Responses
    事件流）。内层 [DONE]/error 载荷按外层语义续转，出站恒 Responses 形。"""

    def __init__(self, inner, model=""):
        self._inner = inner
        self._outer = ChatSseToResponses(model=model)

    def _relay(self, inner_events):
        events = []
        for _, payload in inner_events:
            events += self._outer.feed("[DONE]" if payload == "[DONE]"
                                       else payload)
        return events

    def feed(self, event):
        return self._relay(self._inner.feed(event))

    def finish(self):
        return self._relay(self._inner.finish())

    def abort(self, message):
        return self._relay(self._inner.abort(message))


def _cloud_backoff(attempt: int) -> float:
    """CCR 风格指数退避：base * 2^attempt，钳到 max（IF config.py:1059 同构）。"""
    return min(CLOUD_BACKOFF_MAX_S, CLOUD_BACKOFF_BASE_S * (2 ** attempt))


def _cloud_retryable_status(status: int) -> bool:
    """R-T9-1 重试态（六波 2 精化 + 七波 2 保守收窄）：**429/502/503**。

    业务副作用显式化（与 ledger R-T9-1 精化行互指）：本面被重放的是
    LLM 推理请求（计费型），并非登记型副作用——之所以对下列状态自动
    重试，依据是状态语义本身构成「未执行」证据：
      429 = 上游准入限流拒绝（业务逻辑未启动）；
      502/503 = 上游网关/基础设施连接级拒绝（未达业务层）。
    504 移除（七波 2）：网关等后端超时——后端可能已执行（重放歧义，
    保守方向优先）；500 = 应用中途失败信号，不重试（六波 2）。
    0.1.17 无 provider 幂等键/未执行保证；如未来引入幂等键可重开 504。"""
    return status in (429, 502, 503)


def _retry_after_canonical(raw):
    """六波 3/4 + 七波 3：Retry-After 差分校验——只取一个头值；**HTTP-date
    文法单独校验**（date 内空格合法——拒严格控制字符（<0x20）与 DEL，
    续行折叠残留（换行/制表属控制字符）随之拒绝）；delay-seconds 整数
    解析（不走 float，无溢出面；负值/带符号/小数/内嵌空格按畸形处理）。

    返回 (canonical, wait) 或 None（缺失/畸形）：
      canonical = 规范形（ASCII 十进制或**原样规范 date**——不换算成秒数
      丢精度），供终态透传客户端（保留 provider 实际冷却——不代换内部
      上限、不透传原始脏值）；
      wait      = 重试判定用实际剩余冷却（date 为完整剩余区间，秒数形为
      整数值；可能超内部上限：内部不重试，仍保留给客户端——「有效但超
      上限」与「缺失/畸形」两态分立）。"""
    if not raw:
        return None
    text = str(raw).strip()
    # 七波 3：只拒严格控制字符与 DEL（<0x20 / 0x7F）——HTTP-date 内空格
    # （0x20）合法；换行/制表（折叠残留）属控制字符随之拒绝
    if not text or any(ord(c) < 0x20 or ord(c) == 0x7F for c in text):
        return None
    if text.isdigit():
        # delay-seconds：整数解析（RFC 7231 delta-seconds 为非负整数）
        try:
            seconds = int(text)
        except ValueError:
            return None
        return str(seconds), seconds
    # HTTP-date 形（RFC 7231 IMF-fixdate；解析失败 → 畸形）
    try:
        dt = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    # 重试判定用完整剩余区间（不向零取整——宁可多等不过早重打）
    wait = max((dt - datetime.now(timezone.utc)).total_seconds(), 0.0)
    return email.utils.formatdate(dt.timestamp(), usegmt=True), wait


def _anthropic_messages_path(base_url: str) -> str:
    """A-B11（块6 T9，IF forwarder.py:375-379 同构）：云 anthropic base 双约定
    兼容（Anthropic SDK 行业惯例）——base 尾带 /v1（预设惯例）→ 拼 /messages；
    裸 base（用户照抄厂商文档）→ 拼 /v1/messages。无条件拼 /messages 对裸
    base 拼出错误 URL（直路与池路径同病）。"""
    stripped = (base_url or "").rstrip("/")
    return "/messages" if stripped.endswith("/v1") else "/v1/messages"


def _openai_chat_path(base_url: str) -> str:
    """审计 D2（2026-12-15）：云 openai base 双约定的 chat 补全面路径——
    与 _anthropic_messages_path 同构（尾 /v1 → +/chat/completions；
    裸 base → +/v1/chat/completions）。此前直路云分支无条件裸拼
    /chat/completions：裸 base 上游 404（M1 实证），改无条件 CHAT_COMPLETIONS
    又对尾 /v1 base 双写前缀（test_cloud_routing_and_upstream_precedence 钉）。
    池云候选分支同病为 A2 发现，归 G1 契约协调，不在本修复范围。"""
    stripped = (base_url or "").rstrip("/")
    return "/chat/completions" if stripped.endswith("/v1") else "/v1/chat/completions"


# ---------- 块7 O1 S5（D4 对等模型源，#92 §2.2.2）：<source>/<model> 显式寻址 ----------

# S5b #6：请求时 readiness 总预算（classify+状态检查+TCP+HTTP 探测合计的
# 单一 monotonic 截止窗——拖死引擎不拖请求，超时=未就绪）。
_ROUTE_READY_BUDGET_S = 1.0


def _split_source_address(model):
    """`<source>/<model>` 显式寻址解析（D4 S5；S5b #3 扩展）：按首段 '/'
    分割返回 (source, name)——name 段可含 '/'（碰撞字面 ID 的 source 限定形
    如 local/<lit>、声明名含 '/' 的远程模型限定寻址因此可路由）；空段 →
    None。寻址只影响转发目标选择，不写任何配置域。解析序（S5b #3 共享
    契约）：调用方先整串精确字面，未命中才走本寻址。"""
    if not isinstance(model, str) or "/" not in model:
        return None
    src, _, name = model.partition("/")
    if not src or not name:
        return None
    return src, name


def _profile_ingress_allows(upstream, protocol: str) -> bool:
    """S5b #1 共享 profile ingress 门（直路由 upstream 分支与池 profile 候选
    转发同用同判，池面不再绕过直路拒绝）：ingress.<protocol> 显式 false →
    拒绝（anthropic/openai 两开关对称）；声明缺失/畸形按放行（写侧
    _validate_profiles 已强制两布尔，磁盘存量宽容）。"""
    ingress = (upstream or {}).get("ingress")
    if not isinstance(ingress, dict):
        return True
    return ingress.get(protocol) is not False


def _cloud_provider_model(crec, name):
    """<provider>/<model> 显式寻址的 provider 内解析（resolve_cloud_model 的
    单 provider 投影）：别名→规范形同则、spec 短名归一 model_id、可达地板
    （floor_models）命中；未命中 → None。"""
    floor = cloud_mod.floor_models(crec)
    target = (crec.get("aliases") or {}).get(name)
    if target:
        spec = (crec.get("model_specs") or {}).get(target)
        if spec and spec.get("model_id"):
            target = spec["model_id"]
        return target if target in floor else None
    spec = (crec.get("model_specs") or {}).get(name)
    if spec and spec.get("model_id"):
        return spec["model_id"]
    return name if name in floor else None


# ---------- A-PS1/A-PS2（块6 T9）：池错误契约（IF dispatch.py@35aeb10:47-58,
# 249-256,373-392 _ERROR_CONTRACT/_ANTHROPIC_CONTRACT 同构）。unknown_pool
# AF=400 为 D5 在案有意差异（IF=404）；no_compatible_target 归位 400（请求
# 形状/协议对该池结构性无解），不随 select 错误一律 503。----------

_POOL_ERROR_STATUS = {
    "unknown_pool": 400,
    "no_compatible_target": 400,
    "pool_disabled": 503,
    "no_ready_target": 503,
    "fallback_disabled": 503,
    "pool_unavailable": 503,
}
_POOL_RETRY_AFTER_S = 10  # IF _RETRY_AFTER_S
_POOL_ANTHROPIC_ERROR_TYPES = {
    # IF _ANTHROPIC_CONTRACT error type 分形；未列码（503 类）→ overloaded_error
    "unknown_pool": "not_found_error",
    "no_compatible_target": "invalid_request_error",
}
# 动作表终态（非回退类上游错误终止）→ Anthropic error type（IF
# _ANTHROPIC_STATUS_TYPE 同构）
_POOL_UPSTREAM_STATUS_TYPES = {
    400: "invalid_request_error", 404: "invalid_request_error",
    413: "request_too_large", 422: "invalid_request_error",
    429: "rate_limit_error",
}


def _pool_no_eligible_message(model: str, sel) -> str:
    """no eligible target 的自解释消息（IF _no_eligible_message 同构）：
    逐候选列出排除理由，openai/anthropic 共用。"""
    parts = [f"{d.candidate_id}: {d.reason}"
             for d in sel.decisions if not d.included]
    return (f"No eligible target for {model} "
            f"({', '.join(parts) or 'no candidates'})")


class GatewayServer(ThreadingHTTPServer):
    # SO_REUSEADDR：允许停启后立即重绑同口（前轮连接的 TIME_WAIT 不阻塞监听）；
    # 对「活监听」的占用仍报错（exit 3 语义不变，posix 不因 REUSEADDR 抢占监听）。
    allow_reuse_address = True
    daemon_threads = True
    health = None  # UpstreamHealthMonitor（make_server 注入并启动）
    idle_reaper = None  # EngineIdleReaper（S9：make_server 注入并启动）
    engine_health_monitor = None  # EngineHealthMonitor（S7：make_server 注入并启动）
    http_client = None  # 进程级上游 httpx.Client（make_server 注入，块7 O1 S2）

    def server_close(self):
        if self.health is not None:
            self.health.stop()  # 探测线程随监听关闭（测试/进程退出不留悬线程）
        if self.idle_reaper is not None:
            self.idle_reaper.stop()  # S9：到期归还线程随监听关闭
        if self.engine_health_monitor is not None:
            self.engine_health_monitor.stop()  # S7：健康采集线程随监听关闭
        if self.http_client is not None:
            # 块7 O1 S2（#92 §2.1.1）：上游连接池随监听释放（空闲连接关闭、
            # 归还面收口——进程退出/测试停启不留悬 socket）
            self.http_client.close()
            self.http_client = None
        super().server_close()


def _json_pairs_no_dupes(pairs):
    """数据面路由解析用：拒绝重复成员名（RFC 8259 SHOULD unique）。

    自动评审 #3：路由按 json.loads（重复成员后者胜）取 model，直通转发原始
    字节时上游解析器可能取前者——重复成员名让「路由判定」与「上游实际执行
    的模型」可差分化绕过 per-profile 模型约束。路由决策只允许无歧义模型
    选择子；重复成员名一律 ValueError → 400 duplicate_json，不路由不转发。
    """
    seen = set()
    out = {}
    for k, v in pairs:
        if k in seen:
            raise ValueError(f"duplicate JSON member: {k}")
        seen.add(k)
        out[k] = v
    return out


class _CloudHttpError(Exception):
    """云端管理面处理器内短路错误（http 状态 + 响应载荷）。"""

    def __init__(self, http: int, payload: dict):
        self.http = http
        self.payload = payload
        super().__init__(payload.get("error", ""))


def _engine_host_capable() -> bool:
    """引擎域可能宿主判定（块9 O3 S2，D7② 双平台化）：Linux 系全量，或
    darwin-arm64（Apple Silicon——宿主画像见 device.py S1；Mac 包实装归 M1
    窗口，判定与实装解耦）。其余平台非宿主。"""
    if sys.platform.startswith("linux"):
        return True
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _default_console_path() -> Path:
    # 单文件控制台位于包根 console/index.html（gateway/ 的兄弟目录）。
    return Path(__file__).resolve().parent.parent.parent / "console" / "index.html"


class ServerDeps:
    """P0-3 拆分注入面（plan §2.2）：make_server 局部态的显式命名空间。

    搬移 mixin 方法（cloud_handlers/pools_http）经 `self.deps.<名>` 访问；
    字段名与原闭包名逐字同——改写=纯前缀（`X` → `self.deps.X`），不改任何取值/
    时序/锁粒度。可调用字段（_generation_meta_locked 等）为 make_server 内嵌函数
    的函数对象——留守方法沿用裸名闭包解析（零改写），搬移方法经 deps 调用。"""

    def __init__(self, **fields):
        for k, v in fields.items():
            setattr(self, k, v)


class CloudRuntimeState:
    """D4 目标形运行投影容器（契约 v1.3 §2.5）：发现候选与最近发现时刻。

    进程内投影语义不变（T3 起供 cloud_handlers mixin 经 `self.cloud_rt.<名>`
    访问）；持久化=candidates 区（write_cloud CAS），本容器不持久化。"""

    def __init__(self, **fields):
        for k, v in fields.items():
            setattr(self, k, v)


def make_server(root: Path, host: str, port: int, token: str, log: RequestLog | None,
                console_path: Path | None = None) -> GatewayServer:
    """组装网关服务；log=None 时在 <root>/data/requests.db 自建请求日志；
    console_path 缺省取包内 console/index.html（测试可注入）。"""
    root = Path(root)
    # 0.1.8 ③：迁移前置备份（fail-closed）——旧 schema 库在打开迁移前先整代备份；
    # 备份失败即启动失败，绝不在无副本的情况下触发 schema 迁移。
    upgrade.ensure_backup(root)
    log = log if log is not None else RequestLog(root / "data" / "requests.db")
    console_file = Path(console_path) if console_path is not None else _default_console_path()
    started_at = config.now_iso()
    # 引擎管理器（③-2）：网关进程内单实例；跨进程由 gateway.lock 单写者保证。
    mgr = engine_mod.EngineManager(root)
    anomalies = AnomalyCollector()  # ③-3：纯内存环形缓冲；引擎健康断连事件经 sink 注入
    mgr.anomaly_sink = anomalies.record

    # 上游健康周期探测（0.1.9 C）：独立线程 TCP 探活，绝不阻塞转发与启动；
    # 间隔取 config/health.json（缺省 60s，损坏 fail-closed——load_root 已校验）
    health_mon = health_mod.UpstreamHealthMonitor(
        root, interval_s=config.read_health_config(root)["interval_s"])

    # 终审 I-A 启动对账：上次进程的 in-flight 装配行随进程消亡，标 failed
    # （自解释 + 可重装）；worker 只在本进程内存活，重启后 installing 必为孤儿。
    try:
        _pst = packs_mod.read_state(root)["packs"]
        _dirty = False
        for _pid, _rec in _pst.items():
            if isinstance(_rec, dict) and _rec.get("status") == "installing":
                _rec.update({"status": "failed", "stage": "failed",
                             "reason": "interrupted", "kind": "unknown",
                             "message": "网关重启时装配中断",
                             "action": "重试安装"})
                _dirty = True
        if _dirty:
            packs_mod.write_state(root, _pst)
    except Exception:  # noqa: BLE001 — 对账失败不阻断启动（状态机读取自身容错）
        pass

    # 云端块（0.1.5 P1）进程内态：发现候选与最近发现时刻（重启即失，按需重发现）
    _cloud_candidates: dict[str, list] = {}
    _cloud_last_discovery: list = [None]

    # 块10 O4 S3：账号级 429 冷却账本（进程内纯内存；R-O4-1 注入层内部账本
    # ——对 O1 池冷却透明；TTL 语义分立见 quota 模块头注释）
    _oauth_ledger = quota_mod.AccountCooldownLedger()
    # 块10 O4 S4：余量视图聚合（第一层探针 + Codex 窗口 + S5 头捕获并位；
    # 60s TTL 视图缓存——_gpu_capability 同族观测热路径纪律）
    _quota_store = quota_mod.QuotaStore(root, ledger=_oauth_ledger)

    # 块1 T2/T4：实例标识与有效代令牌。实例标识每次 make_server 重生成——
    # 重启/回滚后客户端按「实例 + 版本」重取基线，不比较单调数字；令牌只含
    # 实例标识与三域 revision，不含任何秘密/凭据摘要（识别摘要本就不出 HTTP 面）。
    _instance_id = secrets.token_hex(4)

    def _generation_meta_locked() -> dict:
        # 调用方须已持有 _ADMIN_WRITE_LOCK：三域 revision 与域体同锁同快照。
        revs = {"profiles": config.read_profiles(root)["revision"],
                "bindings": config.read_bindings(root)["revision"],
                "keys": config.read_keys(root)["revision"],
                "pools": config.read_pools(root)["revision"]}
        return {"instance": _instance_id, "revisions": revs,
                "config_version": "cfg-{i}-p{p}-b{b}-k{k}-o{o}".format(
                    i=_instance_id, p=revs["profiles"],
                    b=revs["bindings"], k=revs["keys"], o=revs["pools"])}

    def _domain_revision(domain: str) -> int:
        if domain == "profiles":
            return config.read_profiles(root)["revision"]
        if domain == "bindings":
            return config.read_bindings(root)["revision"]
        return config.read_keys(root)["revision"]

    # 观测面脱敏（终审 Important）：model 值若与任何已知凭据相同（客户端误配置把
    # 密钥填进模型字段），日志/异常/指标一律以 [redacted] 呈现；路由仍用原值。
    # 凭据集带 1s TTL 缓存：避免每请求三次配置读，密钥轮换 1s 内生效。
    _secrets_cache: list = [0.0, set()]  # [epoch, set]

    def _known_secrets() -> set:
        now = time.time()
        if now - _secrets_cache[0] > 1.0:
            s: set = set()
            failed = False

            def _source(fn) -> None:
                # 安全评审 #2：单一配置源失败不吞掉其余源——各源独立 try，
                # 整体不再「部分集整替换上一全量集」（见下）。
                nonlocal failed
                try:
                    fn()
                except Exception:
                    failed = True

            def _keys() -> None:
                # A2：keys 值外移 secrets/keys/<id>——脱敏集按解析值取全集
                for _k in config.read_keys(root).get("keys", []):
                    _kv = config.key_value(root, _k)
                    if _kv:
                        s.add(_kv)

            def _profiles() -> None:
                # 凭据集与可路由性解耦（安全评审）：disabled/unbound 上游的 secrets
                # 同样可能被误填进 model 字段——按 profiles 全集取值。
                for _prof in config.read_profiles(root).get("profiles", {}).values():
                    _ref = _prof.get("credential_ref")
                    if isinstance(_ref, str):
                        _v = config.read_secret(root, _ref)
                        if _v:
                            s.add(_v)

            def _engines() -> None:
                s.update(e.get("api_key") for e in config.read_engines(root).get("engines", {}).values()
                         if e.get("api_key"))

            def _cloud() -> None:
                s.update(v for v in cloud_mod.secrets_all(root).values() if v)  # 云端块 secrets

            for _fn in (_keys, _profiles, _engines, _cloud):
                _source(_fn)
            # 失败时并入上一集（只增不减）：部分成功源照常贡献，已知凭据值
            # 不因一次读取失败脱敏失效（密钥样 model 漏进审计行即泄露）。
            _secrets_cache[1] = s if not failed else (_secrets_cache[1] | s)
            _secrets_cache[0] = now
        return _secrets_cache[1]

    def _scrub_model(model):
        if isinstance(model, str) and model and model in _known_secrets():
            return "[redacted]"
        return model

    # S4 自动安全评审（块7 O1，随 S5 同 commit 处置）：客户端可控 model/名字
    # 串进 telemetry（requests.db 行、异常账、pool_summary 展示字段）前的有界
    # 净化——凭证形态值（sk- 形）/异常长值/畸形 Unicode（孤代理等 UTF-8 不可
    # 编码值）一律不落账；无效值替换占位，不阻断可信目标记账（可信维 =
    # 解析后物理目标，见 _handle_pool_inference 记账段）。
    _ACCT_TEXT_MAX_CHARS = 512

    def _sanitize_acct_text(value):
        if value is None:
            return None
        if not isinstance(value, str):
            return "[invalid_model]"
        try:
            value.encode("utf-8", errors="strict")   # 孤代理/不可编码 → 占位
        except UnicodeEncodeError:
            return "[invalid_model]"
        if value.startswith(("sk-", "Bearer ", "ghp_", "github_pat_")):
            return "[redacted]"
        if len(value) > _ACCT_TEXT_MAX_CHARS:
            return "[oversize_model]"
        return value

    def _acct_safe_model(model):
        """telemetry 入账统一口：先既有已知凭据精确脱敏，再有界净化。"""
        return _sanitize_acct_text(_scrub_model(model))

    def _scrub_pool_summary_models(summary):
        """S3c-2（安全评审五批 #2）：pool_summary 落库模型名字段与顶层
        model 列同一脱敏规则（_acct_safe_model = 已知凭据精确匹配 +
        形态净化）——客户端可控 requested_model（/pool 入口 2 原请求名）
        不得绕过已知密文集；选择失败（sel_summary）与正常尝试
        （build_pool_summary）经 _record 单一收口同规。字段面：
        requested_model + first/final_target 的 requested_model_id/
        actual_model_id（v1 形态全部模型名字段）。"""
        if not isinstance(summary, dict):
            return summary
        scrubbed = dict(summary)
        if "requested_model" in scrubbed:
            scrubbed["requested_model"] = _acct_safe_model(
                scrubbed["requested_model"])
        for key in ("first_attempted", "final_target"):
            target = scrubbed.get(key)
            if isinstance(target, dict):
                target = dict(target)
                for field in ("requested_model_id", "actual_model_id"):
                    if field in target:
                        target[field] = _acct_safe_model(target[field])
                scrubbed[key] = target
        return scrubbed

    # 观测面 GPU 能力缓存（终审 I13）：/api/status 是 launcher 启动探测与 UI
    # 5s 轮询的热路径，nvidia-smi 子进程（正常数十 ms，驱动挂死可拖满超时）
    # 不得逐请求同步支付——TTL 5s；能力探测用短预算（launcher fetchOk 1s 窗口
    # 内必须应答），引擎域面板 /api/gpu 仍走全预算实时读。
    _gpu_cache: list = [0.0, {"source": "unavailable"}]

    def _gpu_capability() -> bool:
        now = time.time()
        if now - _gpu_cache[0] > 5.0:
            _gpu_cache[1] = engine_mod.read_nvidia_smi(timeout=0.5)
            _gpu_cache[0] = now
        return _gpu_cache[1].get("source") != "unavailable"

    def _scrub_secret_text(text):
        """终审 I11：桥接错误出站脱敏——上游会把鉴权信息回显进错误 message
        （回显 Bearer、网关误配把密钥送进模型字段），JSON 错误信封与 SSE
        event:error 帧出站前对已知凭据值一律 [redacted]，其余内容照常透传。"""
        if not isinstance(text, str) or not text:
            return text
        for sec in _known_secrets():
            if sec and sec in text:
                text = text.replace(sec, "[redacted]")
        return text

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = f"atlasfabric/{__version__}"

        def log_message(self, fmt, *args):  # 产品默认静默，stderr 不留噪音
            pass

        # ---------- 响应助手 ----------
        def _json(self, code: int, payload: dict, headers: dict | None = None) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _err_json(self, code: int, payload: dict,
                      headers: dict | None = None) -> None:
            """推理分派错误出站（S2）：responses 入站时把网关平面错误信封
            {"error": <str>, …} 升格为 OpenAI error 对象形（responses 形
            信封——同错误信封面语义）；其余协议/形态原样透出。"""
            if getattr(self, "_resp_mode", False) \
                    and isinstance(payload, dict) \
                    and isinstance(payload.get("error"), str):
                err = payload["error"]
                status_code = payload.get("status")
                payload = _responses_error_envelope(
                    err,
                    etype="invalid_request_error" if 400 <= code < 500
                    else "api_error",
                    code=status_code if isinstance(status_code, str) else err)
            self._json(code, payload, headers=headers)

        def _pool_error_json(self, path: str, status: int, code: str,
                             model: str, message: str | None = None) -> None:
            """A-PS1/A-PS2：池错误信封按入站协议成形 + 503 类附 Retry-After
            （IF _send_pool_error_openai/_anthropic 同构）——/v1/messages 回
            Anthropic error 信封，responses 入口回 OpenAI error 对象形
            （S2 responses 形信封），其余 openai 入口回 {"error","status"} 形。"""
            headers = ({"Retry-After": str(_POOL_RETRY_AFTER_S)}
                       if status == 503 else None)
            if message is None:
                message = code
            if path == ANTHROPIC_MESSAGES:
                etype = _POOL_ANTHROPIC_ERROR_TYPES.get(code, "overloaded_error")
                self._json(status, {"type": "error",
                                    "error": {"type": etype,
                                              "message": message}},
                           headers=headers)
            elif getattr(self, "_resp_mode", False):
                self._json(status, _responses_error_envelope(
                    message,
                    etype="invalid_request_error" if status < 500
                    else "api_error", code=code),
                    headers=headers)
            else:
                self._json(status, {"error": message, "status": code},
                           headers=headers)

        def _read_body(self) -> bytes:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            return self.rfile.read(length) if length > 0 else b""

        def _serve_console(self) -> None:
            # GET / 伺服单文件控制台（start 输出的 console_url 指向此处）。
            # 不入请求日志（静态资源，非推理/管理事件）。
            try:
                body = console_file.read_bytes()
            except OSError:
                self._json(404, {"error": "console_missing",
                                 "detail": f"控制台文件缺失: {console_file}"
                                           "（重新安装或重跑 node scripts/build-product.mjs）"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _record(self, route: str, model, upstream, status: int,
                    duration_ms: int, request_bytes: int, response_bytes: int,
                    error: str | None = None, *, ttft_ms: int | None = None,
                    tokens_in: int = 0, tokens_in_cached: int = 0,
                    tokens_out: int = 0,
                    pool_summary: dict | None = None,
                    provider: str | None = None) -> None:
            log.record(route=route, model=_acct_safe_model(model),
                       upstream=_sanitize_acct_text(upstream), status=status,
                       duration_ms=duration_ms, request_bytes=request_bytes,
                       response_bytes=response_bytes, error=error, ttft_ms=ttft_ms,
                       tokens_in=tokens_in, tokens_in_cached=tokens_in_cached,
                       tokens_out=tokens_out,
                       key_name=getattr(self, "_req_key_name", None),
                       pool_summary=(None if pool_summary is None
                                     else _scrub_pool_summary_models(pool_summary)),
                       provider=provider)

        def _emit(self, category: str, severity: str, model, status_code,
                  message: str, possible_cause: str, detail: str | None = None) -> None:
            # ③-3 异常发射点：只带元数据（model/status/code），不带请求体与密钥；
            # model 值若与任何已知凭据相同（误配置）一并遮蔽（终审 Important）；
            # S4 安全评审：再有界净化（sk- 形/超长/畸形 Unicode 不进异常账）
            anomalies.record(category=category, severity=severity,
                             model=_acct_safe_model(model),
                             message=message, status_code=status_code,
                             possible_cause=possible_cause, detail=detail)

        # ---------- 路由 ----------
        def do_GET(self):
            path = urlsplit(self.path).path
            m_pool_entry = _POOL_ENTRY_RE.match(path)
            if path == "/healthz":
                self._json(200, {"ok": True})
            elif path == "/":
                self._serve_console()
            elif path == "/api/status":
                view = config.read_effective_upstreams(root)
                engines = config.read_engines(root)["engines"]
                self._json(200, {
                    "name": "atlasfabric",
                    "version": __version__,
                    "started_at": started_at,
                    "root": str(root),
                    "upstreams": len(view["upstreams"]),
                    "requests_total": log.total(),
                    # C 能力门控：UI 按声明渲染，不做平台硬编码判断。
                    # engine_domain = 引擎域可用性（终审 I12 语义修正；块9 O3
                    # S2 按 D7② 双平台化——见 _engine_host_capable）：有实例
                    # 在册，或本机是引擎域可能宿主（Linux 类，或 darwin-arm64
                    # Apple Silicon）。全新 GPU 机零实例即见装机向导，不再
                    # 「无实例→无面板→无法经 UI 注册首实例」；其余非宿主且
                    # 零实例才折叠。gpu = /api/gpu source 唯一事实源。
                    "capabilities": {
                        "engine_domain": bool(engines)
                                         or _engine_host_capable(),
                        "gpu": _gpu_capability(),
                    },
                    # 逐上游健康：ok=已验证 / down=已探测失败 / pending=待探测
                    # （块1 T5 三态）；unbound/disabled=配置派生
                    "upstreams_health": health_mon.snapshot(),
                    # 健康节拍回执（块1 T5）：interval_s 构造时读一次，暂不
                    # 支持热改——回执明示需重启，不得显示为即时生效。
                    "health_probe": {
                        "interval_s": health_mon.interval_s,
                        "hot_reload": False,
                        "note": "interval_s 修改需重启网关进程生效（监视器构造时读一次）",
                    },
                })
            elif path == "/admin/profiles":
                # 块1 T4：域体与有效代令牌同锁同快照——管理读不得高于/低于
                # 同代数据面所见。
                with _ADMIN_WRITE_LOCK:
                    view = config.read_profiles(root)
                    meta = _generation_meta_locked()
                self._json(200, {**view, "instance": meta["instance"],
                                 "config_version": meta["config_version"]})
            elif path == "/admin/bindings":
                with _ADMIN_WRITE_LOCK:
                    view = config.read_bindings(root)
                    meta = _generation_meta_locked()
                self._json(200, {**view, "instance": meta["instance"],
                                 "config_version": meta["config_version"]})
            elif path == "/admin/cloud/providers":
                self._json(200, self._cloud_view())
            elif path == "/admin/oauth/accounts":
                # 块10 O4 S2：OAuth 账号掩码清单（R-O4-2：绝不含 token 明文）
                self._json(200, {"accounts": oauth_mod.list_account_statuses(root)},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/quota":
                # 块10 O4 S4：全 provider/账号余量视图（60s TTL 缓存；探针
                # 失败 = 该源无数据不误报 0；S5 头捕获数据并位）
                self._json(200, _quota_store.view(),
                           headers={"Cache-Control": "no-store"})
            elif path.startswith("/admin/oauth/login/"):
                self._handle_oauth_login_status(
                    path[len("/admin/oauth/login/"):])
            elif path == "/admin/cloud/presets":
                presets = cloud_mod.load_presets(root)
                self._json(200, {"presets": [dict(p, id=pid, model_count=len(p.get("models") or {}))
                                             for pid, p in presets.items()]})
            elif path == "/admin/config/version":
                # 块1 T4：轻量版本端点——前台轮询「版本没变不取正文」的基础；
                # 只含实例标识与三域 revision，无任何秘密。
                # 块1 T8：integrity 逐域诊断外部直改（ok/unknown/external_versioned/
                # external_unversioned/corrupted）。本端点是诊断面：损坏域不炸端点
                # ——revisions 该域 null + degraded 令牌（有效代不可信的可识别形态）。
                with _ADMIN_WRITE_LOCK:
                    try:
                        meta = _generation_meta_locked()
                    except Exception:  # noqa: BLE001 — 诊断面永不 500（T8）
                        meta = {"instance": _instance_id,
                                "revisions": {"profiles": None, "bindings": None,
                                              "keys": None, "pools": None},
                                "config_version": f"cfg-{_instance_id}-degraded"}
                    integrity = config.read_integrity(root)
                self._json(200, {**meta, "integrity": integrity},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/keys":
                # 终审 I-D：密钥清单（含明文域）不进任何缓存。
                # A2：读侧零明文——条目只出 ref；key_digest 是值的 sha256 前缀，
                # admin 无鉴权（回环裁定）下不给本地进程离线猜测 oracle，
                # 识别摘要不出 HTTP 面（盘上保留供对账；安全评审 #3）
                with _ADMIN_WRITE_LOCK:
                    view = config.read_keys(root)
                    meta = _generation_meta_locked()
                safe = [{k: v for k, v in e.items()
                         if k not in ("key", "key_digest")}
                        for e in view.get("keys", [])]
                self._json(200, {"revision": view["revision"], "keys": safe,
                                 "instance": meta["instance"],
                                 "config_version": meta["config_version"]},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/security/status":
                self._handle_security_status()
            elif path == "/admin/packs/catalog":
                self._json(200, {"packs": packs_mod.load_catalog()})
            elif path == "/admin/packs/status":
                self._handle_packs_status()
            elif path == "/admin/packs/policy":
                self._json(200, packs_mod.read_policy(root))
            elif path == "/admin/packs/uninstall-preview":
                q = parse_qs(urlsplit(self.path).query)
                pack_id = (q.get("pack_id") or [""])[0]
                if not pack_id:
                    self._json(400, {"error": "invalid request"})
                elif not any(p["pack_id"] == pack_id for p in packs_mod.load_catalog()):
                    self._json(404, {"error": "unknown_pack_id"})
                else:
                    # 块4 E4 兑现：真实披露将被池引用的引擎模型
                    models = ((config.read_engines(root)["engines"].get(pack_id)
                               or {}).get("models")) or []
                    self._json(200, {"affected_pools":
                                     _affected_pools_for_models(root, models)})
            elif path == "/admin/engines":
                self._json(200, config.read_engines(root))
            elif path == "/admin/pools/status":
                # 块4 T3：全池双协议决策表（同一选择函数，R2；零副作用）
                self._handle_pools_status()
            elif path == "/admin/pools":
                # 块4 T2：池域管理读（全保真 + revision + 版本代，与三域 GET 同形）
                with _ADMIN_WRITE_LOCK:
                    meta = _generation_meta_locked()
                view = config.read_pools(root)
                self._json(200, {**meta, "revision": view["revision"],
                                 "pools": view["pools"]},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/pools/catalog":                # 块4 R8 候选选择源：engines 声明 + cloud 启用模型（结构面，
                # 无 base/凭据字段；就绪标注随 T3 runtime_view 收口）；
                # S5 D4（#92 §2.2.2）：profiles 声明进候选源（结构面同则）
                engines = config.read_engines(root)["engines"]
                eng = sorted(
                    ({"id": eid,
                      "models": sorted(m for m in (spec.get("models") or [])
                                       if isinstance(m, str))}
                     for eid, spec in engines.items() if isinstance(spec, dict)),
                    key=lambda e: e["id"])
                providers = cloud_mod.read_cloud(root)["providers"]
                cld = sorted(
                    ({"name": name, "enabled": bool(rec.get("enabled", True)),
                      "models": sorted(str(m) for m in (rec.get("enabled_models") or [])
                                       if m),
                      "model_spec_ids": sorted(
                          str(spec.get("model_id") or short)
                          for short, spec in (rec.get("model_specs") or {}).items()
                          if isinstance(spec, dict))}
                     for name, rec in providers.items() if isinstance(rec, dict)),
                    key=lambda c: c["name"])
                profiles = config.read_profiles(root)["profiles"]
                prf = sorted(
                    ({"id": pid, "enabled": bool(spec.get("enabled") is True),
                      "models": sorted(m for m in (spec.get("models") or [])
                                       if isinstance(m, str) and m)}
                     for pid, spec in profiles.items() if isinstance(spec, dict)),
                    key=lambda p: p["id"])
                self._json(200, {"engines": eng, "cloud": cld, "profiles": prf})
            elif path == "/admin/deploy/options":
                # P4 向导（W2）：available 由 engines.json 声明派生；探测有界
                self._json(200, deploy_wizard_mod.deploy_options(
                    config.read_engines(root)["engines"]))
            elif path == "/admin/deploy/search":
                self._handle_deploy_search()
            elif path == "/api/engines":
                self._json(200, mgr.view(config.read_engines(root)["engines"]))
            elif path == "/api/gpu":
                view = mgr.gpu_view(config.read_engines(root)["engines"])
                # S1（D7①）双硬件画像并入：host_profile 平台分派
                # （Linux→Nvidia / darwin-arm64→Apple / 其余 unknown），只读
                # 采集零写状态，失败降级 unknown 不抛；/api/gpu 面板沿既有
                # 全预算实时读（观测热路径 TTL 约束见 _gpu_capability 注释，
                # 语义不变）。
                view["host"] = device_mod.host_profile()
                self._json(200, view)
            elif path == "/api/requests":
                self._handle_requests_list()
            elif path == "/api/anomalies":
                q = parse_qs(urlsplit(self.path).query)
                since = float((q.get("since") or ["0"])[0])
                limit = int((q.get("limit") or ["100"])[0])
                category = (q.get("category") or [None])[0]
                severity = (q.get("severity") or [None])[0]
                events = anomalies.query(since=since, limit=max(0, min(limit, 500)),
                                         category=category, severity=severity)
                # S7 钥匙面同批（S3c-3 候选收编，共享观测授权策略）：message/
                # possible_cause/detail 为自由文本面、model 为身份列——受限态
                # 只留事件骨架（id/ts/category/severity/status_code）。本路由
                # 自本批起为凭据差异化响应，两态同加 no-store（S3c-1 同据由）。
                if self._telemetry_detail_allowed():
                    self._json(200, {"events": [e.as_dict() for e in events],
                                     "count": len(events)},
                               headers={"Cache-Control": "no-store"})
                else:
                    skeleton = [{"id": e.id, "ts": e.ts, "category": e.category,
                                 "severity": e.severity,
                                 "status_code": e.status_code}
                                for e in events]
                    self._json(200, {"events": skeleton,
                                     "count": len(skeleton),
                                     "restricted_sections":
                                         ["anomalies.detail"]},
                               headers={"Cache-Control": "no-store"})
            elif path == "/api/metrics":
                q = parse_qs(urlsplit(self.path).query)
                window, from_ts = obs.resolve_window((q.get("window") or [None])[0])
                to_ts = config.now_iso()
                stats = obs.aggregate_metrics(log.window_rows(from_ts), window, from_ts, to_ts)
                # 块11 O5 缺口3（S3）：by_pool 增量键——数据源 pool_summary 列，
                # 与 by_model（model 列 = 物理落点）独立聚合（R-O5-6：双表
                # 严禁合并视图，同一请求数据两表数字可不同）。
                # S3b-3（安全评审四批 #1）：window_pool_rows 行上限，超限
                # truncated 诚实降级标志。
                # S3b-4/S3c-3（安全评审四批 #2 → 五批 #1 共享化）：双表段凭据
                # 门——policy 非 off 且无有效凭据 → 段降级不返回
                #（restricted_sections 标注，非 401，既有 totals/by_status
                # 消费面零破坏）。
                # S3c-1（安全评审五批 #3）：响应 no-store——凭据判定的差异化
                # 响应不可被缓存旁路（privileged 与 restricted 两态同加）。
                if self._telemetry_detail_allowed():
                    pool_rows, pool_truncated = log.window_pool_rows(from_ts)
                    stats["by_pool"] = obs.aggregate_by_pool(pool_rows)
                    stats["by_pool_truncated"] = pool_truncated
                    # R-O5-8（P-O5-3 收编）：口径固定说明（存量 NULL 摘要行
                    # 不计入；不做 (direct) 组）
                    stats["by_pool_note"] = obs.BY_POOL_NOTE
                else:
                    stats.pop("by_model", None)
                    stats["restricted_sections"] = ["by_pool", "by_model"]
                self._json(200, stats,
                           headers={"Cache-Control": "no-store"})
            elif path == "/api/metrics/providers":
                # 块10 O4 S6：provider 归属聚合（v6 provider 记账列；窗口
                # 24h|7d|30d，非法回退 24h——obs.resolve_window 同则）+
                # cloud.json provider 级可选 budget_warning 越线标注（仅
                # metrics 响应标注，不熔断）。口径：观测值 = 窗口 tokens_in
                # + tokens_out（无价格数据——fixture 脱敏红线不虚构单价）。
                q = parse_qs(urlsplit(self.path).query)
                window = (q.get("window") or ["24h"])[0]
                seconds = {"24h": 86400, "7d": 604800, "30d": 2592000}.get(window)
                if seconds is None:
                    window, seconds = "24h", 86400
                from_ts = time.strftime("%Y-%m-%dT%H:%M:%S",
                                        time.gmtime(time.time() - seconds)) + "Z"
                # S7 钥匙面同批（S3c-3 候选收编）：行=provider 身份聚合，无
                # 骨架可保留——受限态空表 + restricted_sections 标注；两态
                # no-store（差异化响应同据由）。
                if not self._telemetry_detail_allowed():
                    self._json(200, {"window": window, "from_ts": from_ts,
                                     "providers": [],
                                     "restricted_sections": ["providers"]},
                               headers={"Cache-Control": "no-store"})
                    return
                rows = log.window_provider_stats(from_ts)
                try:
                    providers_cfg = cloud_mod.read_cloud(root)["providers"]
                except Exception:  # noqa: BLE001 — cloud 域损坏按无配置
                    providers_cfg = {}
                for row in rows:
                    bw = (providers_cfg.get(row["provider"]) or {}).get(
                        "budget_warning")
                    if (isinstance(bw, (int, float))
                            and not isinstance(bw, bool) and bw > 0):
                        observed = row["tokens_in"] + row["tokens_out"]
                        if observed > bw:
                            row["budget_warning"] = {"threshold": int(bw),
                                                     "observed": observed}
                self._json(200, {"window": window, "from_ts": from_ts,
                                 "providers": rows},
                           headers={"Cache-Control": "no-store"})
            elif path == "/metrics":
                # 抓取快路径（终审 Important）：SQL 直聚不物化全史行、不算不导出的分位数，
                # 避免在写锁内长读阻塞记账；anomalies_total 用生命周期累计（counter 语义）
                stats = log.window_stats(None)
                engines_cfg = config.read_engines(root)["engines"]
                owned = sum(1 for e in mgr.view(engines_cfg)["engines"].values()
                            if e.get("ownership") == "owned")
                # S3c-3（安全评审五批 #1，共享观测授权策略）：scrape 受限面
                # 剔除模型标签序列（by_model 计数/错误族），核心无标签序列
                # 保留（totals/时长/token/anomalies/build_info）——scrape 面
                # 无 console 消费者，纯收敛。
                text = obs.render_prometheus(stats, anomalies.count(), anomalies.totals_by(),
                                             owned, __version__,
                                             include_model_series=self._telemetry_detail_allowed())
                body = text.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                # S3e-1（安全评审六批 #1）：抓取面两态 no-store——认证形态
                # （Bearer/x-api-key 经 _telemetry_detail_allowed 判定）与
                # restricted 同加，差异化响应不可被缓存旁路。
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/v1/models":
                self._handle_v1_models()
            elif m_pool_entry is not None and m_pool_entry.group(2) == "models":
                # S4 入口 2（#92 §2.1.3）：GET /pool/<name>/v1/models——池过滤
                # 模型视图（四源合并投影；<name> 归一 fabric-<name>）
                self._handle_pool_models(m_pool_entry.group(1))
            else:
                self._json(404, {"error": "not_found", "path": path})

        def do_PUT(self):
            if not self._guard_local():
                return
            path = urlsplit(self.path).path
            body = self._read_body()
            if path == "/admin/profiles":
                self._handle_put_profiles(body)
            elif path == "/admin/bindings":
                self._handle_put_bindings(body)
            elif path == "/admin/keys":
                self._handle_put_keys(body)
            elif path == "/admin/config":
                self._handle_put_config(body)
            elif path == "/admin/pools":
                # 块4 T2：池域 CAS 全量替换（唯一池写者 = 管理API，R2）
                self._handle_put_pools(body)
            elif path == "/admin/engines":
                self._handle_put_engines(body)
            else:
                self._json(404, {"error": "not_found", "path": path})

        def do_POST(self):
            if not self._guard_local():
                return
            path = urlsplit(self.path).path
            m_pool_entry = _POOL_ENTRY_RE.match(path)
            if path in INFERENCE_PATHS:
                self._handle_inference(path)
            elif m_pool_entry is not None and m_pool_entry.group(2) != "models":
                # S4 入口 2（#92 §2.1.3）：POST /pool/<name>/v1/{chat/
                # completions,messages}——池由路径锁定（字面归一 fabric-<name>），
                # 请求体写死 model 名不参与路由；Origin/Host 守卫同面（上方
                # _guard_local 已过），key 门禁在 _handle_inference 内与 /v1
                # 面同锁同代。S4 安全评审：记账 route 列 = 固定路由模板（不带
                # 实际池名——未鉴权/畸形请求不落客户端可控路径）；已验证池标识
                # 仅在池查找成功后随 pool_summary.pool 附账。
                self._handle_inference(
                    CHAT_COMPLETIONS
                    if m_pool_entry.group(2) == "chat/completions"
                    else ANTHROPIC_MESSAGES,
                    route=f"/pool/{{name}}/v1/{m_pool_entry.group(2)}",
                    forced_pool=f"fabric-{m_pool_entry.group(1)}")
            elif path == "/admin/engines/switch":
                self._handle_engines_switch(self._read_body())
            elif path == "/admin/ops/reconcile":
                self._eng_call(lambda: self._reconcile_with_packs())
            elif path == "/admin/ops/reset":
                self._eng_call(lambda: mgr.reset(config.read_engines(root)["engines"]))
            elif path == "/admin/security/enable":
                self._handle_security_enable(self._read_body())
            elif path == "/admin/security/keys":
                self._handle_security_create_key(self._read_body())
            elif path == "/admin/security/keys/revoke":
                self._handle_security_revoke(self._read_body())
            elif path == "/admin/packs/policy":
                self._handle_packs_policy(self._read_body())
            elif path == "/admin/pools/validate":
                # 块4 T2：只验不写（与 PUT 同一校验器、同一错误形状）
                self._handle_validate_pools(self._read_body())
            elif path == "/admin/pools/dry-run":
                # 块4 T3：真实选择函数的零副差别名（R2）
                self._handle_pools_dry_run(self._read_body())
            elif path == "/admin/pools/servable-models":
                # 0.1.29 F05：管理面池可服务清单投影（与数据面发现同视图）
                self._handle_pools_servable_models(self._read_body())
            elif path == "/admin/pools/real-test":
                # 0.1.30 MP08（D10，#133 契约已批）：管理面实发测试——显式触发、
                # 1-token 强制、走池路径全链（选择/回退/桥/记账真实发生）
                self._handle_pools_real_test(self._read_body())
            elif path == "/admin/packs/install":
                self._handle_packs_install(self._read_body())
            elif path == "/admin/packs/uninstall":
                self._handle_packs_uninstall(self._read_body())
            elif path.startswith("/admin/engines/"):
                self._handle_engine_action(path)
            elif path == "/admin/cloud/providers":
                self._handle_cloud_add(self._read_body())
            elif path == "/admin/oauth/login":
                # 块10 O4 S2：发起 OAuth Device 授权流（掩码设备码面返回）
                self._handle_oauth_login(self._read_body())
            elif path == "/admin/quota/refresh":
                # 块10 O4 S4：强制刷余量视图（绕过 60s TTL）
                self._json(200, _quota_store.view(force=True),
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/cloud/reload":
                # 终审 I-E9：CloudReloadResponse = {status, providers: n, cloud_models: n}
                _view = self._cloud_view()
                self._json(200, {"status": "reloaded",
                                 "providers": len(_view["providers"]),
                                 "cloud_models": len(_view["models"])})
            elif path == "/admin/cloud/discover":
                self._handle_cloud_discover(self._read_body())
            elif path == "/admin/cloud/test":
                self._handle_cloud_test(self._read_body())
            elif path == "/admin/cloud/provider-test":
                self._handle_cloud_provider_test(self._read_body())
            elif path == "/admin/cloud/provider-models":
                self._handle_cloud_provider_models(self._read_body())
            elif path == "/admin/cloud/provider-update":
                self._handle_cloud_provider_update(self._read_body())
            elif path == "/admin/cloud/provider-alias":
                self._handle_cloud_provider_alias(self._read_body())
            elif path == "/admin/import/preview":
                self._handle_import_preview(self._read_body())
            elif path == "/admin/import/apply":
                self._handle_import_apply(self._read_body())
            else:
                self._json(404, {"error": "not_found", "path": path})

        def do_DELETE(self):
            if not self._guard_local():
                return
            path = urlsplit(self.path).path
            if path == "/admin/cloud/providers":
                self._handle_cloud_delete(self._read_body())
            elif path.startswith("/admin/oauth/"):
                # 块10 O4 S2：注销删档 + 撤销尽力而为
                self._handle_oauth_delete(path[len("/admin/oauth/"):])
            else:
                self._json(404, {"error": "not_found", "path": path})

        def _guard_local(self) -> bool:
            """终审 C4：非安全方法逐请求校验 Origin（若带）与 Host 须回环。
            0.1.x admin 无鉴权（回环 + 本机控制台裁定），浏览器跨源 CSRF 是
            主要残面：恶意页面可用用户浏览器对 127.0.0.1 发 POST。curl/SDK
            （无 Origin、Host=回环）不受影响；控制台同源（回环 Origin）放行。"""
            host_name = _host_header_name(self.headers.get("Host") or "")
            if host_name and not _is_loopback_name(host_name):
                self._json(403, {"error": "untrusted_origin",
                                 "detail": "Host 非回环（拒绝跨源管理写）"})
                return False
            origin = self.headers.get("Origin")
            if origin:
                o = urlsplit(origin).hostname or ""
                if not _is_loopback_name(o):
                    self._json(403, {"error": "untrusted_origin",
                                     "detail": "Origin 非回环（拒绝跨源写）"})
                    return False
            return True

        # ---------- 管理：CAS 写入 ----------
        def _handle_put_profiles(self, body: bytes) -> None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            expected = payload.get("expected_revision")
            if not isinstance(expected, int) or isinstance(expected, bool):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["expected_revision must be an integer"]})
                return
            # Task 6 前置（评审裁决）：write-only key 通道（A2 同则，与
            # /admin/keys 一致）——旧形输入契约携带明文 key，落盘只存 ref，
            # 明文进 secrets/upstreams/<pid>；CAS 先行、落盘在后，409 零副作用。
            # （通道抽取为模块级 _extract_profile_key_channel：与块1 T2 组合
            # 提交 /admin/config 共用同一契约。）
            specs = payload.get("profiles")
            keys_in: dict[str, str] = {}
            issues: list[str] = []
            if isinstance(specs, dict):
                stripped, keys_in, issues = _extract_profile_key_channel(specs)
                payload["profiles"] = stripped
            if issues:
                self._json(400, {"error": "invalid_config", "issues": issues})
                return
            # H1（0.1.31 C3）：模板形态 CAS 前整批拒（写入中途拒会留已提交无键态）
            tpl = config.scan_template_secrets(keys_in)
            if tpl:
                self._json(400, {"error": "invalid_config",
                                 "issues": [f"secrets 值含 ${{ 模板形态"
                                            f"（IF 代模板串，AF 不解析）：{tpl}"]})
                return
            issues = _validate_profiles(payload.get("profiles"))
            if not issues:
                # 大小写歧义 id fail-closed（安全评审）：不区分大小写文件系统上
                # 会共写同一 secrets 槽位，静默交叉覆写凭据。
                amb = config.case_collisions(payload.get("profiles") or {})
                if amb:
                    issues = [f"id 大小写歧义（secrets 槽位互撞风险）：{amb}"]
            # D4 裁决（#92；ledger S5）：跨域（engine×profile）与跨 profile 同名
            # 物理模型硬写禁已删除——同名消解走 <source>/<model> 寻址与裸名确定性
            # 解析；fabric- 前缀写禁与单源内唯一保留。
            if not issues:
                # 块4 评审 I3：fabric- 池名空间写禁。
                issues = _fabric_namespace_conflicts(payload.get("profiles"), "profile")
            if issues:
                self._json(400, {"error": "invalid_config", "issues": issues})
                return
            try:
                # 终审 C2：进程内互斥——CAS + 槽位写 + 孤儿清理对其他管理写原子。
                with _ADMIN_WRITE_LOCK:
                    # 跨域一致（安全评审 F1，与 /admin/config 同则）：全量替换
                    # 语义下 candidate 缺失的 id = 删除——仍被现有 bindings 引用
                    # 的 profile 不得删（悬挂 binding）。先摘 binding，或改用
                    # /admin/config 同代提交。
                    unknown = sorted(set(config.read_bindings(root)["bindings"])
                                     - set(payload["profiles"] or {}))
                    if unknown:
                        self._json(400, {"error": "invalid_config",
                                         "issues": [f"profiles 删除后仍被现有 bindings 引用：{unknown}"
                                                    f"（先摘 binding，或改用 /admin/config 同代提交）"]})
                        return
                    revision = config.write_profiles(root, payload["profiles"], expected)
                    # A2 时序：CAS 成功后写槽位；中断 → 新值缺失/旧值仍在
                    #（fail-closed：转发凭据解析 read_secret or "" → 上游 401 显性失败，
                    # 与 /admin/keys 同一已裁决窗口；重试即收敛）。
                    for pid, k in keys_in.items():
                        config.write_secret(root, f"upstreams/{pid}", k)
                    udir = root / "secrets" / "upstreams"
                    if udir.is_dir():
                        # 安全评审 #7-2：孤儿判定按「已提交 credential_ref 引用集」，
                        # 不按 profile id——他指共享槽位不被任何 id 命名，误删即静默丢凭据。
                        keep = {
                            str(spec.get("credential_ref")).split("/")[-1]
                            for spec in (payload.get("profiles") or {}).values()
                            if isinstance(spec, dict) and isinstance(spec.get("credential_ref"), str)
                        }
                        for p in udir.iterdir():
                            if p.is_file() and p.name not in keep:
                                p.unlink()
            except config.RevisionConflict as exc:
                self._json(409, {"error": "revision_conflict",
                                 "current_revision": exc.current_revision})
                return
            self._json(200, {"revision": revision})

        def _handle_put_bindings(self, body: bytes) -> None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            expected = payload.get("expected_revision")
            if not isinstance(expected, int) or isinstance(expected, bool):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["expected_revision must be an integer"]})
                return
            issues = _validate_bindings(payload.get("bindings"))
            if issues:
                self._json(400, {"error": "invalid_config", "issues": issues})
                return
            try:
                revision = config.write_bindings(root, payload["bindings"], expected)
            except config.RevisionConflict as exc:
                self._json(409, {"error": "revision_conflict",
                                 "current_revision": exc.current_revision})
                return
            self._json(200, {"revision": revision})

        def _handle_put_keys(self, body: bytes) -> None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            expected = payload.get("expected_revision")
            if not isinstance(expected, int) or isinstance(expected, bool):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["expected_revision must be an integer"]})
                return
            issues = _validate_keys(payload.get("keys"))
            if issues:
                self._json(400, {"error": "invalid_config", "issues": issues})
                return
            keys_in = payload["keys"]
            # A2：id 重复/大小写歧义 → secrets/keys 槽位互撞风险，fail-closed
            #（与 profiles/导入写路径同则，安全评审 #8；终审 C1：精确重复
            # 同样共写一槽——disabled 值借 enabled 元数据复活）
            amb = config.case_collisions([e.get("id") for e in keys_in])
            if amb:
                self._json(400, {"error": "invalid_config",
                                 "issues": [f"id 重复或大小写歧义（secrets 槽位互撞风险）：{amb}"]})
                return
            # H1（0.1.31 C3）：模板形态 CAS 前整批拒（同 profiles 面）
            tpl = config.scan_template_secrets(
                {e.get("id", "?"): e.get("key") for e in keys_in
                 if isinstance(e, dict)})
            if tpl:
                self._json(400, {"error": "invalid_config",
                                 "issues": [f"secrets 值含 ${{ 模板形态"
                                            f"（IF 代模板串，AF 不解析）：{tpl}"]})
                return
            # A2：管理面写路径 =「存引用 + 写 secrets」——输入契约不变
            #（条目仍带明文 key），落盘条目只存 ref + 识别摘要。
            # 安全评审 #1：keys.json CAS 先行提交，secrets 落盘在后——
            # 409 路径零副作用（被拒请求不得轮换活跃凭据）；CAS 成功后
            # 写槽位中断 → 新值缺失/旧值仍在（fail-closed，重试即收敛）。
            entries = []
            for e in keys_in:
                stored = {k: v for k, v in e.items()
                          if k not in ("key", "ref", "key_digest")}
                ref = f"keys/{e['id']}"
                stored["ref"] = ref
                stored["key_digest"] = config.key_digest(e["key"])
                entries.append(stored)
            try:
                # 终审 C2：进程内互斥——CAS + 槽位写 + 孤儿清理对其他管理写原子
                #（与 _handle_put_profiles 同则）。
                with _ADMIN_WRITE_LOCK:
                    revision = config.write_keys(root, entries, expected)
                    for e, stored in zip(keys_in, entries):
                        config.write_secret(root, stored["ref"], e["key"])
                    # 全量替换：清掉不再在册的 secrets 槽位（防孤儿明文累积）
                    keep = {e["ref"] for e in entries}
                    kdir = root / "secrets" / "keys"
                    if kdir.is_dir():
                        for p in kdir.iterdir():
                            if p.is_file() and f"keys/{p.name}" not in keep:
                                p.unlink()
            except config.RevisionConflict as exc:
                self._json(409, {"error": "revision_conflict",
                                 "current_revision": exc.current_revision})
                return
            self._json(200, {"revision": revision})

        # ---------- 块1 T2：多域同代提交 ----------
        def _handle_put_config(self, body: bytes) -> None:
            """组合提交：一次用户操作涉及的多域改动 = 一个受校验的提交。

            payload = {"expected": {域: revision}, "profiles"?, "bindings"?, "keys"?}
            出现的域按全量替换（与各单域 PUT 同形同校验），expected 只须给出提交
            域的 revision（保留各域 CAS；未提交域不受无关变更牵连）。
            校验失败 → 400 零写入；任一提交域 CAS 冲突 → 409 零写入或已写域
            回滚（回执带三域当前 revision）；成功回执含三域 revision 与有效代令牌。
            跨域 binding→profile 校验在锁内 CAS 预检后终审（安全评审 F1）：提交后
            的 bindings 全集（提交了 bindings 用 candidate，未提交则 current 原样
            保留）引用的 profile 必须存在于提交后的 profiles 全集——candidate 无
            即删除，不得留悬挂 binding。
            写序 profiles→bindings→keys 三域 JSON 先行（凭据发布域最后落笔：
            前两域冲突零写入，keys 冲突回滚已写域不留半代——安全评审 F2），
            明文与孤儿清理后置（破坏性动作只在三域 JSON 全部落定后执行；明文在
            后与单域 PUT 同一已裁决中断窗口：fail-closed、重试收敛）。"""
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            expected = payload.get("expected")
            if not isinstance(expected, dict):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["expected 必须是 {域: revision} 对象"]})
                return
            # 提交域集合：payload 中非 null 的域；expected 只须覆盖提交域
            domains = [d for d in ("profiles", "bindings", "keys")
                       if payload.get(d) is not None]
            if not domains:
                self._json(400, {"error": "invalid_config",
                                 "issues": ["提交为空：至少携带一个域"]})
                return
            bad_exp = [d for d in domains
                       if not isinstance(expected.get(d), int)
                       or isinstance(expected.get(d), bool)]
            if bad_exp:
                self._json(400, {"error": "invalid_config",
                                 "issues": [f"expected.{d} 必须是整数" for d in bad_exp]})
                return
            # ---- 校验阶段（零写入）：域内形状 + write-only 通道 + 派生 + 跨域 ----
            issues: list[str] = []
            profiles_in = payload.get("profiles")
            bindings_in = payload.get("bindings")
            keys_in = payload.get("keys")
            stripped_profiles: dict | None = None
            prof_keys_in: dict[str, str] = {}
            if profiles_in is not None:
                if not isinstance(profiles_in, dict):
                    issues.append("profiles must be an object")
                else:
                    stripped_profiles, prof_keys_in, chan = \
                        _extract_profile_key_channel(profiles_in)
                    issues += chan
            if bindings_in is not None and not isinstance(bindings_in, dict):
                issues.append("bindings must be an object")
            if keys_in is not None and not isinstance(keys_in, list):
                issues.append("keys must be a list")
            if not issues:
                if stripped_profiles is not None:
                    issues += _validate_profiles(stripped_profiles)
                if isinstance(bindings_in, dict):
                    issues += _validate_bindings(bindings_in)
                if isinstance(keys_in, list):
                    issues += _validate_keys(keys_in)
            if not issues and stripped_profiles is not None:
                # 大小写歧义 id fail-closed（安全评审，与单域 PUT 同则）
                amb = config.case_collisions(stripped_profiles or {})
                if amb:
                    issues.append(f"id 大小写歧义（secrets 槽位互撞风险）：{amb}")
            if not issues and isinstance(keys_in, list):
                amb = config.case_collisions([e.get("id") for e in keys_in])
                if amb:
                    issues.append(f"id 重复或大小写歧义（secrets 槽位互撞风险）：{amb}")
            if not issues:
                # H1（0.1.31 C3）：模板形态整批预检（CAS 前拒，同两单域 PUT 面）
                kv: dict[str, str] = dict(prof_keys_in)
                if isinstance(keys_in, list):
                    for e in keys_in:
                        if isinstance(e, dict) and isinstance(e.get("key"), str):
                            kv[f"keys/{e.get('id', '?')}"] = e["key"]
                tpl = config.scan_template_secrets(kv)
                if tpl:
                    issues.append(f"secrets 值含 ${{ 模板形态"
                                  f"（IF 代模板串，AF 不解析）：{tpl}")
            if not issues and stripped_profiles is not None:
                # D4 裁决（#92；ledger S5，与单域 PUT 同则）：跨域（engine×profile）
                # 与跨 profile 同名硬写禁已删除——寻址与裸名确定性解析消解；
                # 评审 I3 fabric- 池名空间写禁保留。
                issues += _fabric_namespace_conflicts(stripped_profiles, "profile")
            if issues:
                self._json(400, {"error": "invalid_config", "issues": issues})
                return
            # ---- CAS + 写入（进程内互斥；400 零副作用；CAS 冲突 → 预检 stale
            # 零写入 409，写入窗被外部抢先 → 已写域回滚后 409，见内层 F2 处置）----
            with _ADMIN_WRITE_LOCK:
                    # 全部提交域 CAS 先行：任一 stale → 整笔拒绝、零写入
                    for d in domains:
                        if _domain_revision(d) != expected[d]:
                            current = {dd: _domain_revision(dd)
                                       for dd in ("profiles", "bindings", "keys")}
                            self._json(409, {"error": "revision_conflict",
                                             "current": current})
                            return
                    # T8 写门禁：未提交域存在「内容变、revision 未变」的坏候选
                    # （external_unversioned）→ 有效代不可信，整笔拒绝并指名修复
                    # 路径（同代提交该域以重建基线）。提交域全量替换天然重建基线，
                    # 不受门禁约束；带版本的外部改动（external_versioned）合法可
                    # 识别，不由本门禁拦截（CAS 按域 revision 照常保护）。
                    tainted = [d for d in ("profiles", "bindings", "keys")
                               if d not in domains
                               and config.read_integrity(root)[d]
                               == "external_unversioned"]
                    if tainted:
                        self._json(400, {"error": "invalid_config", "issues": [
                            f"域 {tainted} 存在未带版本的外部修改（内容变、"
                            f"revision 未变），有效代不可信：先同代提交该域重建"
                            f"基线，再提交其余域"]})
                        return
                    if stripped_profiles is not None or isinstance(bindings_in, dict):
                        # 跨域一致性（T2-c 终审 + 安全评审 F1，锁内判定）：提交后
                        # bindings 全集引用的 profile 必须存在于提交后的 profiles
                        # 全集——提交了 bindings 用 candidate，未提交则 current
                        # bindings 原样保留也须核对（profiles-only 删除同样不得
                        # 留悬挂 binding）；提交 profiles 即以 candidate 为准
                        # （全量替换：candidate 无 = 删除）。锁内读取 + 三域
                        # 组合提交写方持锁；其余管理写方（单域 bindings PUT、
                        # security/engines/packs/importer）不持锁、靠域文件 CAS
                        # 串行——楔入提交窗只会令后续域 CAS 失败走下方 F2 回滚
                        # （外部直改盘上文件见 T8 外部变更识别）。
                        if stripped_profiles is not None:
                            known = set(stripped_profiles or {})
                        else:
                            known = set(config.read_profiles(root)["profiles"])
                        checked = (bindings_in if isinstance(bindings_in, dict)
                                   else config.read_bindings(root)["bindings"])
                        unknown = sorted(set(checked) - known)
                        if unknown:
                            if isinstance(bindings_in, dict):
                                msg = (f"bindings 引用未声明 profile：{unknown}"
                                       f"（同代提交须完整）")
                            else:
                                msg = (f"profiles 删除后仍被现有 bindings 引用：{unknown}"
                                       f"（同代提交须一并更新 bindings）")
                            self._json(400, {"error": "invalid_config",
                                             "issues": [msg]})
                            return
                    # ---- JSON 域提交（CAS 序 profiles→bindings→keys：凭据发布
                    # 域最后落笔——前两域被外部直改抢先冲突时零写入；keys 冲突时
                    # 回滚已写域，不留半代。安全评审 F2）----
                    written: list[tuple[str, object]] = []  # (域, 写前内容) 回滚材料
                    conflict = False
                    entries: list | None = None
                    try:
                        if stripped_profiles is not None:
                            old = config.read_profiles(root)["profiles"]
                            config.write_profiles(root, stripped_profiles,
                                                  expected["profiles"])
                            written.append(("profiles", old))
                        if isinstance(bindings_in, dict):
                            old = config.read_bindings(root)["bindings"]
                            config.write_bindings(root, bindings_in,
                                                  expected["bindings"])
                            written.append(("bindings", old))
                        if keys_in is not None:
                            entries = []
                            for e in keys_in:
                                stored = {k: v for k, v in e.items()
                                          if k not in ("key", "ref", "key_digest")}
                                stored["ref"] = f"keys/{e['id']}"
                                stored["key_digest"] = config.key_digest(e["key"])
                                entries.append(stored)
                            old = config.read_keys(root)["keys"]
                            config.write_keys(root, entries, expected["keys"])
                            written.append(("keys", old))
                    except config.RevisionConflict:
                        conflict = True
                    if conflict:
                        # CAS 预检与写入间被外部手改抢先（进程锁不覆盖外部写）：
                        # 已写域回滚到写前内容（仍持锁，以磁盘现 revision 为 CAS
                        # 基）；回滚再被抢先 → 503 显性半代回执，指向版本令牌核对。
                        rollback_failed: list[str] = []
                        for d, old in written:
                            writer = {"profiles": config.write_profiles,
                                      "bindings": config.write_bindings,
                                      "keys": config.write_keys}[d]
                            try:
                                writer(root, old, _domain_revision(d))
                            except config.RevisionConflict:
                                rollback_failed.append(d)
                        current = {dd: _domain_revision(dd)
                                   for dd in ("profiles", "bindings", "keys")}
                        if rollback_failed:
                            self._json(503, {
                                "error": "partial_commit_rollback_failed",
                                "failed_rollback": rollback_failed,
                                "current": current,
                                "message": "外部直改与提交竞争致半代且回滚未竟，"
                                           "请以 GET /admin/config/version 核对后处置"})
                        else:
                            self._json(409, {"error": "revision_conflict",
                                             "current": current})
                        return
                    # ---- 明文落盘与孤儿清理（后置：破坏性动作只在三域 JSON 全部
                    # 落定后执行——后续写入被外部手改抢先作废整笔时，不留下已删
                    # 槽位；明文在后与单域 PUT 同一已裁决中断窗口：fail-closed、
                    # 重试收敛）----
                    if entries is not None:
                        for e, stored in zip(keys_in, entries):
                            config.write_secret(root, stored["ref"], e["key"])
                        keep = {e["ref"] for e in entries}
                        kdir = root / "secrets" / "keys"
                        if kdir.is_dir():
                            for p in kdir.iterdir():
                                if p.is_file() and f"keys/{p.name}" not in keep:
                                    p.unlink()
                    if stripped_profiles is not None:
                        for pid, k in prof_keys_in.items():
                            config.write_secret(root, f"upstreams/{pid}", k)
                        udir = root / "secrets" / "upstreams"
                        if udir.is_dir():
                            # 孤儿判定按「已提交 credential_ref 引用集」（安全评审 #7-2）
                            keep = {
                                str(spec.get("credential_ref")).split("/")[-1]
                                for spec in stripped_profiles.values()
                                if isinstance(spec, dict)
                                and isinstance(spec.get("credential_ref"), str)
                            }
                            for p in udir.iterdir():
                                if p.is_file() and p.name not in keep:
                                    p.unlink()
                    # 回执快照与写入同锁（S-3，Mac 评审）：主锁释放后再取锁会让
                    # 并发管理写楔入两锁之间——回执显示「本提交+他人」叠加代，
                    # 极端边（楔入者致域损坏）甚至对已成功的提交回 500。
                    meta = _generation_meta_locked()
            self._json(200, {"revisions": meta["revisions"],
                             "instance": meta["instance"],
                             "config_version": meta["config_version"]})

        # ---------- P2 安全深化：/admin/security/*（console schema.ts 契约） ----------

        def _security_append_key(self, entry: dict, value: str) -> None:
            # A2：值外移 secrets/keys/<id>（0600），条目只存 ref + 识别摘要；
            # keys.json CAS 读-追加-写（进程锁内三着重试；单写者回环，冲突即退避）
            ref = f"keys/{entry['id']}"
            config.write_secret(root, ref, value)
            stored = {k: v for k, v in entry.items()
                      if k not in ("key", "ref", "key_digest")}
            stored["ref"] = ref
            stored["key_digest"] = config.key_digest(value)
            for _ in range(3):
                view = config.read_keys(root)
                try:
                    config.write_keys(root, list(view["keys"]) + [stored], view["revision"])
                    return
                except config.RevisionConflict:
                    continue
            raise RuntimeError("keys CAS contention")

        def _security_write_policy(self, policy: str) -> None:
            for _ in range(3):
                view = config.read_security(root)
                try:
                    config.write_security(root, {"policy": policy}, view["revision"])
                    return
                except config.RevisionConflict:
                    continue
            raise RuntimeError("security CAS contention")

        def _handle_security_status(self) -> None:
            policy = config.read_security(root)["security"].get("policy")
            keys = config.read_keys(root).get("keys", [])
            self._json(200, {
                "active": policy is not None,
                "policy": policy,
                # 终审 I-D：null≡all（fail-closed）——enforced 语义对齐数据面实际
                # 行为（sec_policy != "off" 即强制），只有显式 off 才是免密。
                "enforced": policy != "off",
                "key_count": len(keys),
                "effective_keys": sum(1 for e in keys if _key_effective(e)),
                "password_set": False,  # D6：口令/会话套件裁掉（回环威胁模型）
                "keys": [{"id": e.get("id"), "name": e.get("name"),
                          "created_at": e.get("created_at")} for e in keys],
            })

        def _handle_security_enable(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            enforce = payload.get("enforce")
            if not isinstance(enforce, bool):
                self._json(400, {"error": "invalid request"})
                return
            key_name = payload.get("key_name")
            if key_name is not None and not _valid_key_name(key_name):
                self._json(400, {"error": "invalid key name"})
                return
            issued = None
            if enforce:
                if not config.read_keys(root).get("keys"):
                    issued = "sk-af-" + secrets.token_urlsafe(32)
                    self._security_append_key({"id": secrets.token_hex(16),
                                               "name": key_name or "default",
                                               "created_at": config.now_iso()},
                                              issued)
                self._security_write_policy("all")
            else:
                self._security_write_policy("off")
            headers = {"Cache-Control": "no-store"} if issued else None
            self._json(200, {"status": "ok", "policy": "all" if enforce else "off",
                             "enforced": enforce, "key": issued}, headers=headers)

        def _handle_security_create_key(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            name = payload.get("name") or "default"
            if not _valid_key_name(name):
                self._json(400, {"error": "invalid key name"})
                return
            if any(e.get("name") == name for e in config.read_keys(root).get("keys", [])):
                self._json(400, {"error": "key name already exists"})
                return
            key = "sk-af-" + secrets.token_urlsafe(32)
            self._security_append_key({"id": secrets.token_hex(16), "name": name,
                                       "created_at": config.now_iso()}, key)
            self._json(200, {"status": "ok", "key": key, "name": name},
                       headers={"Cache-Control": "no-store"})

        def _handle_security_revoke(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            kid = payload.get("id")
            if not isinstance(kid, str) or not kid:
                self._json(400, {"error": "invalid request"})
                return
            for _ in range(3):
                view = config.read_keys(root)
                keys = view["keys"]
                if not any(e.get("id") == kid for e in keys):
                    self._json(404, {"error": f"key {kid} 不存在"})
                    return
                try:
                    config.write_keys(root, [e for e in keys if e.get("id") != kid],
                                      view["revision"])
                    # 安全评审 #4：吊销即清明文槽位（ref 与 id 一一对应，余下
                    # 条目不再引用）；kid 先过安全段校验再拼路径（不可穿越）。
                    if config.secret_ref_valid(f"keys/{kid}"):
                        try:
                            (root / "secrets" / "keys" / kid).unlink(missing_ok=True)
                        except OSError:
                            pass  # 残留不构成鉴权面（无条目引用）；全量替换兜底
                    self._json(200, {"status": "ok"})
                    return
                except config.RevisionConflict:
                    continue
            raise RuntimeError("keys CAS contention")

        # ---------- 0.1.6 显式导入首批：IF 配置根 → AF（0.1.8 起按 domain 分发） ----------
        def _import_source_of(self, payload) -> str | None:
            source = payload.get("source_path")
            if not isinstance(source, str) or not source:
                self._json(400, {"error": "invalid_import_source",
                                 "detail": "source_path 必须是非空字符串"})
                return None
            return source

        def _import_domain_of(self, payload) -> str | None:
            """可选 domain 字段：缺省 config（0.1.6 契约不变）；未知值 → None（400）。"""
            domain = payload.get("domain", "config")
            if domain not in importer_mod.IMPORT_DOMAINS:
                self._json(400, {"error": "invalid_import_domain",
                                 "detail": f"domain 须为 {'/'.join(importer_mod.IMPORT_DOMAINS)}"})
                return None
            return domain

        def _handle_import_preview(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            source = self._import_source_of(payload)
            if source is None:
                return
            domain = self._import_domain_of(payload)
            if domain is None:
                return
            try:
                if domain == "observability":
                    out = importer_mod.preview_observability(root, Path(source))
                elif domain == "packs":
                    out = importer_mod.preview_packs(root, Path(source))
                else:
                    out = importer_mod.preview(root, source)
            except importer_mod.ImportSourceError as exc:
                self._json(400, {"error": "invalid_import_source",
                                 "detail": str(exc)})
                return
            # 预览派生自含密钥的源文件：响应已剥值，仍按敏感面禁缓存
            self._json(200, out, headers={"Cache-Control": "no-store"})

        def _handle_import_apply(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            source = self._import_source_of(payload)
            if source is None:
                return
            domain = self._import_domain_of(payload)
            if domain is None:
                return
            confirmed = payload.get("confirmed", False)
            overwrite = payload.get("overwrite", False)
            expected_fp = payload.get("expected_fingerprint")
            # B 导入分类：source_host 操作者声明来源机器（快照无主机名），
            # 仅作引擎条目 note 标注——限定安全字符，防控制字符注入台账。
            source_host = payload.get("source_host")
            if not isinstance(confirmed, bool) or not isinstance(overwrite, bool) \
                    or not (expected_fp is None or isinstance(expected_fp, str)) \
                    or not (source_host is None
                            or (isinstance(source_host, str) and source_host
                                and len(source_host) <= 100
                                and all(ord(c) >= 32 for c in source_host))):
                self._json(400, {"error": "invalid request"})
                return
            try:
                if domain == "observability":
                    # metadata-only：无 overwrite/冲突语义（传入值忽略）
                    out = importer_mod.apply_observability(
                        root, Path(source), confirmed=confirmed,
                        expected_fingerprint=expected_fp)
                elif domain == "packs":
                    out = importer_mod.apply_packs(
                        root, Path(source), confirmed=confirmed,
                        expected_fingerprint=expected_fp)
                else:
                    out = importer_mod.apply(root, source, confirmed=confirmed,
                                             overwrite=overwrite,
                                             expected_fingerprint=expected_fp,
                                             source_host=source_host)
            except importer_mod.ImportConfirmationRequired:
                self._json(400, {"error": "confirmation_required"})
                return
            except importer_mod.ImportSourceError as exc:
                self._json(400, {"error": "invalid_import_source",
                                 "detail": str(exc)})
                return
            except importer_mod.ImportConflict as exc:
                self._json(409, {"error": "import_conflict",
                                 "conflicts": exc.conflicts})
                return
            self._json(200, out, headers={"Cache-Control": "no-store"})

        # ---------- P3 能力包：/admin/packs/*（console schema.ts 契约） ----------

        def _handle_packs_status(self) -> None:
            state = packs_mod.read_state(root)["packs"]
            self._json(200, {"packs": [_packs_status_record(pid, rec, root)
                                       for pid, rec in state.items()]})

        def _handle_packs_policy(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            policy = {"max_model_parameters_b": payload.get("max_model_parameters_b",
                                                             packs_mod.POLICY_DEFAULT["max_model_parameters_b"]),
                      "system_reserved_memory_mb": payload.get("system_reserved_memory_mb",
                                                               packs_mod.POLICY_DEFAULT["system_reserved_memory_mb"])}
            try:
                packs_mod.write_policy(root, policy)
            except (TypeError, ValueError):
                self._json(400, {"error": "invalid_config",
                                 "issues": [f"策略值须在 [{packs_mod.POLICY_MIN}, {packs_mod.POLICY_MAX}] 内"]})
                return
            self._json(200, packs_mod.read_policy(root))

        def _handle_packs_install(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            pid = payload.get("pack_id")
            if not isinstance(pid, str) or not pid:
                self._json(400, {"error": "invalid request"})
                return
            if payload.get("gpu_devices"):
                self._json(400, {"error": "invalid request",
                                 "message": "本版本不支持设备域（gpu_devices）"})
                return
            entry = next((p for p in packs_mod.load_catalog() if p["pack_id"] == pid), None)
            if entry is None:
                self._json(404, {"error": "unknown_pack_id", "pack_id": pid})
                return
            if packs_mod.active_record(root, pid) is not None:
                self._json(409, {"error": "already_installed_or_installing", "pack_id": pid})
                return
            # 终审 C2：包桥只许占用自己写入的引擎声明——engines.json 已有同名
            # 声明（用户手工引擎/另一包）时拒绝，绝不静默覆盖
            if pid in config.read_engines(root)["engines"]:
                self._json(409, {"error": "engine_id_occupied", "pack_id": pid,
                                 "message": "engines.json 已有同名引擎声明，"
                                            "包不得占用（请改名或先移除该声明）"})
                return
            # 块9 O3 S5（F-4 条目层 + R-O3-2）：override 形态校验 → 条目层平台
            # 门禁 → 占位条目 override 通道——先于资源 admit（条目资格优先）
            override = payload.get("image_override")
            if override is not None and \
                    (not isinstance(override, str) or not override):
                self._json(400, {"error": "invalid_request", "pack_id": pid,
                                 "message": "image_override 必须是非空字符串"})
                return
            # S7 并办 (b)：进程形态条目（runtime 非 docker）无镜像可覆盖——
            # 一律 400 不受理（原实现被静默接受，覆盖语义在进程形态上无意义）
            if override is not None and \
                    ((entry.get("manifest") or {}).get("runtime") or {}).get(
                        "engine") != "docker":
                self._json(400, {"error": "image_override_unsupported",
                                 "pack_id": pid,
                                 "message": "进程形态条目（runtime 非 docker）"
                                            "无镜像可覆盖——image_override "
                                            "不受理"})
                return
            host_key = _host_platform_key()
            entry_platforms = entry.get("platforms")
            if entry_platforms and host_key not in entry_platforms:
                self._json(409, {"error": "platform_unsupported", "pack_id": pid,
                                 "message": f"本机平台 {host_key} 不在条目声明平台 "
                                            f"{sorted(entry_platforms)} 内，拒绝安装"})
                return
            if entry.get("synthetic_placeholder") and not override:
                self._json(400, {"error": "catalog_placeholder_requires_override",
                                 "pack_id": pid,
                                 "message": "占位条目（synthetic_placeholder）须在安装"
                                            "请求提供 image_override（真镜像不落公开"
                                            " catalog，R-O3-2）"})
                return
            manifest = entry["manifest"]
            # A-B9/A-B10 准入：拒绝与降级均发诊断事件（fail-visible）；
            # platform/total_memory 传真实本机探测事实（D4-4：形参收下不用 →
            # 参与判定）；内存门 fail-closed（评审 R-T9-4）——峰值/物理内存
            # 缺事实 resource_unknown 拒绝；platforms 未声明降级放行 + 告警
            # （B5-14 处置，基线差异在案）
            verdict = packs_mod.admit(manifest, packs_mod.read_policy(root),
                                      _disk_free_mb(root),
                                      platform=packs_mod.detect_platform(),
                                      total_memory_mb=packs_mod.detect_total_memory_mb())
            for warning in verdict["warnings"]:
                self._emit("config", "warning", None, None,
                           f"能力包 {pid} 降级放行：{warning['message']}",
                           warning["reason"], detail=f"dimension={warning['dimension']}")
            if not verdict["allowed"]:
                d = verdict["decision"]
                if d["dimension"] == "platform":
                    # platform∉声明 → 409 platform_mismatch；本机事实不足且有
                    # 声明 → 409 platform_unverified（IF 判定语义同构）
                    code, err = 409, d["reason"]
                else:
                    code, err = 422, "admission_rejected"
                self._emit("config", "warning", None, code,
                           f"能力包 {pid} 拒绝安装：{d['message']}",
                           d["reason"], detail=f"dimension={d['dimension']}")
                self._json(code, {"error": err, "pack_id": pid,
                                  "message": d.get("message", "准入拒绝"),
                                  "decision": d})
                return
            # 块9 O3 S6（B5-17）：原地模型引用——宿主权重路径在场性 fail-closed
            #（缺失带 cause；权重不随包不复制，路径仅供只读挂载消费）
            model_path = (manifest.get("model") or {}).get("path")
            if isinstance(model_path, str) and model_path \
                    and not os.path.isdir(model_path):
                self._json(422, {"error": "model_path_missing", "pack_id": pid,
                                 "message": f"manifest 引用的宿主模型路径不存在: "
                                            f"{model_path}（原地引用不复制权重，"
                                            f"路径须先在场）"})
                return
            # 记账先于响应：所有权登记（installed_at 先空，worker 完成时补）
            state = packs_mod.read_state(root)["packs"]
            state[pid] = {"pack_version": manifest["pack_version"], "status": "installing",
                          "stage": "preflight", "installed_at": None}
            packs_mod.write_state(root, state)
            threading.Thread(target=_packs_install_worker,
                             args=(root, pid, manifest, override,
                                   bool(entry.get("synthetic_placeholder"))),
                             daemon=True).start()
            self._json(202, {"pack_id": pid, "status": "preflight"})

        def _handle_packs_uninstall(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            pid = payload.get("pack_id")
            if not isinstance(pid, str) or not pid:
                self._json(400, {"error": "invalid request"})
                return
            state = packs_mod.read_state(root)["packs"]
            rec = state.get(pid)
            if rec is None or rec.get("status") in ("removed", "failed"):
                self._json(404, {"error": "not_installed", "pack_id": pid})
                return
            # 终审 I-A：在途状态不与 worker 争写（装配窗/卸载窗显式拒绝）
            if rec.get("status") == "installing":
                self._json(409, {"error": "install_in_progress", "pack_id": pid,
                                 "message": "装配进行中，等待 installed/failed 终态后再卸载"})
                return
            if rec.get("status") == "removing":
                self._json(409, {"error": "uninstall_in_progress", "pack_id": pid})
                return
            if payload.get("confirmed") is not True:
                # E4 安全默认（比 IF「无候选即执行」保守，记账）：未显式确认一律 409
                # 块4 E4 兑现：真实披露将被池引用的引擎模型
                models = ((config.read_engines(root)["engines"].get(pid)
                           or {}).get("models")) or []
                self._json(409, {"affected_pools":
                                 _affected_pools_for_models(root, models)})
                return
            # 终审 C2 所有权核验：只删自己写入的 spec。engines 声明在安装后被
            # 外部改动（或包从未写入该声明）→ 拒卸并保留现场
            engines_view = config.read_engines(root)
            es = engines_view["engines"].get(pid)
            # 块4 E4：spec 移除前计算受影响池（终态响应披露）
            affected_pools = _affected_pools_for_models(
                root, ((es or {}).get("models")) or [])
            snap = rec.get("engine_spec")
            if es is not None and (snap is None or es != snap):
                self._json(409, {"error": "engine_modified_since_install", "pack_id": pid,
                                 "message": "引擎声明在安装后被外部修改，包卸载不会删除它"
                                            "（请先在引擎域处理该声明）"})
                return
            # 卸载序列（E7）：removing → 停引擎（尽力）→ CAS 移除 → removed
            state[pid]["stage"] = "removing"
            state[pid]["status"] = "removing"
            packs_mod.write_state(root, state)
            if es is not None:
                try:
                    mgr.stop(pid, es)  # 尽力停；不用 _eng_call（其会先发错误响应 → 与 200 双写）
                except Exception:  # noqa: BLE001 — 引擎已停/不存在均视为可移除
                    pass
            removed = False
            modified_midway = False
            for _ in range(3):
                view = config.read_engines(root)
                engines = dict(view["engines"])
                # E7 终审（T7）：所有权核验与 CAS 移除之间声明被并发改动
                # （PUT /admin/engines 只靠文件 CAS、不持管理写锁）→ 报冲突并
                # 保留新声明，不按 ID 无条件 pop 吞掉。核验时无声明（es None）
                # 而窗内被新增同样算改动；声明被删（cur None）则无可删，照常完成。
                cur = engines.get(pid)
                if cur is not None and cur != es:
                    modified_midway = True
                    break
                engines.pop(pid, None)
                try:
                    config.write_engines(root, engines, view["revision"])
                    removed = True
                    break
                except config.RevisionConflict:
                    continue
            if modified_midway:
                # 卸载未生效：回滚 installed 可重试；新声明保留（进程已尽力停止）
                state = packs_mod.read_state(root)["packs"]
                state[pid].update({"stage": "installed", "status": "installed"})
                packs_mod.write_state(root, state)
                self._json(409, {"error": "engine_modified_since_install", "pack_id": pid,
                                 "message": "卸载进行中引擎声明被并发修改，包卸载未生效"
                                            "（已回滚到 installed，新声明保留；"
                                            "请先在引擎域处理该声明再卸载）"})
                return
            if not removed:
                # 终审 I-A：CAS 耗尽 ≠ removed——回滚 installed，可重试
                state = packs_mod.read_state(root)["packs"]
                state[pid].update({"stage": "installed", "status": "installed"})
                packs_mod.write_state(root, state)
                self._json(503, {"error": "remove_failed", "pack_id": pid,
                                 "message": "engines.json 持续并发冲突，卸载未生效"
                                            "（已回滚到 installed，可重试）"})
                return
            state = packs_mod.read_state(root)["packs"]
            state[pid].update({"stage": "removed", "status": "removed"})
            packs_mod.write_state(root, state)
            self._json(200, {"pack_id": pid, "status": "removed",
                             "affected_pools": affected_pools})

        # ---------- 引擎配置域（③-2 Task 1） ----------
        def _handle_put_pools(self, body: bytes) -> None:
            """块4 T2：池域 CAS 全量替换——validate_pools 同一校验器（fail-closed
            400 issues）、stale 409 零写入、成功侧车自动记录（integrity）。"""
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            expected = payload.get("expected_revision")
            if not isinstance(expected, int) or isinstance(expected, bool):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["expected_revision must be an integer"]})
                return
            try:
                normalized = config.validate_pools(payload.get("pools"))
            except config.PoolsValidationError as exc:
                self._json(400, {"error": "invalid_config", "issues": exc.issues})
                return
            try:
                revision = config.write_pools(root, normalized, expected)
            except config.RevisionConflict as exc:
                self._json(409, {"error": "revision_conflict",
                                 "current_revision": exc.current_revision})
                return
            with _ADMIN_WRITE_LOCK:
                meta = _generation_meta_locked()
            self._json(200, {**meta, "revision": revision, "pools": normalized})

        def _handle_validate_pools(self, body: bytes) -> None:
            """块4 T2：只验不写（validate 永不动 revision）。"""
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            try:
                normalized = config.validate_pools(payload.get("pools"))
            except config.PoolsValidationError as exc:
                self._json(400, {"error": "invalid_config", "issues": exc.issues})
                return
            self._json(200, {"valid": True, "pools": normalized})

        def _engine_runtime_states(self, engines_cfg: dict | None = None) -> dict:
            """块4 T5 步骤4：mgr 运行态快照 → pools.build_runtime_view 输入
            （R3：local 就绪 = classify owned 且非 switching/sleeping/removing）。
            classify 探针失败保守按 stopped（不可观测 ≠ 就绪）；纯读无副作用。
            S5b #2：engines_cfg 显式传入时用调用方快照（同一事务代——模型归属
            核验与就绪门同记录），缺省自读（既有调用方）。"""
            if engines_cfg is None:
                engines_cfg = config.read_engines(root)["engines"]
            removing = {eid for eid, prec
                        in packs_mod.read_state(root)["packs"].items()
                        if isinstance(prec, dict) and prec.get("stage") == "removing"}
            states = {}
            for eid, es in engines_cfg.items():
                if not isinstance(es, dict):
                    continue
                try:
                    kind, _ = mgr.classify(eid, es)
                except Exception:
                    kind = "stopped"
                states[eid] = {
                    "ownership": kind,
                    "sleeping": mgr.store.get_sleeping() == eid,
                    "switching": mgr.switch_target == eid,
                    "removing": eid in removing,
                    # 块9 O3 S7：健康快照读（独立节拍采集缓存；S7b-2：绑当前
                    # 实例代与 spec 身份核验）——本函数是快照组装点，绝不在此
                    # 探活。None=无新鲜观测 → 池就绪门按 not-ready（S7b-1）
                    "health": mgr.cached_health(eid, es),
                }
            return states

        def _engine_ready(self, eid: str, es: dict) -> bool:
            """D4 裸名解析 tier1 门（owned ∧ healthy，A-ENG2 口径）：classify
            owned + 非睡眠/切换/卸载（池 R3 状态门同族）+ HTTP 健康探测
            healthy；探针异常保守按未就绪。S5b #6：整个 readiness 包裹单一
            monotonic 截止（_ROUTE_READY_BUDGET_S）——classify/状态检查/健康
            探测合计受同一总预算约束，探测预算 = 剩余窗；截止耗尽（含探针
            超线返回）一律未就绪，不采信迟到的 healthy。纯读无副作用。"""
            started = time.monotonic()
            try:
                kind, _ = mgr.classify(eid, es)
            except Exception:  # noqa: BLE001 — 探针失败保守按 stopped（同运行态快照）
                return False
            if kind != "owned":
                return False
            if mgr.store.get_sleeping() == eid or mgr.switch_target == eid:
                return False
            prec = packs_mod.read_state(root)["packs"].get(eid)
            if isinstance(prec, dict) and prec.get("stage") == "removing":
                return False
            remaining = _ROUTE_READY_BUDGET_S - (time.monotonic() - started)
            if remaining <= 0:
                return False   # 单一截止：分类/状态检查已耗尽总预算
            try:
                healthy = mgr.probe_health(es, budget=remaining) == "healthy"
            except Exception:  # noqa: BLE001 — 健康不可观测 ≠ 就绪
                return False
            if time.monotonic() - started > _ROUTE_READY_BUDGET_S:
                return False   # 单一截止：探针超线（TCP+HTTP 合计越窗）不采信
            return healthy

        def _resolve_direct_target(self, model, engines_cfg, upstreams,
                                   cproviders):
            """D4 对等模型源直路由解析（块7 O1 S5，#92 §2.2.2 + D4 裁决行；
            S5b #3 共享解析器——与 /v1/models 发布面同一内外 ID 契约）。

            返回 ("engine", eid, spec, target_model) |
            ("upstream", uid, spec, target_model) |
            ("cloud", provider, target_model, crec) | None（无命中 → 既有
            404 no_route）。寻址解析只影响转发目标选择，不写任何配置域；
            target_model = 上游声明形（寻址形态由调用方改写转发模型名）。

            解析序（S5b #3：发现/路由同一序，字面 ID 与 <source>/<model>
            寻址串碰撞时不再各说各话）：
            1) 整串精确字面（既有裸名确定性解析）：本地就绪引擎（tier1）>
               显式 default_route 启用远程源（tier2）> 字典序首启用 profile
               源（tier3；profile 域先于 cloud 域为既有契约，cloud 裸名沿用
               resolve_cloud_model 别名→规范形→可达地板解析）。仅停机/未就绪
               引擎声明且无远程命中 → 回落该引擎（既有引擎态错误语义如实
               呈现）。
            2) 字面未命中 → <source>/<name> 显式寻址（首段 '/' 分割，name 段
               可含 '/'——碰撞字面的 source 限定形因此可路由）：local/<m>
               精确本地引擎；<profile>/<m> 精确有效上游；<provider>/<m> 精确
               云端源。"local" 为本地源保留名。
            碰撞语义（S5b #3 裁决行）：字面 ID 与寻址串同形时字面胜出（存量
            无碰撞含斜杠 ID 行为不变——字面未命中才寻址，既有 D4 寻址回归钉
            不动）；发现面把碰撞字面只以 source 限定形发布（_merged_model_view
            同一序）。"""
            if not isinstance(model, str) or not model:
                return None
            # ---- 1) 整串精确字面（裸名确定性解析） ----
            stalled = None
            for eid, es in engines_cfg.items():
                if isinstance(es, dict) and model in (es.get("models") or []):
                    if stalled is None:
                        stalled = (eid, es)
                    if self._engine_ready(eid, es):
                        return ("engine", eid, es, model)  # tier1：本地就绪引擎
            # tier2+tier3：启用远程源——default_route 优先，其后字典序
            route_pids = sorted(
                (uid for uid, spec in (upstreams or {}).items()
                 if isinstance(spec, dict)
                 and model in (spec.get("models") or [])),
                key=lambda uid: (not upstreams[uid].get("default_route", False),
                                 uid))
            if route_pids:
                uid = route_pids[0]
                return ("upstream", uid, upstreams[uid], model)
            hit = cloud_mod.resolve_cloud_model(cproviders, model)
            if hit is not None:
                provider_name, target_model = hit
                return ("cloud", provider_name, target_model,
                        cproviders[provider_name])
            if stalled is not None:
                # 无远程源命中：回落声明引擎（既有引擎态 503 语义保留）
                return ("engine", stalled[0], stalled[1], model)
            # ---- 2) 字面未命中 → <source>/<name> 显式寻址 ----
            addr = _split_source_address(model)
            if addr is not None:
                src, name = addr
                if src == "local":
                    hit = next(((eid, es) for eid, es in engines_cfg.items()
                                if isinstance(es, dict)
                                and name in (es.get("models") or [])), None)
                    return ("engine", hit[0], hit[1], name) if hit else None
                up = (upstreams or {}).get(src)
                if isinstance(up, dict) and name in (up.get("models") or []):
                    return ("upstream", src, up, name)
                crec = (cproviders or {}).get(src)
                if isinstance(crec, dict) and crec.get("enabled", True):
                    t = _cloud_provider_model(crec, name)
                    if t is not None:
                        return ("cloud", src, t, crec)
            return None

        def _guard_api_key(self, anomaly_model: str) -> bool:
            """数据面发现面 key 门禁（/v1/models 契约抽离，S4 池模型视图
            复用同一门禁）：Authorization Bearer 优先、缺席回落首个 x-api-key；
            policy off 放行；缺失/停用/过期/非法 expires_at → 401
            invalid_api_key（异常账发射后调用方直接返回）。"""
            auth = self.headers.get("Authorization")
            key = ""
            if auth is not None:
                if auth.startswith("Bearer "):
                    key = auth[len("Bearer "):].strip()
            else:
                xkey = self.headers.get_all("x-api-key") or []
                key = (xkey[0] if xkey else "").strip()
            with _ADMIN_WRITE_LOCK:
                sec_policy = (config.read_security(root)["security"] or {}).get("policy")
                kentries = config.read_keys(root).get("keys", [])
                kmatch = next((e for e in kentries
                               if key and config.key_value(root, e) == key), None)
            if sec_policy == "off":
                return True
            reject = None
            if kmatch is None:
                reject = "密钥缺失或不在授权清单（检查 agent 配置的 key）"
            elif kmatch.get("enabled") is False:
                reject = "密钥已停用（enabled=false）"
            else:
                exp = _parse_expires_at(kmatch.get("expires_at"))
                if exp is None and kmatch.get("expires_at") is not None:
                    reject = "密钥过期时间非法（fail-closed）"
                elif exp is not None and exp <= datetime.now(timezone.utc):
                    reject = "密钥已过期（expires_at）"
            if reject is not None:
                self._emit("auth", "warning", anomaly_model, 401,
                           "invalid_api_key 拒绝", reject)
                self._json(401, {"error": "invalid_api_key"})
                return False
            return True

        def _telemetry_detail_allowed(self) -> bool:
            """S3c-3（安全评审五批 #1）：暴露池/模型遥测明细读面的**共享授权
            策略**。事实链（已核实）：/api 读面 0.1.x 本就不门控——回环绑定即
            边界（__main__ 拒非回环绑定："admin API 未鉴权"），_guard_local 的
            Origin/Host 回环守卫仅覆盖写面；console 同源 fetch 不带凭据，且
            常规路径渲染 /api/requests 的 model/upstream 身份列。路由清单：
            /api/metrics（by_pool/by_model 双表段）、/api/requests（原始
            pool_summary 逐跳轨迹）、/metrics scrape（模型标签序列）。

            判定：policy off 恒放行；非 off 按数据面同一钥匙库校验
            （Bearer/x-api-key、enabled、expires_at 同规——与 _guard_api_key
            同判据，但不发 401/异常账：调用方降级为受限面——兼容面保留
            （totals/行骨架/核心序列 + 身份列），受保护明细（双表/原始
            summary/模型标签序列）剔除；console 常规路径不锁死。"""
            auth = self.headers.get("Authorization")
            key = ""
            if auth is not None:
                if auth.startswith("Bearer "):
                    key = auth[len("Bearer "):].strip()
            else:
                xkey = self.headers.get_all("x-api-key") or []
                key = (xkey[0] if xkey else "").strip()
            with _ADMIN_WRITE_LOCK:
                sec_policy = (config.read_security(root)["security"] or {}).get("policy")
                kentries = config.read_keys(root).get("keys", [])
                kmatch = next((e for e in kentries
                               if key and config.key_value(root, e) == key), None)
            if sec_policy == "off":
                return True
            if kmatch is None or kmatch.get("enabled") is False:
                return False
            exp = _parse_expires_at(kmatch.get("expires_at"))
            if exp is None and kmatch.get("expires_at") is not None:
                return False  # expires_at 非法 fail-closed（数据面同规）
            if exp is not None and exp <= datetime.now(timezone.utc):
                return False
            return True

        def _merged_model_view(self, *, include_pools: bool = True) -> dict:
            """既有 /v1/models 四源合并视图（块4 T6 R7/N5 同源抽离，S4 池过滤
            投影复用）：engines 声明 + profiles 有效视图 + cloud 启用模型
            （+ 池名 fabric-*）。键 = 模型 id，值 = {protocols: set,
            sources: set}；每项暴露可服务协议（桥语义计入：openai 形端点
            在场即双协议可服务，与直路由 A1b/池 N1 同判）。无凭据/内部端点
            字段（观测脱敏同级）。include_pools=False 供池过滤投影复用
            （池名项与物理模型投影无关，免逐池选择开销）。
            S5 D4（#92 §2.2.2）：跨源同名物理模型解禁后，裸名被多个源声明时
            追加 `<source>/<model>` 前缀消歧条目（与直路由寻址解析同源；裸名
            与带前缀并存，裸名唯一时省略前缀——既有消费方视图不膨胀）。
            S5b #3：字面 ID 与 <source>/<model> 寻址串碰撞时，碰撞字面只以
            source 限定形发布、寻址形不占碰撞裸键（与路由字面优先解析同一
            序——发现与路由不再各说各话）。"""
            merged: dict[str, dict] = {}
            # 逐源声明面（D4 前缀消歧）：mid → {src_id: (source_class, protocols)}
            by_source: dict[str, dict] = {}

            def add(mid: str, source: str, protocols,
                    src_id: str | None = None) -> None:
                e = merged.setdefault(mid, {"protocols": set(), "sources": set()})
                e["protocols"] |= set(protocols)
                e["sources"].add(source)
                if src_id is not None:
                    by_source.setdefault(mid, {})[src_id] = (source, set(protocols))

            # 源 1：engines 声明（运行态不入 models 列表——声明面与池的
            # 选择面各自诚实；stopped 引擎推理仍 503，发现面列声明模型）；
            # 引擎域统一记源 id "local"（local/<m> 寻址保留名）
            engines_cfg = config.read_engines(root)["engines"]
            for es in engines_cfg.values():
                if not isinstance(es, dict):
                    continue
                for m in es.get("models") or []:
                    if isinstance(m, str) and m:
                        add(m, "engine", ("openai", "anthropic"), src_id="local")
            # 源 2：profiles 有效视图（路由同源——disabled/unbound 不列）
            view = config.read_effective_upstreams(root)
            for uid, us in view["upstreams"].items():
                for m in us.get("models") or []:
                    if isinstance(m, str) and m:
                        add(m, "profile", ("openai", "anthropic"), src_id=uid)
            # 源 3：cloud 启用模型（anthropic = 双 base 原生或经桥，N1）
            cproviders = cloud_mod.read_cloud(root)["providers"]
            for pname, rec in cproviders.items():
                if not isinstance(rec, dict) or not rec.get("enabled"):
                    continue
                protos = []
                if rec.get("openai_base"):
                    protos.append("openai")
                if rec.get("anthropic_base") or rec.get("openai_base"):
                    protos.append("anthropic")
                for m in rec.get("enabled_models") or []:
                    if isinstance(m, str) and m:
                        add(m, "cloud", protos, src_id=pname)
            # 源 4：池名（选择函数逐协议判定——pool_disabled/无就绪候选不列）
            if include_pools:
                pools_map = config.read_pools(root)["pools"]
                if pools_map:
                    runtime = pools_mod.build_runtime_view(
                        root, engine_states=self._engine_runtime_states(),
                        cooling_fingerprints=_POOL_COOLDOWNS.cooling_fingerprints())
                    cand_view = pools_mod.build_candidates_view(root, pools_map)
                    for pname, pool_body in pools_map.items():
                        if not isinstance(pool_body, dict):
                            continue
                        protos = []
                        for proto in ("openai", "anthropic"):
                            sel = pools_mod.select_pool(
                                {**pool_body, "name": pname}, cand_view.get(pname, {}),
                                pools_mod.RequestRequirements(proto), runtime)
                            if sel.error is None:
                                protos.append(proto)
                        if protos:
                            add(pname, "pool", protos)
            # S5b #3（寻址碰撞消歧，与 _resolve_direct_target 字面优先同序）：
            # 字面 ID 含 '/' 且与 <source>/<model> 寻址串碰撞（首段恰为声明
            # 该剩余名的源 id）→ 该字面不再裸发布（裸键让位，避免「视图说 A
            # 路由说 B」），只以 source 限定形发布（路由字面优先同序可路由；
            # 无碰撞含斜杠字面照旧裸发布——存量不改道）。
            addr_colliding: set[str] = set()
            for mid, srcs in by_source.items():
                if "/" not in mid:
                    continue
                addr = _split_source_address(mid)
                if addr is not None and addr[0] in by_source.get(addr[1], {}):
                    addr_colliding.add(mid)
            for mid in addr_colliding:
                entry = merged.pop(mid, None)
                if entry is None:
                    continue
                for src_id, (src_class, protos) in by_source[mid].items():
                    qual = merged.setdefault(f"{src_id}/{mid}",
                                             {"protocols": set(),
                                              "sources": set()})
                    qual["protocols"] |= set(protos)
                    qual["sources"].add(src_class)
            # D4 前缀消歧条目：仅跨源同名（声明源 > 1）追加；与既有模型 id
            # 同形时裸名优先不覆写；S5b #3——寻址形前缀条目不占用碰撞字面
            # 裸键（路由解析字面优先，视图同序不误标）。
            for mid, srcs in by_source.items():
                if len(srcs) <= 1:
                    continue
                for src_id, (src_class, protos) in srcs.items():
                    pid_key = f"{src_id}/{mid}"
                    if pid_key in merged or pid_key in addr_colliding:
                        continue
                    merged[pid_key] = {"protocols": set(protos),
                                       "sources": {src_class}}
            return merged

        def _handle_pool_models(self, pool_name_raw: str) -> None:
            """S4 入口 2（#92 §2.1.3）：GET /pool/<name>/v1/models——该池当前
            可服务模型视图 = 既有 /v1/models 四源合并的池过滤投影（条目同形
            {id, object, protocols, sources}；protocols 取池选择函数逐协议
            判定——「经本池当前可服务」口径；sources 沿四源合并原值；候选
            模型不在合并视图的配置漂移窗口以 sources=["pool"] 诚实列出）。
            错误语义对齐既有池面：未知池 → 400 unknown_pool；池不可用 →
            既有池错误归位（A-PS1 信封 + 503 类 Retry-After；发现面无入站
            协议上下文 → openai 形信封）。鉴权与 /v1 面同 key 门禁；发现面
            不入请求账（与 /v1/models 同判）。"""
            pool_name = f"fabric-{pool_name_raw}"
            # S4 安全评审：401 异常账 model = 固定路由模板（不落原始池名）
            if not self._guard_api_key("/pool/{name}/v1/models"):
                return
            status_body = self._pool_servable_view(pool_name_raw)
            if status_body is None:
                self._pool_error_json(CHAT_COMPLETIONS, 400, "unknown_pool",
                                      pool_name,
                                      message=f"Unknown logical model: {pool_name}")
                return
            status, body = status_body
            if status != 200:
                sel_err = body.get("error") if isinstance(body, dict) else None
                self._pool_error_json(CHAT_COMPLETIONS, status, sel_err or "no_eligible",
                                      pool_name,
                                      message=_pool_no_eligible_message(
                                          pool_name, body.get("_sel")
                                          if isinstance(body, dict) else None))
                return
            self._json(200, body)

        def _pool_servable_view(self, pool_name_raw: str) -> tuple[int, dict] | None:
            """0.1.29 F03/F05：池可服务模型视图核心（数据面 /pool/<name>/v1/models
            与管理面 /admin/pools/servable-models 共用——同一投影，鉴权面各自）。
            返回 (status, body)；未知池 → None（两调用面各归位错误形）。"""
            pool_name = f"fabric-{pool_name_raw}"
            pools_map = config.read_pools(root)["pools"]
            pool_body = pools_map.get(pool_name)
            if not isinstance(pool_body, dict):
                return None
            with _ADMIN_WRITE_LOCK:
                runtime = pools_mod.build_runtime_view(
                    root, engine_states=self._engine_runtime_states(),
                    cooling_fingerprints=_POOL_COOLDOWNS.cooling_fingerprints())
            cand_view = pools_mod.build_candidates_view(
                root, {pool_name: pool_body}).get(pool_name, {})
            sel_by_proto = {}
            for proto in ("openai", "anthropic"):
                sel_by_proto[proto] = pools_mod.select_pool(
                    {**pool_body, "name": pool_name}, cand_view,
                    pools_mod.RequestRequirements(proto), runtime)
            if all(s.error is not None for s in sel_by_proto.values()):
                # 双协议均无就绪目标 → 既有池错误归位（结构性 400 类优先呈报，
                # 其余按 openai 位；A-PS1 状态归位同一契约表）
                sel, err = sel_by_proto["openai"], sel_by_proto["openai"].error
                for proto in ("anthropic", "openai"):
                    if sel_by_proto[proto].error in ("pool_disabled",
                                                     "no_compatible_target"):
                        sel = sel_by_proto[proto]
                        err = sel_by_proto[proto].error
                        break
                status = _POOL_ERROR_STATUS.get(err, 503)
                return status, {"error": err, "_sel": sel}
            model_protos: dict[str, set] = {}
            for proto, sel in sel_by_proto.items():
                if sel.error is not None:
                    continue
                for c in sel.ordered:
                    # 0.1.29 F02（#128 评审）：physical_model 三类语义对齐
                    # （pools.py:444-448）——profile 候选的 model 字段不得漏。
                    mid = (c.get("model_name") or c.get("model_id")
                           or c.get("model"))
                    if isinstance(mid, str) and mid:
                        model_protos.setdefault(mid, set()).add(proto)
            merged = self._merged_model_view(include_pools=False)
            data = [{"id": mid, "object": "model",
                     "protocols": sorted(model_protos[mid]),
                     "sources": sorted(merged[mid]["sources"])
                     if mid in merged else ["pool"]}
                    for mid in sorted(model_protos)]
            return 200, {"object": "list", "data": data}

        def _handle_pools_servable_models(self, body: bytes) -> None:
            """0.1.29 F05（#128 评审）：管理面池可服务清单投影——本机管理沿用
            管理面凭据（不新增登录/不反复输数据面密钥）；与数据面发现同视图。
            未知池 → 404 unknown_pool（管理面形，与 dry-run 同则）；不可用 →
            503 类结构错误体。零副作用（同 dry-run 判）。"""
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            pool_name = payload.get("pool")
            if not isinstance(pool_name, str) or not pool_name:
                self._json(400, {"error": "invalid_config",
                                 "issues": ["pool must be non-empty string"]})
                return
            view = self._pool_servable_view(
                pool_name[len("fabric-"):] if pool_name.startswith("fabric-")
                else pool_name)
            if view is None:
                self._json(404, {"error": "unknown_pool", "pool": pool_name})
                return
            status, body = view
            if status != 200:
                self._json(status, {"error": body.get("error") or "no_eligible",
                                    "pool": pool_name})
                return
            self._json(200, body)

        def _handle_pools_real_test(self, body: bytes) -> None:
            """0.1.30 MP08（D10，#133 契约已批）：管理面池实发测试——**显式触发**
            （UI 费用提示），内部经本机数据面池路径执行 1-token 推理（max_tokens
            强制 1）：选择/回退/桥/记账全链真实发生，结果与 /api/requests 账行
            对照（R2 探测⇔路由一致性的管理面兑现）。零推理 dry-run 语义不变。
            未知池 404；无数据面 key 409 no_dataplane_key；上游结果原样分级回。"""
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            pool_name = payload.get("pool")
            if not isinstance(pool_name, str) or not pool_name:
                self._json(400, {"error": "invalid_config",
                                 "issues": ["pool must be non-empty string"]})
                return
            logical = pool_name if pool_name.startswith("fabric-") else f"fabric-{pool_name}"
            if not isinstance(config.read_pools(root)["pools"].get(logical), dict):
                self._json(404, {"error": "unknown_pool", "pool": pool_name})
                return
            key_entry = next((k for k in config.read_keys(root)["keys"]
                              if k.get("enabled", True)), None)
            api_key = config.key_value(root, key_entry) if key_entry else None
            if not api_key:
                self._json(409, {"error": "no_dataplane_key",
                                 "message": "未配置数据面 key——实发测试不可用"})
                return
            port = self.server.server_address[1]
            url = f"http://127.0.0.1:{port}/pool/{logical[len('fabric-'):]}/v1/chat/completions"
            req_body = {"model": logical, "max_tokens": 1,
                        "messages": [{"role": "user", "content": "ping"}]}
            import urllib.error as _ue
            import urllib.request as _ur
            t0 = time.monotonic()
            try:
                req = _ur.Request(url, data=json.dumps(req_body).encode(),
                                  headers={"Content-Type": "application/json",
                                           "Authorization": f"Bearer {api_key}"})
                with _ur.urlopen(req, timeout=90) as r:
                    resp = json.loads(r.read())
                    duration = int((time.monotonic() - t0) * 1000)
                    content = ((resp.get("choices") or [{}])[0].get("message") or {}).get("content", "")
                    self._json(200, {"status": "ok", "http_status": r.status,
                                     "duration_ms": duration,
                                     "content": str(content)[:200],
                                     "usage": resp.get("usage") or {}})
                    return
            except _ue.HTTPError as e:
                duration = int((time.monotonic() - t0) * 1000)
                detail = ""
                try:
                    detail = e.read().decode()[:300]
                except Exception:
                    pass
                self._json(e.code if e.code >= 400 else 502,
                           {"status": "error", "http_status": e.code,
                            "duration_ms": duration, "detail": detail})
                return
            except Exception as e:
                duration = int((time.monotonic() - t0) * 1000)
                self._json(502, {"status": "error", "http_status": None,
                                 "duration_ms": duration,
                                 "detail": f"实发失败：{e}"})

        def _handle_v1_models(self) -> None:
            """块4 T6（R7/N5）：数据面模型发现——四源合并视图全量投影
            （_merged_model_view；S4 起池过滤投影共用同一构建）。鉴权与数据
            面同契约（401 invalid_api_key）。发现面不入请求账（可被客户端
            轮询，记账会淹没推理观测）。"""
            if not self._guard_api_key("/v1/models"):
                return
            merged = self._merged_model_view()
            data = [{"id": mid, "object": "model",
                     "protocols": sorted(e["protocols"]),
                     "sources": sorted(e["sources"])}
                    for mid, e in sorted(merged.items())]
            self._json(200, {"object": "list", "data": data})

        def _handle_pools_dry_run(self, body: bytes) -> None:
            """块4 T3：dry-run = 真实选择函数的零副差别名（R2）。
            管理面未知名 404 unknown_pool；数据面 fabric-* 未知名
            = 400 unknown_pool（D5 唯一行为变化，T5 接入）。"""
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            pool_name = payload.get("pool")
            protocol = payload.get("protocol") or "openai"
            if protocol not in ("openai", "anthropic"):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["protocol must be openai|anthropic"]})
                return
            pools_map = config.read_pools(root)["pools"]
            pool_body = pools_map.get(pool_name)
            if not isinstance(pool_body, dict):
                self._json(404, {"error": "unknown_pool", "pool": pool_name})
                return
            with _ADMIN_WRITE_LOCK:
                runtime = pools_mod.build_runtime_view(
                    root, engine_states=self._engine_runtime_states(),
                    cooling_fingerprints=_POOL_COOLDOWNS.cooling_fingerprints())
            cand_view = pools_mod.build_candidates_view(root, {pool_name: pool_body})
            sel = pools_mod.select_pool(
                {**pool_body, "name": pool_name}, cand_view.get(pool_name, {}),
                pools_mod.RequestRequirements(protocol), runtime)
            self._json(200, sel.as_dict())

        def _handle_pools_status(self) -> None:
            """块4 T3：全池双协议决策表（同一选择函数；T5 接入 mgr 运行态）。"""
            pools_map = config.read_pools(root)["pools"]
            with _ADMIN_WRITE_LOCK:
                runtime = pools_mod.build_runtime_view(
                    root, engine_states=self._engine_runtime_states(),
                    cooling_fingerprints=_POOL_COOLDOWNS.cooling_fingerprints())
            cand_view = pools_mod.build_candidates_view(root, pools_map)
            out = {}
            for pname, pool_body in pools_map.items():
                entry = {}
                for proto in ("openai", "anthropic"):
                    sel = pools_mod.select_pool(
                        {**pool_body, "name": pname}, cand_view.get(pname, {}),
                        pools_mod.RequestRequirements(proto), runtime)
                    entry[proto] = sel.as_dict()
                out[pname] = entry
            self._json(200, {"pools": out})

        def _passthrough_pump(self, resp, scanner, acc, is_sse):
            """块4 T5：池路径普通透传泵（直路由内联段零改动的同源复制；
            语义 = 逐块写回 + scanner 喂送 + 断写/断流旗标）。"""
            _USAGE_CAP = 1 << 20
            sent = 0
            client_broken = False
            upstream_broken = False
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.content_type or "application/json")
            self.end_headers()
            try:
                for chunk in resp.iter_chunks():
                    if is_sse:
                        scanner.feed(chunk)
                    elif len(acc) < _USAGE_CAP:
                        acc += chunk
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except OSError:
                        client_broken = True
                        break
                    sent += len(chunk)
            except OSError:
                upstream_broken = True
            return sent, client_broken, upstream_broken

        def _pool_forward_once(self, cand, path: str, model: str, payload,
                               body: bytes, t0: float, cproviders: dict,
                               engines_cfg: dict, upstreams_cfg: dict,
                               remaining: float,
                               resp_mode: bool = False,
                               local_engine_id: str | None = None
                               ) -> "pools_mod.AttemptResult":
            """块4 T5（修订 A）：池候选单次传输——非 200 缓冲不落笔（交动作表）、
            200 落笔即 committed、连接失败不写客户端；直路由转发段零改动。
            本段实现 cloud、profile 与 local 候选：base/协议判定序与直路由同源
            （云：anthropic 双 base 原生直通 / 仅 openai 经桥；profile：
            anthropic_base_url 原生直通 / 仅 openai 经桥——直路由 upstream
            分支同源（D4 S5 对等源）；引擎：anthropic_native verbatim 直通 /
            否则经桥）。池候选恒需模型改写——请求 model=池名 ≠ 目标模型，
            重组 body。"""
            c = cand.candidate
            # Q03 #21 契约①：目标 record 的 anthropic 面鉴权 scheme（local
            # 分支用缺省=D1；cloud/profile 分支随 record）
            auth_scheme = "x-api-key"
            if c.get("kind") == "cloud":
                crec = cproviders.get(c.get("provider")) or {}
                # Q03 #21：provider record 的 anthropic 面鉴权 scheme
                auth_scheme = crec.get("anthropic_auth") or "x-api-key"
                target_model = c.get("model_id")
                # 块10 O4 S3 注入点（池路径同面）：OAuth 账号替换静态 api_key
                #（R-O4-1 对池透明——账号冷却不进池动作表，仅注入层记账）
                eng_key, _pf_oauth_acct = self._cloud_credential(
                    c.get("provider"), crec)
                if path == ANTHROPIC_MESSAGES:
                    anth_base = crec.get("anthropic_base")
                    if anth_base:
                        base_url, bridge, upstream_path = \
                            anth_base, False, _anthropic_messages_path(anth_base)
                    else:
                        base_url = crec.get("openai_base")
                        if not base_url:
                            return pools_mod.AttemptResult(status=None,
                                                           error="unreachable")
                        base_url, bridge, upstream_path = base_url, True, CHAT_COMPLETIONS
                else:
                    base_url = crec.get("openai_base")
                    if not base_url:
                        # 反向桥（0.1.19 S1）：仅声明 anthropic_base 的
                        # provider 候选——OpenAI Chat 入站映射为 /v1/messages
                        anth_base = crec.get("anthropic_base")
                        if not anth_base:
                            return pools_mod.AttemptResult(status=None,
                                                           error="unreachable")
                        base_url = anth_base
                        bridge = "reverse"
                        upstream_path = _anthropic_messages_path(anth_base)
                    else:
                        bridge, upstream_path = False, CHAT_COMPLETIONS
                pl = dict(payload) if isinstance(payload, dict) else {}
                pl["model"] = target_model
            elif c.get("kind") == "profile":
                # S5 D4（#92 §2.2.2）：profile 候选（profiles∘bindings 远程源）
                # ——base/key/路径约定与直路由 upstream 分支同源（binding 端点
                # = host 根，整路径原样拼接）；anthropic 入站 anthropic_base_url
                # 原生直通 / 仅 openai 形端点经桥（A1b 判定序 2/3）。目标模型 =
                # 候选声明名原样转发（无别名改写）；配置在途变更（候选 profile
                # 失效/解绑）→ unreachable 交动作表。
                # S5b #1：读 base_url 前先复查共享 ingress 门（直路由 upstream
                # 分支同源同判，池面不再绕过直路拒绝）——同一快照记录上
                # enforce；未准入不计预算/不冷却，交动作表切下一候选。
                up = (upstreams_cfg or {}).get(c.get("profile")) or {}
                target_model = c.get("model")
                # Q03 #21：upstream record 的 anthropic 面鉴权 scheme
                auth_scheme = up.get("anthropic_auth") or "x-api-key"
                if not up or not isinstance(up, dict):
                    return pools_mod.AttemptResult(status=None,
                                                   error="unreachable")
                if not _profile_ingress_allows(
                        up, "anthropic" if path == ANTHROPIC_MESSAGES
                        else "openai"):
                    return pools_mod.AttemptResult(
                        status=None, error="profile_ingress_disabled",
                        admitted=False)
                eng_key = up.get("api_key") or ""
                pl = dict(payload) if isinstance(payload, dict) else {}
                pl["model"] = target_model
                if path == ANTHROPIC_MESSAGES:
                    anth_base = up.get("anthropic_base_url")
                    if anth_base:
                        base_url, bridge, upstream_path = anth_base, False, path
                    else:
                        base_url = up.get("openai_base_url")
                        if not base_url:
                            return pools_mod.AttemptResult(status=None,
                                                           error="unreachable")
                        bridge, upstream_path = True, CHAT_COMPLETIONS
                else:
                    base_url = up.get("openai_base_url")
                    if not base_url:
                        return pools_mod.AttemptResult(status=None,
                                                       error="unreachable")
                    bridge, upstream_path = False, path
            elif c.get("kind") == "local":
                # 引擎候选（T5 步骤4）：base/key 与直路由引擎分支同源；
                # anthropic_native → verbatim 直通（判定序 2），否则桥接转
                # OpenAI 形（判定序 3 同款桥）。选择层已保证引擎就绪；
                # 配置在途变更（候选消失）→ local_not_ready 交动作表。
                model_name = c.get("model_name")
                eng_id = local_engine_id
                if eng_id is None:  # 兼容内部解析（直调形态）
                    eng_id = next((eid for eid, es in (engines_cfg or {}).items()
                                   if isinstance(es, dict)
                                   and model_name in (es.get("models") or [])), None)
                if eng_id is None:
                    return pools_mod.AttemptResult(status=None,
                                                   error="local_not_ready")
                es = engines_cfg[eng_id]
                base_url = f"http://127.0.0.1:{es['port']}"
                eng_key = es.get("api_key") or ""
                pl = dict(payload) if isinstance(payload, dict) else {}
                pl["model"] = model_name
                if path == ANTHROPIC_MESSAGES and not es.get("anthropic_native"):
                    upstream_body = self._translate_messages_or_none(pl)
                    if upstream_body is None:
                        # 畸形 /v1/messages：请求形状问题（与直路由 I18 同语义）
                        return pools_mod.AttemptResult(status=400,
                                                       error="invalid_request")
                    bridge, upstream_path = True, CHAT_COMPLETIONS
                elif path == CHAT_COMPLETIONS and es.get("anthropic_native"):
                    # 反向桥（0.1.19 S1）：OpenAI Chat 入站 × anthropic_native
                    # 引擎候选（与直路由引擎分支同判定）
                    bridge, upstream_path = "reverse", ANTHROPIC_MESSAGES
                else:
                    bridge, upstream_path = False, path
                    upstream_body = json.dumps(pl).encode()
            else:
                return pools_mod.AttemptResult(status=None, error="local_not_ready")
            if bridge == "reverse":
                # 反向桥（0.1.19 S1）：OpenAI Chat 候选请求 → Anthropic
                # messages JSON 字节（模型名改写已随 pl 完成）
                upstream_body = self._translate_chat_or_none(pl)
                if upstream_body is None:
                    # 畸形 /v1/chat/completions：请求形状问题对所有同形候选
                    # 同样成立 → 400 交动作表（正向桥 I18 同语义）
                    return pools_mod.AttemptResult(status=400,
                                                   error="invalid_request")
            elif bridge:
                upstream_body = self._translate_messages_or_none(pl)
                if upstream_body is None:
                    # 畸形 /v1/messages：请求形状问题对所有同形候选同样成立
                    # → 400 交动作表（不回退类终止，与直路由 I18 同语义）
                    return pools_mod.AttemptResult(status=400,
                                                   error="invalid_request")
            else:
                # A-PS4（池域审计 A-4，块6 T9）：openai 直通流式注入
                # stream_options.include_usage——对齐 IF dispatch.py@35aeb10:
                # 326-329（PR-G2）。OpenAI SSE 默认不回 usage 块，不注入则客户端
                # 未显式 opt-in 的池流式记账恒 0；setdefault 不覆盖客户端显式值。
                # 仅 openai 流式（path==CHAT_COMPLETIONS 非桥）：Anthropic 直通
                # 流恒带 usage（message_start/message_delta）无对应缺口；非流式
                # 响应体自含 usage 不动。桥分支由 translate.anthropic_to_openai
                # 注入（translate.py 先例），不经此处。
                if path == CHAT_COMPLETIONS and pl.get("stream"):
                    opts = pl.get("stream_options")
                    opts = dict(opts) if isinstance(opts, dict) else {}
                    opts.setdefault("include_usage", True)
                    pl["stream_options"] = opts
                upstream_body = json.dumps(pl).encode()
            # Q03 #21：四站单写口（同直路面 cloud.apply_upstream_auth）——
            # anthropic 原生面 version 恒发+凭据头按 auth_scheme；openai 面/
            # 正向桥恒 Bearer
            headers = {"Content-Type": "application/json"}
            cloud_mod.apply_upstream_auth(headers, bridge,
                                          path == ANTHROPIC_MESSAGES,
                                          eng_key, auth_scheme)
            if c.get("kind") == "cloud":
                # A-B1（块6 T9，D3-6）：池云候选同属云出口（IF forward_to_cloud
                # 恒带显式 UA，suppress 池模式同一组装）——缺 UA 同样暴露于
                # 云入口边缘 CDN 客户端签名封禁
                headers["User-Agent"] = CLOUD_USER_AGENT
            _pf_token = None
            if c.get("kind") == "local" and eng_id is not None:
                # S9b-2：候选校验通过、即将实发才占额（被拒请求不占额
                # 不刷 idle 计时）；S9b-加4：draining 拒绝 = admitted=False
                # 形态（同 profile ingress 门）——run_attempts 释放半开声明
                # 并试下一候选，不计失败尝试、不延长冷却
                _pf_token = mgr.request_begin(eng_id)
                if _pf_token is None:
                    return pools_mod.AttemptResult(status=None,
                                                   error="local_not_ready",
                                                   admitted=False)
            try:
                resp = None  # S9b-加3：转发前初始化——异常退出可关已获取响应
                try:
                    # A-B2（块6 T9）：池路径剩余预算传导——pre-commit（connect/
                    # headers）超时 = 剩余预算（IF 终审 #7 同构，排队堆积防线；
                    # 块7 O1 S2：请求级 read 取 min(remaining,120)，connect/write
                    # 四段钳制见 proxy.forward）；committed 后独立 idle =
                    # max(remaining, LOCAL_STREAM_IDLE_TIMEOUT=300)（IF
                    # forwarder.py:184-239 #41/#42 同构），长推理静默不截断已提交流
                    resp = proxy.forward(
                        base_url, upstream_path, upstream_body, headers,
                        timeout=remaining,
                        post_commit_idle=proxy.effective_post_commit_idle(remaining),
                        client=self.server.http_client)
                except proxy.UpstreamUnreachable as up:
                    # S3：phase 透传（R-O1-3）——connect 类供熔断 streak 计数
                    return pools_mod.AttemptResult(status=None, error="unreachable",
                                                   phase=up.phase)
                if c.get("kind") == "cloud":
                    # 块10 O4 S5：池云候选响应头捕获（主路径一次轻量提取，
                    # 白名单头名、无网络无重 IO；原始头值不落日志 R-O4-5）
                    _quota_store.capture_headers(
                        resp.header, c.get("provider"),
                        _pf_oauth_acct or base_url)
                if resp.status != 200:
                    # 动作表候选失败：捕获 Retry-After 后不落笔（iter_chunks finally 收口）
                    # A-B4（块6 T9）：双形解析（延迟秒数 + HTTP-date）+ 0..3600 钳制
                    retry_after = pools_mod.parse_retry_after(resp.header("Retry-After"))
                    # A-B5（块6 T9）：400 体 error.code ∈ 能力不匹配集 → incompatible
                    # 信号（动作表切下一候选不冷却，池 SDD R4）；排空收口同前，
                    # 失败候选体不采 usage，仅在 64KB 上限内采样供码提取
                    err_body = bytearray()
                    for chunk in resp.iter_chunks():
                        if len(err_body) < 65536:
                            err_body += chunk
                    incompatible = (
                        resp.status == 400
                        and pools_mod.upstream_error_code(bytes(err_body))
                        in pools_mod.INCOMPATIBLE_UPSTREAM_CODES)
                    return pools_mod.AttemptResult(status=resp.status,
                                                   retry_after=retry_after,
                                                   incompatible=incompatible)
                is_sse = "event-stream" in (resp.content_type or "").lower()
                scanner = obs.SseUsageScanner(t0)
                acc = bytearray()
                self.close_connection = True
                bridge_err = None  # 普通路径不经桥分支（直路由同形初始化）
                rec_status = 200
                # 落笔旗标：泵阶段一旦开始写客户端，后续异常一律按 committed 收场
                #（防线：传输异常后绝不在同一连接写第二响应——协议腐坏防线）
                self._pool_client_write = True
                if bridge == "reverse" and is_sse:
                    # 反向桥：Anthropic SSE → chat.completion.chunk（0.1.19 S1）；
                    # responses 入站（S2）再链 ChatSseToResponses 出站两级链
                    machine = anthropic_reverse.AnthropicSseToChat(
                        model=target_model)
                    if resp_mode:
                        machine = ResponsesSseChain(machine, model=target_model)
                    sent, client_broken, upstream_broken, bridge_err = \
                        self._bridge_sse_pump(resp, scanner, machine)
                    rec_status = 200
                elif bridge == "reverse":
                    sent, client_broken, upstream_broken, rec_status = \
                        self._bridge_json_response(
                            resp, scanner, target_model, acc,
                            direction=("responses_rev" if resp_mode else "chat"))
                elif resp_mode and is_sse:
                    # S2 responses 入站 × openai 上游候选：chunk 流 → Responses
                    # 事件流（记账仍吃上游原始行）
                    sent, client_broken, upstream_broken, bridge_err = \
                        self._bridge_sse_pump(
                            resp, scanner, ChatSseToResponses(model=target_model))
                    rec_status = 200
                elif resp_mode:
                    # S2 responses 入站 × openai 上游候选非流式（含非 200 终态）
                    sent, client_broken, upstream_broken, rec_status = \
                        self._bridge_json_response(resp, scanner, target_model,
                                                   acc, direction="responses")
                elif bridge and is_sse:
                    sent, client_broken, upstream_broken, bridge_err = \
                        self._bridge_sse_pump(
                            resp, scanner, translate_mod.SseToAnthropic(model=target_model))
                    rec_status = 200
                elif bridge:
                    sent, client_broken, upstream_broken, rec_status = \
                        self._bridge_json_response(resp, scanner, target_model, acc)
                else:
                    sent, client_broken, upstream_broken = self._passthrough_pump(
                        resp, scanner, acc, is_sse)
                    rec_status = 200
                if is_sse:
                    tokens_in, tokens_cached, tokens_out = scanner.result
                else:
                    tokens_in, tokens_cached, tokens_out = obs.parse_usage(
                        bytes(acc), resp.content_type or "")
                scan_err = None
                if scanner.error_seen:
                    scan_err = "inband_error"
                elif scanner.overflow_seen:
                    scan_err = "sse_line_overflow"
                premature = ("premature_eof"
                             if is_sse and not scanner.completed and not bridge else None)
                error = ("client_write_failed" if client_broken
                         else ("upstream_disconnected" if upstream_broken
                               else (bridge_err or scan_err or premature)))
                ok = rec_status == 200 and error is None and not client_broken
                committed = sent > 0
                return pools_mod.AttemptResult(
                    ok=ok, committed=committed, status=rec_status, error=error,
                    ttft_ms=scanner.ttft_ms,
                    usage={"tokens_in": tokens_in, "tokens_in_cached": tokens_cached,
                           "tokens_out": tokens_out, "sent": sent})
            finally:
                if _pf_token is not None:
                    # S9b-2：finally 恰一次释放，只覆盖已受理尝试
                    mgr.request_end(eng_id, _pf_token)
                if sys.exc_info()[0] is not None:
                    # S9b-加3：异常退出关掉已获取（或获取中途）的上游响应——
                    # 与直路共享响应生命周期纪律，不悬挂连接
                    try:
                        if resp is not None:
                            resp.close()
                    except Exception:  # noqa: BLE001 — 关闭失败不遮蔽原异常
                        pass

        def _handle_pool_inference(self, path: str, model: str, payload,
                                   body: bytes, t0: float, *,
                                   route: str | None = None,
                                   original_model: str | None = None,
                                   acct_original_model: bool = False,
                                   resp_mode: bool = False) -> None:
            """块4 T5（R5）：数据面池分支——fabric-* 已由派发最前分流至此。
            出口 _record 一次 + pool_summary v1（N7）。
            S5b #2：池数据面单一事务快照——pools 域 + profiles/bindings/凭据
            （有效上游）+ engines + cloud 在同一 _ADMIN_WRITE_LOCK 段内一次
            读全，贯通 readiness→候选构造→传输（模型归属核验用同一记录）；
            在途请求保持捕获代的目标与凭据，管理写在途提交不再产出「gen1 候选
            × gen2 凭据/端点」混合代出站（TOCTOU 收口）。
            S4 入口 2（#92 §2.1.3）路径前缀形态可选参：route = 记账 route 列
            （固定模板 /pool/{name}/v1/...——S4 安全评审，不带实际池名）；
            acct_original_model=True（入口 2）时客户端原请求 model 名只作净化
            展示字段进 pool_summary.requested_model——账目 model 列恒记可信
            维（解析后物理目标 / 服务端派生池名），物理落点仍由
            pool_summary.final_target / upstream=pool:<候选> 承载。缺省
            （入口 1）维持 A-PS3 物理落点形态。"""
            acct_route = route or path

            # S4 自动安全评审（块7 O1）：可信记账维 = 解析后物理目标
            #（pool_summary.final_target 同维，云候选含 provider 身份）——
            # 客户端原 model 串不入账 model 列（归因仿冒面收口），两条记账
            # 路径（成功/committed 与未提交失败）同取本维。
            def _acct_model(physical):
                """记账 model 列（A-PS3 / S4 入口 2 统一）：可信物理目标。"""
                return physical
            # 客户端原请求 model 名（净化展示字段；仅入口 2 携带）
            acct_requested_display = (_sanitize_acct_text(original_model)
                                      if acct_original_model else None)

            protocol = "anthropic" if path == ANTHROPIC_MESSAGES else "openai"
            # S5b #2：单一事务锁快照（pools + 有效上游 + engines + cloud 同代）
            pool_body = None
            pools_revision = 0
            cproviders: dict = {}
            engines_cfg: dict = {}
            upstreams_cfg: dict = {}
            runtime = None
            cand_view: dict = {}
            with _ADMIN_WRITE_LOCK:
                pools_now = config.read_pools(root)
                pools_revision = pools_now["revision"]
                body_ = pools_now["pools"].get(model)
                if isinstance(body_, dict):
                    pool_body = body_
                    engines_cfg = config.read_engines(root)["engines"]
                    cproviders = cloud_mod.read_cloud(root)["providers"]
                    # S5 D4：profile 候选转发源（profiles∘bindings 有效上游快照）
                    upstreams_cfg = \
                        config.read_effective_upstreams(root)["upstreams"]
                    runtime = pools_mod.build_runtime_view(
                        root,
                        engine_states=self._engine_runtime_states(
                            engines_cfg=engines_cfg),
                        cooling_fingerprints=_POOL_COOLDOWNS.cooling_fingerprints(),
                        engines=engines_cfg, providers=cproviders,
                        upstreams=upstreams_cfg)
                    cand_view = pools_mod.build_candidates_view(
                        root, {model: pool_body}, engines=engines_cfg,
                        providers=cproviders,
                        upstreams=upstreams_cfg).get(model, {})
            if pool_body is None:
                # S5b #5：未命中池 = 未验证路径段——upstream 列固定占位（不当
                # 已验证标识序列化）、回显净化后才落遥测/响应体
                self._record(acct_route, _acct_model(model), "pool:unknown",
                             400, _ms(t0), len(body), 0, "unknown_pool")
                self._emit("routing", "warning", model, 400, "unknown_pool",
                           "fabric-* 请求未命中任何池（D5 唯一数据面行为变化）")
                self._pool_error_json(
                    path, 400, "unknown_pool", model,
                    message=("Unknown logical model: "
                             f"{_sanitize_acct_text(model)}"))
                return
            sel = pools_mod.select_pool(
                {**pool_body, "name": model}, cand_view,
                pools_mod.RequestRequirements(
                    protocol,
                    vision=pools_mod.request_needs_vision(payload)), runtime)
            if sel.error is not None:
                # A-PS1/A-PS2：状态按契约归位（no_compatible_target=400）、
                # 信封按入站协议成形、503 类附 Retry-After: 10
                status = _POOL_ERROR_STATUS.get(sel.error, 503)
                # S3b-1（安全评审四批 #3）：选择失败（池已命中但无就绪目标）
                # 入账——既有路径只记请求行、无 pool_summary → by_pool 可用性
                # 虚高。最小 v1 摘要（零 attempts/retries/fallbacks + failed
                # outcome）计入可用性、不计上游活动；与 build_pool_summary v1
                # 同形（first/final 明确 null 不冒认；C1 固定码纪律不变，
                # sel.error 细节走异常账既有 _emit 行）。
                sel_summary = {
                    "v": 1, "pool": model, "protocol": protocol,
                    "config_revision": pools_revision,
                    "requested_model": (acct_requested_display
                                        if acct_original_model
                                        else _sanitize_acct_text(model)),
                    "first_attempted": None, "final_target": None,
                    "attempt_count": 0, "retry_count": 0, "fallback_count": 0,
                    "outcome": "pool_unavailable", "attempts": [],
                }
                self._record(acct_route, _acct_model(model), f"pool:{model}",
                             status, _ms(t0), len(body), 0, sel.error,
                             pool_summary=sel_summary)
                self._emit("routing", "warning", model, status, sel.error,
                           "池选择无就绪目标（/admin/pools/dry-run 可诊断逐候选排除原因）")
                self._pool_error_json(path, status, sel.error, model,
                                      message=_pool_no_eligible_message(model,
                                                                        sel))
                return
            # S3 双指纹（#92 §2.1.2）：候选枚举处随候选生成两键——
            # endpoint_fingerprint（端点级冷却/熔断键）+ target_fingerprint
            # （<endpoint_fp>/<物理模型> 目标级 404 隔离键）
            candidates = []
            for c in sel.ordered:
                entry = cand_view.get(c.get("id")) or {}
                efp = entry.get("fingerprint") or f"pool-cand:{c.get('id')}"
                tfp = entry.get("target_fingerprint") or (
                    f"{efp}/{c.get('model_name') or c.get('model_id')}")
                candidates.append(pools_mod.AttemptCandidate(c, efp, tfp))
            # A-PS6：磁盘存量（未经写侧归一）max_attempts < 候选数 → 运行时
            # 扩展生效并告警（IF config.py@35aeb10:298-309 告警同构，提示择机
            # 对齐）；写侧归一后的配置不再触发（扩展值已入盘）
            cfg_ma = pool_body.get("max_attempts")
            n_cands = len([c for c in (pool_body.get("candidates") or [])
                           if isinstance(c, dict)])
            if (isinstance(cfg_ma, int) and not isinstance(cfg_ma, bool)
                    and n_cands > cfg_ma):
                self._emit(
                    "config", "warning", model, None,
                    f"max_attempts ({cfg_ma}) < candidate count ({n_cands})"
                    f" — auto-extended to {n_cands}",
                    "配置 max_attempts 低于候选数（fabric-max 事故同构，"
                    "A-PS6 自动扩展生效；请择机对齐 max_attempts）",
                    f"pool={model}")

            self._pool_client_write = False

            def _pf_local_engine(cand):
                c = cand.candidate
                if isinstance(c, dict) and c.get("kind") == "local":
                    model_name = c.get("model_name")
                    return next((eid for eid, es in engines_cfg.items()
                                 if isinstance(es, dict)
                                 and model_name in (es.get("models") or [])),
                                None)
                return None

            def transport(cand, remaining):
                # S9/S9b-2：池 local 候选在途/活动记账——占额移入
                # _pool_forward_once 的候选受理点（校验通过、即将实发才
                # begin；被拒请求不占额不刷 idle 计时）；腐坏防线原样
                try:
                    return self._pool_forward_once(
                        cand, path, model, payload, body, t0, cproviders,
                        engines_cfg, upstreams_cfg, remaining,
                        resp_mode=resp_mode,
                        local_engine_id=_pf_local_engine(cand))
                except Exception:
                    # 终审 I7 保守语义的腐坏防线：落笔后异常 → committed 形态
                    # 收场（绝不写第二响应）；未落笔异常照常交动作表
                    if getattr(self, "_pool_client_write", False):
                        return pools_mod.AttemptResult(
                            ok=False, committed=True, status=200,
                            error="pool_transport_error")
                    raise

            out = pools_mod.run_attempts(
                {**pool_body, "name": model}, candidates, transport,
                cooldowns=_POOL_COOLDOWNS, monotonic=time.monotonic,
                deadline_start=t0)
            # S3 熔断诊断事件（pools 域 routing 既有风格；固定码入 message，
            # 人话归因入 possible_cause，池名入 detail——C1 元数据纪律）
            for ev in out.cooldown_events:
                fp = ev.get("fingerprint") or ""
                if ev.get("code") == "pool_breaker_open":
                    cause = (f"端点 {fp} 连续"
                             f"{'连接失败' if ev.get('kind') == 'connect' else '5xx'}"
                             f"达阈值——阶梯短熔断 {ev.get('ttl_s')}s"
                             f"（第 {ev.get('level')}/3 级，恢复走半开单飞）")
                else:
                    cause = f"端点 {fp} 半开探测成功，熔断恢复（阶梯已清零）"
                self._emit("routing", "warning", model, None,
                           ev.get("code") or "pool_breaker_event", cause,
                           f"pool={model}")
            summary = pools_mod.build_pool_summary(
                out, pool_name=model, protocol=protocol,
                config_revision=pools_revision,   # S5b #2：快照代 revision
                requested_model=(acct_requested_display
                                 if acct_original_model
                                 else _sanitize_acct_text(model)),
                candidates=candidates)
            usage = out.usage or {}
            upstream = f"pool:{out.candidate_id}" if out.candidate_id else f"pool:{model}"
            # A-PS3（R-T9-2，IF 终审 #15 同构）：请求账 model 列记物理目标——
            # by_model 聚合与冷却归因按物理模型；逻辑池名保留在既有池字段
            #（pool_summary.requested_model / upstream=pool:<candidate_id>）。
            # AF 无独立 cloud_provider 列 → 云候选以 provider/model_id 入列
            #（与选择器 cloud_models 同形），local 候选记引擎 model_name；
            # 无 admitted 候选（pool_unavailable）回落逻辑池名（IF
            # _send_pool_error_* 同构，物理身份无从谈起）。
            # S4 入口 2（S4 安全评审收口）：路径前缀入口账目 model 列同取可信
            # 物理目标（final_target 同维）——客户端原请求 model 名只作净化
            # 展示字段进 pool_summary.requested_model，不再入账 model 列。
            phys = out.physical_model or model
            if out.cloud_provider and out.physical_model:
                phys = f"{out.cloud_provider}/{out.physical_model}"
            if out.ok:
                self._record(acct_route, _acct_model(phys), upstream,
                             out.status or 200, _ms(t0),
                             len(body), int(usage.get("sent", 0)), None,
                             ttft_ms=out.ttft_ms,
                             tokens_in=int(usage.get("tokens_in", 0)),
                             tokens_in_cached=int(usage.get("tokens_in_cached", 0)),
                             tokens_out=int(usage.get("tokens_out", 0)),
                             pool_summary=summary,
                             provider=out.cloud_provider)
                return
            if out.committed:
                # §6.4：已提交（含流中断）——客户端已收字节，不再写错误信封
                self._record(acct_route, _acct_model(phys), upstream,
                             out.status if out.status is not None else 200,
                             _ms(t0), len(body), int(usage.get("sent", 0)),
                             out.error or "committed_error", pool_summary=summary,
                             provider=out.cloud_provider)
                return
            # 未提交失败 → 结构化错误信封（客户端未收任何字节）。
            # A-PS1/A-PS2：pool_unavailable 走池契约（503 + Retry-After + 协议
            # 信封）；动作表终态（非回退类终止）固定文案 + 协议信封（IF
            # _finish_outcome_* 同构——上游错误体原文不回传客户端，C1）。
            if out.status is None:
                self._record(acct_route, _acct_model(model), upstream, 503,
                             _ms(t0), len(body), 0,
                             "pool_unavailable", pool_summary=summary)
                self._pool_error_json(path, 503, "pool_unavailable", model,
                                      message=f"All targets failed for {model}")
                return
            status = out.status
            self._record(acct_route, _acct_model(phys), upstream, status,
                         _ms(t0), len(body), 0,
                         None, pool_summary=summary,
                         provider=out.cloud_provider)
            detail_msg = f"upstream returned HTTP {status}"
            if path == ANTHROPIC_MESSAGES:
                self._json(status, {"type": "error", "error": {
                    "type": _POOL_UPSTREAM_STATUS_TYPES.get(status, "api_error"),
                    "message": detail_msg}})
            else:
                self._err_json(status, {"error": detail_msg,
                                        "status": out.error_code
                                        or "upstream_error"})


        def _handle_put_engines(self, body: bytes) -> None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            expected = payload.get("expected_revision")
            if not isinstance(expected, int) or isinstance(expected, bool):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["expected_revision must be an integer"]})
                return
            issues = _validate_engines(payload.get("engines"))
            # D4 裁决（#92；ledger S5）：engine×profile 跨源同名硬写禁已删除
            # ——local/<m> 寻址消解；引擎域内唯一（M1）与 fabric- 写禁保留。
            if not issues:
                # 块4 评审 I3：fabric- 池名空间写禁。
                issues = _fabric_namespace_conflicts(payload.get("engines"), "engine")
            if issues:
                self._json(400, {"error": "invalid_config", "issues": issues})
                return
            old_engines = config.read_engines(root)["engines"]
            try:
                revision = config.write_engines(root, payload["engines"], expected)
            except config.RevisionConflict as exc:
                self._json(409, {"error": "revision_conflict",
                                 "current_revision": exc.current_revision})
                return
            # 块5a T4：配置变更不自动重启——owned 引擎声明被改 → 漂移诊断事件
            # （漂移可见；实发继续按旧进程直至显式 stop/start，A08 语义对齐）
            for eid, new_spec in payload["engines"].items():
                old_spec = old_engines.get(eid)
                if old_spec is None or old_spec == new_spec:
                    continue
                try:
                    kind, _ = mgr.classify(eid, old_spec)
                except Exception:  # noqa: BLE001 — 探针失败不影响配置写
                    continue
                if kind == "owned":
                    self._emit("config", "info", None, 200,
                               "engine_spec_drift（声明与运行态漂移，重启前按旧进程实发）",
                               "配置写不触发自动重启（块5a T4 语义显式化）",
                               f"engine={eid}")
            # 评审 F-1：对称遍历——声明被删除的 owned 引擎同属漂移（最危险形态：
            # 操作者以为引擎已不存在，进程还在跑）。漏发即「漂移可见」承诺失效。
            for eid, old_spec in old_engines.items():
                if eid in payload["engines"]:
                    continue
                try:
                    kind, _ = mgr.classify(eid, old_spec)
                except Exception:  # noqa: BLE001 — 探针失败不影响配置写
                    continue
                if kind == "owned":
                    self._emit("config", "info", None, 200,
                               "engine_spec_removed_drift（声明已删除而引擎仍运行，重启前按旧进程实发）",
                               "配置写不触发自动重启（块5a T4 语义显式化）",
                               f"engine={eid}")
            self._json(200, {"revision": revision})

        # ---------- 引擎生命周期（③-2 Task 3） ----------
        _ENGINE_ACTIONS = ("start", "stop", "restart", "sleep", "wake", "adopt")  # Q04 D1 增 restart

        def _eng_call(self, fn) -> None:
            try:
                self._json(200, fn())
            except engine_mod.EngineOpError as exc:
                self._json(exc.http, {"error": exc.code, "detail": exc.detail, **exc.extra})
                if exc.http == 409:
                    # 管理面真实 409（生命周期互斥拒绝）也入异常账（终审 Important）
                    self._emit("config", "info", None, 409,
                               f"{exc.code}（生命周期操作并发冲突，稍后重试）",
                               "管理面并发持有生命周期互斥", exc.detail)

        def _handle_engine_action(self, path: str) -> None:
            parts = path.split("/")  # /admin/engines/<id>/<action>
            if len(parts) != 5 or parts[4] not in self._ENGINE_ACTIONS:
                self._json(404, {"error": "not_found", "path": path})
                return
            eid, action = parts[3], parts[4]
            engines_cfg = config.read_engines(root)["engines"]
            spec = engines_cfg.get(eid)
            if spec is None:
                self._json(404, {"error": "no_such_engine", "engine": eid})
                return
            self._eng_call(lambda: getattr(mgr, action)(eid, spec))

        def _reconcile_with_packs(self) -> dict:
            """块5a T3：reconcile 同时收敛孤儿卸载（removing 记录无 worker）。"""
            out = mgr.reconcile(config.read_engines(root)["engines"])
            out["actions"] = (out.get("actions") or []) + \
                packs_mod.converge_orphan_uninstalls(root, mgr)
            return out

        def _handle_engines_switch(self, body: bytes) -> None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid_json"})
                return
            target = payload.get("target")
            if not isinstance(target, str) or not target:
                self._json(400, {"error": "invalid_config",
                                 "issues": ["target must be an engine id or \"idle\""]})
                return
            self._eng_call(lambda: mgr.switch(target, config.read_engines(root)["engines"]))

        # ---------- P4 部署向导：search 代理（W3；no-store + 错误归一） ----------
        def _handle_deploy_search(self) -> None:
            qs = parse_qs(urlsplit(self.path).query)
            q = qs.get("q", [""])[0]
            try:
                page = int(qs.get("page", ["1"])[0])
            except ValueError:
                self._json(400, {"error": "invalid page", "code": "invalid_request"},
                           headers={"Cache-Control": "no-store"})
                return
            result = deploy_wizard_mod.search_models(q=q, page=page)
            code = 400 if result.get("code") == "invalid_request" \
                else (502 if result.get("code") == "search_failed" else 200)
            self._json(code, result, headers={"Cache-Control": "no-store"})

        # ---------- 请求日志查询 ----------
        def _handle_requests_list(self) -> None:
            qs = parse_qs(urlsplit(self.path).query)
            try:
                limit = int(qs.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            limit = max(1, min(limit, 500))
            rows = log.recent(limit)
            # S3e-2（安全评审六批 #2，收窄 S3c-3 初版）：受限行改**显式白
            # 名单**——身份字段（model/upstream/provider/key_name）与原始
            # pool_summary 一律留在 detail 门内（含 console：无凭据明细为
            # 降级态，接钥匙面=S7 事项）；行骨架（ts/route/status/耗时/
            # 字节/tokens 计数面）保留。
            if not self._telemetry_detail_allowed():
                rows = [{k: v for k, v in row.items()
                         if k in _REQUESTS_ROW_SAFE_FIELDS} for row in rows]
                self._json(200, {"requests": rows,
                                 "restricted_sections": ["requests.detail"]},
                           headers={"Cache-Control": "no-store"})
                return
            # S3c-1 同理据：本路由自 S3c-3 起为凭据差异化响应——两态同加
            # no-store（privileged 响应可缓存即旁路面）。
            self._json(200, {"requests": rows},
                       headers={"Cache-Control": "no-store"})

        # ---------- 云端块（0.1.5 P1）：/admin/cloud IF 契约原样 ----------
        def _cloud_body(self) -> dict:
            data = cloud_mod.read_cloud(root)
            return {"providers": data["providers"], "retired_aliases": data["retired_aliases"],
                    "revision": data["revision"]}

        def _cloud_mutate(self, fn) -> None:
            """读-改-写（进程内 CAS 重试；gateway.lock 保证跨进程单写者）。"""
            last: Exception | None = None
            for _ in range(3):
                body = self._cloud_body()
                fn(body)
                try:
                    cloud_mod.write_cloud(root, {"providers": body["providers"],
                                                 "retired_aliases": body["retired_aliases"]},
                                          body["revision"])
                    return
                except config.RevisionConflict as exc:
                    last = exc
            raise RuntimeError(f"cloud config CAS retry exhausted: {last}")

        def _cloud_view(self) -> dict:
            body = self._cloud_body()
            return cloud_mod.serialize_providers(
                body["providers"], cloud_mod.secrets_all(root),
                _cloud_candidates, _cloud_last_discovery[0])

        def _cloud_key(self, rec: dict) -> str:
            env_name = rec.get("key_env_var") or ""
            if not env_name:
                return ""
            return cloud_mod.secrets_get(root, env_name) or os.environ.get(env_name) or ""

        # ---------- 块10 O4 S3：账号池选号注入 ----------

        def _cloud_oauth_pick(self, provider_name: str) -> dict | None:
            """S3 选号（注入层内部，R-O4-1）：该 provider 未冷却未过期账号
            按余量降序取一（quota_hints 由 S4 余量视图供给——Codex 窗口
            remaining）；无候选 → None。oauth/quota 域故障（账号文件损坏等）
            fail-open 回静态 key——选号面不阻断云转发。"""
            try:
                hints = _quota_store.hints(provider_name)
            except Exception:  # noqa: BLE001 — hints 故障按无数据
                hints = None
            try:
                return quota_mod.select_account(root, provider_name,
                                                ledger=_oauth_ledger,
                                                quota_hints=hints)
            except Exception as exc:  # noqa: BLE001 — oauth 域故障不拦云转发
                # S6b-3：fail-open 行为不变（回退静态 key），异常账发射使
                # 降级可观测——detail 只含异常类型名（不透传异常文本）
                self._emit("cloud", "warning", None, None,
                           "oauth_selector_fallback",
                           "OAuth 选号器故障，已回退静态 key（检查账号文件）",
                           f"selector_error={type(exc).__name__}")
                return None

        def _cloud_credential(self, provider_name: str,
                              rec: dict) -> tuple[str, str | None]:
            """S3 注入点（cloud 转发凭据唯一入口，直路/池路径同面调用）：
            OAuth 账号池有可用账号时其 access_token **替换**静态 api_key 注入
            （D2 双凭据）；无号 → 静态 key 既有语义不变（不制造新错误码）。
            返回 (credential, oauth_account_id|None)。"""
            picked = self._cloud_oauth_pick(provider_name)
            if picked is not None:
                return picked["access_token"], picked["account_id"]
            return self._cloud_key(rec), None

        @staticmethod
        def _set_auth_header(headers: dict, bridge, path: str,
                             credential: str,
                             anthropic_auth: str | None = None) -> None:
            """S3 切号：按转发形态改写凭据头——Q03 #21 起为四站单写口薄委托
            （cloud.apply_upstream_auth；scheme=本请求目标 record 的
            auth_scheme，缺省 x-api-key=现行为逐字节不变——bearer 时切号
            改写不再把 Bearer 回写成 x-api-key）。"""
            cloud_mod.apply_upstream_auth(headers, bridge,
                                          path == ANTHROPIC_MESSAGES,
                                          credential, anthropic_auth)

        # ---------- 块10 O4 S2：OAuth 管理面 ----------

        def _handle_oauth_login(self, body: bytes) -> None:
            payload = self._cloud_parse(body) or {}
            provider = payload.get("provider") or oauth_mod.CODEX_PROVIDER
            if provider != oauth_mod.CODEX_PROVIDER:
                # ledger 非目标：首期仅 Codex
                self._json(400, {"error": "unsupported_provider",
                                 "provider": provider})
                return
            scope = payload.get("scope")
            try:
                flow = oauth_mod.start_device_flow(
                    root, provider=provider,
                    scope=scope if isinstance(scope, str) and scope
                    else oauth_mod.CODEX_DEFAULT_SCOPE)
            except oauth_mod.OAuthError as exc:
                # message 已脱敏（R-O4-2）；端点不可达按上游错误面出 502
                self._json(502, {"error": "oauth_upstream_error",
                                 "detail": str(exc)})
                return
            self._json(200, flow, headers={"Cache-Control": "no-store"})

        def _handle_oauth_login_status(self, flow_id: str) -> None:
            try:
                state = oauth_mod.poll_device_flow(root, flow_id)
            except oauth_mod.OAuthError:
                self._json(404, {"error": "unknown_flow"})
                return
            except Exception:  # noqa: BLE001 — 端点异常不炸管理面（脱敏）
                self._json(502, {"error": "oauth_upstream_error"})
                return
            self._json(200, state, headers={"Cache-Control": "no-store"})

        def _handle_oauth_delete(self, account_id: str) -> None:
            try:
                out = oauth_mod.revoke_account(root, account_id)
            except ValueError:
                self._json(400, {"error": "invalid_account_id"})
                return
            except oauth_mod.OAuthError:
                self._json(404, {"error": "unknown_account"})
                return
            self._json(200, out)

        @staticmethod
        def _cloud_parse(body: bytes) -> dict | None:
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                return None
            return payload if isinstance(payload, dict) else None

        def _handle_cloud_add(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            api_key = payload.get("api_key")
            if not isinstance(api_key, str) or not api_key:
                self._json(400, {"error": "api_key_required", "kind": "probe"})
                return
            presets = cloud_mod.load_presets(root)
            if "preset" in payload:
                preset_id = payload.get("preset")
                preset = presets.get(preset_id) if isinstance(preset_id, str) else None
                if preset is None:
                    self._json(400, {"error": "unknown_preset", "preset": preset_id})
                    return
                name = preset_id
                rec = {"preset_id": preset_id,
                       "display_name": preset.get("display_name"),
                       "openai_base": preset.get("openai_base"),
                       "anthropic_base": preset.get("anthropic_base"),
                       "timeout": preset.get("timeout", 600),
                       "enabled": True,
                       "discovery_enabled": bool(preset.get("discovery", True)),
                       "key_env_var": preset.get("env_var") or cloud_mod.env_key_for_provider(name)}
            else:
                name = payload.get("name")
                if not isinstance(name, str) or not name:
                    self._json(400, {"error": "missing_name"})
                    return
                # 终审 C3：provider 名白名单（charset 保证 env 槽名合法且可往返）
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
                    self._json(400, {"error": "invalid_name",
                                     "detail": "provider 名只允许字母数字与 - _（≤64 字符）"})
                    return
                for attr in ("openai_base", "anthropic_base"):
                    v = payload.get(attr)
                    if v is not None and (not isinstance(v, str)
                                          or not v.startswith(("http://", "https://"))):
                        self._json(400, {"error": "invalid_base", "detail": attr})
                        return
                # Q03 #21 契约①：anthropic_auth 枚举 fail-closed（缺省不落字段）
                if payload.get("anthropic_auth") is not None:
                    try:
                        cloud_mod.normalise_anthropic_auth(payload["anthropic_auth"])
                    except ValueError as exc:
                        self._json(400, {"error": "invalid_config",
                                         "issues": [str(exc)]})
                        return
                rec = {"openai_base": payload.get("openai_base"),
                       "anthropic_base": payload.get("anthropic_base"),
                       "timeout": payload.get("timeout", 600),
                       "enabled": payload.get("enabled", True),
                       "discovery_enabled": payload.get("discovery_enabled", True),
                       "discovery_interval": payload.get("discovery_interval", 3600),
                       "include_pattern": payload.get("include_pattern"),
                       "key_env_var": cloud_mod.env_key_for_provider(name)}
                if payload.get("anthropic_auth") is not None:
                    rec["anthropic_auth"] = payload["anthropic_auth"]
            if name in self._cloud_body()["providers"]:
                self._json(400, {"error": "duplicate_provider", "provider": name})
                return
            env_name = rec["key_env_var"]
            # 终审 C3：env 槽独占——两个 provider 名归一化到同一环境变量时后者拒绝
            # （否则第二家 secrets_set 会静默覆盖第一家的凭据）
            holder = next((p2 for p2, r2 in self._cloud_body()["providers"].items()
                           if r2.get("key_env_var") == env_name and p2 != name), None)
            if holder is not None:
                self._json(400, {"error": "secret_slot_conflict", "provider": name,
                                 "detail": f"密钥环境槽 {env_name} 已被 provider {holder} 占用"})
                return
            old_secret = cloud_mod.secrets_get(root, env_name) if env_name else None
            if env_name:
                # 先写 secret 后落配置（IF 顺序）：secret 写失败 → 配置不动
                try:
                    cloud_mod.secrets_set(root, env_name, api_key)
                except config.SecretTemplateError as exc:
                    # H1（0.1.31 C3）：模板形态精判 400（先于泛 ValueError）
                    self._json(400, {"error": "invalid_secret_template",
                                     "detail": str(exc)})
                    return
                except ValueError as exc:
                    self._json(400, {"error": "invalid_secret", "detail": str(exc)})
                    return

            def mutate(b: dict) -> None:
                if name in b["providers"]:  # 竞态后查：回滚本轮 secret 写
                    if old_secret is None:
                        cloud_mod.secrets_delete(root, env_name)
                    else:
                        cloud_mod.secrets_set(root, env_name, old_secret)
                    raise _CloudHttpError(400, {"error": "duplicate_provider", "provider": name})
                b["providers"][name] = rec

            try:
                self._cloud_mutate(mutate)
            except _CloudHttpError as exc:
                self._json(exc.http, exc.payload)
                return
            except RuntimeError:
                self._json(500, {"error": "save_failed"})
                return
            self._json(200, {"status": "added", "provider": name})

        def _handle_cloud_delete(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            name = payload.get("name")
            found: dict | None = None

            def mutate(b: dict) -> None:
                nonlocal found
                rec = b["providers"].pop(name, None) if isinstance(name, str) else None
                if rec is not None:
                    found = rec
                    if rec.get("aliases"):
                        b["retired_aliases"].setdefault(name, {}).update(rec["aliases"])

            try:
                self._cloud_mutate(mutate)
            except RuntimeError:
                self._json(500, {"error": "save_failed"})
                return
            if found is None:
                self._json(404, {"error": "no_such_provider", "provider": name})
                return
            # P1 剪裁：AF 模型池尚无云端候选（kind=cloud），池级联清空为诚实零值（台账记）
            self._json(200, {"status": "deleted", "provider": name,
                             "pool_candidates_purged": 0, "pool_revision": None,
                             "pool_purge_error": None})

        def _handle_cloud_discover(self, body: bytes) -> None:
            payload = self._cloud_parse(body) or {}
            providers = self._cloud_body()["providers"]
            only = payload.get("provider")
            results: list[dict] = []
            errors: list[str] = []
            for name, rec in providers.items():
                if only and name != only:
                    continue
                if not rec.get("enabled", True) or not rec.get("discovery_enabled", True):
                    continue
                base = rec.get("openai_base")
                if not base:
                    continue
                # 审计 D1（2026-12-15）：列模型路径经 upstream_face_path 归一——
                # 裸 base（尾段无 /v1，如 https://host/maas-api）此前裸拼 /models
                # → 上游 404（刷新模型失败）；尾 /v1 base 钉不双写前缀。
                url = cloud_mod.upstream_face_path(base, "/models")
                headers = {"Authorization": f"Bearer {self._cloud_key(rec)}"}
                try:
                    with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                                timeout=min(rec.get("timeout", 600), 30)) as r:
                        ids = [m.get("id") for m in (json.loads(r.read()).get("data") or [])
                               if isinstance(m, dict) and m.get("id")]
                except Exception as exc:
                    errors.append(f"{name}: {exc}")
                    continue
                pat = rec.get("include_pattern")
                if pat:
                    ids = [i for i in ids if fnmatch.fnmatch(i, pat)]
                _cloud_candidates[name] = ids
                now = int(time.time())
                # 终审 I-E9：线形状对齐 CloudDiscoverResponse——cloud_models=计数，
                # models=行数组（id/provider/openai/anthropic/discovered_at）
                results.extend({"id": i, "provider": name,
                                "openai": True,
                                # A1b：能力声明不再从 anthropic_base URL 推导——
                                # OpenAI-only provider 经网关桥也能服务 anthropic 入口
                                "anthropic": True,
                                "discovered_at": now}
                               for i in ids)
            _cloud_last_discovery[0] = config.now_iso()
            resp: dict = {"status": "ok", "cloud_models": len(results),
                          "models": results}
            if errors:
                resp["status"] = "error" if not results else "partial"
                resp["error"] = "; ".join(errors)
            self._json(200, resp)

        def _handle_cloud_test(self, body: bytes) -> None:
            payload = self._cloud_parse(body) or {}
            url = payload.get("url") or ""
            protocol = payload.get("protocol") or "openai"
            if protocol not in ("openai", "anthropic"):
                self._json(400, {"error": "invalid_protocol", "protocol": protocol})
                return
            # 终审 I-E6：未带 probe_model → listing-only（onboarding 连通性不猜补全模型）
            try:
                result = cloud_mod.probe(url, payload.get("api_key") or "", protocol,
                                         payload.get("probe_model") or None)
            except Exception as exc:  # 探针永不抛（IF 语义：响应永不 throw）
                result = {"status": "error", "pass": False, "message": str(exc)}
            self._json(200, {"status": result["status"], "pass": result["pass"],
                             "protocol": protocol, "url": url,
                             "http_status": result.get("http_status"),
                             "model_count": result.get("model_count", 0),
                             "message": result.get("message", "")})

        def _handle_cloud_provider_test(self, body: bytes) -> None:
            payload = self._cloud_parse(body) or {}
            name = payload.get("name") or payload.get("provider")
            rec = self._cloud_body()["providers"].get(name)
            if rec is None:
                self._json(404, {"error": "no_such_provider", "provider": name})
                return
            key = self._cloud_key(rec)
            results = []
            probe_model = _cloud_probe_model(rec, payload)
            timeout = min(rec.get("timeout", 600), 60)
            if rec.get("openai_base"):
                results.append(dict(cloud_mod.probe(rec["openai_base"], key, "openai",
                                                    probe_model, timeout), base="openai"))
            if rec.get("anthropic_base"):
                results.append(dict(cloud_mod.probe(
                    rec["anthropic_base"], key, "anthropic",
                    probe_model, timeout,
                    anthropic_auth=rec.get("anthropic_auth")), base="anthropic"))
            if not results:
                results = [{"status": "error", "pass": False, "message": "未配置任何 base",
                            "grade": "unconfigured"}]
            # 0.1.29 F10：总体分级（all(pass) 不再是唯一呈现面——429≠正常）
            grades = [r.get("grade", "error") for r in results]
            if not grades:
                overall = "unconfigured"
            elif all(g == "available" for g in grades):
                overall = "available"
            elif any(g == "available" for g in grades):
                overall = "partial"
            elif all(g in ("unverified_inference", "unconfigured") for g in grades):
                overall = "unconfigured" if all(g == "unconfigured" for g in grades) else "unverified"
            elif any(g == "limited" for g in grades):
                overall = "limited"
            else:
                overall = "unavailable"
            self._json(200, {"provider": name, "key_set": bool(key), "results": results,
                             "ok": all(r["pass"] for r in results), "overall": overall})

        _SPEC_ATTRS = (("supports_vision", bool), ("supports_tools", bool),
                       ("context_window", int), ("max_output_tokens", int),
                       ("price_input", float), ("price_output", float))

        def _handle_cloud_provider_models(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            name = payload.get("provider")
            action = payload.get("action")
            model = payload.get("model")
            if action not in ("enable", "disable", "add", "remove", "tag"):
                self._json(400, {"error": "invalid_action", "action": action})
                return
            if not isinstance(model, str) or not model:
                self._json(400, {"error": "invalid_model"})
                return

            def mutate(b: dict) -> None:
                rec = b["providers"].get(name)
                if rec is None:
                    raise _CloudHttpError(404, {"error": "no_such_provider", "provider": name})
                specs = rec.setdefault("model_specs", {})
                if action == "enable":
                    em = rec.setdefault("enabled_models", [])
                    if model not in em:
                        em.append(model)
                elif action == "disable":
                    rec["enabled_models"] = [m for m in rec.get("enabled_models") or [] if m != model]
                elif action == "add":
                    spec: dict = {"model_id": model, "manual": True}
                    for attr, cast in self._SPEC_ATTRS:
                        if attr not in payload:
                            continue
                        v = payload[attr]
                        if cast is bool:
                            if isinstance(v, bool):
                                spec[attr] = v
                        elif isinstance(v, (int, float)) and not isinstance(v, bool):
                            spec[attr] = cast(v)
                    specs[model] = spec
                elif action == "remove":
                    spec = specs.get(model)
                    if spec is None:
                        raise _CloudHttpError(404, {"error": "model_not_found", "model": model})
                    if not spec.get("manual"):
                        raise _CloudHttpError(400, {"error": "not_manual", "model": model})
                    del specs[model]
                elif action == "tag":
                    spec = specs.setdefault(model, {"model_id": model, "manual": True})
                    for attr in ("supports_vision", "supports_tools"):
                        if attr in payload:
                            spec[attr] = bool(payload[attr])

            try:
                self._cloud_mutate(mutate)
            except _CloudHttpError as exc:
                self._json(exc.http, exc.payload)
                return
            except RuntimeError:
                self._json(500, {"error": "save_failed"})
                return
            rec = self._cloud_body()["providers"][name]
            self._json(200, {"status": "ok", "provider": name, "model": model, "action": action,
                             "routable_count": len(cloud_mod.floor_models(rec))})

        def _handle_cloud_provider_update(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            # H2（0.1.31 C2，Mac M1 实证）：未知字段 fail-closed——此前
            # 白名单外字段静默 no-op 回 200（IF 时代字段名 replace_key/
            # new_key 假成功），契约错误必须显性暴露。
            _known = {"name", "expected_config_fingerprint", "enabled",
                      "display_name", "timeout", "discovery_enabled",
                      "discovery_interval", "openai_base", "anthropic_base",
                      "anthropic_auth",
                      "include_pattern", "key_action", "api_key", "probe_model"}
            unknown = sorted(set(payload) - _known)
            if unknown:
                self._json(400, {"error": "unknown_field", "fields": unknown})
                return
            name = payload.get("name")
            body_now = self._cloud_body()
            rec = body_now["providers"].get(name)
            if rec is None:
                self._json(404, {"error": "no_such_provider", "provider": name})
                return
            current_fp = cloud_mod.provider_fingerprint(rec)
            if payload.get("expected_config_fingerprint") != current_fp:
                self._json(409, {"error": "config_conflict", "config_fingerprint": current_fp})
                return
            if "enabled" in payload and not isinstance(payload["enabled"], bool):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["enabled must be a boolean"]})
                return
            for attr in ("openai_base", "anthropic_base"):
                v = payload.get(attr)
                if v is not None and (not isinstance(v, str)
                                      or not v.startswith(("http://", "https://"))):
                    self._json(400, {"error": "invalid_base", "detail": attr})
                    return
            # Q03 #21 契约①：anthropic_auth 枚举 fail-closed（缺省 x-api-key）
            if "anthropic_auth" in payload:
                try:
                    cloud_mod.normalise_anthropic_auth(payload["anthropic_auth"])
                except ValueError as exc:
                    self._json(400, {"error": "invalid_config",
                                     "issues": [str(exc)]})
                    return
            # 终审 I-E7：enabled 入白名单（此前被静默丢弃）
            changes = {attr: payload[attr] for attr in
                       ("display_name", "timeout", "discovery_enabled", "discovery_interval",
                        "openai_base", "anthropic_base", "anthropic_auth",
                        "include_pattern", "enabled")
                       if attr in payload and payload[attr] != rec.get(attr)}
            base_changed = any(a in changes for a in ("openai_base", "anthropic_base"))
            key_action = payload.get("key_action") or "keep"
            if key_action not in ("keep", "replace", "none"):
                self._json(400, {"error": "invalid_config",
                                 "issues": ["key_action 须为 keep|replace|none"]})
                return
            replace_key = key_action == "replace"
            clear_key = key_action == "none"
            new_key = payload.get("api_key")
            if replace_key:
                if not isinstance(new_key, str) or not new_key:
                    self._json(400, {"error": "api_key_required", "kind": "probe"})
                    return
                if "${" in new_key:
                    # H1（0.1.31 C3）：模板形态 probe 前 fail-fast（不发网）
                    self._json(400, {"error": "invalid_secret_template",
                                     "detail": "secret 值含 ${ 模板形态"
                                               "（IF 代模板串，AF 不解析）——"
                                               "请写入明文密值或在 IF 侧展开后再录入"})
                    return
                if cloud_mod.key_source_of(rec, cloud_mod.secrets_all(root)) == "external":
                    self._json(400, {"error": "external_key_managed", "kind": "probe",
                                     "detail": "key 由环境变量管理（secrets 未接管），请经环境侧更换"})
                    return
            if clear_key:
                if not rec.get("key_env_var"):
                    clear_key = False  # 无 key 槽：置空即无操作
                elif cloud_mod.key_source_of(rec, cloud_mod.secrets_all(root)) == "external":
                    self._json(400, {"error": "external_key_managed", "kind": "probe",
                                     "detail": "key 由环境变量管理，网关侧无 secret 可置空"})
                    return

            # 拟应用密钥（写后视角，终审 C1）：replace → 新值；none → 环境回退
            # （secrets 移除后 provider 实际会用的值）；keep → 现值
            def eff_key() -> str:
                if replace_key:
                    return new_key
                env_name = rec.get("key_env_var") or ""
                if clear_key:
                    return os.environ.get(env_name, "") if env_name else ""
                return self._cloud_key(rec)

            # 终审 C1 门禁：换域 + 沿用旧 Key + 旧 Key 在管 → 旧凭据绝不自动发往新域
            # 块13 #3（评审定见：removal-only 只放行该形态）：纯端点移除豁免——
            # 门禁防的是「旧凭据发往新域」，移除不产生新域（无泄漏向量）；
            # external key（_cloud_key env 回退）+ 移除原三路径全 400 死锁
            # （O5 已知限制③）。混合形态（一移除一重指向）不豁免（保守）。
            removal_only = all(
                not changes.get(a)
                for a in ("openai_base", "anthropic_base") if a in changes)
            if (base_changed and key_action == "keep" and self._cloud_key(rec)
                    and not removal_only):
                self._json(400, {"error": "destination_key_unconfirmed", "kind": "probe",
                                 "message": "换域但沿用旧 Key——旧凭据绝不自动发往新域；"
                                            "请用 key_action=replace 提交新 Key",
                                 "config_fingerprint": current_fp})
                return
            # 探针门：换域/换 key 时对每个受影响目的地用拟应用值探测（任一失败零写入）
            changed_protocols = {a[:-5] for a in ("openai_base", "anthropic_base") if a in changes}
            if replace_key or clear_key:
                changed_protocols |= {p for p in ("openai", "anthropic") if rec.get(f"{p}_base")}
            probe_model = _cloud_probe_model(rec, payload)
            timeout = min(rec.get("timeout", 600), 60)
            for proto in ("openai", "anthropic"):
                if proto not in changed_protocols:
                    continue
                post_base = changes.get(f"{proto}_base", rec.get(f"{proto}_base"))
                if not post_base:
                    continue
                result = cloud_mod.probe(post_base, eff_key(), proto, probe_model,
                                         timeout=timeout)
                if not cloud_mod.probe_passes_for_update(result):
                    self._json(400, {"error": "probe_failed", "kind": "probe",
                                     "probe": result, "protocol": proto,
                                     "config_fingerprint": current_fp})
                    return
            if replace_key and rec.get("key_env_var"):
                try:
                    cloud_mod.secrets_set(root, rec["key_env_var"], new_key)
                except config.SecretTemplateError as exc:
                    # H1（0.1.31 C3）：换键路径同门精判——此处 CAS 未提交，
                    # 400 零副作用（probe 只读在前）
                    self._json(400, {"error": "invalid_secret_template",
                                     "detail": str(exc)})
                    return
            if clear_key and rec.get("key_env_var"):
                cloud_mod.secrets_delete(root, rec["key_env_var"])

            def mutate(b: dict) -> None:
                r = b["providers"].get(name)
                if r is None:
                    raise _CloudHttpError(404, {"error": "no_such_provider", "provider": name})
                # 终审 I-B：指纹在提交闭包内重查（预检查与写入间不设窗）
                fp_now = cloud_mod.provider_fingerprint(r)
                if fp_now != current_fp:
                    raise _CloudHttpError(409, {"error": "config_conflict",
                                                "config_fingerprint": fp_now})
                r.update(changes)

            try:
                self._cloud_mutate(mutate)
            except _CloudHttpError as exc:
                self._json(exc.http, exc.payload)
                return
            except RuntimeError:
                self._json(500, {"error": "save_failed"})
                return
            new_fp = cloud_mod.provider_fingerprint(self._cloud_body()["providers"][name])
            self._json(200, {"status": "updated", "provider": name,
                             "config_fingerprint": new_fp})

        def _handle_cloud_provider_alias(self, body: bytes) -> None:
            payload = self._cloud_parse(body)
            if payload is None:
                self._json(400, {"error": "invalid_json"})
                return
            name = payload.get("provider")
            model_id = payload.get("model_id")
            alias = payload.get("alias")
            body_now = self._cloud_body()
            rec = body_now["providers"].get(name)
            if rec is None:
                self._json(404, {"error": "no_such_provider", "provider": name})
                return
            current_fp = cloud_mod.provider_fingerprint(rec)
            if payload.get("expected_config_fingerprint") != current_fp:
                self._json(409, {"error": "config_conflict", "config_fingerprint": current_fp})
                return
            status: str
            if not alias:  # 空别名 = 移除该模型行（幂等）
                had = model_id in (rec.get("aliases") or {}).values()
                status = "removed" if had else "not_set"

                def mutate(b: dict) -> None:
                    r = b["providers"].get(name)
                    if r is None:
                        raise _CloudHttpError(404, {"error": "no_such_provider",
                                                    "provider": name})
                    _fp_now = cloud_mod.provider_fingerprint(r)
                    if _fp_now != current_fp:
                        raise _CloudHttpError(409, {"error": "config_conflict",
                                                    "config_fingerprint": _fp_now})
                    r["aliases"] = {a: m for a, m in (r.get("aliases") or {}).items()
                                    if m != model_id}
            else:
                floor = cloud_mod.floor_models(rec)
                if model_id not in floor:
                    self._json(400, {"error": "model_not_routable", "model": model_id})
                    return
                all_providers = body_now["providers"]
                local_names = {m for s in config.read_engines(root)["engines"].values()
                               for m in s.get("models", [])}
                local_names |= {m for s in config.read_profiles(root)["profiles"].values()
                                for m in s.get("models", [])}
                other_aliases = {a for p in all_providers.values()
                                 for a in (p.get("aliases") or {})}
                other_aliases -= {a for a, m in (rec.get("aliases") or {}).items()
                                  if m == model_id}
                retired = {a for m in body_now["retired_aliases"].values()
                           for a in m}
                # 终审 I-E8：显式重设与退役条目同名 = 用户确认（契约），放行并出退役区；
                # 其余退役名仍拒绝
                reason = cloud_mod.validate_alias(
                    alias, local_names=local_names, pool_names=set(),
                    provider_floor=set(floor), other_aliases=other_aliases,
                    retired_aliases=retired - {alias})
                if reason:
                    self._json(400, {"error": "invalid_alias", "detail": reason})
                    return
                status = "updated"

                def mutate(b: dict) -> None:
                    r = b["providers"].get(name)
                    if r is None:
                        raise _CloudHttpError(404, {"error": "no_such_provider",
                                                    "provider": name})
                    _fp_now = cloud_mod.provider_fingerprint(r)
                    if _fp_now != current_fp:
                        raise _CloudHttpError(409, {"error": "config_conflict",
                                                    "config_fingerprint": _fp_now})
                    # 一行一别名：该 (provider, model_id) 行已有别名时重设即让位
                    r["aliases"] = {a: m for a, m in (r.get("aliases") or {}).items()
                                    if m != model_id}
                    r.setdefault("aliases", {})[alias] = model_id
                    # 显式确认 → 从退役区移除同名条目（不自动复活，须走本端点）
                    ret_for = b["retired_aliases"].get(name)
                    if isinstance(ret_for, dict) and alias in ret_for:
                        ret_for.pop(alias)
                        if not ret_for:
                            b["retired_aliases"].pop(name, None)
            try:
                self._cloud_mutate(mutate)
            except _CloudHttpError as exc:
                self._json(exc.http, exc.payload)
                return
            except RuntimeError:
                self._json(500, {"error": "save_failed"})
                return
            new_fp = cloud_mod.provider_fingerprint(self._cloud_body()["providers"][name])
            self._json(200, {"status": status, "provider": name, "model_id": model_id,
                             "config_fingerprint": new_fp})

        # ---------- 双协议推理代理 ----------
        def _handle_inference(self, path: str, *, route: str | None = None,
                              forced_pool: str | None = None) -> None:
            """S4 入口 2（#92 §2.1.3）可选形态：route = 记账 route 列（/pool
            原始入站路径，缺省 = path）；forced_pool = 路径入口锁定的池名
            （归一 fabric-<name>）——请求体 model 名不参与路由。"""
            t0 = time.monotonic()
            # 终审 I-C：审计名逐请求重置——keep-alive 连接上前一请求的 key_name
            # 不得残留到无凭据的后继请求
            self._req_key_name = None
            # S2：responses 出站适配旗标（逐请求重置——keep-alive 同 I-C 则）
            self._resp_mode = False
            req_route = route or path
            body = self._read_body()
            try:
                payload = json.loads(body, object_pairs_hook=_json_pairs_no_dupes)
                model = payload.get("model") if isinstance(payload, dict) else None
            except json.JSONDecodeError:
                # 记账先于响应：HTTP/1.1 + Content-Length 下客户端收到体即继续，
                # 先 _json 后记账会让紧跟的 /api/requests、/api/anomalies 查询读到旧账
                self._record(req_route, None, None, 400, _ms(t0), len(body), 0,
                             "invalid_json")
                self._emit("config", "info", None, 400, "invalid_json",
                           "请求体不是合法 JSON（客户端序列化问题）")
                self._json(400, {"error": "invalid_json"})
                return

            except ValueError:
                # 自动评审 #3：重复成员名（object_pairs_hook raise；JSONDecodeError
                # 先于本分支捕获，此处只剩 hook 的普通 ValueError）——与 invalid_json
                # 同一记账形态，独立原因留审计痕。
                self._record(req_route, None, None, 400, _ms(t0), len(body), 0,
                             "duplicate_json")
                self._emit("config", "info", None, 400, "duplicate_json",
                           "请求体含重复 JSON 成员名（拒绝歧义模型选择子）")
                self._json(400, {"error": "duplicate_json"})
                return

            key = ""
            # 0.1.7 头优先级契约：Authorization 在场（任何形态）→ 仅 Bearer 形有效，
            # 失败不回落 x-api-key（「兜底」只指 Authorization 缺席）；缺席时取首个
            # x-api-key 值为唯一候选（同一钥匙库，Anthropic SDK / ANTHROPIC_API_KEY）。
            # 重复头取首值（get_all[0]：出现顺序有公开文档保证；.get 对重复头的
            # 选取无公开契约），不遍历候选。
            auth = self.headers.get("Authorization")
            if auth is not None:
                if auth.startswith("Bearer "):
                    key = auth[len("Bearer "):].strip()
            else:
                xkey = self.headers.get_all("x-api-key") or []
                key = (xkey[0] if xkey else "").strip()
            # P2（D2/D4）：policy off 跳过鉴权（仍记账）；enabled=false 与过期 key 拒绝。
            # 对外 401 契约不变（invalid_api_key），原因入异常账。
            # 块1 评审收紧：鉴权与路由同一有效代——security/keys/命中解析与
            # 有效上游快照一次锁内读全，401 判定与路由共用这份代（提交不再能
            # 从两读之间楔入半代）。在途请求保持捕获时的目标与凭据。
            with _ADMIN_WRITE_LOCK:
                sec_policy = (config.read_security(root)["security"] or {}).get("policy")
                kentries = config.read_keys(root).get("keys", [])
                # A2：命中比对走 secrets 解析（条目无内联明文；旧形回落 key 字段）
                kmatch = next((e for e in kentries
                               if key and config.key_value(root, e) == key), None)
                view = config.read_effective_upstreams(root)
                # S5b #2：池域快照移入 _handle_pool_inference 单一事务锁
                #（pools+有效上游+engines+cloud 同代读全；派发处不再预读）
            # D5：本请求命中的 key 标识（审计列；name 优先、缺省回落 id——旧条目无 name；
            # 401 无身份行为 NULL，路由后续行沿用）
            self._req_key_name = (kmatch.get("name") or kmatch.get("id")) if kmatch else None
            if sec_policy != "off":
                reject = None
                if kmatch is None:
                    reject = "密钥缺失或不在授权清单（检查 agent 配置的 key）"
                elif kmatch.get("enabled") is False:
                    reject = "密钥已停用（enabled=false）"
                else:
                    exp = _parse_expires_at(kmatch.get("expires_at"))
                    if exp is None and kmatch.get("expires_at") is not None:
                        reject = "密钥过期时间非法（fail-closed）"
                    elif exp is not None and exp <= datetime.now(timezone.utc):
                        reject = "密钥已过期（expires_at）"
                if reject is not None:
                    self._record(req_route, model, None, 401, _ms(t0), len(body),
                                 0, "invalid_api_key")
                    self._emit("auth", "warning", model, 401, "invalid_api_key 拒绝", reject)
                    self._json(401, {"error": "invalid_api_key"})
                    return

            # S2（0.1.19，#92 §2.2.1）：无状态 /v1/responses 入站适配——
            # 状态门禁 fail-closed（网关绝不建会话状态库）+ 请求体映射至
            # Chat Completions（R-O2-2：0.1.19 无原生 responses 目标，
            # responses_native 声明字段预留未用——一律映射）。此后 path
            # 协议面 = chat，复用既有寻址/池选/桥转发与记账；req_route
            # 保持 /v1/responses（记账 route 列 = 真实入站路由）。
            if path == RESPONSES:
                self._resp_mode = True
                reject_state = responses_state_reject(payload)
                if reject_state is not None:
                    self._record(req_route, model, None, 400, _ms(t0),
                                 len(body), 0, "unsupported_stateful_response")
                    self._emit("routing", "warning", model, 400,
                               "unsupported_stateful_response",
                               "responses 状态门禁拒绝（网关无会话状态库，fail-closed）",
                               "去掉 previous_response_id，随请求携带完整 input 重放")
                    self._json(400, _responses_error_envelope(
                        reject_state, code="unsupported_stateful_response"))
                    return
                try:
                    payload = responses_to_chat(payload)
                except (TypeError, ValueError, AttributeError, KeyError):
                    self._record(req_route, model, None, 400, _ms(t0),
                                 len(body), 0, "invalid_request")
                    self._emit("routing", "warning", model, 400,
                               "invalid_request",
                               "/v1/responses 请求体形状非法（入站适配拒收）")
                    self._json(400, _responses_error_envelope(
                        "/v1/responses 请求体形状非法"
                        "（instructions/input/tools 映射拒收）"))
                    return
                body = json.dumps(payload).encode()
                path = CHAT_COMPLETIONS   # 协议分派 = chat（记账 req_route 不变）

            # S4 入口 2（#92 §2.1.3）：路径前缀入口——池由 URL 锁定，先于
            # fabric- 前缀判定（请求体即便写 fabric-* 也不改道：路由唯一
            # 事实源是路径；请求体 model 名原样保留记账）。
            if forced_pool is not None:
                return self._handle_pool_inference(
                    path, forced_pool, payload, body, t0,
                    route=req_route,
                    original_model=model if isinstance(model, str) else None,
                    acct_original_model=True)

            # 块4 T5（R5）：池名分支先于 engine/upstream/cloud 三级——fabric- 前缀
            # 判定最前（命名空间互斥由写校验保证，评审 I3）；S5b #2 池域单一
            # 事务快照在处理器内一次读全。
            if isinstance(model, str) and model.startswith("fabric-"):
                return self._handle_pool_inference(
                    path, model, payload, body, t0, route=req_route,
                    resp_mode=self._resp_mode)

            # D4 对等模型源解析（块7 O1 S5，#92 §2.2.2）：<source>/<model> 显式
            # 寻址 + 裸名确定性解析（本地就绪引擎 > default_route 远程源 > 字典
            # 序首启用源 > cloud 既有解析）；跨源同名不再互斥（D4 裁决行）。
            # 解析只定转发目标，不写任何配置域；无命中 → 既有 404 no_route。
            # bridge 三态（0.1.19 S1 反向桥起）：False=协议匹配直通（原生
            # 短路，仅别名/池改写最小替换）| True=正向桥（Anthropic 入站 ×
            # OpenAI 上游，响应转回 Anthropic 形）| "reverse"=反向桥
            # （OpenAI Chat 入站 × Anthropic 原生上游，响应转回 OpenAI 形）
            bridge = False
            cloud_route = False  # A-B1/A-B3：云分支旗标（显式 UA / 同目标重试）
            req_provider = None  # 块10 O4 S6：provider 归属记账（云端转发）
            # Q03 #21 契约①：目标 record 的 anthropic 面鉴权 scheme（engine
            # 分支用缺省=D1 引擎不入 MaaS 鉴权面；cloud/upstream 分支随 record）
            auth_scheme = "x-api-key"
            engines_cfg = config.read_engines(root)["engines"]
            cproviders = cloud_mod.read_cloud(root)["providers"]
            resolved = self._resolve_direct_target(
                model if isinstance(model, str) else None,
                engines_cfg, view["upstreams"], cproviders)
            if resolved is None:
                self._record(req_route, model, None, 404, _ms(t0), len(body), 0, "no_route")
                self._emit("routing", "warning", model, 404, "no_route",
                           "模型未声明于任何引擎、上游或云端（检查路由配置）")
                self._err_json(404, {"error": "no_route", "model": model})
                return
            eng_id = resolved[1] if resolved[0] == "engine" else None
            if eng_id is not None:
                es = resolved[2]
                # D4 寻址改写：转发模型名 = 引擎声明形（local/<m> → <m>；
                # 记账 model 列保留客户端请求名——与云别名「记账用原名」同则）
                addr_aliased = resolved[3] != model
                if addr_aliased:
                    payload["model"] = resolved[3]
                # E7：能力包卸载在途 → 数据面 503（窗口可见；卸载完成自然 404 化）
                prec = packs_mod.read_state(root)["packs"].get(eng_id)
                if prec and prec.get("stage") == "removing":
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "pack_uninstalling")
                    self._err_json(503, {"error": "pack_uninstalling",
                                         "engine": eng_id})
                    return
                if mgr.switch_target is not None and mgr.switch_target != eng_id:
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_switching")
                    self._emit("routing", "warning", model, 503, "switching（引擎切换进行中）",
                               "模型切换未完成（Retry-After 后重试）", f"engine={eng_id}")
                    self._err_json(503, {"error": "switching", "model": model},
                                   headers={"Retry-After": "30"})
                    return
                try:
                    kind, _ = mgr.classify(eng_id, es)
                except engine_mod.EngineOpError as exc:
                    if exc.http == 409:
                        self._emit("config", "info", model, 409, exc.code,
                                   "生命周期操作并发冲突（操作方为管理面）", f"engine={eng_id}")
                    self._err_json(exc.http, {"error": exc.code,
                                              "detail": exc.detail})
                    return
                if mgr.store.get_sleeping() == eng_id:
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_sleeping")
                    self._emit("routing", "info", model, 503, "engine_sleeping",
                               "引擎处于睡眠态（经控制台 wake 或直接请求唤醒）", f"engine={eng_id}")
                    self._err_json(503, {"error": "engine_sleeping",
                                         "engine": eng_id})
                    return
                if kind == "foreign":
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_foreign")
                    self._emit("routing", "info", model, 503, "engine_foreign",
                               "引擎端口被外部进程持有（AF 不越权处置）", f"engine={eng_id}")
                    self._err_json(503, {"error": "engine_foreign",
                                         "engine": eng_id,
                                         "detail": "端口由非 AF 账本进程持有（只读观测）"})
                    return
                if kind != "owned":
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_unavailable")
                    self._emit("routing", "warning", model, 503, "engine_unavailable",
                               "引擎未启动（控制台启动或检查引擎配置）", f"engine={eng_id}")
                    self._err_json(503, {"error": "engine_unavailable",
                                         "engine": eng_id,
                                         "detail": "引擎未运行（控制台可启动）"})
                    return
                target_id = eng_id
                # S9b-加2：所有权门捕获运行代——准入（request_begin）须同代
                _af_gate_gen = mgr.current_generation(eng_id)
                base_url = f"http://127.0.0.1:{es['port']}"
                eng_key = es.get("api_key") or ""
                # A1b（引擎分支）：引擎无 ingress 声明 → 判定序 1 跳过（gate 不适用）；
                # anthropic_native: true 声明引擎原生说 Anthropic → verbatim 直通
                # （判定序 2），否则 OpenAI-only → 转发前转 OpenAI 形（判定序 3 同款桥）
                if path == ANTHROPIC_MESSAGES and not es.get("anthropic_native"):
                    upstream_body = self._translate_messages_or_none(payload)
                    if upstream_body is None:
                        # 畸形 /v1/messages → 400 Anthropic 信封，不 500（I18）
                        self._record(req_route, model, eng_id, 400, _ms(t0),
                                     len(body), 0, "invalid_request")
                        self._emit("routing", "warning", model, 400,
                                   "invalid_request",
                                   "/v1/messages 请求体形状非法（转换桥拒收）")
                        self._json(400, translate_mod.map_upstream_error(
                            400, b"invalid request body")[1])
                        return
                    upstream_path = CHAT_COMPLETIONS
                    bridge = True
                elif path == CHAT_COMPLETIONS and es.get("anthropic_native"):
                    # 反向桥（0.1.19 S1，#92 §2.2.1）：OpenAI Chat 入站 ×
                    # anthropic_native 引擎 → /v1/messages 转发，响应转回
                    # OpenAI 形。寻址改写已写入 payload（转换自然携带）。
                    upstream_body = self._translate_chat_or_none(payload)
                    if upstream_body is None:
                        # 畸形 /v1/chat/completions → 400 OpenAI 信封，不 500
                        self._record(req_route, model, eng_id, 400, _ms(t0),
                                     len(body), 0, "invalid_request")
                        self._emit("routing", "warning", model, 400,
                                   "invalid_request",
                                   "/v1/chat/completions 请求体形状非法（反向桥拒收）")
                        self._json(400, anthropic_reverse.
                                   map_upstream_error_to_chat(
                                       400, b"invalid request body")[1])
                        return
                    upstream_path = ANTHROPIC_MESSAGES
                    bridge = "reverse"
                else:
                    # D4 寻址改写：寻址形态转发需重组 body（verbatim 仅限未
                    # 改名——终审 I5 同则）；桥路径已在上方随 payload 改写
                    upstream_body = (json.dumps(payload).encode()
                                     if addr_aliased else body)
                    upstream_path = path
                    bridge = False
            else:
                # view 已在鉴权时与 keys 同锁同代捕获（块1 评审收紧）——
                # profiles/bindings/凭据一次读全，管理读与新请求同一有效代；
                # 在途请求保持捕获时的目标与凭据（旧在途不换 stub 不换凭据）。
                # D4 S5：upstream 分支目标由 _resolve_direct_target 定出
                #（<profile>/<model> 显式寻址或裸名确定性解析 tier2/tier3）
                found = ((resolved[1], resolved[2])
                         if resolved[0] == "upstream" else None)
                if found is None:
                    # 第三路由类（0.1.5 P1 → D4 S5）：cloud 分支目标已由上方
                    # _resolve_direct_target 定出（<provider>/<model> 显式寻址
                    # 或裸名解析既有 cloud 契约——别名→规范形→可达地板同序）；
                    # 无命中已在解析返回 None 处 404 no_route。
                    provider_name, target_model = resolved[1], resolved[2]
                    crec = resolved[3]
                    target_id = f"cloud:{provider_name}"
                    cloud_route = True
                    req_provider = provider_name  # S6：provider 归属记账
                    # Q03 #21：provider record 的 anthropic 面鉴权 scheme
                    auth_scheme = crec.get("anthropic_auth") or "x-api-key"
                    # 块10 O4 S3 注入点：OAuth 账号池选号替换静态 api_key
                    eng_key, oauth_account_id = self._cloud_credential(
                        provider_name, crec)
                    aliased = target_model != model
                    if aliased:
                        payload["model"] = target_model  # 别名/短名 → 转发全名（记账用原名）
                    # 云 base 是 API 根（含 /v1，IF 约定）——转发拼端点后缀，不得再加全路径
                    if path == ANTHROPIC_MESSAGES:
                        # A1b 统一判定序（云分支）：per-protocol base 绑定不转换的旧语义
                        # 废止——双 base → anthropic_base 原生直通（判定序 2）；
                        # 仅 openai_base → 网关桥接（判定序 3）；两者皆缺 → no_route。
                        anth_base = crec.get("anthropic_base")
                        if anth_base:
                            base_url = anth_base
                            # 终审 I5：原生直通逐字节 verbatim——仅别名改写需要重组；
                            # 客户端已用全名时 json 重序列化会改变字节形
                            #（Review Focus：直通绝不经过转换/重排）。
                            upstream_body = json.dumps(payload).encode() if aliased else body
                            # A-B11：双约定兼容（尾 /v1 → +/messages；裸 base →
                            # +/v1/messages，IF forwarder.py:375-379 同构）
                            upstream_path = _anthropic_messages_path(anth_base)
                            bridge = False
                        else:
                            base_url = crec.get("openai_base")
                            if not base_url:
                                self._record(req_route, model, provider_name, 404, _ms(t0),
                                             len(body), 0, "no_route",
                                             provider=req_provider)
                                self._emit("routing", "warning", model, 404, "no_route",
                                           "云端 provider 未配置可服务 anthropic 的 base"
                                           "（检查 provider 编辑）",
                                           f"cloud={provider_name}")
                                self._json(404, {"error": "no_route", "model": model})
                                return
                            upstream_body = self._translate_messages_or_none(payload)
                            if upstream_body is None:
                                # 畸形 /v1/messages → 400 Anthropic 信封，不 500（I18）
                                self._record(req_route, model, target_id, 400, _ms(t0),
                                             len(body), 0, "invalid_request",
                                             provider=req_provider)
                                self._emit("routing", "warning", model, 400,
                                           "invalid_request",
                                           "/v1/messages 请求体形状非法（转换桥拒收）")
                                self._json(400, translate_mod.map_upstream_error(
                                    400, b"invalid request body")[1])
                                return
                            # 审计 D2a（2026-12-15）：桥转发路径经 _openai_chat_path
                            # 按 base 双约定归一（尾 /v1 不双写、裸 base 补 /v1）。
                            upstream_path = _openai_chat_path(base_url)
                            bridge = True
                    else:
                        base_url = crec.get("openai_base")
                        if not base_url:
                            # 反向桥（0.1.19 S1）：仅声明 anthropic_base 的
                            # provider——OpenAI Chat 入站映射为 /v1/messages
                            anth_base = crec.get("anthropic_base")
                            if not anth_base:
                                self._record(req_route, model, provider_name, 404,
                                             _ms(t0), len(body), 0,
                                             "no_route", provider=req_provider)
                                self._emit("routing", "warning", model, 404,
                                           "no_route",
                                           "云端 provider 未配置该协议的 base（检查 provider 编辑）",
                                           f"cloud={provider_name}")
                                self._err_json(404, {"error": "no_route",
                                                     "model": model})
                                return
                            base_url = anth_base
                            upstream_body = self._translate_chat_or_none(payload)
                            if upstream_body is None:
                                # 畸形 /v1/chat/completions → 400 OpenAI 信封
                                self._record(req_route, model, target_id, 400,
                                             _ms(t0), len(body), 0,
                                             "invalid_request",
                                             provider=req_provider)
                                self._emit("routing", "warning", model, 400,
                                           "invalid_request",
                                           "/v1/chat/completions 请求体形状非法（反向桥拒收）")
                                self._json(400, anthropic_reverse.
                                           map_upstream_error_to_chat(
                                               400, b"invalid request body")[1])
                                return
                            # A-B11 双约定（尾 /v1 → +/messages；裸 base →
                            # +/v1/messages，IF forwarder.py:375-379 同构）
                            upstream_path = _anthropic_messages_path(anth_base)
                            bridge = "reverse"
                        else:
                            upstream_body = (json.dumps(payload).encode()
                                             if aliased else body)
                            # 审计 D2b（2026-12-15）：云端直连路径经 _openai_chat_path
                            # 按 base 双约定归一——裸拼此前致上游 404（M1 实证）。
                            upstream_path = _openai_chat_path(base_url)
                else:
                    target_id, upstream = found
                    eng_key = upstream["api_key"]
                    # Q03 #21：upstream record 的 anthropic 面鉴权 scheme
                    auth_scheme = upstream.get("anthropic_auth") or "x-api-key"
                    # D4 寻址改写：转发模型名 = profile 声明形（<profile>/<m> →
                    # <m>；记账 model 列保留客户端请求名——云别名同则）
                    addr_aliased = resolved[3] != model
                    if addr_aliased:
                        payload["model"] = resolved[3]
                    if path == ANTHROPIC_MESSAGES:
                        # A1b 统一判定序（upstream 分支）：
                        # 1) ingress.anthropic == false → 显式 404 带原因，不静默回退
                        #    到同模型其他上游/云端（声明即边界；S5b #1 共享
                        #    ingress 判定函数——池候选转发同门同判）；
                        # 2) 双端点 binding（anthropic_base_url）→ 原生直通（0.1.7 契约）；
                        # 3) 仅 openai_base_url → 网关桥接（anthropic→openai）。
                        if not _profile_ingress_allows(upstream, "anthropic"):
                            self._record(req_route, model, target_id, 404, _ms(t0),
                                         len(body), 0, "anthropic_ingress_disabled")
                            self._emit("routing", "warning", model, 404,
                                       "anthropic_ingress_disabled",
                                       "上游声明不接纳 anthropic 入口"
                                       "（检查 profile ingress.anthropic）",
                                       f"upstream={target_id}")
                            self._json(404, {"error": "anthropic_ingress_disabled",
                                             "model": model})
                            return
                        base_url = (upstream.get("anthropic_base_url")
                                    or upstream["openai_base_url"])
                        if upstream.get("anthropic_base_url"):
                            # D4 寻址改写：改名需重组（verbatim 仅限未改名）
                            upstream_body = (json.dumps(payload).encode()
                                             if addr_aliased else body)
                            upstream_path = path
                            bridge = False
                        else:
                            upstream_body = self._translate_messages_or_none(payload)
                            if upstream_body is None:
                                # 畸形 /v1/messages → 400 Anthropic 信封，不 500（I18）
                                self._record(req_route, model, target_id, 400, _ms(t0),
                                             len(body), 0, "invalid_request")
                                self._emit("routing", "warning", model, 400,
                                           "invalid_request",
                                           "/v1/messages 请求体形状非法（转换桥拒收）")
                                self._json(400, translate_mod.map_upstream_error(
                                    400, b"invalid request body")[1])
                                return
                            upstream_path = CHAT_COMPLETIONS
                            bridge = True
                    else:
                        # S5b #1：ingress.openai == false → 显式 404（与
                        # anthropic 门同族对称；池候选转发同门同判）
                        if not _profile_ingress_allows(upstream, "openai"):
                            self._record(req_route, model, target_id, 404, _ms(t0),
                                         len(body), 0, "openai_ingress_disabled")
                            self._emit("routing", "warning", model, 404,
                                       "openai_ingress_disabled",
                                       "上游声明不接纳 openai 入口"
                                       "（检查 profile ingress.openai）",
                                       f"upstream={target_id}")
                            self._err_json(404, {"error": "openai_ingress_disabled",
                                                 "model": model})
                            return
                        base_url = upstream["openai_base_url"]
                        # D4 寻址改写：改名需重组（verbatim 仅限未改名）
                        upstream_body = (json.dumps(payload).encode()
                                         if addr_aliased else body)
                        upstream_path = path
                        bridge = False

            # Q03 #21：四站单写口（cloud.apply_upstream_auth）——anthropic
            # 原生面 version 恒发+凭据头按 auth_scheme（x-api-key 缺省|bearer）；
            # openai 面/正向桥恒 Bearer。bridge 取值 False|True|"reverse"。
            headers = {"Content-Type": "application/json"}
            cloud_mod.apply_upstream_auth(headers, bridge,
                                          path == ANTHROPIC_MESSAGES,
                                          eng_key, auth_scheme)
            if cloud_route:
                # A-B1（块6 T9，D3-6）：云出站显式 UA（缺 UA 被云入口边缘
                # CDN 判客户端签名封禁，IF 实证）；本地/引擎/upstream 直路
                # 不带（IF local 分支无 UA 同构）
                headers["User-Agent"] = CLOUD_USER_AGENT

            # A-B3（块6 T9，R-T9-1）：直路云分支同目标重试+指数退避——
            # 429/5xx/连接错，初次 + 至多 CLOUD_DIRECT_RETRIES 次重试
            # （0.5/1/2s，IF forwarder.py:427-467 CCR 同构；故障窗延迟上限
            # +3.5s）。429 带 Retry-After 按其等待（A-B4 解析复用
            # pools.parse_retry_after，0..3600 钳制同源）。重试只发生在
            # 客户端未收任何字节之前（pre-pump），无 §6.4 重放面。
            # 安全评审处置（3 MEDIUM，随 A-B3 落）：
            # M1 重试预算不受上游操控——单一 monotonic pre-response 截止窗
            #   （CLOUD_RETRY_WINDOW_S）+ 单次等待上限 MAX_RETRY_WAIT_S（池侧
            #   同值同源）；有效 Retry-After 两条线都装不下 → 不睡不早打，
            #   限流响应原样透传客户端；每次尝试传剩余预算（A-B2 池侧传导
            #   同词汇：pre-commit socket 超时 = min(直路预算, 剩余窗)，
            #   committed 后 post-commit idle 解耦不变）；客户端断连取消
            #   未决重试。
            # M2 重试弃用旧响应不读 body 直接关（逐字节排空无墙钟）。
            # M3 非幂等云请求重放——重试集 = 429/5xx 响应（已收响应，无歧义）
            #   + connect/headers 阶段连接失败（UpstreamUnreachable.retryable）；
            #   send 中途/读超时 = 可能已送达，不重试直接失败（0.1.17 无
            #   provider 幂等键机制）；每次被重试的上游尝试独立落异常环
            #  （cloud_retry 携失败态，与最终客户端结果分离）。
            resp = None
            unreachable: proxy.UpstreamUnreachable | None = None
            attempts = (CLOUD_DIRECT_RETRIES + 1) if cloud_route else 1
            deadline = ((time.monotonic() + CLOUD_RETRY_WINDOW_S)
                        if cloud_route else None)
            resp = None
            resp_discarded = False  # 二轮 M4：区分拟交付响应与为重试丢弃的响应
            unreachable: proxy.UpstreamUnreachable | None = None
            attempts = (CLOUD_DIRECT_RETRIES + 1) if cloud_route else 1
            deadline = ((time.monotonic() + CLOUD_RETRY_WINDOW_S)
                        if cloud_route else None)
            _af_token = None
            # 块10 O4 S3：直路 OAuth 账号切号态（429 → 冷却 + 切号重试一次）
            _oauth_switch = {"account_id":
                             oauth_account_id if cloud_route else None,
                             "switched": False}
            if eng_id is not None:
                # S9/S9b：直路引擎在途/活动记账——占额返回代际令牌；
                # draining（S9b-3）→ 未就绪 503 改道；try/finally 恰一次释放
                _af_token = mgr.request_begin(
                    eng_id, expected_generation=_af_gate_gen)
                if _af_token is None:
                    self._record(req_route, model, eng_id, 503, _ms(t0),
                                 len(body), 0, "local_not_ready")
                    self._err_json(503, {"error": "local_not_ready",
                                         "engine": eng_id,
                                         "detail": "引擎空闲归还在途（稍后重试）"})
                    return
            try:
                for attempt in range(attempts):
                    if attempt > 0:
                        # 六波 6：recv(MSG_PEEK) 接收侧 EOF 不作取消信号——
                        # 取消只由截止线/传输层证据驱动；未决重试照常，
                        # 终态限流响应（含 Retry-After）照常交付
                        if deadline - time.monotonic() <= 0:
                            break  # 截止窗耗尽：不早打（二轮 M4 收场）
                    try:
                        if cloud_route:
                            # 二轮 M3：pre-response I/O 全程 enforce 同一绝对截止线
                            #（forward 内 per-op 钳制 + 看门狗关连，迟到处期响应头
                            # 在切 idle 前拒绝）；流式独立 idle 仅在最终响应接受后
                            # 启用（循环不传 post_commit_idle）。块7 O1 S2：请求级
                            # read=120（直路常量），四段超时钳制见 proxy.forward
                            resp = proxy.forward(
                                base_url, upstream_path, upstream_body, headers,
                                timeout=_DIRECT_PRE_COMMIT_TIMEOUT_S,
                                deadline=deadline,
                                client=self.server.http_client)
                        else:
                            resp = proxy.forward(base_url, upstream_path,
                                                 upstream_body, headers,
                                                 client=self.server.http_client)
                        unreachable = None
                        resp_discarded = False
                    except proxy.UpstreamUnreachable as exc:
                        unreachable, resp = exc, None
                    if unreachable is not None:
                        if attempt < attempts - 1 and unreachable.retryable:
                            self._emit("model", "warning", model, None,
                                       "cloud_retry",
                                       "直路云同目标重试（连接阶段失败）",
                                       f"attempt={attempt + 1}/{attempts}"
                                       f" phase={unreachable.phase}"
                                       f" target={target_id}")
                            delay = _cloud_backoff(attempt)
                            # 二轮 M3：退避 sleep 前再查时间——装不下即止不越线
                            if (deadline is not None
                                    and time.monotonic() + delay > deadline):
                                break
                            time.sleep(delay)
                            continue
                        break
                    if (cloud_route and resp.status == 429
                            and _oauth_switch["account_id"] is not None
                            and not _oauth_switch["switched"]):
                        # 块10 O4 S3（F-O4-2）：429 → 账号级冷却（TTL =
                        # Retry-After 原值或 Codex 5h 窗，独立于 O1 3600 钳）
                        # + 切号重试一次（新选号不含被冷账号）；无号可用 →
                        # 落入下方既有 429 语义（退避/透传，不制造新错误码）。
                        _oauth_ledger.note_429(_oauth_switch["account_id"],
                                               resp.header("Retry-After"))
                        _oauth_switch["switched"] = True
                        nxt = self._cloud_oauth_pick(provider_name)
                        if nxt is not None:
                            self._set_auth_header(headers, bridge, path,
                                                  nxt["access_token"],
                                                  auth_scheme)
                            _oauth_switch["account_id"] = nxt["account_id"]
                            resp.close()  # M2：弃置响应不读 body 直接关
                            resp = None
                            resp_discarded = True
                            continue  # 立即切号重试（不退避；截止线仍受上方预算约束）
                    if attempt < attempts - 1 and _cloud_retryable_status(resp.status):
                        wait = _cloud_backoff(attempt)
                        retry_canonical = None
                        if resp.status == 429:
                            # 六波 3/4：差分解析——规范形 + 实际冷却秒数；畸形 →
                            # None（走退避），有效但超上限 → 内部不重试、客户端
                            # 仍保留规范值
                            retry_canonical = _retry_after_canonical(
                                resp.header("Retry-After"))
                            if retry_canonical is not None:
                                wait = retry_canonical[1]
                        # M1：等待两条线（单次上限 + 截止窗）——装不下 = 不睡
                        # 不早打，限流/错误响应原样透传（规范 Retry-After 随行，
                        # 见下方泵段）
                        if (wait > pools_mod.MAX_RETRY_WAIT_S
                                or time.monotonic() + wait > deadline):
                            break
                        self._emit("model", "warning", model, resp.status,
                                   "cloud_retry",
                                   "直路云同目标重试（上游可重试状态）",
                                   f"attempt={attempt + 1}/{attempts}"
                                   f" target={target_id}")
                        resp.close()  # M2：不读 body 直接关（排空无墙钟）
                        resp = None       # 二轮 M4：弃置响应立即清引用
                        resp_discarded = True
                        time.sleep(wait)
                        continue
                    break

                if unreachable is not None:
                    self._record(req_route, model, target_id, 502, _ms(t0), len(upstream_body), 0,
                                 "upstream_unreachable", provider=req_provider)
                    self._emit("model", "error", model, 502, "upstream_unreachable",
                               "上游引擎/服务不可达（检查进程与端口）", f"target={target_id}")
                    if bridge == "reverse":
                        # OpenAI 客户端 → OpenAI error 信封
                        self._json(502, anthropic_reverse.map_upstream_error_to_chat(
                            502, f"upstream unreachable: {unreachable}".encode())[1])
                        return
                    if bridge:
                        # Anthropic 客户端 → error 信封（不裸 {"error": …}）
                        self._json(502, translate_mod.map_upstream_error(
                            502, f"upstream unreachable: {unreachable}".encode())[1])
                        return
                    self._err_json(502, {"error": "upstream_unreachable",
                                         "detail": str(unreachable)})
                    return
                if resp is None or resp_discarded:
                    # 二轮 M4：客户端断连/截止线到期且无保留响应——记账 + 有界
                    # 网关错误（固定文案，不含上游内容），绝不泵已丢弃流
                    self._record(req_route, model, target_id, 502, _ms(t0),
                                 len(upstream_body), 0, "upstream_retry_exhausted",
                                 provider=req_provider)
                    self._emit("model", "error", model, 502,
                               "upstream_retry_exhausted",
                               "直路云重试预算耗尽或客户端断连（无完整上游响应可交付）",
                               f"target={target_id}")
                    if bridge == "reverse":
                        self._json(502, anthropic_reverse.map_upstream_error_to_chat(
                            502, b"upstream retry budget exhausted")[1])
                        return
                    if bridge:
                        self._json(502, translate_mod.map_upstream_error(
                            502, b"upstream retry budget exhausted")[1])
                        return
                    self._err_json(502, {"error": "upstream_retry_exhausted",
                                         "detail": "cloud retry budget exhausted"
                                                   "（无完整上游响应可交付）"})
                    return

                if cloud_route:
                    # 块10 O4 S5：第二层头捕获——主路径一次轻量提取（白名单
                    # 头名纯字典查询，无网络无重 IO；非数值丢弃；原始头值
                    # 不落日志不存状态，R-O4-5）。捕获失败不影响转发。
                    _quota_store.capture_headers(
                        resp.header, provider_name,
                        _oauth_switch["account_id"] or base_url)

                # 二轮 M3 + 六波 5：流式独立 idle 超时仅在最终「成功」响应接受后
                # 启用（终态错误体的采集不换流式 idle——pre-commit socket 超时
                # 与桥接层墙钟限照常约束）
                if cloud_route and resp.status == 200:
                    proxy.apply_post_commit_idle(
                        resp, proxy.effective_post_commit_idle(
                            _DIRECT_PRE_COMMIT_TIMEOUT_S))
                # 二轮 M5 + 六波 3/4：终态 429 透传保留「规范形」Retry-After——
                # 解析重排（ASCII 十进制/HTTP-date），保留 provider 实际冷却；
                # 脏值（控制字符/折叠残留/畸形）不透传、客户端响应不带该头
                retry_after_out = None
                if resp.status == 429:
                    canonical = _retry_after_canonical(resp.header("Retry-After"))
                    if canonical is not None:
                        retry_after_out = canonical[0]

                # 统一 close-delimited 透传：Content-Type 原样、逐块写回、字节序保真；
                # 桥接请求（bridge=True）在写回前做 OpenAI→Anthropic 转换
                # 七波 5：元数据快照——有界错误路径关上游/清引用后仍可用于记账
                resp_status = resp.status
                resp_content_type = resp.content_type
                is_sse = "event-stream" in (resp_content_type or "").lower()
                scanner = obs.SseUsageScanner(t0)  # TTFT 起点 = 请求受理时刻
                acc = bytearray()  # 非 SSE 响应体累积（上限内）供 usage 解析；超限即停采不扰透传
                _USAGE_CAP = 1 << 20
                self.close_connection = True
                sent = 0
                client_broken = False
                upstream_broken = False
                rec_status = resp_status
                bridge_err = None  # 块3 T2：桥接路径错误分类（inband_error/stream_truncated）
                if bridge == "reverse" and is_sse and resp_status == 200:
                    # 状态先行（I13）：非 200 的 SSE 体走错误映射，不按 200 泵给客户端
                    # 原始 chunk 喂 scanner（记账不丢），转换事件写客户端
                    # 反向桥：Anthropic SSE → chat.completion.chunk（0.1.19 S1）；
                    # responses 入站（S2）再链 ChatSseToResponses 出站两级链
                    machine = anthropic_reverse.AnthropicSseToChat(model=model)
                    if self._resp_mode:
                        machine = ResponsesSseChain(machine, model=model)
                    sent, client_broken, upstream_broken, bridge_err = \
                        self._bridge_sse_pump(resp, scanner, machine)
                elif bridge == "reverse":
                    sent, client_broken, upstream_broken, rec_status = \
                        self._bridge_json_response(resp, scanner, model, acc,
                                                   extra_headers=(
                                                       {"Retry-After": retry_after_out}
                                                       if retry_after_out else None),
                                                   direction=("responses_rev"
                                                              if self._resp_mode
                                                              else "chat"))
                elif self._resp_mode and is_sse and resp_status == 200:
                    # S2 responses 入站 × openai 上游：chat.completion.chunk 流
                    # → Responses 标准 SSE 事件流（记账仍吃上游原始行）
                    sent, client_broken, upstream_broken, bridge_err = \
                        self._bridge_sse_pump(resp, scanner,
                                              ChatSseToResponses(model=model))
                elif self._resp_mode:
                    # S2 responses 入站 × openai 上游非流式（含非 200 终态错误
                    # 体）——有界读全 → response 对象 / responses 错误信封
                    sent, client_broken, upstream_broken, rec_status = \
                        self._bridge_json_response(resp, scanner, model, acc,
                                                   extra_headers=(
                                                       {"Retry-After": retry_after_out}
                                                       if retry_after_out else None),
                                                   direction="responses")
                elif bridge and is_sse and resp_status == 200:
                    sent, client_broken, upstream_broken, bridge_err = self._bridge_sse_pump(
                        resp, scanner, translate_mod.SseToAnthropic(model=model))
                elif bridge:
                    sent, client_broken, upstream_broken, rec_status = \
                        self._bridge_json_response(resp, scanner, model, acc,
                                                   extra_headers=(
                                                       {"Retry-After": retry_after_out}
                                                       if retry_after_out else None))
                else:
                    self.send_response(resp_status)
                    self.send_header("Content-Type", resp_content_type or "application/json")
                    if retry_after_out:
                        # 二轮 M5：终态 429 的对外冷却指引原样透传
                        self.send_header("Retry-After", retry_after_out)
                    self.end_headers()
                    try:
                        for chunk in resp.iter_chunks():
                            if is_sse:
                                scanner.feed(chunk)
                            elif len(acc) < _USAGE_CAP:
                                acc += chunk
                            try:
                                self.wfile.write(chunk)
                                self.wfile.flush()
                            except OSError:
                                # 客户端断写不得记成功（终审 Important）：上游 status/usage 保留，
                                # error 明确；上游连接由 iter_chunks 的 finally 收口
                                client_broken = True
                                break
                            sent += len(chunk)
                    except OSError:
                        upstream_broken = True  # 上游中断：已透传部分有效，中断计入错误
                if is_sse:
                    tokens_in, tokens_cached, tokens_out = scanner.result
                else:
                    tokens_in, tokens_cached, tokens_out = obs.parse_usage(bytes(acc), resp_content_type or "")
                ttft = scanner.ttft_ms
                # 块3 T2（§1.1 流内失败记账一条）：优先级 客户端断写 > 上游断流 >
                # 带内错误帧（透传扫描/桥接馈入）> 桥接截断；保留已发状态与已观测
                # 用量（_record 一次调用即一条失败记录）。
                # 安全评审：超限未完成行无法按文法解析 → 显式降级记账态（非子串猜测）
                scan_err = None
                if scanner.error_seen:
                    scan_err = "inband_error"
                elif scanner.overflow_seen:
                    scan_err = "sse_line_overflow"
                premature = None
                if is_sse and not scanner.completed and not bridge:
                    # 透传 SSE 无协议终态收尾（[DONE]/message_stop）——客户端同样
                    # 没见到终态，账本如实记提前 EOF（桥接路径由 machine 判截断）。
                    premature = "premature_eof"
                error = ("client_write_failed" if client_broken
                         else ("upstream_disconnected" if upstream_broken
                               else (bridge_err or scan_err or premature)))
                self._record(req_route, model, target_id, rec_status, _ms(t0), len(upstream_body), sent,
                             error, ttft_ms=ttft, tokens_in=tokens_in,
                             tokens_in_cached=tokens_cached, tokens_out=tokens_out,
                             provider=req_provider)
            finally:
                if eng_id is not None:
                    # S9b-1：恰一次释放（覆盖转发/写头/泵送全程与异常路径）；
                    # 异常退出同时关掉未泵送（或泵送中途）的上游响应
                    mgr.request_end(eng_id, _af_token)
                if sys.exc_info()[0] is not None:
                    try:
                        if resp is not None:
                            resp.close()
                    except Exception:  # noqa: BLE001 — 关闭失败不遮蔽原异常
                        pass

        @staticmethod
        def _translate_messages_or_none(payload):
            """Anthropic 请求体 → OpenAI JSON 字节；形状非法 → None（I18：400 信封）。"""
            try:
                return json.dumps(
                    translate_mod.anthropic_to_openai(payload)).encode()
            except (TypeError, ValueError, AttributeError, KeyError):
                return None

        @staticmethod
        def _translate_chat_or_none(payload):
            """OpenAI Chat 请求体 → Anthropic messages JSON 字节（0.1.19 S1
            反向桥）；形状非法 → None（400 OpenAI 信封，正向桥 I18 同则）。"""
            try:
                return json.dumps(
                    anthropic_reverse.chat_to_anthropic(payload)).encode()
            except (TypeError, ValueError, AttributeError, KeyError):
                return None

        def _bridge_sse_pump(self, resp, scanner, machine):
            """桥接 SSE 泵：上游 data 行喂转换机，事件字节写客户端。
            [DONE] 终态后停读停计账（I15）；超长 data 行封顶（I17）；
            流内错误帧/截断由转换机产出 event:error（I12），不伪装成功。
            0.1.19 S1 反向桥：name=None 的帧 = 纯 data 行（OpenAI chunk
            无事件名，anthropic_reverse.chat_sse_bytes 序列化）；其
            {"error": …} 载荷与 event:error 帧同入错误分类与脱敏。"""
            _SSE_LINE_CAP = 1 << 20  # 单条 data 行缓冲上限（I17）
            sent = 0
            client_broken = False
            upstream_broken = False
            buf = b""
            done = False
            err_kind = None  # 块3 T2：feed 来源=带内错误；finish 截断=流截断

            def _is_error_frame(event):
                name, payload = event
                return name == "error" or (
                    name is None and isinstance(payload, dict)
                    and payload.get("error") is not None)

            def emit(events, source="feed"):
                nonlocal sent, client_broken, err_kind
                if client_broken or not events:
                    return
                if err_kind is None and any(_is_error_frame(e)
                                            for e in events):
                    err_kind = "inband_error" if source == "feed" else "stream_truncated"
                out_events = []
                for name, payload in events:
                    if _is_error_frame((name, payload)) \
                            and isinstance(payload, dict):
                        # 终审 I11：错误 message 可能平铺或嵌套在 error 对象里
                        if isinstance(payload.get("message"), str):
                            payload = {**payload, "message":
                                       _scrub_secret_text(payload["message"])}
                        err = payload.get("error")
                        if isinstance(err, dict) \
                                and isinstance(err.get("message"), str):
                            payload = {**payload, "error":
                                       {**err, "message":
                                        _scrub_secret_text(err["message"])}}
                    out_events.append((name, payload))
                parts = []
                for name, payload in out_events:
                    parts.append(translate_mod.sse_event_bytes((name, payload))
                                 if name is not None else
                                 anthropic_reverse.chat_sse_bytes(payload))
                blob = b"".join(parts)
                try:
                    self.wfile.write(blob)
                    self.wfile.flush()
                    sent += len(blob)
                except OSError:
                    client_broken = True

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for chunk in resp.iter_chunks():
                    if done or client_broken:
                        break  # [DONE] 终态：其后字节不读不计账（I15）
                    buf += chunk
                    if len(buf) > _SSE_LINE_CAP:
                        # 超长 data 行封顶（I17）：不无界缓冲，按上游故障收场
                        upstream_broken = True
                        if not client_broken:
                            emit(machine.abort(
                                "upstream SSE data line exceeds buffer limit"))
                        break
                    while b"\n" in buf and not done and not client_broken:
                        line, buf = buf.split(b"\n", 1)
                        # 记账逐行喂（I15）：与原始字节流等价，但 [DONE] 行之后
                        # 的同 chunk 尾部不再进账
                        scanner.feed(line + b"\n")
                        s = line.strip()
                        if not s.startswith(b"data:"):
                            continue
                        payload = s[5:].strip()
                        if payload == b"[DONE]":
                            emit(machine.feed("[DONE]"))
                            done = True
                            break
                        try:
                            obj = json.loads(payload)
                        except ValueError:
                            continue  # 心跳/非 JSON data 行容忍
                        emit(machine.feed(obj))
                else:
                    if not client_broken:
                        if buf and not done:
                            scanner.feed(buf)  # EOF 尾部不完整行照记，machine 判截断
                        emit(machine.finish(), "finish")  # EOF：machine 判截断/收尾（I12）
            except OSError:
                upstream_broken = True
                if not client_broken:
                    emit(machine.abort("upstream disconnected mid-stream"))
            return sent, client_broken, upstream_broken, err_kind

        def _bridge_json_response(self, resp, scanner, model, acc,
                                  extra_headers: dict | None = None,
                                  direction: str = "anthropic"):
            """桥接非流式：读全（≤1MB 采账，原始体进 acc 供 usage 解析）
            → 转换 → Anthropic 信封。200 内嵌错误体同样映射（I13）。
            direction（0.1.19 S1 反向桥）："anthropic"（缺省，正向桥——
            OpenAI 响应 → Anthropic 信封）| "chat"（反向桥——Anthropic
            message → OpenAI chat.completion 信封，错误换 OpenAI 外壳）|
            "responses"（S2——chat.completion → response 对象）|
            "responses_rev"（S2 反向桥链——Anthropic message → chat 形 →
            response 对象）；错误外壳 chat/responses 三向共用 OpenAI 形。
            extra_headers：随终态透传的响应头（二轮 M5 终态 429 的
            Retry-After 规范形保留——直路云专用，池路径不传）。
            六波 5 + 七波 4/5：终态错误体（status != 200，pre-delivery）封
            字节（64KB）+ 墙钟（5s，可取消绝对时限——watchdog 到点关连，
            读取中阻塞亦收口）双限——先查 prospective 长度再 append（最多
            读到剩余额度+1 字节判溢出）；任一触发先关上游、原地清调用方
            accumulator、发固定错误信封（不带上游体内容）；被丢弃内容跳过
            usage parse（acc 已空）。成功响应（200）仍按 1MB 采账读全。"""
            cap = 1 << 20
            err_cap = 65536
            code = resp.status   # 六波 5：先快照元数据——有界弃流后引用已清
            err_watchdog = None
            err_expires = None
            if code != 200:
                err_expires = time.monotonic() + _ERR_BODY_WALL_CLOCK_S
                # 七波 4：可取消绝对时限——读取阻塞中到点亦收口
                err_watchdog = threading.Timer(
                    _ERR_BODY_WALL_CLOCK_S, resp.close)
                err_watchdog.daemon = True
                err_watchdog.start()
            body_bounded = False
            client_broken = False
            upstream_broken = False
            try:
                for chunk in resp.iter_chunks():
                    if code != 200:
                        quota = err_cap - len(acc)
                        if quota <= 0:
                            body_bounded = True   # 额度已尽
                            break
                        keep = chunk[:quota]
                        acc += keep
                        if len(keep) < len(chunk):
                            body_bounded = True   # 剩余额度+1 内判溢出
                            break
                    elif len(acc) < cap:
                        acc += chunk
            except OSError:
                upstream_broken = True
            finally:
                if err_watchdog is not None:
                    err_watchdog.cancel()
            if body_bounded or (err_expires is not None
                                and time.monotonic() > err_expires):
                resp.close()          # 先关上游（watchdog/字节限触发）
                acc.clear()           # 七波 5：原地清调用方 accumulator
                upstream_broken = True
            raw = bytes(acc)
            try:
                obj = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                obj = None
            inband_err = isinstance(obj, dict) and obj.get("error") is not None
            if code == 200 and obj is not None and not inband_err:
                if direction in ("responses", "responses_rev"):
                    # S2 responses 出站：非流式 response 对象。
                    # responses_rev 先经反向桥 anthropic_to_chat 归一为
                    # chat 形再映射（与 SSE 两级链同构）。
                    chat_obj = (anthropic_reverse.anthropic_to_chat(
                        obj, model=model)
                        if direction == "responses_rev" else obj)
                    env = chat_to_responses(chat_obj, model=model)
                elif direction == "chat":
                    env = anthropic_reverse.anthropic_to_chat(obj, model=model)
                else:
                    env = translate_mod.openai_to_anthropic(obj, model=model)
            else:
                if code == 200:
                    code = 502  # 200 但体不可解析 / 内嵌错误对象 → 502 api_error
                if direction != "anthropic":
                    # chat / responses 面共用 OpenAI error 对象外壳
                    #（responses 形信封——同错误信封形态，S2）
                    _, env = anthropic_reverse.map_upstream_error_to_chat(
                        code, raw)
                else:
                    _, env = translate_mod.map_upstream_error(code, raw)
                if isinstance(env.get("error"), dict):
                    # 终审 I11：错误 message 出站前对已知凭据值脱敏
                    env["error"]["message"] = _scrub_secret_text(
                        env["error"]["message"])
            body = json.dumps(env).encode()
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                for k, v in (extra_headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                client_broken = True
            return (0 if client_broken else len(body)), client_broken, upstream_broken, code

    # P0-3 T2：显式注入面（plan §2.2）——闭包局部态收拢为命名空间，Handler 类
    # 属性挂载。零行为变化：现有方法仍按闭包原语义解析（本提交不迁移任何方法）；
    # T3/T4 搬移方法改经 self.deps/self.cloud_rt（injection-ledger.json 销账）。
    deps = ServerDeps(
        root=root, log=log, console_file=console_file, started_at=started_at,
        mgr=mgr, anomalies=anomalies, health_mon=health_mon,
        _instance_id=_instance_id, _oauth_ledger=_oauth_ledger,
        _quota_store=_quota_store, _generation_meta_locked=_generation_meta_locked,
        _sanitize_acct_text=_sanitize_acct_text, _scrub_secret_text=_scrub_secret_text,
        _acct_safe_model=_acct_safe_model,
        _scrub_pool_summary_models=_scrub_pool_summary_models,
        _domain_revision=_domain_revision, _gpu_capability=_gpu_capability)
    cloud_rt = CloudRuntimeState(_cloud_candidates=_cloud_candidates,
                                 _cloud_last_discovery=_cloud_last_discovery)
    Handler._deps = deps
    Handler._cloud_rt = cloud_rt

    srv = GatewayServer((host, port), Handler)
    srv.health = health_mon
    health_mon.start()
    # 块9 O3 S9：idle_timeout_s 到期归还 reaper——随 GatewayServer 生命周期
    # 启停（server_close 停止）；拍间不假设既有周期循环
    idle_reaper = engine_mod.IdleReaper(mgr)
    srv.idle_reaper = idle_reaper
    idle_reaper.start()
    # 块9 O3 S7：引擎健康周期采集（独立节拍；间隔取 config/health.json 与
    # 上游探活同一运维面）——随 GatewayServer 生命周期启停。
    # S7b-1：新鲜度窗口 = 2×采集节拍（观测至多一拍旧 + 一拍容差）；
    # monitor.start() 即首轮扫描（boot 时 owned 引擎立即入账）
    _eh_interval = config.read_health_config(root)["interval_s"]
    mgr.health_ttl_s = float(_eh_interval) * 2
    engine_health = engine_mod.EngineHealthMonitor(
        mgr, interval_s=_eh_interval)
    srv.engine_health_monitor = engine_health
    engine_health.start()
    srv.mgr = mgr  # 测试/视图经 server.mgr 访问互斥态（switch_target 等）
    srv.anomalies = anomalies  # ③-3：异常缓冲（测试与诊断入口）
    # 块7 O1 S2（#92 §2.1.1）：进程级上游 httpx.Client——连接池
    # Limits(100/20/30s expiry)、follow_redirects=False、trust_env=False；
    # 直路与池路径全部 proxy.forward 调用点共用同一传输，server_close 释放。
    srv.http_client = proxy.build_upstream_client()
    return srv


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


# A1 profile 校验（fail-closed）：schema 全字段 + 未知字段拒收。
# id 与 secrets 段同规（^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$）——credential_ref 可含 id。
_PROFILE_KINDS = ("engine", "cloud")
_PROFILE_SOURCES = ("builtin", "if-import", "user")
_PROFILE_KEYS = {"kind", "models", "credential_ref", "ingress", "enabled", "source", "note",
                 "default_route"}   # 块7 O1 S5（D4）：裸名解析 tier2 显式默认路由旗标
_BINDING_KEYS = {"openai_base_url", "anthropic_base_url", "host_scope",
                 "anthropic_auth"}   # Q03 #21：anthropic 面鉴权 scheme（枚举校验下同）


def _validate_profiles(profiles) -> list[str]:
    if not isinstance(profiles, dict):
        return ["profiles must be an object"]
    issues: list[str] = []
    for pid, spec in profiles.items():
        if not config.profile_id_valid(pid):
            issues.append(f"{pid}: profile id 非法（安全段：字母数字开头，限 [A-Za-z0-9._-]）")
            continue
        if not isinstance(spec, dict):
            issues.append(f"{pid}: profile must be an object")
            continue
        unknown = set(spec) - _PROFILE_KEYS
        if unknown:
            issues.append(f"{pid}: 未知字段 {sorted(unknown)}（fail-closed 拒收）")
            continue
        if spec.get("kind") not in _PROFILE_KINDS:
            issues.append(f"{pid}: kind must be one of {list(_PROFILE_KINDS)}")
        models = spec.get("models")
        if not isinstance(models, list) or not models or \
                not all(isinstance(m, str) and m for m in models):
            issues.append(f"{pid}: models must be a non-empty list of strings")
        ref = spec.get("credential_ref")
        if ref is not None and not (isinstance(ref, str) and config.secret_ref_valid(ref)
                                    and ref.startswith("upstreams/")):
            # 安全评审 #7：凭据命名空间隔离——keys/ 是网关鉴权域，上游
            # credential_ref 不得指向（否则上游写路径可覆写鉴权槽位）
            issues.append(f"{pid}: credential_ref 必须为 null 或 upstreams/ 域的"
                          " secrets 相对名（keys/ 为网关鉴权域，禁止上游引用）")
        ingress = spec.get("ingress")
        if not isinstance(ingress, dict) or \
                not isinstance(ingress.get("openai"), bool) or \
                not isinstance(ingress.get("anthropic"), bool):
            issues.append(f"{pid}: ingress 必须含 openai/anthropic 两个布尔（接入端声明，不从端点推导）")
        if not isinstance(spec.get("enabled"), bool):
            issues.append(f"{pid}: enabled must be a boolean")
        if spec.get("source") not in _PROFILE_SOURCES:
            issues.append(f"{pid}: source must be one of {list(_PROFILE_SOURCES)}")
        if not isinstance(spec.get("default_route", False), bool):
            # 块7 O1 S5（D4）：可选 bool——缺省 false；非 bool fail-closed 拒收
            issues.append(f"{pid}: default_route must be a boolean")
        note = spec.get("note", "")
        if not isinstance(note, str):
            issues.append(f"{pid}: note must be a string")
    return issues


def _validate_bindings(bindings) -> list[str]:
    if not isinstance(bindings, dict):
        return ["bindings must be an object"]
    issues: list[str] = []
    for pid, spec in bindings.items():
        if not config.profile_id_valid(pid):
            issues.append(f"{pid}: binding id 非法（须与 profile id 一致）")
            continue
        if not isinstance(spec, dict):
            issues.append(f"{pid}: binding must be an object")
            continue
        unknown = set(spec) - _BINDING_KEYS
        if unknown:
            issues.append(f"{pid}: 未知字段 {sorted(unknown)}（fail-closed 拒收）")
            continue
        base = spec.get("openai_base_url")
        if not isinstance(base, str) or not (base.startswith("http://") or base.startswith("https://")):
            issues.append(f"{pid}: openai_base_url must start with http:// or https://")
        anth = spec.get("anthropic_base_url")
        if anth is not None and not (isinstance(anth, str) and
                                     (anth.startswith("http://") or anth.startswith("https://"))):
            issues.append(f"{pid}: anthropic_base_url 缺省或 http(s)（双端点直通声明）")
        # Q03 #21 契约①：anthropic_auth 枚举（缺省 x-api-key=现行为）
        if spec.get("anthropic_auth") is not None:
            try:
                cloud_mod.normalise_anthropic_auth(spec.get("anthropic_auth"))
            except ValueError as exc:
                issues.append(f"{pid}: {exc}")
        if spec.get("host_scope") != "this-host":
            issues.append(f'{pid}: host_scope must be "this-host"（bindings 机器绑定）')
    return issues


_VALID_GPU_ROLES = ("exclusive", "shared", "none")

# A-ENG3（IF config.py@8c9f490:30 _PROTECTED_ENV_KEYS 基线 + 本块扩展）：launch.env
# 禁止覆盖的子进程环境键。IF 基线：PATH/HOME/CONDA_DEFAULT_ENV/CUDA_VISIBLE_DEVICES/
# PYTHONPATH/LD_LIBRARY_PATH；AF 扩展（块6 T9 任务口径）：LD_* 动态链接面（前缀规则）
# 与 NPU 可见性类（ASCEND_RT_VISIBLE_DEVICES/ASCEND_VISIBLE_DEVICES）。fail-closed：
# 引擎声明校验拒绝——启动器运行链路与加速设备可见性不开放声明覆盖。
_PROTECTED_ENV_KEYS = frozenset({
    "PATH", "HOME", "CONDA_DEFAULT_ENV", "PYTHONPATH",  # IF 基线
    "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES",          # IF 基线
    "ASCEND_RT_VISIBLE_DEVICES", "ASCEND_VISIBLE_DEVICES",  # NPU 可见性类（AF 扩展）
})


def _is_protected_env_key(key: str) -> bool:
    """IF 基线集合 + LD_ 前缀（LD_* 动态链接面：LD_PRELOAD/LD_DEBUG 等同类）。"""
    return key in _PROTECTED_ENV_KEYS or key.startswith("LD_")


# ---------- P3 能力包模块级辅助（类作用域对方法不可见，故置于模块层） ----------

def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _disk_free_mb(root) -> int:
    return shutil.disk_usage(root).free // (1024 * 1024)


# 块4 T4/T5：进程内端点冷却库（401/403 冷却 + 404 隔离 + 半开单飞；
# 键 = selector 派生的端点指纹；重启即清，IF N8 同构）
_POOL_COOLDOWNS = pools_mod.CooldownStore()


def _affected_pools_for_models(root, model_names) -> list[str]:
    """块4 E4 兑现：pools 域 local 候选引用给定引擎模型名的池名列表（packs
    卸载链四处 affected_pools 的真实来源；pools 域损坏时诚实空列表——诊断面
    不炸；advisory 语义见方案 R6，运行时排除是正确性保证）。"""
    if not model_names:
        return []
    try:
        pools = config.read_pools(root)["pools"]
    except Exception:  # noqa: BLE001 — E4 是卸载披露面，损坏不阻塞卸载主流程
        return []
    names = {m for m in model_names if isinstance(m, str)}
    if not names:
        return []
    out: list[str] = []
    for pname, pool in pools.items():
        if not isinstance(pool, dict):
            continue
        for cand in pool.get("candidates") or []:
            if (isinstance(cand, dict) and cand.get("kind") == "local"
                    and cand.get("model_name") in names):
                out.append(pname)
                break
    return sorted(out)


def _packs_status_record(pid: str, rec: dict, root=None) -> dict:
    out = {
        "pack_id": pid,
        "pack_version": rec.get("pack_version", ""),
        "status": rec.get("status", ""),
        "stage": rec.get("stage", ""),
        "error": rec.get("error"),
        "sandbox_degraded": False,  # E5：沙箱维裁（SBPL macOS 特有）
        "install_path": None,
        "installed_at": rec.get("installed_at"),
        "affected_pools": (_affected_pools_for_models(
            root, (((rec.get("engine_spec") or {}).get("models")) or []))
            if root is not None else []),
    }
    for k in ("reason", "kind", "message", "action"):
        if rec.get(k) is not None:
            out[k] = rec[k]
    return out


def _packs_fail(root, pid: str, rec: dict, *, reason: str, kind: str,
                message: str, action: str) -> None:
    rec.update({"status": "failed", "stage": "failed", "reason": reason,
                "kind": kind, "message": message, "action": action})
    state = packs_mod.read_state(root)["packs"]
    state[pid] = rec
    packs_mod.write_state(root, state)


def _host_platform_key() -> str:
    """条目层平台键（块9 O3 S5）：粗粒度 OS 族 linux/darwin；词汇外 OS 一律
    unknown——不在任何声明内 → 有声明条目拒装（事实不足不猜，与 manifest 层
    detect_platform 的 unknown 处置同纪律）。"""
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "darwin"
    return "unknown"


def _packs_install_worker(root, pid: str, manifest: dict,
                          image_override: str | None = None,
                          synthetic_placeholder: bool = False) -> None:
    # 后台线程推进 preflight → preparing_runtime → writing_config → installed
    # （记账先于响应：所有权已在受理时落 state；engines.json 写失败 → failed 自解释行）
    def set_stage(stage: str) -> None:
        state = packs_mod.read_state(root)["packs"]
        state[pid]["stage"] = stage
        packs_mod.write_state(root, state)

    try:
        set_stage("preparing_runtime")
        port = _free_tcp_port()
        if (manifest.get("runtime") or {}).get("engine") == "docker":
            # 块9 O3 S5：容器形态——镜像 override 优先（R-O3-2），catalog 永不
            # 回写；S3b-3：占位旗标随桥落 spec（发射期 --pull=never 依据）
            spec = packs_mod.build_engine_spec(
                manifest, engine_id=pid, port=port,
                image_override=image_override,
                synthetic_placeholder=synthetic_placeholder)
        else:
            argv = [a.replace("{python}", sys.executable).replace("{port}", str(port))
                    for a in manifest["runtime"]["launch_argv"]]
            spec = packs_mod.build_engine_spec(manifest, engine_id=pid, port=port, argv=argv)
        set_stage("writing_config")
        for _ in range(3):
            view = config.read_engines(root)
            engines = dict(view["engines"])
            if pid in engines:
                # 终审 C2 兜底：受理后同名声明并发出现 → 绝不覆盖
                _packs_fail(root, pid, {"pack_version": manifest["pack_version"],
                                        "installed_at": None},
                            reason="engine_id_occupied", kind="conflict",
                            message="engines.json 已有同名引擎声明（与受理时并发出现）",
                            action="移除同名引擎后重试")
                return
            engines[pid] = spec
            issues = _validate_engines(engines)
            # D4 裁决（#92；ledger S5）：包引擎×profile 跨源同名硬写禁已删除
            # ——local/<m> 寻址消解；引擎域内唯一（M1）仍由 _validate_engines 守
            #（残余失败面 = 装配 spec 域内校验，reason 随之改名）。
            if issues:
                _packs_fail(root, pid, {"pack_version": manifest["pack_version"],
                                        "installed_at": None},
                            reason="engine_spec_invalid", kind="conflict",
                            message="；".join(issues),
                            action="修正装配 spec 后重试")
                return
            try:
                config.write_engines(root, engines, view["revision"])
                break
            except config.RevisionConflict:
                continue
        else:
            raise RuntimeError("engines CAS contention")
        state = packs_mod.read_state(root)["packs"]
        state[pid].update({"stage": "installed", "status": "installed",
                           "installed_at": int(time.time()), "port": port,
                           # 所有权快照（终审 C2）：卸载只删与此逐字相等的声明
                           "engine_spec": spec})
        packs_mod.write_state(root, state)
    except Exception as exc:  # noqa: BLE001 — 状态机终态必须落盘
        _packs_fail(root, pid, packs_mod.read_state(root)["packs"].get(pid, {}),
                    reason="install_error", kind="unknown",
                    message=str(exc), action="检查日志后重试")


# S3b-1/S3c-3（R-O3-7 v1 口径）：bind-mount 宿主路径 denylist 实现收敛于
# engines.py（bind_mount_host_issues/bind_mount_launch_issues）——写路径校验
# 与发射重检共用同一实现（S3c-2 单一事实源）。


def _valid_health_request_target(hu: str) -> bool:
    """A-ENG5 安全评审 M1：health_url 是 HTTP request-target——原始空格与
    控制字符拒绝（request line 注入面）、非 ASCII 必须百分号编码（raw 非
    ASCII 非合法 request-target）。写入侧 400 拒绝；探测期同类残错由
    engines.probe_health 映射为非就绪（不逃逸回滚机制）。"""
    try:
        hu.encode("ascii")
    except UnicodeEncodeError:
        return False
    return all(ord(c) > 0x20 and ord(c) != 0x7F for c in hu)


def _validate_engines(engines) -> list[str]:
    if not isinstance(engines, dict):
        return ["engines must be an object"]
    issues: list[str] = []
    ports: dict[int, str] = {}
    models_seen: dict[str, str] = {}
    for eid, spec in engines.items():
        if not isinstance(eid, str) or not eid:
            issues.append("engine id must be a non-empty string")
            continue
        if eid == "idle":
            issues.append("engine id 'idle' is reserved（switch 逃生保留字）")  # M4
        if not isinstance(spec, dict):
            issues.append(f"{eid}: engine must be an object")
            continue
        if not isinstance(spec.get("type"), str) or not spec["type"]:
            issues.append(f"{eid}: type must be a non-empty string")
        models = spec.get("models")
        if not isinstance(models, list) or not models or \
                not all(isinstance(m, str) and m for m in models):
            issues.append(f"{eid}: models must be a non-empty list of strings")
        else:
            for m in models:  # M1：引擎间模型重复 fail-closed（路由不得静默先到者优先）
                if m in models_seen:
                    issues.append(f"model_conflict: {m} declared in engines "
                                  f"{models_seen[m]} and {eid}")
                else:
                    models_seen[m] = eid
        port = spec.get("port")
        if isinstance(port, bool) or not isinstance(port, int) or not (1024 <= port <= 65535):
            issues.append(f"{eid}: port must be an integer in [1024, 65535]")
        elif port in ports:
            issues.append(f"port_conflict: {eid} and {ports[port]} share port {port}")
        else:
            ports[port] = eid
        if spec.get("gpu_role") not in _VALID_GPU_ROLES:
            issues.append(f"{eid}: gpu_role must be one of exclusive/shared/none")
        # 块11 O5 缺口4（S4，R-O5-3）：可选结构化 params——ctx_size/batch_size
        # 两键齐备、各为正 int（bool 拒），未知键拒；params 缺省校验面零改动
        #（无 params 行为逐字节不变，既有全量回归守护）。启动器消费见
        # engines.resolve_launch_argv（docker 形态本版本不消费 params——
        # 容器发射参数由 image/volumes/env 表达）。
        params = spec.get("params")
        if params is not None:
            if not isinstance(params, dict):
                issues.append(f"{eid}: params must be an object")
            else:
                unknown = sorted(set(params) - {"ctx_size", "batch_size"})
                if unknown:
                    issues.append(f"{eid}: params has unknown keys {unknown} "
                                  "(allowed: ctx_size, batch_size)")
                for key in ("ctx_size", "batch_size"):
                    v = params.get(key)
                    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
                        issues.append(f"{eid}: params.{key} must be an integer > 0")
        # 块9 O3 S3（5b T1 + F-1/F-2 收编）：按类型条件必填——type:"docker" 走
        # 容器字段校验（image 必填、launch 互斥、volumes host 绝对路径）；进程
        # 形态校验行为零改动（R-O3-5：解析面按类型分派）。port/models 校验在
        # 上方对所有形态无条件生效（docker 必填 port/models 由同一门承担）。
        if spec.get("type") == "docker":
            image = spec.get("image")
            if not isinstance(image, str) or not image:
                issues.append(f"{eid}: docker 形态 image 必须是非空字符串")
            # 块13 #8（O3 :147c 延窗收口）：可选 container_port——容器内侧
            # 端口（真镜像固定内部端口接入）；缺省=port 零行为变化。容器
            # 侧端口不入宿主 port 冲突表（两容器可同内部端口）。
            cp = spec.get("container_port")
            if cp is not None:
                if isinstance(cp, bool) or not isinstance(cp, int) \
                        or not (1 <= cp <= 65535):
                    issues.append(
                        f"{eid}: container_port must be an integer in [1, 65535]")
            if "launch" in spec:  # 与 docker 互斥（同现 400）
                issues.append(
                    f"{eid}: docker 形态与 launch 互斥（容器发射参数由 "
                    "image/volumes/env 表达）")
            volumes = spec.get("volumes")
            if volumes is not None:
                if not isinstance(volumes, list):
                    issues.append(f"{eid}: volumes must be a list")
                else:
                    for i, vol in enumerate(volumes):
                        if not isinstance(vol, dict):
                            issues.append(f"{eid}: volumes[{i}] must be an object")
                            continue
                        host, container = vol.get("host"), vol.get("container")
                        if not isinstance(host, str) or not host:
                            issues.append(
                                f"{eid}: volumes[{i}].host must be a non-empty string")
                        elif not os.path.isabs(host):
                            issues.append(
                                f"{eid}: volumes[{i}].host must be an absolute path")
                        else:
                            # S3c-1：--mount 字段文法（`:` `,` 空白拒——校验串
                            # 必须等于 Docker 消费的字段）
                            field_issue = engine_mod.mount_field_issue(host)
                            if field_issue:
                                issues.append(
                                    f"{eid}: volumes[{i}].host {field_issue}")
                            else:
                                # S3b-1/S3c-3（R-O3-7）：根/socket/运行时
                                # socket/系统目录 denylist（realpath 归一后
                                # 判定，含 symlink 解析）
                                for issue in engine_mod.bind_mount_host_issues(host):
                                    issues.append(
                                        f"{eid}: volumes[{i}].host {issue}")
                        if not isinstance(container, str) or not container:
                            issues.append(
                                f"{eid}: volumes[{i}].container must be "
                                "a non-empty string")
                        elif not os.path.isabs(container):
                            # S3c-1：容器目的地必须绝对路径（--mount target）
                            issues.append(
                                f"{eid}: volumes[{i}].container must be "
                                "an absolute path")
                        else:
                            field_issue = engine_mod.mount_field_issue(container)
                            if field_issue:
                                issues.append(
                                    f"{eid}: volumes[{i}].container {field_issue}")
                        if "ro" in vol and not isinstance(vol["ro"], bool):
                            issues.append(f"{eid}: volumes[{i}].ro must be a boolean")
            env = spec.get("env")
            if env is not None:
                if not isinstance(env, dict) or not all(
                        isinstance(k, str) and isinstance(v, str)
                        for k, v in env.items()):
                    issues.append(f"{eid}: env must be an object of string to string")
                else:
                    # S3c-4 + S3d-5：env 键文法（严格标识符）先于保护键检查；
                    # 不回显原始键串（日志注入/泄漏面）——只报计数 + 期望文法
                    bad_key_count = sum(1 for k in env
                                        if not packs_mod.env_key_valid(k))
                    if bad_key_count:
                        issues.append(
                            f"{eid}: env 有 {bad_key_count} 个键不符合 "
                            f"[A-Za-z_][A-Za-z0-9_]* 文法（键内容不予回显）")
                    # S3b-2：容器 env 与 launch.env 同边界（A-ENG3 同规）——
                    # 启动链路/加速设备可见性键不开放容器声明覆盖
                    hits = sorted(k for k in env if _is_protected_env_key(k))
                    if hits:
                        issues.append(
                            f"{eid}: env 保护键禁止覆盖: {', '.join(hits)}"
                            "（IF config.py@8c9f490:776-782 同规；"
                            "运行链路/设备可见性键不开放声明覆盖）")
            sp = spec.get("synthetic_placeholder")  # S3b-3：发射期 --pull=never 依据
            if sp is not None and not isinstance(sp, bool):
                issues.append(f"{eid}: synthetic_placeholder must be a boolean")
            pp = spec.get("pull_policy")  # S3e-2(a)：no-pull 持久字段
            if pp is not None and pp != "never":
                issues.append(f"{eid}: pull_policy 仅支持 \"never\"")
        else:
            launch = spec.get("launch")
            if not isinstance(launch, dict) or not isinstance(launch.get("argv"), list) or \
                    not launch["argv"] or not all(isinstance(a, str) and a for a in launch["argv"]):
                issues.append(f"{eid}: launch.argv must be a non-empty list of strings")
            else:
                env = launch.get("env", {})
                if not isinstance(env, dict) or not all(
                        isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
                    issues.append(f"{eid}: launch.env must be an object of string to string")
                else:
                    hits = sorted(k for k in env if _is_protected_env_key(k))
                    if hits:  # A-ENG3：保护键覆盖 fail-closed（错误列出拒绝键）
                        issues.append(
                            f"{eid}: launch.env 保护键禁止覆盖: {', '.join(hits)}"
                            "（IF config.py@8c9f490:776-782 同规；"
                            "运行链路/设备可见性键不开放声明覆盖）")
        sleep = spec.get("sleep")
        if sleep is not None and \
                (not isinstance(sleep, dict) or not isinstance(sleep.get("enabled"), bool)):
            issues.append(f"{eid}: sleep must be an object with boolean enabled")
        rt = spec.get("ready_timeout")  # M3：类型化——非数字会在账本写入后 ValueError 漏杀子进程
        if rt is not None and (isinstance(rt, bool) or not isinstance(rt, int) or rt < 1):
            issues.append(f"{eid}: ready_timeout must be a positive integer")
        iot = spec.get("idle_timeout_s")  # S9：可选，正整数秒（缺省无到期归还）
        if iot is not None and (isinstance(iot, bool) or not isinstance(iot, int)
                                or iot < 1):
            issues.append(f"{eid}: idle_timeout_s must be a positive integer")
        api_key = spec.get("api_key")
        if api_key is not None and not isinstance(api_key, str):
            issues.append(f"{eid}: api_key must be a string")
        an = spec.get("anthropic_native")  # 0.1.6 桥：缺省容忍，非 bool 拒绝
        if an is not None and not isinstance(an, bool):
            issues.append(f"{eid}: anthropic_native must be a boolean")
        hu = spec.get("health_url")  # A-ENG5：可选健康端点覆盖（相对路径）
        if hu is not None and (
                not isinstance(hu, str) or not hu.startswith("/")
                or hu.startswith("//") or len(hu) < 2
                or not _valid_health_request_target(hu)):
            issues.append(
                f"{eid}: health_url must be a relative request-target starting"
                " with '/'（探活端点覆盖；绝对/协议相对 URL、原始空格/控制"
                "字符、未编码非 ASCII 拒绝——探针只打引擎本机端口）")
    return issues


def _valid_key_name(name) -> bool:
    """P2（D1）：key 名称 1-100 字符、无控制字符（IF key_store 词族）。"""
    return (isinstance(name, str) and 0 < len(name) <= 100
            and not any(ord(c) < 32 or ord(c) == 127 for c in name))


def _parse_expires_at(value) -> datetime | None:
    """ISO 8601 且须 timezone-aware；不可解析返回 None（数据面按 fail-closed 处置）。"""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def _key_effective(e: dict) -> bool:
    """终审 I-D：该 key 此刻能否真实通过数据面闸（判据与 _handle_inference 逐字同源：
    停用 / 过期 / 过期时间非法（fail-closed）都算无效）。"""
    if e.get("enabled") is False:
        return False
    exp = _parse_expires_at(e.get("expires_at"))
    if exp is None and e.get("expires_at") is not None:
        return False
    if exp is not None and exp <= datetime.now(timezone.utc):
        return False
    return True


def _is_loopback_name(name: str) -> bool:
    """终审 C4：回环名判定（ipaddress 语义，无 startswith 前缀陷阱）。"""
    if not name:
        return False
    n = name.strip("[]")
    if n == "localhost":
        return True
    try:
        import ipaddress
        return ipaddress.ip_address(n).is_loopback
    except ValueError:
        return False


def _host_header_name(value: str) -> str:
    """Host 头取主机名（剥端口；IPv6 兼容 [::1]:port 与裸 ::1）。"""
    v = (value or "").strip()
    if v.startswith("["):
        end = v.find("]")
        return v[1:end] if end != -1 else v[1:]
    if v.count(":") == 1:  # host:port（IPv4/主机名）
        return v.rsplit(":", 1)[0]
    return v


def _extract_profile_key_channel(specs: dict) -> tuple[dict, dict[str, str], list[str]]:
    """write-only key 通道（A2 同则，与 /admin/keys 一致）——输入契约携带明文
    key，落盘只存 ref，明文进 secrets/upstreams/<pid>；CAS 先行、落盘在后，
    409 零副作用。单域 PUT /admin/profiles 与组合提交 /admin/config 共用
    （块1 T2）。调用方保证 specs 是 dict。返回 (stripped, keys_in, issues)。"""
    keys_in: dict[str, str] = {}
    issues: list[str] = []
    stripped: dict = {}
    for pid, spec in specs.items():
        if isinstance(spec, dict) and "key" in spec:
            k = spec.pop("key")
            if not isinstance(k, str) or not k or \
                    any(ord(c) < 32 or ord(c) == 127 for c in k):
                # 安全评审 #7-5：明文进 Authorization 头——空值与
                # 控制字符（含 CRLF 头注入形）写通道 fail-closed；
                # 错误信息只述形状不回显值本身。
                issues.append(f"{pid}: key 必须为不含控制字符的非空字符串（write-only 通道）")
                continue
            ref = spec.get("credential_ref")
            if ref is not None and ref != f"upstreams/{pid}":
                # key 通道只写本条目派生槽位；显式他指 ref 并存 → fail-closed
                issues.append(f"{pid}: key 与他指 credential_ref 不得并存")
                continue
            keys_in[pid] = k
            spec["credential_ref"] = f"upstreams/{pid}"
        stripped[pid] = spec
    return stripped, keys_in, issues


def _validate_keys(keys) -> list[str]:
    if not isinstance(keys, list):
        return ["keys must be a list"]
    issues: list[str] = []
    for i, entry in enumerate(keys):
        if not isinstance(entry, dict):
            issues.append(f"keys[{i}]: entry must be an object")
            continue
        if not isinstance(entry.get("id"), str) or not entry["id"]:
            issues.append(f"keys[{i}]: id must be a non-empty string")
        elif not config.profile_id_valid(entry["id"]):
            # 安全评审 #8：id 派生 secrets 槽位 keys/<id>——必须是单安全段
            #（拒嵌套/穿越/带空白 id，防 500 与越界槽位）
            issues.append(f"keys[{i}]: id 必须是单安全段"
                          "（字母数字开头，限 [A-Za-z0-9._-]）")
        if not isinstance(entry.get("key"), str) or not entry["key"]:
            issues.append(f"keys[{i}]: key must be a non-empty string")
        name = entry.get("name")
        if name is not None and not _valid_key_name(name):
            issues.append(f"keys[{i}]: name must be a string of 1-100 chars without control characters")
        if entry.get("expires_at") is not None and _parse_expires_at(entry.get("expires_at")) is None:
            issues.append(f"keys[{i}]: expires_at must be a timezone-aware ISO 8601 datetime")
        enabled = entry.get("enabled")
        if enabled is not None and not isinstance(enabled, bool):
            issues.append(f"keys[{i}]: enabled must be a boolean")
    return issues
