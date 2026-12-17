"""模型池处理域（P0-3 G3 拆分——pools_http）。

内容=server.py C/B-E 块（_handle_put_pools.._handle_pool_inference 全族）+模块级
pools helper/常量/_POOL_COOLDOWNS 盒——**纯机械搬移**（T4_TRANSFORM 证据：
docs/sdd/2026-12-15-p03-server-split/t4_extract.py）；行为逐字同由
p03-split-parity.sh 钉。改写面仅注入前缀（injection-ledger.json）。
import 方向不变量：本模块**禁止** import server；跨域调用经 self.（mixin 共享）
或 from .cloud_handlers import（单向允许，如 _split_source_address）。
写者：线 B（vince-pc）——门禁清单 T6 收编。
"""
import fnmatch
import json
import secrets
import sys
import time
import urllib
from urllib.parse import parse_qs, urlsplit

from . import proxy
from . import observability as obs
from .cloud_handlers import (
    CLOUD_USER_AGENT,
    _anthropic_messages_path,
    _openai_chat_path,
    _split_source_address,
)
from . import anthropic_reverse as anthropic_reverse
from .anthropic_sanitize import native_messages_bytes
from . import cloud as cloud_mod
from . import config
from . import packs as packs_mod
from . import pools as pools_mod
from . import translate as translate_mod
import json
import time



# ---- Responses 协议族（T4 单源化：server 回流导入；_handle_inference 与池共用；_positive_int/_image_part 随族入池域？否——嵌套符号随宿主搬移）----

class ResponsesSseScanner:
    """Q38 T2：native responses SSE 旁路扫描器（与 obs.SseUsageScanner 同
    接口面：feed/result/ttft_ms/error_seen/overflow_seen/completed）。
    usage 取 response.completed 事件的 response.usage（input_tokens/
    input_tokens_details.cached_tokens/output_tokens）；response.failed 记
    error_seen；completed 哨兵=response.completed（premature_eof 判据消费）。
    TTFT=首个 response.output_text.delta（A-B8 语义对齐：首内容 delta）。
    单行 1MB 上限同 obs 族（超限丢弃采集缓冲直到下一换行，透传不受影响）。"""

    _MAX_LINE_BYTES = 1 << 20

    def __init__(self, start_monotonic: float | None = None) -> None:
        self._t0 = start_monotonic
        self._buffer = b""
        self._tokens_in = 0
        self._tokens_in_cached = 0
        self._tokens_out = 0
        self._error_seen = False
        self._overflow_seen = False
        self._completed = False
        self._ttft_ms: float | None = None

    def feed(self, chunk: bytes) -> None:
        self._buffer += chunk
        while b"\n" in self._buffer:
            line, _, rest = self._buffer.partition(b"\n")
            self._buffer = rest
            if len(line) > self._MAX_LINE_BYTES:
                self._overflow_seen = True
                continue
            self._consume_line(line.strip())

    def _consume_line(self, line: bytes) -> None:
        if not line.startswith(b"data:"):
            return  # event:/注释行不旁路（事件类型在 data JSON 的 type 字段）
        payload = line[5:].strip()
        if not payload or payload == b"[DONE]":
            return
        try:
            obj = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(obj, dict):
            return
        etype = obj.get("type")
        if (etype == "response.output_text.delta"
                and self._ttft_ms is None and self._t0 is not None):
            self._ttft_ms = (time.monotonic() - self._t0) * 1000.0
        if etype == "response.failed":
            self._error_seen = True
        if etype == "response.completed":
            response = obj.get("response")
            usage = response.get("usage") if isinstance(response, dict) else None
            self._absorb(usage)
            self._completed = True

    def _absorb(self, usage) -> None:
        if not isinstance(usage, dict):
            return
        self._tokens_in = usage.get("input_tokens") or 0
        details = usage.get("input_tokens_details")
        self._tokens_in_cached = (
            details.get("cached_tokens") or 0
            if isinstance(details, dict) else 0)
        self._tokens_out = usage.get("output_tokens") or 0

    @property
    def result(self):
        return (self._tokens_in, self._tokens_in_cached, self._tokens_out)

    @property
    def ttft_ms(self):
        return self._ttft_ms

    @property
    def error_seen(self):
        return self._error_seen

    @property
    def overflow_seen(self):
        return self._overflow_seen

    @property
    def completed(self):
        return self._completed


def _responses_usage_of(data: bytes) -> tuple[int, int, int]:
    """Q38 T2：native responses 非流式体 usage 解析（obs.parse_usage 识
    chat 形不识 responses 形）——解析失败零值（记账缺形不猜）。"""
    try:
        obj = json.loads(data)
        usage = obj.get("usage") if isinstance(obj, dict) else None
        if not isinstance(usage, dict):
            return 0, 0, 0
        details = usage.get("input_tokens_details")
        return (usage.get("input_tokens") or 0,
                details.get("cached_tokens") or 0
                if isinstance(details, dict) else 0,
                usage.get("output_tokens") or 0)
    except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
        return 0, 0, 0


def _openai_responses_path(base_url: str) -> str:
    """Q38 T2：云 openai base 双约定的 responses 补全面路径——与
    _openai_chat_path（cloud_handlers.py，Mac 域）同构同规则（尾 /v1 →
    +/responses；裸 base → +/v1/responses）。本域视图落 pools_http 避免
    跨域 file-touch；对齐由契约 §3 双形判据矩阵钉（test：本 helper(base)
    的全 URL 形 == upstream_face_path(base, "/responses")）。"""
    stripped = (base_url or "").rstrip("/")
    return "/responses" if stripped.endswith("/v1") else "/v1/responses"


def _annotate_responses_transport(decisions, pool_body, runtime) -> None:
    """Q38 T3：逐候选 responses 传输面标注（D-Q38-1 传输分流的可视化——
    选择语义不变）：native=provider 声明 responses 直发（原形出站），
    bridge=responses 入站经 chat 桥（现状语义）。本地/profile 候选恒
    bridge（responses 入站经 chat 映射）。消费方=池控编排抽屉
    （limitations #2 处置升级：transport 盲区消除，选择复用保留）。"""
    by_id = {}
    for c in (pool_body.get("candidates") or []):
        if isinstance(c, dict) and c.get("id"):
            by_id[c["id"]] = c
    native = getattr(runtime, "responses_native", frozenset())
    for d in decisions if isinstance(decisions, list) else []:
        if not isinstance(d, dict):
            continue
        c = by_id.get(d.get("candidate_id")) or {}
        d["responses_transport"] = (
            "native" if c.get("provider") in native else "bridge")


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


def _responses_image_part(part):
    """input_image 件 → chat image_url 件；无法解析 → None（跳过）。"""
    url = part.get("image_url") if isinstance(part, dict) else None
    if not isinstance(url, str) or not url:
        return None
    return {"type": "image_url", "image_url": {"url": url}}

def _responses_positive_int(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if value > 0 else None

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

_POOL_UPSTREAM_STATUS_TYPES = {
    400: "invalid_request_error", 404: "invalid_request_error",
    413: "request_too_large", 422: "invalid_request_error",
    429: "rate_limit_error",
}

CHAT_COMPLETIONS = "/v1/chat/completions"

ANTHROPIC_MESSAGES = "/v1/messages"

_ROUTE_READY_BUDGET_S = 1.0

def _profile_ingress_allows(upstream, protocol: str) -> bool:
    """S5b #1 共享 profile ingress 门（直路由 upstream 分支与池 profile 候选
    转发同用同判，池面不再绕过直路拒绝）：ingress.<protocol> 显式 false →
    拒绝（anthropic/openai 两开关对称）；声明缺失/畸形按放行（写侧
    _validate_profiles 已强制两布尔，磁盘存量宽容）。"""
    ingress = (upstream or {}).get("ingress")
    if not isinstance(ingress, dict):
        return True
    return ingress.get(protocol) is not False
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


def _pool_no_eligible_message(model: str, sel) -> str:
    """no eligible target 的自解释消息（IF _no_eligible_message 同构）：
    逐候选列出排除理由，openai/anthropic 共用。"""
    parts = [f"{d.candidate_id}: {d.reason}"
             for d in sel.decisions if not d.included]
    return (f"No eligible target for {model} "
            f"({', '.join(parts) or 'no candidates'})")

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



class PoolsHandlersMixin:
    """C/B-E 块池 Handler 方法（逐字搬移+注入前缀改写）。"""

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
            revision = config.write_pools(self.deps.root, normalized, expected)
        except config.RevisionConflict as exc:
            self._json(409, {"error": "revision_conflict",
                             "current_revision": exc.current_revision})
            return
        with self.deps._ADMIN_WRITE_LOCK:
            meta = self.deps._generation_meta_locked()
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
        """块4 T5 步骤4：self.deps.mgr 运行态快照 → pools.build_runtime_view 输入
        （R3：local 就绪 = classify owned 且非 switching/sleeping/removing）。
        classify 探针失败保守按 stopped（不可观测 ≠ 就绪）；纯读无副作用。
        S5b #2：engines_cfg 显式传入时用调用方快照（同一事务代——模型归属
        核验与就绪门同记录），缺省自读（既有调用方）。"""
        if engines_cfg is None:
            engines_cfg = config.read_engines(self.deps.root)["engines"]
        removing = {eid for eid, prec
                    in packs_mod.read_state(self.deps.root)["packs"].items()
                    if isinstance(prec, dict) and prec.get("stage") == "removing"}
        states = {}
        for eid, es in engines_cfg.items():
            if not isinstance(es, dict):
                continue
            try:
                kind, _ = self.deps.mgr.classify(eid, es)
            except Exception:
                kind = "stopped"
            states[eid] = {
                "ownership": kind,
                "sleeping": self.deps.mgr.store.get_sleeping() == eid,
                "switching": self.deps.mgr.switch_target == eid,
                "removing": eid in removing,
                # 块9 O3 S7：健康快照读（独立节拍采集缓存；S7b-2：绑当前
                # 实例代与 spec 身份核验）——本函数是快照组装点，绝不在此
                # 探活。None=无新鲜观测 → 池就绪门按 not-ready（S7b-1）
                "health": self.deps.mgr.cached_health(eid, es),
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
            kind, _ = self.deps.mgr.classify(eid, es)
        except Exception:  # noqa: BLE001 — 探针失败保守按 stopped（同运行态快照）
            return False
        if kind != "owned":
            return False
        if self.deps.mgr.store.get_sleeping() == eid or self.deps.mgr.switch_target == eid:
            return False
        prec = packs_mod.read_state(self.deps.root)["packs"].get(eid)
        if isinstance(prec, dict) and prec.get("stage") == "removing":
            return False
        remaining = _ROUTE_READY_BUDGET_S - (time.monotonic() - started)
        if remaining <= 0:
            return False   # 单一截止：分类/状态检查已耗尽总预算
        try:
            healthy = self.deps.mgr.probe_health(es, budget=remaining) == "healthy"
        except Exception:  # noqa: BLE001 — 健康不可观测 ≠ 就绪
            return False
        if time.monotonic() - started > _ROUTE_READY_BUDGET_S:
            return False   # 单一截止：探针超线（TCP+HTTP 合计越窗）不采信
        return healthy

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
        engines_cfg = config.read_engines(self.deps.root)["engines"]
        for es in engines_cfg.values():
            if not isinstance(es, dict):
                continue
            for m in es.get("models") or []:
                if isinstance(m, str) and m:
                    add(m, "engine", ("openai", "anthropic"), src_id="local")
        # 源 2：profiles 有效视图（路由同源——disabled/unbound 不列）
        view = config.read_effective_upstreams(self.deps.root)
        for uid, us in view["upstreams"].items():
            for m in us.get("models") or []:
                if isinstance(m, str) and m:
                    add(m, "profile", ("openai", "anthropic"), src_id=uid)
        # 源 3：cloud 启用模型（anthropic = 双 base 原生或经桥，N1）
        cproviders = cloud_mod.read_cloud(self.deps.root)["providers"]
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
            pools_map = config.read_pools(self.deps.root)["pools"]
            if pools_map:
                runtime = pools_mod.build_runtime_view(
                    self.deps.root, engine_states=self._engine_runtime_states(),
                    cooling_fingerprints=self.deps._POOL_COOLDOWNS.cooling_fingerprints())
                cand_view = pools_mod.build_candidates_view(self.deps.root, pools_map)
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
        pools_map = config.read_pools(self.deps.root)["pools"]
        pool_body = pools_map.get(pool_name)
        if not isinstance(pool_body, dict):
            return None
        with self.deps._ADMIN_WRITE_LOCK:
            engines_cfg = config.read_engines(self.deps.root)["engines"]
            cproviders = cloud_mod.read_cloud(self.deps.root)["providers"]
            upstreams = config.read_effective_upstreams(self.deps.root)["upstreams"]
            cooling = self.deps._POOL_COOLDOWNS.cooling_fingerprints()
        # Q37R follow-up（锁纪律同款 Q37R-1）：运行态组装（classify→
        # port_owner lsof/fuser timeout=5s/引擎）移出管理写锁——锁内零进程
        # spawn，只做配置快照；engines 快照同传入（S5b #2 同代语义保留）
        engine_states = self._engine_runtime_states(engines_cfg)
        runtime = pools_mod.build_runtime_view(
            self.deps.root, engine_states=engine_states, engines=engines_cfg,
            providers=cproviders, upstreams=upstreams,
            cooling_fingerprints=cooling)
        cand_view = pools_mod.build_candidates_view(
            self.deps.root, {pool_name: pool_body}).get(pool_name, {})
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
        if not isinstance(config.read_pools(self.deps.root)["pools"].get(logical), dict):
            self._json(404, {"error": "unknown_pool", "pool": pool_name})
            return
        key_entry = next((k for k in config.read_keys(self.deps.root)["keys"]
                          if k.get("enabled", True)), None)
        api_key = config.key_value(self.deps.root, key_entry) if key_entry else None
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
        # Q37 R1：dry-run 补 vision 参——实发用 request_needs_vision(payload)
        # 构造 RequestRequirements（:1501 同源），两入口必须同判。
        vision = payload.get("vision", False)
        if not isinstance(vision, bool):
            self._json(400, {"error": "invalid_config",
                             "issues": ["vision must be boolean"]})
            return
        pools_map = config.read_pools(self.deps.root)["pools"]
        pool_body = pools_map.get(pool_name)
        if not isinstance(pool_body, dict):
            self._json(404, {"error": "unknown_pool", "pool": pool_name})
            return
        with self.deps._ADMIN_WRITE_LOCK:
            engines_cfg = config.read_engines(self.deps.root)["engines"]
            cproviders = cloud_mod.read_cloud(self.deps.root)["providers"]
            upstreams = config.read_effective_upstreams(self.deps.root)["upstreams"]
            cooling = self.deps._POOL_COOLDOWNS.cooling_fingerprints()
        # Q37R follow-up（锁纪律同款 Q37R-1）：运行态组装（classify→
        # port_owner lsof/fuser timeout=5s/引擎）移出管理写锁——锁内零进程
        # spawn，只做配置快照；engines 快照同传入（S5b #2 同代语义保留）
        engine_states = self._engine_runtime_states(engines_cfg)
        runtime = pools_mod.build_runtime_view(
            self.deps.root, engine_states=engine_states, engines=engines_cfg,
            providers=cproviders, upstreams=upstreams,
            cooling_fingerprints=cooling)
        cand_view = pools_mod.build_candidates_view(self.deps.root, {pool_name: pool_body})
        sel = pools_mod.select_pool(
            {**pool_body, "name": pool_name}, cand_view.get(pool_name, {}),
            pools_mod.RequestRequirements(protocol, vision=vision), runtime)
        out = sel.as_dict()
        # Q38 T3：逐候选 responses 传输面标注（D-Q38-1 选择不变，transport
        # 事实化——limitations #2 处置升级）
        _annotate_responses_transport(out.get("decisions") or [], pool_body,
                                      runtime)
        self._json(200, out)

    def _handle_pools_status(self) -> None:
        """块4 T3：全池双协议决策表（同一选择函数；T5 接入 self.deps.mgr 运行态）。"""
        pools_map = config.read_pools(self.deps.root)["pools"]
        with self.deps._ADMIN_WRITE_LOCK:
            engines_cfg = config.read_engines(self.deps.root)["engines"]
            cproviders = cloud_mod.read_cloud(self.deps.root)["providers"]
            upstreams = config.read_effective_upstreams(self.deps.root)["upstreams"]
            cooling = self.deps._POOL_COOLDOWNS.cooling_fingerprints()
        # Q37R follow-up（锁纪律同款 Q37R-1）：运行态组装（classify→
        # port_owner lsof/fuser timeout=5s/引擎）移出管理写锁——锁内零进程
        # spawn，只做配置快照；engines 快照同传入（S5b #2 同代语义保留）
        engine_states = self._engine_runtime_states(engines_cfg)
        runtime = pools_mod.build_runtime_view(
            self.deps.root, engine_states=engine_states, engines=engines_cfg,
            providers=cproviders, upstreams=upstreams,
            cooling_fingerprints=cooling)
        cand_view = pools_mod.build_candidates_view(self.deps.root, pools_map)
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

    def _handle_routing_explain(self) -> None:
        """Q37 T2（D1-D3）：解析解释面——管理读面给出与真实路由同判定序
        的解析解释（直路由判定序逐层 ⊕ 池决策表）。
        纪律：配置域单次加载（_ADMIN_WRITE_LOCK 段内一次读全，D2② 同锁
        同代；锁内零进程 spawn——Q37R-1）；引擎运行态 classify 在锁外
        （Q37-1：真实路由同源，时点观测如实标注；classify→port_owner
        逐引擎 lsof 子进程不押管理写锁）；判定函数共享不复制（D2③——
        消融输入四连问同一 _resolve_direct_target）；零秘密白名单透出
        （D3）；不触发推理/扣额/账号切换/冷却更新（#151 A2）。错误契约：
        未知直路由管理面 404（#151 D1 草案）；未知池管理面 404
        unknown_pool（既有不变）。"""
        q = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        model = (q.get("model") or [""])[0]
        if not model:
            self._json(400, {"error": "invalid_config",
                             "issues": ["model is required"]})
            return
        protocol = (q.get("protocol") or ["openai"])[0]
        if protocol not in ("openai", "anthropic"):
            self._json(400, {"error": "invalid_config",
                             "issues": ["protocol must be openai|anthropic"]})
            return
        vision_raw = (q.get("vision") or [None])[0]
        vision = False
        if vision_raw is not None:
            if vision_raw == "true":
                vision = True
            elif vision_raw == "false":
                vision = False
            else:
                self._json(400, {"error": "invalid_config",
                                 "issues": ["vision must be true|false"]})
                return
        root = self.deps.root
        # ---- 配置域单次加载（D2②：同锁同代快照，锁内零进程 spawn） ----
        with self.deps._ADMIN_WRITE_LOCK:
            engines_cfg = config.read_engines(root)["engines"]
            upstreams = config.read_effective_upstreams(root)["upstreams"]
            cproviders = cloud_mod.read_cloud(root)["providers"]
            pools_map = config.read_pools(root)["pools"]
            cooling = self.deps._POOL_COOLDOWNS.cooling_fingerprints()
        # ---- 锁外：引擎运行态 classify（Q37-1 时点观测）——classify→
        #      port_owner 逐引擎 spawn lsof 子进程，绝不押管理写锁
        #      （Q37R-1：评审指认锁内押锁，修）；视图组装全快照显式传入
        #      零二次读；随后判定与序列化 ----
        engine_states = self._engine_runtime_states(engines_cfg)
        runtime = pools_mod.build_runtime_view(
            root, engine_states=engine_states, engines=engines_cfg,
            providers=cproviders, upstreams=upstreams,
            cooling_fingerprints=cooling)
        if model.startswith("fabric-"):
            self._explain_pool_face(model, protocol, vision, pools_map,
                                    engines_cfg, cproviders, upstreams,
                                    runtime)
            return
        resolution = self._explain_resolution(model, protocol, engines_cfg,
                                              upstreams, cproviders)
        if not any(lyr["hit"] for lyr in resolution):
            self._json(404, {"error": "no_route", "model": model,
                             "resolution": resolution})
            return
        self._json(200, {"model": model, "protocol": protocol,
                         "resolution": resolution, "pools": {}})

    def _explain_pool_face(self, model, protocol, vision, pools_map,
                           engines_cfg, cproviders, upstreams, runtime):
        """D1 pools 半边：select_pool 决策表+candidates_view 摘要
        （指纹形天然零秘密）；vision 参与 dry-run/实发同判。"""
        pool_body = pools_map.get(model)
        if not isinstance(pool_body, dict):
            self._json(404, {"error": "unknown_pool", "pool": model})
            return
        cand_view = pools_mod.build_candidates_view(
            self.deps.root, {model: pool_body}, engines=engines_cfg,
            providers=cproviders, upstreams=upstreams)
        sel = pools_mod.select_pool(
            {**pool_body, "name": model}, cand_view.get(model, {}),
            pools_mod.RequestRequirements(protocol, vision=vision), runtime)
        out = sel.as_dict()
        # Q38 T3：逐候选 responses 传输面标注（同 dry-run，D-Q38-1）
        _annotate_responses_transport(out.get("decisions") or [], pool_body,
                                      runtime)
        self._json(200, {"model": model, "protocol": protocol,
                         "resolution": [],
                         "pools": {model: {**out,
                                           "candidates_view":
                                           cand_view.get(model, {})}}})

    def _explain_resolution(self, model, protocol, engines_cfg, upstreams,
                            cproviders):
        """D1 直路由半边：判定序逐层透出。hit=该层即实际落点（判定序首位
        可服务命中）；未命中层如实 hit:false+原因。消融输入四连问共用
        _resolve_direct_target（D2③ 不复制判断树）；引擎层证据含
        _engine_ready 时点观测（锁外，Q37-1）；profile 层 ingress 门与
        数据面同判（server.py:2636/2671 同源 _profile_ingress_allows）。"""
        actual = self._resolve_direct_target(model, engines_cfg, upstreams,
                                             cproviders)
        actual_kind = actual[0] if actual else None
        layers = []
        # 层1 engine（tier1 就绪命中与 tier-回落同层透出）
        eng_sel = self._resolve_direct_target(model, engines_cfg, {}, {})
        if eng_sel:
            eid, es = eng_sel[1], eng_sel[2]
            ready = self._engine_ready(eid, es)
            ev = {"eid": eid, "target_model": eng_sel[3],
                  "serviceable": ready}
            if not ready:
                ev["reason"] = "engine_not_ready"
            if actual_kind != "engine":
                ev["reason"] = ev.get("reason") or (
                    "preceded_by_" + (actual_kind or "no_route"))
        else:
            ev = {"serviceable": False, "reason": "not_declared"}
        layers.append({"tier": "engine", "hit": actual_kind == "engine",
                       "evidence": ev})
        # 层2 default_route profile
        dr_map = {uid: spec for uid, spec in upstreams.items()
                  if isinstance(spec, dict) and spec.get("default_route")}
        dr_sel = self._resolve_direct_target(model, {}, dr_map, {})
        if dr_sel and upstreams.get(dr_sel[1], {}).get("default_route"):
            ev = {"uid": dr_sel[1], "target_model": dr_sel[3],
                  "serviceable": _profile_ingress_allows(dr_sel[2],
                                                         protocol)}
            if not ev["serviceable"]:
                ev["reason"] = "ingress_disabled"
            if actual != dr_sel:
                ev["reason"] = ev.get("reason") or (
                    "preceded_by_" + (actual_kind or "no_route"))
        else:
            ev = {"serviceable": True, "reason": "not_declared"}
        layers.append({"tier": "default_route",
                       "hit": actual_kind == "upstream" and bool(dr_sel)
                       and actual[1] == dr_sel[1],
                       "evidence": ev})
        # 层3 字典序首启用 profile（ingress 门同数据面）
        prof_declared = {uid: spec for uid, spec in upstreams.items()
                         if isinstance(spec, dict)
                         and not spec.get("default_route")}
        prof_map = {uid: spec for uid, spec in prof_declared.items()
                    if _profile_ingress_allows(spec, protocol)}
        prof_sel = self._resolve_direct_target(model, {}, prof_map, {})
        if prof_declared and not prof_map:
            ev = {"uid": sorted(prof_declared)[0], "serviceable": False,
                  "reason": "ingress_disabled"}
        elif prof_sel:
            ev = {"uid": prof_sel[1], "target_model": prof_sel[3],
                  "serviceable": _profile_ingress_allows(prof_sel[2],
                                                         protocol)}
            if actual != prof_sel:
                ev["reason"] = ev.get("reason") or (
                    "preceded_by_" + (actual_kind or "no_route"))
        else:
            ev = {"serviceable": True, "reason": "not_declared"}
        layers.append({"tier": "profile",
                       "hit": actual_kind == "upstream" and bool(prof_sel)
                       and actual[1] == prof_sel[1]
                       and not upstreams.get(actual[1], {}).get(
                           "default_route"),
                       "evidence": ev})
        # 层4 cloud（别名→规范形→可达地板；bridge=anthropic 原生端点缺席）
        cld_sel = self._resolve_direct_target(model, {}, {}, cproviders)
        if cld_sel:
            ev = {"provider": cld_sel[1], "target_model": cld_sel[2],
                  "bridge": not bool((cld_sel[3] or {}).get(
                      "anthropic_base"))}
            if actual != cld_sel:
                ev["reason"] = "preceded_by_" + (actual_kind or "no_route")
        else:
            ev = {"serviceable": True, "reason": "not_declared"}
        layers.append({"tier": "cloud", "hit": actual_kind == "cloud",
                       "evidence": ev})
        return layers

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
                           resp_original: dict | None = None,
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
        native = False  # Q38：native 直发旗标（cloud openai 面判定，见下）
        _pf_oauth_acct = None  # Q38/T1（#7）：OAuth 账号冷却联动（cloud 分支赋值）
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
                    base_url, bridge, upstream_path = \
                        base_url, True, _openai_chat_path(base_url)
                    # A2 池半边（2026-12-16）：桥转发路径经 _openai_chat_path
                    # 双约定归一（尾 /v1 不双写、裸 base 补 /v1）——与直路由
                    # #152 修复同规则同源（契约 §3 双形判据）。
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
                    bridge, upstream_path = False, _openai_chat_path(base_url)
                    # A2 池半边（2026-12-16）：openai 入站直连同上双约定归一。
                    # Q38 T2（契约 v1.7/D-Q38-1）：responses 入站 × provider
                    # native_responses=true → 原形直发 /responses 面（单写口
                    # upstream_face_path 本体，免两级桥）；失败原形透传不降
                    # 级（D-Q38-2）。无声明逐字现状桥（parity 钉）。
                    if (resp_mode and resp_original is not None
                            and crec.get("native_responses") is True):
                        native = True
                        upstream_path = _openai_responses_path(base_url)
            # Q38 T2：native 直发体源=原始 responses 载荷（模型改写同规则）；
            # 桥路径体源=chat 映射载荷（现状不变）
            _resp_src = resp_original if native else payload
            pl = dict(_resp_src) if isinstance(_resp_src, dict) else {}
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
        elif path == ANTHROPIC_MESSAGES and c.get("kind") in ("cloud", "profile"):
            upstream_body = native_messages_bytes(pl)
        else:
            # A-PS4（池域审计 A-4，块6 T9）：openai 直通流式注入
            # stream_options.include_usage——对齐 IF dispatch.py@35aeb10:
            # 326-329（PR-G2）。OpenAI SSE 默认不回 usage 块，不注入则客户端
            # 未显式 opt-in 的池流式记账恒 0；setdefault 不覆盖客户端显式值。
            # 仅 openai 流式（path==CHAT_COMPLETIONS 非桥）：Anthropic 直通
            # 流恒带 usage（message_start/message_delta）无对应缺口；非流式
            # 响应体自含 usage 不动。桥分支由 translate.anthropic_to_openai
            # 注入（translate.py 先例），不经此处。
            if (not native and path == CHAT_COMPLETIONS
                    and pl.get("stream")):
                # Q38：native responses 体不走 chat stream_options 注入
                #（responses SSE 恒回 usage 于 response.completed，记账走
                # ResponsesSseScanner）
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
            _pf_token = self.deps.mgr.request_begin(eng_id)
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
                self.deps._quota_store.capture_headers(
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
                # T1（#7 收口，0.1.40 用户工作单）：池路径 OAuth 账号 429
                # 联动账号冷却——与直路 O4 S3 同写口（_oauth_ledger.note_429，
                # TTL=Retry-After 原值或 5h 缺省）；_cloud_oauth_pick 未冷却
                # 过滤自然跳过刚限流账号。R-O4-1「语义独立」裁决由用户单修订；
                # Q03 非联动钉随本钉翻转（test_pools_dataplane 双测）。
                if resp.status == 429 and _pf_oauth_acct is not None:
                    self.deps._oauth_ledger.note_429(
                        _pf_oauth_acct, resp.header("Retry-After"))
                return pools_mod.AttemptResult(status=resp.status,
                                               retry_after=retry_after,
                                               incompatible=incompatible)
            is_sse = "event-stream" in (resp.content_type or "").lower()
            scanner = (ResponsesSseScanner(t0) if native
                       else obs.SseUsageScanner(t0))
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
            elif native:
                # Q38 T2：native responses 原生透传（json/SSE 同泵，免桥
                # 链）；记账走 ResponsesSseScanner/响应体 responses usage
                sent, client_broken, upstream_broken = self._passthrough_pump(
                    resp, scanner, acc, is_sse)
                rec_status = 200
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
            elif native:
                tokens_in, tokens_cached, tokens_out = _responses_usage_of(
                    bytes(acc))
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
                self.deps.mgr.request_end(eng_id, _pf_token)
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
                               resp_mode: bool = False,
                               resp_original: dict | None = None) -> None:
        """块4 T5（R5）：数据面池分支——fabric-* 已由派发最前分流至此。
        出口 _record 一次 + pool_summary v1（N7）。
        S5b #2：池数据面单一事务快照——pools 域 + profiles/bindings/凭据
        （有效上游）+ engines + cloud 在同一 self.deps._ADMIN_WRITE_LOCK 段内一次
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
        acct_requested_display = (self.deps._sanitize_acct_text(original_model)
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
        with self.deps._ADMIN_WRITE_LOCK:
            pools_now = config.read_pools(self.deps.root)
            pools_revision = pools_now["revision"]
            body_ = pools_now["pools"].get(model)
            if isinstance(body_, dict):
                pool_body = body_
                engines_cfg = config.read_engines(self.deps.root)["engines"]
                cproviders = cloud_mod.read_cloud(self.deps.root)["providers"]
                # S5 D4：profile 候选转发源（profiles∘bindings 有效上游快照）
                upstreams_cfg = \
                    config.read_effective_upstreams(self.deps.root)["upstreams"]
                cooling = self.deps._POOL_COOLDOWNS.cooling_fingerprints()
                cand_view = pools_mod.build_candidates_view(
                    self.deps.root, {model: pool_body}, engines=engines_cfg,
                    providers=cproviders,
                    upstreams=upstreams_cfg).get(model, {})
        if pool_body is not None:
            # Q37R follow-up（锁纪律同款 Q37R-1）：运行态组装（classify→
            # port_owner lsof/fuser timeout=5s/引擎）移出管理写锁——数据面
            # 热路径不再押管理锁跑子进程；engines_cfg 锁内快照传入（S5b #2
            # 事务代语义保留），selection 输入零重读
            engine_states = self._engine_runtime_states(engines_cfg)
            runtime = pools_mod.build_runtime_view(
                self.deps.root, engine_states=engine_states,
                engines=engines_cfg, providers=cproviders,
                upstreams=upstreams_cfg, cooling_fingerprints=cooling)
        if pool_body is None:
            # S5b #5：未命中池 = 未验证路径段——upstream 列固定占位（不当
            # 已验证标识序列化）、回显净化后才落遥测/响应体
            self._record(acct_route, _acct_model(model), "pool:unknown",
                         400, self.deps._ms(t0), len(body), 0, "unknown_pool")
            self._emit("routing", "warning", model, 400, "unknown_pool",
                       "fabric-* 请求未命中任何池（D5 唯一数据面行为变化）")
            self._pool_error_json(
                path, 400, "unknown_pool", model,
                message=("Unknown logical model: "
                         f"{self.deps._sanitize_acct_text(model)}"))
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
                                    else self.deps._sanitize_acct_text(model)),
                "first_attempted": None, "final_target": None,
                "attempt_count": 0, "retry_count": 0, "fallback_count": 0,
                "outcome": "pool_unavailable", "attempts": [],
            }
            self._record(acct_route, _acct_model(model), f"pool:{model}",
                         status, self.deps._ms(t0), len(body), 0, sel.error,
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
                    resp_mode=resp_mode, resp_original=resp_original,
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
            cooldowns=self.deps._POOL_COOLDOWNS, monotonic=time.monotonic,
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
                             else self.deps._sanitize_acct_text(model)),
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
                         out.status or 200, self.deps._ms(t0),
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
                         self.deps._ms(t0), len(body), int(usage.get("sent", 0)),
                         out.error or "committed_error", pool_summary=summary,
                         provider=out.cloud_provider)
            return
        # 未提交失败 → 结构化错误信封（客户端未收任何字节）。
        # A-PS1/A-PS2：pool_unavailable 走池契约（503 + Retry-After + 协议
        # 信封）；动作表终态（非回退类终止）固定文案 + 协议信封（IF
        # _finish_outcome_* 同构——上游错误体原文不回传客户端，C1）。
        if out.status is None:
            self._record(acct_route, _acct_model(model), upstream, 503,
                         self.deps._ms(t0), len(body), 0,
                         "pool_unavailable", pool_summary=summary)
            self._pool_error_json(path, 503, "pool_unavailable", model,
                                  message=f"All targets failed for {model}")
            return
        status = out.status
        self._record(acct_route, _acct_model(phys), upstream, status,
                     self.deps._ms(t0), len(body), 0,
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

