"""IF #141: promote dynamic tools before remote native Messages forwarding."""
import json


def _addition(block):
    return isinstance(block, dict) and block.get("type") == "tool_addition"


def _blocks(content):
    if content is None:
        return []
    return content if isinstance(content, list) else [content]


def sanitize_anthropic_body(body):
    """Return the original body unless an inline tool requires rewriting."""
    messages = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(messages, list) or not any(
        isinstance(m, dict) and isinstance(m.get("content"), list)
        and any(map(_addition, m["content"])) for m in messages
    ):
        return body

    tools = list(body["tools"]) if isinstance(body.get("tools"), list) else []
    names = {t["name"] for t in tools if isinstance(t, dict)
             and isinstance(t.get("name"), str)}
    result = []
    for msg in messages:
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list):
            kept = []
            for block in content:
                if not _addition(block):
                    kept.append(block)
                    continue
                tool = block.get("tool")
                definition = tool.get("definition") if isinstance(tool, dict) else None
                name = definition.get("name") if isinstance(definition, dict) else None
                if isinstance(name, str) and name and name not in names:
                    tools.append(definition)
                    names.add(name)
            if not kept:
                continue
            msg = {**msg, "content": kept}

        if (result and isinstance(result[-1], dict) and isinstance(msg, dict)
                and result[-1].get("role") == msg.get("role")):
            prev = result[-1]
            result[-1] = {**prev, "content": _blocks(prev.get("content"))
                          + _blocks(msg.get("content"))}
        else:
            result.append(msg)
    out = {**body, "messages": result}
    if tools:
        out["tools"] = tools
    return out


def native_messages_bytes(payload, original=None):
    """Callers supply original bytes only when no model rewrite was needed."""
    clean = sanitize_anthropic_body(payload)
    if original is not None and clean is payload:
        return original
    return json.dumps(clean).encode()
