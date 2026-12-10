"""部署向导后端（0.1.5 P4）—— GET /admin/deploy/{options,search}。

AF 适配（W2，与 IF 收窄语义的差异）：engines 三框架 id 恒列（schema 枚举内），
available 由 engines.json 声明的 type 派生——AF 引擎是用户声明 argv，不做
PATH/二进制探测收窄；platform 有界 nvidia-smi -L；deployment_modes 仅
packs-catalog（GGUF 下载链路与 local-dir 本版本全裁，UI 不得开启走不通的通道）。

search 段 verbatim 移植自 IF proxy/deploy_wizard.py（transport 注入 / 5s /
单行垃圾跳过 / invalid_request→400、search_failed→502）。本版本无 UI 入口
（向导 step④ 依赖已裁的 local-gguf），契约面先行，下载器落地即接。
"""
import json
import platform
import re
import subprocess
import urllib.request

# 块9 O3 S5（R-O3-6）：容器形态引擎 id 入列——available 按 engines.json 声明的
# type 派生（type:"docker" 在场即 available），与进程三框架同一判定面。
ENGINE_LABELS = {"llama_cpp": "llama.cpp", "vllm": "vLLM", "sglang": "SGLang",
                 "docker": "Docker（容器）"}
ENGINE_IDS = ("llama_cpp", "vllm", "sglang", "docker")
CAPABILITIES = ["llm", "embedding", "tts", "asr", "ocr"]
DEPLOYMENT_MODES = {eid: ["packs-catalog"] for eid in ENGINE_IDS}


def _probe_nvidia() -> bool:
    """有界探测（评审 F7 同源）：二进制缺失/超时/非零退出/空清单一律 False。"""
    try:
        r = subprocess.run(["nvidia-smi", "-L"], capture_output=True,
                           text=True, timeout=3)
    except Exception:
        return False
    if r.returncode != 0:
        return False
    return any(ln.strip().startswith("GPU")
               for ln in (r.stdout or "").splitlines())


def deploy_options(engines: dict, *, has_nvidia: bool | None = None,
                   os_name: str | None = None, arch: str | None = None) -> dict:
    """向导首屏选项；engines/has_nvidia/平台参数注入供测试（默认真实探测）。"""
    declared = {s.get("type") for s in engines.values() if isinstance(s, dict)}
    if has_nvidia is None:
        has_nvidia = _probe_nvidia()
    if os_name is None:
        os_name = platform.system().lower()
    if arch is None:
        arch = platform.machine().lower()
    return {
        "capabilities": list(CAPABILITIES),
        "engines": [{"id": eid, "label": ENGINE_LABELS[eid],
                     "available": eid in declared} for eid in ENGINE_IDS],
        "platform": {"os": os_name, "arch": arch, "nvidia": bool(has_nvidia)},
        "deployment_modes": {k: list(v) for k, v in DEPLOYMENT_MODES.items()},
    }


# ─── ModelScope 搜索代理（GET /admin/deploy/search）──────────────────────
# 线上校准（IF 2026-11-21，真实 curl）：搜索为 PUT（POST 404）
#   PUT https://modelscope.cn/api/v1/dolphin/models
#   {"Name": q, "PageSize": N, "PageNumber": P}
#   → Data.Model.Models[]{Path, Name, Downloads, Pipelines, ...}
#     + Data.Model.TotalCount
MODELSCOPE_SEARCH_URL = "https://modelscope.cn/api/v1/dolphin/models"
SEARCH_TIMEOUT = 5            # 网络对面可能变动/被限流 → 超时兜底
SEARCH_PAGE_SIZE = 20
SEARCH_MAX_PAGE = 100
# pull_model 白名单正则同形态：id 允许字母数字._-:/，拒绝路径穿越（..）——
# 搜索归一化层据此跳过畸形/恶意条目
_SEARCH_ID_RE = re.compile(r'^(?!.*\.\.)[\w.\-:/]+$')


def _default_search_transport(url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="PUT",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=SEARCH_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def search_models(transport=None, q: str = "", page: int = 1) -> dict:
    """ModelScope 搜索代理：归一化 + 错误归一，前端不因半截 JSON 崩。

    transport 注入 `(url, payload) -> dict`（测试密闭化；默认 urllib PUT）。
    错误形态 {"error", "code"}：invalid_request（本地参数）|
    search_failed（网络/响应畸形）。
    """
    if transport is None:
        transport = _default_search_transport
    q = (q or "").strip()
    if not q or ".." in q or len(q) > 200:
        return {"error": "invalid query", "code": "invalid_request"}
    if not isinstance(page, int) or isinstance(page, bool) \
            or page < 1 or page > SEARCH_MAX_PAGE:
        return {"error": "invalid page", "code": "invalid_request"}
    payload = {"Name": q, "PageSize": SEARCH_PAGE_SIZE, "PageNumber": page}
    try:
        raw = transport(MODELSCOPE_SEARCH_URL, payload)
        if not isinstance(raw, dict):
            raise ValueError("response is not an object")
        data = raw.get("Data")
        if not isinstance(data, dict):
            raise ValueError("Data missing")
        bucket = data.get("Model")
        if not isinstance(bucket, dict):
            raise ValueError("Model bucket missing")
        models_raw = bucket.get("Models")
        if not isinstance(models_raw, list):
            raise ValueError("Models is not a list")
        total = int(bucket.get("TotalCount") or 0)
    except Exception as e:  # 网络/超时/畸形响应统一归一（不崩、不透传半截 JSON）
        return {"error": f"search_failed: {e}", "code": "search_failed"}
    models = []
    for m in models_raw:
        try:
            models.append(_normalize_row(m))
        except Exception:
            continue      # 单行 schema 垃圾跳过，整页不得崩
    return {"models": models, "total": total}


def _normalize_row(m) -> dict:
    if not isinstance(m, dict):
        raise ValueError("row is not an object")
    path, name = m.get("Path"), m.get("Name")
    if not path or not name:
        raise ValueError("row missing Path/Name")
    mid = f"{path}/{name}"
    # ModelScope id 形态恒为 org/name 两段：Path/Name 任一段含 / 或整体不过
    # 白名单形态的条目跳过（终审 Minor：防三段 id）
    if "/" in str(path) or "/" in str(name) or not _SEARCH_ID_RE.match(mid):
        raise ValueError("row id rejected")
    # 仅字符串 pipeline 参与 blob/首选项（对象项会经 map(str) 泄入能力猜测与 pipeline 字段）
    pipelines = [p for p in (m.get("Pipelines") or []) if isinstance(p, str)]
    blob = f"{name} {' '.join(map(str, pipelines))}".lower()
    return {
        "id": mid,
        "name": name,
        "downloads": int(m.get("Downloads") or 0),
        # 能力猜测：仅 UI 提示，最终能力由用户在步骤①声明
        "capability_guess": "embedding" if "embed" in blob else "llm",
        "pipeline": pipelines[0] if pipelines else None,
    }
