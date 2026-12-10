"""0.1.19 S1 反向桥：OpenAI Chat Completions → Anthropic /v1/messages。

设计源 #92 §2.2.1；ledger R-O2-1（新增转换层——正向桥 translate.py 语义
零改动，本模块与之同包并列，仅复用其公开纯函数）。

要点（与正向桥镜像的语义取向）：
- 请求：首段 system/developer 合并顶层 system（中段降级 user——正向桥
  中段 system 降级同则）；user/assistant/tool 转换 + 相邻同角色合并
  （Anthropic 严格交替约束）；tool 结果聚合为 user 内 tool_result 块
  （合并时 tool_result 前置）；tools→input_schema（clean_schema 复用）；
  tool_choice 映射；reasoning_effort→thinking.budget_tokens 阶梯映射；
  缺省 max_tokens 安全兜底（Anthropic 必填）。
- 响应：thinking/text/tool_use/stop_reason → choices[0].message；
  usage 三桶恒等映射（A-B6 口径——prompt_tokens = input + cache_read +
  cache_creation 总输入，cached 单列 cache_read）。
- SSE：Anthropic 事件流 → chat.completion.chunk 标准流（role 首 chunk、
  finish 终块、usage 终块、[DONE] 哨兵）；流内 error 事件 → 纯 data 行
  {"error": …} 帧，不伪装成功（对齐正向桥 0.1.14 语义）。

错误信封/消息提取复用正向桥 map_upstream_error 的同一解析（Anthropic
错误体、纯文本、JSON 兼容），仅换 OpenAI error 对象外壳。

fixture 全脱敏：桩模型名/桩数（无真实模型名/价格/provider 组合）。
"""

import json
import time

from . import translate as translate_mod

# 缺省 max_tokens（Anthropic 必填；OpenAI 请求常缺省——安全兜底值）
_DEFAULT_MAX_TOKENS = 4096
# thinking 开启且 max_tokens ≤ budget 时上抬的余量（Anthropic 要求
# max_tokens > budget_tokens）
_THINKING_TOKEN_MARGIN = 1024
# reasoning_effort → thinking.budget_tokens 阶梯（本仓自定映射；Anthropic
# 要求 budget_tokens ≥ 1024。正向桥 effort_from_thinking 的同族概念，
# 阈值不要求双向可逆）
_THINKING_BUDGET_TOKENS = {"minimal": 1024, "low": 4096, "medium": 8192,
                           "high": 16384, "xhigh": 32768, "max": 32768}
_STOP_TO_FINISH = {"end_turn": "stop", "stop_sequence": "stop",
                   "max_tokens": "length", "tool_use": "tool_calls",
                   "refusal": "content_filter", "pause_turn": "stop"}


def _as_count(value):
    """token 计数规整：非负 int/float（非 bool）→ int，否则 0。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if value < 0:
        return 0
    return int(value)


def _positive_int(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value <= 0:
        return None
    return int(value)


def effort_to_thinking(effort):
    """reasoning_effort → thinking 块；未知/非字符串/none → None（不声明）。"""
    if not isinstance(effort, str):
        return None
    budget = _THINKING_BUDGET_TOKENS.get(effort.strip().lower())
    if budget is None:
        return None
    return {"type": "enabled", "budget_tokens": budget}


def map_chat_tool_choice(tool_choice, parallel_tool_calls=None):
    """OpenAI tool_choice → Anthropic tool_choice；未识别 → None（不声明）。"""
    tc = None
    if tool_choice == "auto":
        tc = {"type": "auto"}
    elif tool_choice == "none":
        tc = {"type": "none"}
    elif tool_choice == "required":
        tc = {"type": "any"}
    elif isinstance(tool_choice, dict) and tool_choice.get("type") == "function":
        fn = tool_choice.get("function")
        if isinstance(fn, dict) and fn.get("name"):
            tc = {"type": "tool", "name": fn["name"]}
    if tc is None:
        return None
    if parallel_tool_calls is False:
        tc["disable_parallel_tool_use"] = True
    return tc


def map_stop_reason_to_finish(stop):
    """Anthropic stop_reason → OpenAI finish_reason；未知/缺失 → None
    （调用方按 stop 兜底——正向桥未知→end_turn 的镜像缺省）。"""
    if not isinstance(stop, str):
        return None
    return _STOP_TO_FINISH.get(stop)


def anthropic_usage_to_chat(usage):
    """Anthropic usage 三桶 → OpenAI usage（恒等映射，A-B6 口径）。

    prompt_tokens = input + cache_read + cache_creation（cache 桶计总量）；
    cached 单列 cache_read（prompt_tokens_details.cached_tokens）；
    completion/total 恒等。与 obs.parse_usage 的 OpenAI 读法互为逆。
    """
    if not isinstance(usage, dict):
        usage = {}
    inp = _as_count(usage.get("input_tokens"))
    cache_read = _as_count(usage.get("cache_read_input_tokens"))
    cache_creation = _as_count(usage.get("cache_creation_input_tokens"))
    out = _as_count(usage.get("output_tokens"))
    prompt = inp + cache_read + cache_creation
    out_usage = {"prompt_tokens": prompt, "completion_tokens": out,
                 "total_tokens": prompt + out}
    if cache_read > 0:
        out_usage["prompt_tokens_details"] = {"cached_tokens": cache_read}
    return out_usage


# ── 请求：OpenAI Chat → Anthropic messages ──────────────────────────────


def _text_block(text):
    return {"type": "text", "text": text}


def _message_text(content):
    """system/developer 消息文本提取：str 直取；数组取 text 部分并 join。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [p.get("text") for p in content
                 if isinstance(p, dict) and isinstance(p.get("text"), str)]
        return "\n".join(t for t in texts if t)
    return ""


def _image_url_to_anthropic(image_url):
    """OpenAI image_url → Anthropic image 块；无法解析 → None（跳过）。"""
    url = image_url.get("url") if isinstance(image_url, dict) else image_url
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("data:"):
        head, _, data = url.partition(",")
        meta = head[5:]  # 剥 "data:"
        mime = meta.split(";", 1)[0] or "image/png"
        if not mime.startswith("image/") or not data:
            return None
        return {"type": "image",
                "source": {"type": "base64", "media_type": mime,
                           "data": data}}
    if url.startswith(("http://", "https://")):
        return {"type": "image", "source": {"type": "url", "url": url}}
    return None


def _parse_arguments(args):
    """tool_calls.arguments（JSON 字符串）→ dict；解析失败 → {}。"""
    if isinstance(args, dict):
        return args
    if isinstance(args, str) and args:
        try:
            v = json.loads(args)
        except ValueError:
            return {}
        return v if isinstance(v, dict) else {}
    return {}


def _convert_chat_user(m):
    blocks = []
    content = m.get("content")
    if isinstance(content, str):
        if content:
            blocks.append(_text_block(content))
    elif isinstance(content, list):
        for part in content:
            if isinstance(part, str):
                if part:
                    blocks.append(_text_block(part))
                continue
            if not isinstance(part, dict):
                continue
            pt = part.get("type")
            if pt == "text" and isinstance(part.get("text"), str) \
                    and part["text"]:
                blocks.append(_text_block(part["text"]))
            elif pt == "image_url":
                img = _image_url_to_anthropic(part.get("image_url"))
                if img is not None:
                    blocks.append(img)
    return [{"role": "user", "content": blocks}] if blocks else []


def _convert_chat_assistant(m):
    blocks = []
    raw = m.get("content")
    if isinstance(raw, str):
        if raw:
            blocks.append(_text_block(raw))
    elif isinstance(raw, list):
        for part in raw:
            if isinstance(part, str):
                if part:
                    blocks.append(_text_block(part))
                continue
            if isinstance(part, dict) and part.get("type") == "text" \
                    and isinstance(part.get("text"), str) and part["text"]:
                blocks.append(_text_block(part["text"]))
    tcs = m.get("tool_calls")
    if isinstance(tcs, list):
        for tc in tcs:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            fn = fn if isinstance(fn, dict) else {}
            inp = _parse_arguments(fn.get("arguments"))
            blocks.append({"type": "tool_use", "id": tc.get("id") or "",
                           "name": fn.get("name") or "", "input": inp})
    return [{"role": "assistant", "content": blocks}] if blocks else []


def _convert_chat_tool(m):
    inner = m.get("content")
    if isinstance(inner, str):
        content = inner
    elif isinstance(inner, list):
        blocks = []
        for part in inner:
            if isinstance(part, str):
                if part:
                    blocks.append(_text_block(part))
                continue
            if not isinstance(part, dict):
                continue
            pt = part.get("type")
            if pt == "text" and isinstance(part.get("text"), str) \
                    and part["text"]:
                blocks.append(_text_block(part["text"]))
            elif pt == "image_url":
                img = _image_url_to_anthropic(part.get("image_url"))
                if img is not None:
                    blocks.append(img)
        content = blocks
    else:
        content = ""
    return {"role": "user",
            "content": [{"type": "tool_result",
                         "tool_use_id": m.get("tool_call_id") or "",
                         "content": content}]}


def _merge_same_role(messages):
    """相邻同角色合并（Anthropic 严格交替约束）。

    user 消息合并时 tool_result 块前置（Anthropic：tool_result 必须位于
    消息开头；tool 结果消息聚合为 user 后与相邻 user 文本合并的产物）。
    """
    merged = []
    for m in messages:
        if merged and merged[-1]["role"] == m["role"]:
            blocks = list(merged[-1]["content"]) + list(m["content"])
            if m["role"] == "user":
                blocks = ([b for b in blocks if b.get("type") == "tool_result"]
                          + [b for b in blocks
                             if b.get("type") != "tool_result"])
            merged[-1]["content"] = blocks
        else:
            merged.append(m)
    return merged


def chat_to_anthropic(body):
    """OpenAI Chat Completions 请求体 → Anthropic /v1/messages 请求体。

    不改动入参；形状非法（非 dict）→ TypeError（服务层转 400）。
    """
    if not isinstance(body, dict):
        raise TypeError("body must be a dict")
    out = {"model": body.get("model") or ""}

    tool_choice = None
    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        anth_tools = []
        for t in tools:
            if not isinstance(t, dict):
                continue
            fn = t.get("function")
            if not isinstance(fn, dict):
                continue  # 非 function 工具不转发
            entry = {"name": fn.get("name") or "",
                     "input_schema": translate_mod.clean_schema(
                         fn.get("parameters"))}
            if isinstance(fn.get("description"), str):
                entry["description"] = fn["description"]  # 缺省省略，不写 null
            anth_tools.append(entry)
        if anth_tools:
            out["tools"] = anth_tools
            tc = map_chat_tool_choice(body.get("tool_choice"),
                                      body.get("parallel_tool_calls"))
            if tc is not None:
                out["tool_choice"] = tc
                tool_choice = tc

    thinking = effort_to_thinking(body.get("reasoning_effort"))
    # Anthropic：thinking 与强制工具选择不兼容（any/tool）——保工具语义
    #（agent 循环的承载面），丢 thinking（推理为尽力面）
    if thinking is not None and tool_choice is not None \
            and tool_choice.get("type") in ("any", "tool"):
        thinking = None

    mt = _positive_int(body.get("max_completion_tokens"))
    if mt is None:
        mt = _positive_int(body.get("max_tokens"))
    if mt is None:
        mt = _DEFAULT_MAX_TOKENS
    if thinking is not None and mt <= thinking["budget_tokens"]:
        mt = thinking["budget_tokens"] + _THINKING_TOKEN_MARGIN
    out["max_tokens"] = mt

    if thinking is not None:
        # thinking 与 temperature/top_p 修改不兼容——一并省略
        out["thinking"] = thinking
    else:
        for key in ("temperature", "top_p"):
            if body.get(key) is not None:
                out[key] = body[key]

    stop = body.get("stop")
    if isinstance(stop, str) and stop:
        stops = [stop]
    elif isinstance(stop, list):
        stops = [s for s in stop if isinstance(s, str) and s]
    else:
        stops = []
    if stops:
        out["stop_sequences"] = stops[:4]  # Anthropic stop_sequences 上限 4
    if body.get("stream"):
        out["stream"] = True

    messages = []
    system_parts = []
    seen_non_system = False
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role in ("system", "developer"):
            text = _message_text(m.get("content"))
            if not seen_non_system:
                if text:
                    system_parts.append(text)
                continue
            # 中段 system/developer 降级 user（正向桥同则）
            messages.append({"role": "user",
                             "content": [_text_block(text)]})
            continue
        seen_non_system = True
        if role == "assistant":
            messages.extend(_convert_chat_assistant(m))
        elif role == "tool":
            messages.append(_convert_chat_tool(m))
        else:
            messages.extend(_convert_chat_user(m))
    out["messages"] = _merge_same_role(
        [m for m in messages if m.get("content")])
    if system_parts:
        out["system"] = "\n".join(system_parts)
    return out


# ── 响应：Anthropic message → OpenAI chat.completion ────────────────────


def anthropic_to_chat(resp, model=""):
    """Anthropic 非流式 message → OpenAI chat.completion 信封。"""
    if not isinstance(resp, dict):
        resp = {}
    blocks = resp.get("content")
    blocks = blocks if isinstance(blocks, list) else []
    texts = []
    reasoning = []
    tool_calls = []
    for b in blocks:
        if not isinstance(b, dict):
            continue
        bt = b.get("type")
        if bt == "text" and isinstance(b.get("text"), str):
            texts.append(b["text"])
        elif bt == "thinking" and isinstance(b.get("thinking"), str) \
                and b["thinking"]:
            reasoning.append(b["thinking"])
        elif bt == "tool_use":
            inp = b.get("input")
            tool_calls.append(
                {"id": b.get("id") or "", "type": "function",
                 "function": {
                     "name": b.get("name") or "",
                     "arguments": translate_mod.canonical_json_string(
                         inp if inp is not None else {})}})
    msg = {"role": "assistant",
           "content": "\n".join(texts) if texts else None}
    if reasoning:
        msg["reasoning_content"] = "\n".join(reasoning)
    if tool_calls:
        msg["tool_calls"] = tool_calls
    finish = map_stop_reason_to_finish(resp.get("stop_reason")) or "stop"
    if tool_calls and finish != "tool_calls":
        finish = "tool_calls"  # has_tool_use 兜底（正向桥同则）
    return {"id": resp.get("id") or "chatcmpl_bridge",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model or resp.get("model") or "",
            "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
            "usage": anthropic_usage_to_chat(resp.get("usage"))}


# ── 流式：Anthropic SSE → chat.completion.chunk ─────────────────────────


def chat_sse_bytes(payload):
    """(None, data) 帧 → 纯 data 行 SSE 字节（OpenAI chunk 无事件名）。"""
    if payload == "[DONE]":
        return b"data: [DONE]\n\n"
    return ("data: %s\n\n"
            % json.dumps(payload, ensure_ascii=False)).encode("utf-8")


def _error_message(err):
    """流内错误对象 → 人类可读消息（正向桥 _error_message 同规则）。"""
    if isinstance(err, dict) and isinstance(err.get("message"), str) \
            and err["message"]:
        return err["message"]
    if isinstance(err, str) and err:
        return err
    return translate_mod.canonical_json_string(err)[:2000]


class AnthropicSseToChat:
    """Anthropic SSE 事件流 → OpenAI chat.completion.chunk 流。

    feed(event: dict) 收解析后的 Anthropic 事件（非 dict 容忍忽略）；
    finish() 收上游 EOF（未见 message_stop → 错误帧，不伪装成功）；
    abort(message) 收错误路径。产出 (name, data) 帧：name 恒为 None——
    OpenAI chunk 是纯 data 行，由 server 桥接泵经 chat_sse_bytes 序列化；
    错误帧也是纯 data 行 {"error": …}（服务层按 error 语义分类记账）。
    usage 终块随 message_stop 产出（choices 空数组 + OpenAI usage 形），
    其后附 [DONE] 哨兵。
    """

    def __init__(self, model=""):
        self._model = model or ""
        self._terminal = False
        self._role_sent = False
        self._finish_reason = None
        self._usage = {}       # input/cache_read/cache_creation（max 合并）
        self._out_tokens = 0   # output_tokens（max 合并，A-B7 同则）
        self._msg_id = "chatcmpl_bridge"
        self._created = int(time.time())
        self._block_kind = {}  # anthropic block index → "text"|"thinking"|"tool"
        self._tool_index = {}  # anthropic block index → openai tool_calls index
        self._next_tool = 0

    def feed(self, event):
        if self._terminal:
            return []
        if not isinstance(event, dict):
            return []
        etype = event.get("type")
        if etype == "message_start":
            msg = event.get("message")
            msg = msg if isinstance(msg, dict) else {}
            mid = msg.get("id")
            if isinstance(mid, str) and mid:
                self._msg_id = mid
            if not self._model and isinstance(msg.get("model"), str):
                self._model = msg["model"]
            self._merge_usage(msg.get("usage"))
            return [self._role_chunk()]
        if etype == "content_block_start":
            return self._block_start(event)
        if etype == "content_block_delta":
            return self._block_delta(event)
        if etype == "message_delta":
            delta = event.get("delta")
            if isinstance(delta, dict) \
                    and isinstance(delta.get("stop_reason"), str):
                fr = map_stop_reason_to_finish(delta["stop_reason"])
                if fr is not None:
                    self._finish_reason = fr  # 末者胜（正向桥 I14 同则）
            self._merge_usage(event.get("usage"))
            return []
        if etype == "message_stop":
            return self._terminate()
        if etype == "error":
            # 流内错误事件（部分上游把错误混进 200 SSE）：
            # {"error": …} 错误帧，不伪装成功终止
            return self._abort_events(_error_message(event.get("error")))
        return []

    def finish(self):
        """上游 EOF：未见 message_stop → 错误帧（截断，不伪装成功）。"""
        if self._terminal:
            return []
        return self._abort_events("upstream stream ended without completion")

    def abort(self, message):
        if self._terminal:
            return []
        return self._abort_events(str(message))

    # ── 内部 ──

    def _role_chunk(self):
        self._role_sent = True
        return (None, self._chunk({"role": "assistant", "content": ""}))

    def _emit_delta(self, delta):
        events = []
        if not self._role_sent:
            events.append(self._role_chunk())  # 迟到启动：role 首 chunk 补发
        events.append((None, self._chunk(delta)))
        return events

    def _block_start(self, event):
        idx = event.get("index")
        cb = event.get("content_block")
        cb = cb if isinstance(cb, dict) else {}
        bt = cb.get("type")
        if bt in ("text", "thinking"):
            self._block_kind[idx] = bt
            return []
        if bt == "tool_use":
            self._block_kind[idx] = "tool"
            ordinal = self._next_tool
            self._next_tool += 1
            self._tool_index[idx] = ordinal
            return self._emit_delta({"tool_calls": [{
                "index": ordinal, "id": cb.get("id") or "",
                "type": "function",
                "function": {"name": cb.get("name") or "",
                             "arguments": ""}}]})
        return []

    def _block_delta(self, event):
        idx = event.get("index")
        delta = event.get("delta")
        delta = delta if isinstance(delta, dict) else {}
        dt = delta.get("type")
        if dt == "text_delta" and isinstance(delta.get("text"), str) \
                and delta["text"]:
            return self._emit_delta({"content": delta["text"]})
        if dt == "thinking_delta" and isinstance(delta.get("thinking"), str) \
                and delta["thinking"]:
            return self._emit_delta({"reasoning_content": delta["thinking"]})
        if dt == "input_json_delta" \
                and isinstance(delta.get("partial_json"), str) \
                and delta["partial_json"]:
            if idx not in self._tool_index:
                return []  # 孤儿 args 分片（块未声明）忽略
            return self._emit_delta({"tool_calls": [
                {"index": self._tool_index[idx],
                 "function": {"arguments": delta["partial_json"]}}]})
        # signature_delta 等其余增量不映射（OpenAI 无对应面）
        return []

    def _merge_usage(self, usage):
        if not isinstance(usage, dict):
            return
        for key in ("input_tokens", "cache_read_input_tokens",
                    "cache_creation_input_tokens"):
            v = _as_count(usage.get(key))
            if v > self._usage.get(key, 0):
                self._usage[key] = v
        out = _as_count(usage.get("output_tokens"))
        if out > self._out_tokens:
            self._out_tokens = out

    def _terminate(self):
        events = []
        if not self._role_sent:
            events.append(self._role_chunk())
        events.append((None, self._chunk({}, finish_reason=(
            self._finish_reason or "stop"))))
        usage = dict(self._usage)
        usage["output_tokens"] = self._out_tokens
        events.append((None, {
            "id": self._msg_id, "object": "chat.completion.chunk",
            "created": self._created, "model": self._model, "choices": [],
            "usage": anthropic_usage_to_chat(usage)}))
        events.append((None, "[DONE]"))
        self._terminal = True
        return events

    def _abort_events(self, message):
        self._terminal = True
        return [(None, {"error": {"message": str(message),
                                  "type": "stream_error"}})]

    def _chunk(self, delta, finish_reason=None):
        return {"id": self._msg_id, "object": "chat.completion.chunk",
                "created": self._created, "model": self._model,
                "choices": [{"index": 0, "delta": delta,
                             "finish_reason": finish_reason}]}


def map_upstream_error_to_chat(status, body):
    """上游非 200 → (status, OpenAI error 信封)。

    消息提取复用正向桥 map_upstream_error 的同一解析（Anthropic 错误体、
    纯文本、JSON 兼容；桩 0/空体回退链同源），仅换 OpenAI error 外壳。
    """
    _, env = translate_mod.map_upstream_error(status, body)
    err = env.get("error")
    err = err if isinstance(err, dict) else {}
    etype = err.get("type") or "api_error"
    return status, {"error": {"message": err.get("message") or "上游未返回错误内容",
                              "type": etype, "code": etype}}
