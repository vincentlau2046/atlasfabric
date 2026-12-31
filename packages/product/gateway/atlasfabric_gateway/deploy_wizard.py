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
import urllib.request

from . import device as device_mod

# 块9 O3 S5（R-O3-6）：容器形态引擎 id 入列——available 按 engines.json 声明的
# type 派生（type:"docker" 在场即 available），与进程三框架同一判定面。
ENGINE_LABELS = {"llama_cpp": "llama.cpp", "vllm": "vLLM", "sglang": "SGLang",
                 "docker": "Docker（容器）"}
ENGINE_IDS = ("llama_cpp", "vllm", "sglang", "docker")
CAPABILITIES = ["llm", "embedding", "tts", "asr", "ocr"]
DEPLOYMENT_MODES = {eid: ["packs-catalog"] for eid in ENGINE_IDS}


def _gpu_present(profile: dict) -> bool:
    """host_profile → GPU 在场布尔（块11 O5 缺口2）：仅 state=ok 且 gpus 非空
    算在场；降级/缺卡不猜——事实不足按不在场标注（device.py 同纪律）。"""
    return isinstance(profile, dict) and profile.get("state") == "ok" \
        and bool(profile.get("gpus"))


def _darwin_native_pack_ids() -> list[str]:
    """darwin 原生「进程形态」能力包 id（catalog 派生，块11 O5 缺口1/2 联动）：
    platforms 含 darwin 且 runtime 非 docker——docker 占位条目（darwin-stub）
    不属原生进程推荐。catalog 读失败降级空表（推荐面不阻塞向导）。"""
    try:
        from . import packs as packs_mod
        out: list[str] = []
        for e in packs_mod.load_catalog():
            if not isinstance(e, dict) or e.get("capability") != "llm":
                continue
            if "darwin" not in (e.get("platforms") or []):
                continue
            runtime = (e.get("manifest") or {}).get("runtime") or {}
            if runtime.get("engine") == "docker":
                continue
            out.append(e["pack_id"])
        return out
    except Exception:  # noqa: BLE001 — 推荐面降级，不阻塞向导首屏
        return []


def deploy_options(engines: dict, *,
                   os_name: str | None = None, arch: str | None = None,
                   host_profile: dict | None = None,
                   facts: dict | None = None) -> dict:
    """向导首屏选项；engines/平台参数/host_profile 注入供测试
    （默认真实探测）。

    块11 O5 缺口2（S2）宿主感知：host_profile 缺省调 device.host_profile()
    （O3 双硬件画像）。darwin 分支：推荐 llama.cpp 原生进程 + darwin 原生
    catalog 条目（native_packs），屏蔽 vllm/sglang/docker-CUDA 推荐
    （recommended 标注——id 恒列语义不变，屏蔽经推荐面表达）；platform_note
    携带屏蔽说明与统一内存可用预算（画像 ok 时）。linux 分支：现状行为 +
    按 host_profile.gpu 在场与否标注各框架适配性（recommended）。既有
    HTTP 契约零破坏（新增字段为增量；available/engines 语义不变）。"""
    declared = {s.get("type") for s in engines.values() if isinstance(s, dict)}
    if os_name is None:
        os_name = platform.system().lower()
    if arch is None:
        arch = platform.machine().lower()
    # K02 单一事实源（本地推理 P1）：GPU 结论与画像同源——缺省走
    # host_facts() 一次取全（画像查询即探测，独立 nvidia-smi -L 退场）。
    # facts 注入口（增量票 8176462286②）：部署建议按同一份已验证事实呈现
    # ——signal=present 恒驱动旗标/note（holders 失败只丢占用细节不丢平台
    # 事实）；host_profile 注入为 legacy 面（旗标从画像派生）。
    if facts is None:
        if host_profile is None:
            facts = device_mod.host_facts()
            host_profile = facts["profile"]
    elif host_profile is None:
        # 补充票④（nit）：注入 facts 而画像缺省——自 facts["profile"] 回退
        #（生产路径 facts=None 不变）
        host_profile = facts.get("profile")
    profile = host_profile if isinstance(host_profile, dict) else {}
    if facts is not None:
        has_nvidia = facts.get("gpu_signal") == "present"
    else:
        has_nvidia = _gpu_present(profile)
    extra: dict = {}
    if os_name == "darwin":
        # P-O5-2（R-O5-8 同批收编）：屏蔽面收窄为「仅 Linux CUDA 的容器框架」
        # ——vllm/sglang（CUDA 形）屏蔽；docker 形态不限 CUDA，不误伤
        # （darwin 上用户自装非 CUDA docker 引擎仍可推荐/标注）。
        recommended = {"llama_cpp": True, "vllm": False,
                       "sglang": False, "docker": True}
        native = _darwin_native_pack_ids()
        note = ("darwin 宿主：推荐 llama.cpp（Metal）原生进程与 darwin 原生"
                "能力包")
        if native:
            note += "（" + "、".join(native) + "）"
        note += ("；vLLM/SGLang 为 Linux CUDA 容器框架（CUDA 形），"
                 "已从推荐屏蔽；Docker 形态不限 CUDA（自装非 CUDA 引擎"
                 "可自行评估）")
        if profile.get("state") == "ok" and \
                isinstance(profile.get("inference_budget_bytes"), int):
            note += ("；统一内存可用推理预算 "
                     f"{profile['inference_budget_bytes'] // 1024 ** 3} GB")
        extra["native_packs"] = native
    else:
        gpu = has_nvidia
        recommended = {"llama_cpp": True, "vllm": gpu,
                       "sglang": gpu, "docker": gpu}
        if gpu:
            note = ("Linux 宿主：检测到 NVIDIA GPU——vLLM/SGLang/Docker CUDA "
                    "容器框架与 llama.cpp 均适配")
        else:
            note = ("Linux 宿主：未检测到可用 NVIDIA GPU——vLLM/SGLang/Docker "
                    "CUDA 容器框架不适配（不推荐），llama.cpp CPU 形态可行")
    return {
        "capabilities": list(CAPABILITIES),
        "engines": [{"id": eid, "label": ENGINE_LABELS[eid],
                     "available": eid in declared,
                     "recommended": recommended[eid]} for eid in ENGINE_IDS],
        "platform": {"os": os_name, "arch": arch, "nvidia": bool(has_nvidia)},
        "deployment_modes": {k: list(v) for k, v in DEPLOYMENT_MODES.items()},
        "platform_note": note,
        **extra,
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
