"""Responses 协议转换族（0.1.41 T2 自 pools_http.py 整体迁出，parity-only 零行为变更）。

范围（工作单 39cc T2）：responses_to_chat / chat_to_responses / ChatSseToResponses /
ResponsesSseChain / responses_state_reject / _responses_error_envelope / _responses_count /
_responses_message_to_chat / chat_usage_to_responses / _responses_status_of /
_new_responses_id / _openai_responses_path（+内部私有件 _responses_image_part /
_responses_positive_int 随迁——家族内单向闭包）。

依赖纪律：**严格单向**——只依赖 stdlib；禁反向 import server.py / pools_http.py
（池域转发经 pools_http 导入本件符号；server.py 直导）。_annotate_responses_transport
（池编排标注面）留 pools_http 不属转换族。
"""
import secrets
import time

from . import translate as translate_mod

def _openai_responses_path(base_url: str) -> str:
    """Q38 T2：云 openai base 双约定的 responses 补全面路径——与
    _openai_chat_path（cloud_handlers.py，Mac 域）同构同规则（尾 /v1 →
    +/responses；裸 base → +/v1/responses）。本域视图落 pools_http 避免
    跨域 file-touch；对齐由契约 §3 双形判据矩阵钉（test：本 helper(base)
    的全 URL 形 == upstream_face_path(base, "/responses")）。"""
    stripped = (base_url or "").rstrip("/")
    return "/responses" if stripped.endswith("/v1") else "/v1/responses"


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


