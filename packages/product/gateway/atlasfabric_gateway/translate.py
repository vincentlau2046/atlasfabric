"""0.1.6 协议转换桥：Anthropic /v1/messages ↔ OpenAI /v1/chat/completions。

语义基线（2026-12-06 用户裁决）：弃 IF anthropic_translate.py 语义，按
CC-Switch（farion1231/cc-switch）transform.rs / streaming.rs / inline_think.rs
的成熟方案移植；只移植语义，不搬运代码。stdlib-only。

要点：
- 请求：billing-header 首行剥离、system 数组 join、tool_use/tool_result 映射
  （结果序 assistant→tool→user）、tools 清洗（BatchTool 过滤、description 缺省
  省略不写 null、format:"uri" 递归剥离）、tool_choice 映射、o 系
  max_completion_tokens、stream 补 include_usage、中段 system 降级 user。
- 响应：{"data":{choices}} 信封解包、reasoning_content→thinking、首段内联
  think 块拆分、tool_calls 与旧 function_call 兜底、finish_reason 映射 +
  has_tool_use 兜底、usage 三桶互斥恒等（input+cache_read+cache_creation ==
  prompt_tokens）与桩 0 回退链。
- SSE：SseToAnthropic 事件机（迟到启动缓冲、无限空白中止、finish 去重、
  [DONE] 终态、错误路径不伪装成功终止）。
"""

import json

# ── 内联 think 标签（两对；尖括号形式以拼接构造，防字面量在传输层被吞）──
_THINK_OPEN = "<" + "think" + ">"
_THINK_CLOSE = "</" + "think" + ">"
_THINKING_OPEN = "<thinking>"
_THINKING_CLOSE = "</thinking>"
_PAIRS = ((_THINK_OPEN, _THINK_CLOSE), (_THINKING_OPEN, _THINKING_CLOSE))
# 标签与内容之间的分隔符：只认换行（空格/制表符可能是正文缩进）。
_SEPARATORS = "\r\n"
_BILLING_PREFIX = "x-anthropic-billing-header:"
_FINISH_MAP = {"stop": "end_turn", "length": "max_tokens",
               "tool_calls": "tool_use", "function_call": "tool_use",
               "content_filter": "end_turn"}
_ERROR_TYPES = {401: "authentication_error", 403: "authentication_error",
                429: "rate_limit_error", 400: "invalid_request_error",
                404: "invalid_request_error", 422: "invalid_request_error"}


def canonical_json_string(value):
    """键序稳定 JSON（提示缓存稳定）；不可序列化值回退 str。"""
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        return json.dumps(str(value), ensure_ascii=False)


def strip_leading_anthropic_billing_header(text):
    """仅当首行以 billing-header 前缀开头时剥离该首行（#2350 前缀缓存稳定）。"""
    if not isinstance(text, str) or not text:
        return text
    first, _, rest = text.partition("\n")
    if first.startswith(_BILLING_PREFIX):
        return rest
    return text


def is_openai_o_series(model):
    """o 系列判定：模型名 o + ASCII 数字开头（o1/o3/o4-…）。"""
    m = model or ""
    return len(m) >= 2 and m[0] == "o" and "0" <= m[1] <= "9"


def supports_reasoning_effort(model):
    m = model or ""
    return is_openai_o_series(m) or m.startswith("gpt-5")


def effort_from_thinking(thinking):
    """thinking 块 → reasoning_effort；disabled/未知 → None（不声明）。"""
    if not isinstance(thinking, dict):
        return None
    ttype = thinking.get("type")
    if ttype == "adaptive":
        return "xhigh"
    if ttype == "enabled":
        budget = thinking.get("budget_tokens")
        if isinstance(budget, (int, float)) and not isinstance(budget, bool):
            if budget < 4000:
                return "low"
            if budget < 16000:
                return "medium"
            return "high"
    return None


def clamp_reasoning_effort_for_model(effort, model):
    if not effort:
        return effort
    m = model or ""
    if m == "gpt-5-pro":
        return {"xhigh": "high", "max": "high"}.get(effort, effort)
    if m.endswith("-pro") and effort == "low":
        return "medium"
    return effort


# ── 请求：Anthropic → OpenAI ────────────────────────────────────────────


def _strip_uri_formats(node):
    if isinstance(node, dict):
        return {k: _strip_uri_formats(v) for k, v in node.items()
                if not (k == "format" and v == "uri")}
    if isinstance(node, list):
        return [_strip_uri_formats(x) for x in node]
    return node


def clean_schema(schema):
    """根 schema 补 type/properties 缺省；format:"uri" 递归剥离。"""
    s = _strip_uri_formats(schema) if isinstance(schema, dict) else {}
    if not isinstance(s, dict):
        s = {}
    s = dict(s)
    if "type" not in s:
        s["type"] = "object"
    if "properties" not in s:
        s["properties"] = {}
    return s


def map_tool_choice_to_chat(tool_choice):
    """any→required；auto/none 直映；tool→function 选择器；未知 → None。"""
    if isinstance(tool_choice, dict):
        t = tool_choice.get("type")
        if t == "any":
            return "required"
        if t == "none":
            return "none"
        if t == "auto":
            return "auto"
        if t == "tool" and tool_choice.get("name"):
            return {"type": "function",
                    "function": {"name": tool_choice["name"]}}
        return None
    if tool_choice == "any":
        return "required"
    if tool_choice in ("auto", "none", "required"):
        return tool_choice
    return None


def _system_text(system):
    if isinstance(system, str):
        return system
    if isinstance(system, list):
        texts = [b["text"] for b in system
                 if isinstance(b, dict) and isinstance(b.get("text"), str)]
        return "\n".join(texts)
    return ""


def _content_parts_to_chat(blocks):
    """Anthropic blocks → OpenAI 多模态 content 数组（user 消息用）。
    裸字符串块规整为 text（终审 I18）；image source 非映射 → TypeError（服务层转 400）。"""
    parts = []
    for b in blocks or []:
        if isinstance(b, str):
            if b:
                parts.append({"type": "text", "text": b})
            continue
        if not isinstance(b, dict):
            continue
        btype = b.get("type")
        if btype == "text" and isinstance(b.get("text"), str):
            parts.append({"type": "text", "text": b["text"]})
        elif btype == "image":
            src = b.get("source")
            if not isinstance(src, dict):
                raise TypeError("image source must be a mapping")
            if src.get("type") == "base64":
                url = "data:%s;base64,%s" % (src.get("media_type") or "",
                                             src.get("data") or "")
                parts.append({"type": "image_url", "image_url": {"url": url}})
            elif src.get("type") == "url" and isinstance(src.get("url"), str):
                parts.append({"type": "image_url",
                              "image_url": {"url": src["url"]}})
    return parts


def _convert_assistant(m, preserve_reasoning_content):
    texts = []
    reasoning = []
    tool_calls = []
    blocks = m.get("content")
    if isinstance(blocks, str):
        texts.append(blocks)
    elif isinstance(blocks, list):
        for b in blocks:
            if isinstance(b, str):  # 裸字符串块规整为 text（终审 I18）
                texts.append(b)
                continue
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "text" and isinstance(b.get("text"), str):
                texts.append(b["text"])
            elif bt == "tool_use":
                inp = b.get("input")
                args = canonical_json_string(inp if inp is not None else {})
                tool_calls.append({"id": b.get("id") or "", "type": "function",
                                   "function": {"name": b.get("name") or "",
                                                "arguments": args}})
            elif bt in ("thinking", "redacted_thinking"):
                th = b.get("thinking")
                if isinstance(th, str) and th:
                    reasoning.append(th)
    msg = {"role": "assistant",
           "content": "\n".join(texts) if texts else None}
    if preserve_reasoning_content and reasoning:
        msg["reasoning_content"] = "\n".join(reasoning)
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return [msg]


def _convert_user(m):
    content = m.get("content")
    role = m.get("role") or "user"
    if isinstance(content, str):
        return [{"role": role, "content": content}]
    blocks = content if isinstance(content, list) else []
    msgs = []
    tail = []
    for b in blocks:
        if isinstance(b, str):  # 裸字符串块规整为 text（终审 I18）
            tail.extend(_content_parts_to_chat([b]))
            continue
        if not isinstance(b, dict):
            continue
        if b.get("type") == "tool_result":
            inner = b.get("content")
            if isinstance(inner, str):
                text = inner
            else:
                text = canonical_json_string(inner if inner is not None else "")
            msgs.append({"role": "tool",
                         "tool_call_id": b.get("tool_use_id") or "",
                         "content": text})
        else:
            tail.extend(_content_parts_to_chat([b]))
    if tail:
        msgs.append({"role": "user", "content": tail})
    return msgs


def anthropic_to_openai(body, preserve_reasoning_content=False):
    """Anthropic /v1/messages 请求体 → OpenAI chat 请求体。不改动入参。"""
    if not isinstance(body, dict):
        raise TypeError("body must be a dict")
    model = body.get("model") or ""
    out = {"model": model}
    mt = body.get("max_tokens")
    if mt is not None:
        if is_openai_o_series(model):
            out["max_completion_tokens"] = mt
        else:
            out["max_tokens"] = mt
    for key in ("temperature", "top_p"):
        if body.get(key) is not None:
            out[key] = body[key]
    if body.get("stop_sequences"):
        out["stop"] = body["stop_sequences"]
    if body.get("stream"):
        out["stream"] = True
        opts = dict(body["stream_options"]) if isinstance(
            body.get("stream_options"), dict) else {}
        opts["include_usage"] = True
        out["stream_options"] = opts
    effort = effort_from_thinking(body.get("thinking"))
    if effort and supports_reasoning_effort(model):
        out["reasoning_effort"] = clamp_reasoning_effort_for_model(effort, model)

    messages = []
    sys_text = strip_leading_anthropic_billing_header(
        _system_text(body.get("system")))
    if sys_text:
        messages.append({"role": "system", "content": sys_text})
    seen_non_system = False
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role == "system":
            raw = m.get("content")
            text = raw if isinstance(raw, str) else _system_text(raw)
            if seen_non_system:
                # 中段 system 降级 user（首段连续 system run 保留）
                messages.append({"role": "user", "content": text})
            else:
                text = strip_leading_anthropic_billing_header(text)
                if text:
                    messages.append({"role": "system", "content": text})
            continue
        seen_non_system = True
        if role == "assistant":
            messages.extend(_convert_assistant(m, preserve_reasoning_content))
        else:
            messages.extend(_convert_user(m))
    out["messages"] = messages

    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        chat_tools = []
        for t in tools:
            if not isinstance(t, dict):
                continue
            if t.get("type") == "BatchTool" or t.get("name") == "BatchTool":
                continue
            fn = {"name": t.get("name")}
            if isinstance(t.get("description"), str):
                fn["description"] = t["description"]  # 缺省省略，不写 null
            fn["parameters"] = clean_schema(t.get("input_schema"))
            chat_tools.append({"type": "function", "function": fn})
        if chat_tools:
            out["tools"] = chat_tools
    tc = body.get("tool_choice")
    if tc is not None:
        mapped = map_tool_choice_to_chat(tc)
        if mapped is not None:
            out["tool_choice"] = mapped
    return out


# ── 响应：OpenAI → Anthropic ────────────────────────────────────────────


def _first_positive(*values):
    for v in values:
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return int(v)
    return 0


def _usage_buckets(usage):
    """三桶互斥恒等：input + cache_read + cache_creation == prompt_tokens。

    桩 0 中转：显式 0 视为未上报，沿回退链向后找（#8041）。
    """
    if not isinstance(usage, dict):
        return {"input_tokens": 0, "output_tokens": 0}
    prompt = usage.get("prompt_tokens")
    prompt = prompt if isinstance(prompt, (int, float)) and not isinstance(
        prompt, bool) else 0
    completion = usage.get("completion_tokens")
    completion = completion if isinstance(completion, (int, float)) and not \
        isinstance(completion, bool) else 0
    details = usage.get("prompt_tokens_details")
    details = details if isinstance(details, dict) else {}
    cache_read = _first_positive(usage.get("cache_read_input_tokens"),
                                 details.get("cached_tokens"),
                                 usage.get("prompt_cache_hit_tokens"))
    cache_creation = _first_positive(usage.get("cache_creation_input_tokens"),
                                     details.get("cache_write_tokens"))
    inp = int(prompt) - cache_read - cache_creation
    buckets = {"input_tokens": max(inp, 0),
               "output_tokens": int(completion)}
    if cache_read > 0:
        buckets["cache_read_input_tokens"] = cache_read
    if cache_creation > 0:
        buckets["cache_creation_input_tokens"] = cache_creation
    return buckets


def _parse_arguments(args):
    if isinstance(args, dict):
        return args
    if isinstance(args, str) and args:
        try:
            v = json.loads(args)
        except ValueError:
            return {}
        return v if isinstance(v, dict) else {}
    return {}


def _split_leading_think_block(text):
    """非流式：正文开头的内联 think 块拆成 (思考, 正文)。

    开头不是 think 块或块未闭合 → None。容忍开闭标签不配对。
    """
    after_ws = text.lstrip()
    after = None
    for open_tag, _ in _PAIRS:
        if after_ws.startswith(open_tag):
            after = after_ws[len(open_tag):]
            break
    if after is None:
        return None
    close = None
    for _, close_tag in _PAIRS:
        pos = after.find(close_tag)
        if pos != -1 and (close is None or pos < close[0]):
            close = (pos, close_tag)
    if close is None:
        return None
    close_start, close_tag = close
    answer = after[close_start + len(close_tag):].lstrip(_SEPARATORS)
    thinking = after[:close_start].strip(_SEPARATORS)
    return thinking, answer


def map_finish_reason(fr):
    return _FINISH_MAP.get(fr)


def openai_to_anthropic(resp, model=""):
    """OpenAI chat 响应 → Anthropic message（含 {"data":{…}} 信封解包）。"""
    if not isinstance(resp, dict):
        resp = {}
    data = resp.get("data")
    if isinstance(data, dict) and isinstance(data.get("choices"), list):
        resp = data
    choices = resp.get("choices") or []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    msg = choice.get("message")
    msg = msg if isinstance(msg, dict) else {}

    content = []
    rc = msg.get("reasoning_content")
    if isinstance(rc, str) and rc:
        content.append({"type": "thinking", "thinking": rc})
    seg_thinking = []
    seg_text = []
    raw = msg.get("content")
    if isinstance(raw, str):
        seg_text.append(raw)
    elif isinstance(raw, list):
        for seg in raw:
            if not isinstance(seg, dict):
                continue
            st = seg.get("type")
            if st in ("text", "output_text") and isinstance(seg.get("text"), str):
                seg_text.append(seg["text"])
            elif st == "thinking" and isinstance(seg.get("thinking"), str):
                seg_thinking.append(seg["thinking"])
    for th in seg_thinking:
        content.append({"type": "thinking", "thinking": th})
    joined = "".join(seg_text)
    split = _split_leading_think_block(joined)
    if split is not None:
        th, answer = split
        if th:
            content.append({"type": "thinking", "thinking": th})
        if answer:
            content.append({"type": "text", "text": answer})
    elif joined:
        content.append({"type": "text", "text": joined})
    refusal = msg.get("refusal")
    if isinstance(refusal, str) and refusal:
        content.append({"type": "text", "text": refusal})

    tool_used = False
    for tc in msg.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function")
        fn = fn if isinstance(fn, dict) else {}
        content.append({"type": "tool_use", "id": tc.get("id") or "",
                        "name": fn.get("name") or "",
                        "input": _parse_arguments(fn.get("arguments"))})
        tool_used = True
    fc = msg.get("function_call")
    if isinstance(fc, dict) and fc.get("name"):
        content.append({"type": "tool_use", "id": "fc_0", "name": fc["name"],
                        "input": _parse_arguments(fc.get("arguments"))})
        tool_used = True

    fr = choice.get("finish_reason")
    if fr is None:
        stop = "tool_use" if tool_used else "end_turn"
    else:
        stop = map_finish_reason(fr) or "end_turn"  # 未知 → end_turn
    if tool_used and stop != "tool_use":
        stop = "tool_use"  # has_tool_use 兜底

    return {"id": resp.get("id") or "msg_bridge",
            "type": "message",
            "role": "assistant",
            "model": model or resp.get("model") or "",
            "content": content,
            "stop_reason": stop,
            "stop_sequence": None,
            "usage": _usage_buckets(resp.get("usage"))}


# ── 流式：SSE 事件机 ────────────────────────────────────────────────────


def sse_event_bytes(event):
    """(event_name, data) → SSE 字节帧。"""
    name, data = event
    return ("event: %s\ndata: %s\n\n"
            % (name, json.dumps(data, ensure_ascii=False))).encode("utf-8")


class _InlineThinkSplitter:
    """流式内联 think 块剥离：Detecting/Reasoning/Text 三态（移植语义）。"""

    def __init__(self):
        self._mode = "detecting"
        self._buffer = ""
        self._strip_sep = False

    def push(self, delta):
        """喂入 content 增量 → (thinking 增量, 正文增量)，均可为 None。"""
        if self._mode == "text":
            return None, self._push_text(delta)
        self._buffer += delta
        if self._mode == "detecting":
            decision = self._prefix_decision()
            if decision == "need_more":
                return None, None
            if decision == "reasoning":
                self._mode = "reasoning"
                self._strip_sep = True
                after_ws = self._buffer.lstrip()
                rest = ""
                for open_tag, _ in _PAIRS:
                    if after_ws.startswith(open_tag):
                        rest = after_ws[len(open_tag):]
                        break
                self._buffer = rest
                return self._drain()
            self._mode = "text"
            text, self._buffer = self._buffer, ""
            return None, self._nonempty(text)
        return self._drain()

    def flush(self):
        """边界冲刷（幂等）：未闭合 think 块按思考下发，Detecting 缓冲按正文。"""
        buffered, self._buffer = self._buffer, ""
        was_reasoning = self._mode == "reasoning"
        self._mode = "text"
        self._strip_sep = False
        if was_reasoning:
            return self._nonempty(buffered), None
        return None, self._nonempty(buffered)

    def _prefix_decision(self):
        trimmed = self._buffer.lstrip()
        if not trimmed:
            return "need_more"
        for open_tag, _ in _PAIRS:
            if trimmed.startswith(open_tag):
                return "reasoning"
        for open_tag, _ in _PAIRS:
            if open_tag.startswith(trimmed):
                return "need_more"
        return "text"

    def _push_text(self, delta):
        if not self._strip_sep:
            return self._nonempty(delta)
        rest = delta.lstrip(_SEPARATORS)
        if not rest:
            return None  # 整个增量都是分隔符，正文还没开始
        self._strip_sep = False
        return rest

    def _drain(self):
        if self._strip_sep:
            self._buffer = self._buffer.lstrip(_SEPARATORS)
            if not self._buffer:
                return None, None
            self._strip_sep = False
        close = self._find_close_tag(self._buffer)
        if close is not None:
            close_start, close_tag = close
            buffered, self._buffer = self._buffer, ""
            self._mode = "text"
            self._strip_sep = True
            thinking = buffered[:close_start].rstrip(_SEPARATORS)
            text = self._push_text(buffered[close_start + len(close_tag):])
            return self._nonempty(thinking), text
        holdback = self._holdback_len(self._buffer)
        split_at = len(self._buffer) - holdback
        thinking = self._buffer[:split_at]
        self._buffer = self._buffer[split_at:]
        return self._nonempty(thinking), None

    @staticmethod
    def _find_close_tag(text):
        best = None
        for _, close_tag in _PAIRS:
            pos = text.find(close_tag)
            if pos != -1 and (best is None or pos < best[0]):
                best = (pos, close_tag)
        return best

    @staticmethod
    def _holdback_len(buffer):
        """扣住不下发的尾长：可能是闭合标签真前缀的最长后缀 + 其前换行。"""
        partial = 0
        for _, close_tag in _PAIRS:
            for length in range(len(close_tag) - 1, 0, -1):
                if buffer.endswith(close_tag[:length]):
                    if length > partial:
                        partial = length
                    break
        body = buffer[:len(buffer) - partial] if partial else buffer
        return len(buffer) - len(body.rstrip(_SEPARATORS))

    @staticmethod
    def _nonempty(text):
        return text if text else None


class _ToolBlock:
    __slots__ = ("anthropic_index", "pending", "upstream_id", "name", "ws_run")

    def __init__(self, anthropic_index):
        self.anthropic_index = anthropic_index  # -1 = 未启动（迟到启动缓冲）
        self.pending = ""
        self.upstream_id = None  # id/name 分片到达：逐位记忆（终审 I16）
        self.name = None
        self.ws_run = 0          # 跨 chunk 连续空白累计（终审 I16）


# 迟到启动缓冲上限：id/name 永不到达的 args 流不无界累积（终审 I16）
_TOOL_PENDING_CAP = 1 << 20


class SseToAnthropic:
    """OpenAI chat.completion.chunk 流 → Anthropic SSE 事件序列。

    feed(chunk: dict) 收解析后的 JSON chunk；feed("[DONE]") 收终态哨兵；
    finish() 收上游 EOF；abort(message) 收错误路径。事件为 (name, data) 列表。
    """

    def __init__(self, model=""):
        self._model = model or ""
        self._started = False
        self._terminal = False
        self._finish_seen = False
        self._stop_reason = None  # finish_reason 冻结；message_delta 终态单发
        self._usage = None
        self._next_index = 0
        self._open_think = None
        self._open_text = None
        self._tools = {}          # 上游 tool index → _ToolBlock
        self._dead_tools = set()  # 无限空白中止的上游 tool index
        self._splitter = _InlineThinkSplitter()
        self._msg_id = "msg_bridge"

    def feed(self, chunk):
        if self._terminal:
            return []
        if isinstance(chunk, str):
            if chunk.strip() == "[DONE]":
                return self._terminate()
            return []
        if not isinstance(chunk, dict):
            return []
        err = chunk.get("error")
        if err is not None:
            # 流内错误帧（部分后端把错误混进 200 SSE）：event:error，不伪装成功
            return self._abort_events(_error_message(err))
        events = []
        usage = chunk.get("usage")
        if isinstance(usage, dict) and usage:
            self._usage = usage  # usage 先记账：message_start 可能同 chunk 到
        choices = chunk.get("choices")
        if not self._started and isinstance(choices, list) and choices:
            self._started = True
            if isinstance(chunk.get("id"), str) and chunk["id"]:
                self._msg_id = chunk["id"]
            events.append(("message_start", self._message_start()))
        if isinstance(choices, list):
            for choice in choices:
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta")
                if isinstance(delta, dict):
                    events.extend(self._non_tool_events(delta))
                    events.extend(self._tool_events(delta))
                fr = choice.get("finish_reason")
                if fr:
                    # 冻结 stop_reason（重复 finish 去重：末者胜）；
                    # message_delta 终态一次性发出，usage 取最终权值（I14）
                    self._finish_seen = True
                    self._stop_reason = map_finish_reason(fr) or "end_turn"
        return events

    def finish(self):
        """上游 EOF：见过 finish_reason → 正常收尾；纯截断 → event:error（I12）。"""
        if self._terminal:
            return []
        if self._finish_seen:
            return self._terminate()
        return self._abort_events("upstream stream ended without completion")

    def abort(self, message):
        """错误路径：冲刷残留 + event:error；不伪装成功终止。"""
        if self._terminal:
            return []
        return self._abort_events(message)

    # ── 内部 ──

    def _abort_events(self, message):
        events = self._flush_splitter()
        events.append(("error", {"type": "error",
                                 "error": {"type": "stream_error",
                                           "message": str(message)}}))
        self._terminal = True
        return events

    def _message_start(self):
        return {"type": "message_start",
                "message": {"id": self._msg_id, "type": "message",
                            "role": "assistant", "model": self._model,
                            "content": [], "stop_reason": None,
                            "stop_sequence": None,
                            "usage": _usage_buckets(self._usage)}}

    def _terminate(self):
        events = self._flush_splitter()
        for idx in self._open_block_indices():
            events.append(("content_block_stop",
                           {"type": "content_block_stop", "index": idx}))
        self._open_think = self._open_text = None
        self._tools = {}
        if self._started:
            # 终态单发 message_delta：stop_reason 冻结自 finish_reason（缺省
            # [DONE] 即成功宣告 → 合成 end_turn，Anthropic 客户端需要
            # stop_reason）；usage 取最终权值——finish 在前 usage 在后不丢账
            events.append(("message_delta", {
                "type": "message_delta",
                "delta": {"stop_reason": self._stop_reason or "end_turn",
                          "stop_sequence": None},
                "usage": _usage_buckets(self._usage)}))
        events.append(("message_stop", {"type": "message_stop"}))
        self._terminal = True
        return events

    def _open_block_indices(self):
        idxs = []
        if self._open_think is not None:
            idxs.append(self._open_think)
        if self._open_text is not None:
            idxs.append(self._open_text)
        for st in self._tools.values():
            if st.anthropic_index >= 0:
                idxs.append(st.anthropic_index)
        return idxs

    def _flush_splitter(self):
        th, tx = self._splitter.flush()
        events = []
        if th:
            events.extend(self._emit_thinking(th))
        if tx:
            events.extend(self._emit_text(tx))
        return events

    def _non_tool_events(self, delta):
        events = []
        rc = delta.get("reasoning_content")
        if isinstance(rc, str) and rc:
            events.extend(self._emit_thinking(rc))  # 空 reasoning 不开块
        c = delta.get("content")
        if isinstance(c, str) and c:
            th, tx = self._splitter.push(c)
            if th:
                events.extend(self._emit_thinking(th))
            if tx:
                events.extend(self._emit_text(tx))
        return events

    def _emit_thinking(self, text):
        events = []
        if self._open_think is None:
            self._close_text(events)  # 块切换：先关文本块
            self._open_think = self._next_index
            self._next_index += 1
            events.append(("content_block_start", {
                "type": "content_block_start", "index": self._open_think,
                "content_block": {"type": "thinking", "thinking": ""}}))
        events.append(("content_block_delta", {
            "type": "content_block_delta", "index": self._open_think,
            "delta": {"type": "thinking_delta", "thinking": text}}))
        return events

    def _emit_text(self, text):
        events = []
        if self._open_text is None:
            self._close_think(events)
            self._open_text = self._next_index
            self._next_index += 1
            events.append(("content_block_start", {
                "type": "content_block_start", "index": self._open_text,
                "content_block": {"type": "text", "text": ""}}))
        events.append(("content_block_delta", {
            "type": "content_block_delta", "index": self._open_text,
            "delta": {"type": "text_delta", "text": text}}))
        return events

    def _close_text(self, events):
        if self._open_text is not None:
            events.append(("content_block_stop",
                           {"type": "content_block_stop",
                            "index": self._open_text}))
            self._open_text = None

    def _close_think(self, events):
        if self._open_think is not None:
            events.append(("content_block_stop",
                           {"type": "content_block_stop",
                            "index": self._open_think}))
            self._open_think = None

    def _tool_events(self, delta):
        events = []
        tcs = delta.get("tool_calls")
        if not isinstance(tcs, list):
            return events
        for tc in tcs:
            if not isinstance(tc, dict):
                continue
            idx = tc.get("index")
            if not isinstance(idx, int) or isinstance(idx, bool):
                idx = 0
            if idx in self._dead_tools:
                continue
            fn = tc.get("function")
            fn = fn if isinstance(fn, dict) else {}
            args = fn.get("arguments")
            if isinstance(args, dict):
                args = canonical_json_string(args)
            elif not isinstance(args, str):
                args = None
            state = self._tools.get(idx)
            if state is None:
                state = _ToolBlock(-1)
                self._tools[idx] = state
            tid = tc.get("id")       # id/name 分片到达：逐位记忆，双齐才开块
            if isinstance(tid, str) and tid and not state.upstream_id:
                state.upstream_id = tid
            nm = fn.get("name")
            if isinstance(nm, str) and nm and not state.name:
                state.name = nm
            if state.anthropic_index < 0:
                if not (state.upstream_id and state.name):
                    # 迟到启动缓冲：id/name 未齐先攒 args（有上限，不无界）
                    if args is not None:
                        if len(state.pending) + len(args) > _TOOL_PENDING_CAP:
                            self._dead_tools.add(idx)
                            continue
                        state.pending += args
                    continue
                state.anthropic_index = self._next_index
                self._next_index += 1
                events.append(("content_block_start", {
                    "type": "content_block_start",
                    "index": state.anthropic_index,
                    "content_block": {"type": "tool_use",
                                      "id": state.upstream_id,
                                      "name": state.name, "input": {}}}))
                pending, state.pending = state.pending, ""
                if pending:
                    bomb, text = self._ws_scan(state, pending)
                    if bomb:
                        self._dead_tools.add(idx)
                        continue
                    if text:
                        events.append(self._arg_delta(state, text))
            if args is None or state.anthropic_index < 0:
                continue
            bomb, text = self._ws_scan(state, args)
            if bomb:
                self._dead_tools.add(idx)  # 无限空白 bug：整块中止
                continue
            if text:
                events.append(self._arg_delta(state, text))
        return events

    @staticmethod
    def _arg_delta(state, args):
        return ("content_block_delta", {
            "type": "content_block_delta", "index": state.anthropic_index,
            "delta": {"type": "input_json_delta", "partial_json": args}})

    @staticmethod
    def _ws_scan(state, args):
        """跨 chunk 连续空白累计（终审 I16）：≥500 连续空白（Copilot 无限空白
        bug）→ 整增量丢弃并中止块。返回 (bomb, text)。"""
        run = state.ws_run
        for ch in args:
            if ch in " \t\r\n":
                run += 1
                if run >= 500:
                    return True, None
            else:
                run = 0
        state.ws_run = run
        return False, args


def _error_message(err):
    """流内错误对象 → 人类可读消息（不回显全量结构）。"""
    if isinstance(err, dict) and isinstance(err.get("message"), str) \
            and err["message"]:
        return err["message"]
    if isinstance(err, str) and err:
        return err
    return canonical_json_string(err)[:2000]


def map_upstream_error(status, body):
    """上游非 200 → (status, Anthropic error 信封)。body 为原始字节。"""
    text = ""
    if isinstance(body, bytes):
        text = body.decode("utf-8", "replace")
    elif isinstance(body, str):
        text = body
    text = text.strip()
    message = None
    if text:
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and isinstance(err.get("message"), str):
                message = err["message"]
            elif isinstance(err, str):
                message = err
            elif isinstance(data.get("message"), str):
                message = data["message"]
        if message is None:
            message = text[:2000]
    if not message:
        message = "上游未返回错误内容"
    return status, {"type": "error",
                    "error": {"type": _ERROR_TYPES.get(status, "api_error"),
                              "message": message}}
