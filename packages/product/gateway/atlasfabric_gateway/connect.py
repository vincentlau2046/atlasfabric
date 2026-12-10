# 只读 connect 接入片段 CLI（块8 O2 S4，#92 §2.2.1 / 设计 D3④）：
#   atlasfabric connect <claude-code|codex|openai> [--base-url U] [--model M] [--json]
# 铁律（D3④ 克制红线）：**零写盘**——纯 stdout 输出，绝不写 ~/.atlasfabric 之外的
# 任何宿主文件，也绝不写 root 自身（连锁/配置域的读路径之外一概不触）；
# 脱敏：凭据一律 `<your-gateway-key>` 占位——本命令不读 keys/secrets，
# 真实 key 永不出场；`--json` 形为 O5 控制台一键复制面的数据源。
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import cloud as cloud_mod
from . import config, locking

# 网关伺服缺省端口（__main__ --port 缺省引用本常量，单一事实源）；
# root 无存活运行态时的 connect 兜底端口同此。
DEFAULT_PORT = 9200
KEY_PLACEHOLDER = "<your-gateway-key>"
# openai SDK 形参 model= 必须在场：模型未派生时以占位标槽位。
MODEL_PLACEHOLDER = "<your-model>"

TARGETS = ("claude-code", "codex", "openai")


# ---------- 运行态缺省解析（全只读） ----------

def read_running_port(root: Path) -> int | None:
    """root 运行态端口：gateway.lock（pid 存活）→ port；否则 None。

    只读不改锁——死锁接管/清理归网关进程生命周期，connect 不碰锁文件。"""
    try:
        data = json.loads((root / "gateway.lock").read_text(encoding="utf-8"))
        pid = int(data.get("pid") or 0)
        port = data.get("port")
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(port, int) or port <= 0 or not locking._pid_alive(pid):
        return None
    return port


def resolve_base_url(root: Path, override: str | None) -> str:
    """网关根地址：--base-url 覆盖 > 运行态端口（锁存活）> 缺省端口。"""
    if override:
        return override.rstrip("/")
    port = read_running_port(root) or DEFAULT_PORT
    return f"http://127.0.0.1:{port}"


def derive_default_model(root: Path) -> str | None:
    """缺省模型离线派生（只读 config 域；就绪探测归运行进程，此处为声明序启发，
    与裸名确定性解析 tier 序同则）：engines 声明序首个 > 启用 profiles
    （default_route 优先、其后 pid 序）首模型 > cloud 启用 provider 首
    enabled_models。派生不出返回 None（片段不冒模型行，openai SDK 形参除外）。"""
    for spec in config.read_engines(root).get("engines", {}).values():
        if isinstance(spec, dict):
            for m in spec.get("models") or []:
                if isinstance(m, str) and m:
                    return m
    profs = [(pid, p) for pid, p in
             config.read_profiles(root).get("profiles", {}).items()
             if isinstance(p, dict) and p.get("enabled") is True]
    profs.sort(key=lambda item: (item[1].get("default_route", False) is not True,
                                 item[0]))
    for _pid, prof in profs:
        for m in prof.get("models") or []:
            if isinstance(m, str) and m:
                return m
    for rec in cloud_mod.read_cloud(root).get("providers", {}).values():
        if isinstance(rec, dict) and rec.get("enabled", True):
            for m in rec.get("enabled_models") or []:
                if isinstance(m, str) and m:
                    return m
    return None


# ---------- 片段构建（纯函数，O5 控制台复制面同源） ----------

def build_payload(target: str, base_url: str, model: str | None) -> dict:
    """结构化接入片段。base_url = 网关根（claude-code 的 ANTHROPIC_BASE_URL，
    Anthropic SDK 自拼 /v1/messages）；openai/codex 客户端 endpoint_base = 根 + /v1。
    env 映射即片段内同一批值（占位符契约一致）；模型未派生时 env/片段不冒模型行
    （openai SDK 形参除外——占位标槽位）。"""
    endpoint_base = base_url if target == "claude-code" else base_url + "/v1"
    blocks: list[dict] = []

    if target == "claude-code":
        env = {"ANTHROPIC_BASE_URL": base_url,
               "ANTHROPIC_AUTH_TOKEN": KEY_PLACEHOLDER}
        export_lines = [f'export ANTHROPIC_BASE_URL="{base_url}"',
                        f'export ANTHROPIC_AUTH_TOKEN="{KEY_PLACEHOLDER}"']
        if model:
            env["ANTHROPIC_MODEL"] = model
            export_lines.append(f'export ANTHROPIC_MODEL="{model}"')
        blocks.append({"title": "env 形（shell）", "language": "bash",
                       "content": "\n".join(export_lines)})
        blocks.append({
            "title": "settings.json 片段（手工并入 ~/.claude/settings.json 的"
                     " env 块；本命令只打印不写盘）",
            "language": "json",
            "content": json.dumps({"env": env}, ensure_ascii=False, indent=2)})
        return {"target": target, "base_url": base_url,
                "endpoint_base": endpoint_base, "model": model,
                "env": env, "blocks": blocks}

    if target == "codex":
        env = {"ATLASFABRIC_API_KEY": KEY_PLACEHOLDER}
        blocks.append({"title": "env 形（shell）", "language": "bash",
                       "content": 'export ATLASFABRIC_API_KEY="'
                                  + KEY_PLACEHOLDER + '"'})
        toml_lines = ['model_provider = "atlasfabric"']
        if model:
            toml_lines.append(f'model = "{model}"')
        toml_lines += ["[model_providers.atlasfabric]",
                       'name = "AtlasFabric Gateway"',
                       f'base_url = "{endpoint_base}"',
                       'wire_api = "chat"',
                       'env_key = "ATLASFABRIC_API_KEY"']
        blocks.append({
            "title": "config.toml 片段（手工并入 ~/.codex/config.toml；"
                     "本命令只打印不写盘）",
            "language": "toml",
            "content": "\n".join(toml_lines)})
        return {"target": target, "base_url": base_url,
                "endpoint_base": endpoint_base, "model": model,
                "env": env, "blocks": blocks}

    # openai（OpenAI SDK 接入：base_url/api_key env 形）
    env = {"ATLASFABRIC_BASE_URL": endpoint_base,
           "ATLASFABRIC_API_KEY": KEY_PLACEHOLDER}
    blocks.append({"title": "env 形（shell）", "language": "bash",
                   "content": "\n".join([
                       f'export ATLASFABRIC_BASE_URL="{endpoint_base}"',
                       f'export ATLASFABRIC_API_KEY="{KEY_PLACEHOLDER}"'])})
    blocks.append({
        "title": "OpenAI SDK 接入片段",
        "language": "python",
        "content": "\n".join([
            "import os",
            "",
            "from openai import OpenAI",
            "",
            "client = OpenAI(",
            '    base_url=os.environ["ATLASFABRIC_BASE_URL"],',
            '    api_key=os.environ["ATLASFABRIC_API_KEY"],',
            ")",
            "resp = client.chat.completions.create(",
            f'    model="{model or MODEL_PLACEHOLDER}",',
            '    messages=[{"role": "user", "content": "ping"}],',
            ")",
            "print(resp.choices[0].message.content)"])})
    return {"target": target, "base_url": base_url,
            "endpoint_base": endpoint_base, "model": model,
            "env": env, "blocks": blocks}


def render_human(payload: dict) -> str:
    lines = [f"AtlasFabric connect — {payload['target']}"
             f"（只读接入片段：本命令不写任何文件，片段请手工并入目标客户端配置）",
             ""]
    for block in payload["blocks"]:
        lines.append(f"── {block['title']} ──")
        lines.append(block["content"])
        lines.append("")
    return "\n".join(lines).rstrip("\n")


# ---------- CLI 入口（__main__ 按子命令分派，config 组同则） ----------

def cmd_connect(argv: list[str], root: Path) -> int:
    parser = argparse.ArgumentParser(
        prog="atlasfabric connect",
        description="只读接入片段生成器：打印 claude-code / codex / openai 接入"
                    " AtlasFabric 本地网关的配置片段（零写盘，凭据占位脱敏）")
    parser.add_argument("target", choices=TARGETS,
                        help="接入目标客户端")
    parser.add_argument("--base-url", default=None, metavar="URL",
                        help="覆盖网关根地址（缺省读 root 运行态端口；"
                             "未运行用缺省端口 %d）" % DEFAULT_PORT)
    parser.add_argument("--model", default=None, metavar="MODEL",
                        help="覆盖模型（缺省自 root 配置域派生："
                             "engines > profiles > cloud）")
    parser.add_argument("--json", action="store_true",
                        help="输出结构化片段 JSON（控制台一键复制面数据源）")
    a = parser.parse_args(argv)

    base_url = resolve_base_url(root, a.base_url)
    model = a.model if a.model else derive_default_model(root)
    payload = build_payload(a.target, base_url, model)
    if a.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    else:
        print(render_human(payload), flush=True)
    return 0
