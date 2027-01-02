"""atlasfabric_gateway/pools.py — 块4 独立模型池：选择器内核（方案 R3）。

移植 IF inferfabric/model_pool/selector.py @35aeb10（D1 吸收基线）+ N4 简化。
确定性内核：无随机、无时间依赖、不打网络；每次调用返回完整决策表，
dry-run / status 与真实选择共用同一函数（零副差别名，R2）。

坐标平移（与 IF 的差异，全部记账）：
  - IF 五态证据（UNKNOWN/DECLARED/PROBED/FAILED/STALE + accept_declared）
    → N4 简化：结构在场 + 协议可服务性（配置面派生，含桥）。`no_evidence`
    排除码保留，AF 语义 = 「协议不可服务」（provider 无任何可用 base）。
    `accept_declared: false` 在 validate_pools 显式 400 拒绝（N4）。
  - IF active_services（探测端口）/cloud_models（发现列表）
    → AF engines classify 运行态（owned 且非 switching/sleeping/removing）
    + cloud 配置在场（provider enabled 且模型在 enabled_models）。
  - endpoint_fingerprint 冷却注入 → T4 CooldownStore（本模块只消费集合）。
  - vision 缺省翻转（Q37，2026-12-16 用户裁）：带图请求的云候选按
    **允许名单**（model_specs caps supports_vision=true）参与——未打标=
    视为不支持（排除族 vision_unsupported）；local/profile 面不适用；
    不实现排序偏好（配置阶梯=偏好表达位）。

排除原因（CandidateDecision.reason，与 IF 同名同义）：
  location_not_allowed / no_evidence / local_not_ready / cloud_model_missing /
  profile_model_missing（S5 D4 对等源）/ cooldown / cross_location_disabled
错误（Selection.error）：pool_disabled / no_ready_target / fallback_disabled /
  no_compatible_target（unknown_pool 在 dispatch/端点层产生）。
"""

import json
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class RequestRequirements:
    protocol: str          # "openai" | "anthropic"
    vision: bool = False   # Q03 T4（N13 裁 a）：带图请求旗标——云候选按
    # model_specs caps 显式无视觉排除（未知不排除=保守缺省；local 不适用）
    task: str = "llm"      # 0.1.73 P3（K09）：会话推理任务类型，防 embedding/rerank 误入


def request_needs_vision(payload) -> bool:
    """Q03 T4：入站请求是否携带图像内容——openai content parts
    （type=image_url）与 anthropic content blocks（type=image）同判；非列表
    content（纯文本）恒 False。/v1/responses 形不在此判（经 openai 桥面）。"""
    if not isinstance(payload, dict):
        return False
    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if isinstance(part, dict) and part.get("type") in ("image",
                                                               "image_url"):
                return True
    return False


@dataclass(frozen=True)
class RuntimeView:
    active_services: frozenset = frozenset()   # 就绪本地模型名（server 由 mgr 构建）
    cloud_models: frozenset = frozenset()      # "provider/model_id" 在场集
    profile_models: frozenset = frozenset()    # S5 D4："profile/model" 在场集
    cooling_fingerprints: frozenset = frozenset()  # T4 CooldownStore 注入
    vision_known_yes: frozenset = frozenset()  # Q37 翻转（2026-12-16 用户裁）：
    # 显式声明有视觉的 "provider/model" 集（caps supports_vision=true；spec 键
    # 与 spec.model_id 双键都标）——带图请求的云候选**允许名单**：未打标=视为
    # 不支持（云导入打标入口闭环；local/profile 面不适用）。Q03 时代的
    # vision_known_no（显式无视觉集）随允许名单翻转失去消费面，已删（Q37R-2）
    responses_native: frozenset = frozenset()  # Q38 契约 v1.7 激活（D4′ 预留位）：
    # provider 级 native_responses=true 且 enabled 的名字集——/v1/responses 形
    # 直发可服务声明（传输分流 D-Q38-1：选中候选∈集则原形直发，否则现状桥）；
    # 读失败=空集 fail-closed（全量回桥）
    local_model_tasks: tuple = ()  # 0.1.73 P3（K09）：((model_name, task), ...) 本地模型任务分类
    local_pool_excluded: frozenset = frozenset()  # 0.1.86：显式 pool_managed=False 的本地模型名集


def _local_model_task(runtime: RuntimeView, model_name: str | None) -> str:
    if not isinstance(model_name, str) or not model_name:
        return "llm"
    for m, t in runtime.local_model_tasks:
        if m == model_name:
            return t or "llm"
    return "llm"


@dataclass(frozen=True)
class CandidateDecision:
    candidate_id: str
    included: bool
    reason: str

    def as_dict(self) -> dict:
        return {"candidate_id": self.candidate_id, "included": self.included,
                "reason": self.reason}


@dataclass(frozen=True)
class Selection:
    pool: str
    decisions: tuple = ()
    chosen: dict | None = None
    error: str | None = None
    ordered: tuple = ()          # 入选候选（dict），按尝试序
    compatible_count: int = 0    # first_only 截断后至多 1

    def as_dict(self) -> dict:
        return {"pool": self.pool,
                "decisions": [d.as_dict() for d in self.decisions],
                "chosen": self.chosen, "error": self.error,
                "ordered": list(self.ordered),
                "compatible_count": self.compatible_count}


def _candidate_location(cand: dict) -> str:
    return "local" if cand.get("kind") == "local" else "cloud"


def build_candidates_view(root, pools_map: dict, *, engines=None,
                          providers=None, upstreams=None) -> dict:
    """候选拍卖视图：per-pool {candidate_id: {fingerprint,
    target_fingerprint, serviceable}}。

    协议可服务性（N1，配置面派生）：
      cloud  openai    = openai_base 在场
             anthropic = anthropic_base 或 openai_base 在场（经转换桥——
             不做 IF 曾犯的「声明=原生端点」限定，生产缺陷不复刻）
      local  双协议恒 True（anthropic 经块3 转换桥；anthropic_native 引擎直通）
      profile（S5 D4 对等源）= profiles∘bindings 有效上游在场（enabled ∧
             openai 端点绑定）；anthropic = anthropic_base_url 在场或经桥
             （openai 形端点在场即双协议可服务，与直路由 A1b 同判）
    双指纹（S3，#92 §2.1.2）：fingerprint = 端点键（local = engine:<id|
    missing>；cloud = cloud:<provider>；profile = profile:<id>——S5 增设）；
    target_fingerprint = 目标键「<endpoint_fp>/<物理模型>」（404 隔离粒度）。
    engines/providers/upstreams 缺省时从 root 读取（server 路径）。
    """
    if engines is None:
        engines = _read_engines(root)
    if providers is None:
        from . import cloud as cloud_mod
        providers = cloud_mod.read_cloud(root)["providers"]
    if upstreams is None:
        from . import config as _config
        try:
            upstreams = _config.read_effective_upstreams(root)["upstreams"]
        except Exception:  # noqa: BLE001 — 视图构建失败不炸选择器（就绪层报因）
            upstreams = {}
    model_owner: dict[str, str] = {}
    for eid, spec in (engines or {}).items():
        if not isinstance(spec, dict):
            continue
        for m in spec.get("models") or []:
            model_owner.setdefault(m, eid)
    out: dict[str, dict] = {}
    for pname, pool in (pools_map or {}).items():
        entries: dict[str, dict] = {}
        for cand in (pool or {}).get("candidates") or []:
            if not isinstance(cand, dict):
                continue
            cid = cand.get("id")
            if cand.get("kind") == "local":
                eid = model_owner.get(cand.get("model_name") or "", "missing")
                efp = f"engine:{eid}"
                entries[cid] = {
                    "fingerprint": efp,
                    "target_fingerprint":
                        f"{efp}/{cand.get('model_name')}",
                    "serviceable": {"openai": True, "anthropic": True}}
            elif cand.get("kind") == "profile":
                # S5 D4：profiles∘bindings 远程源候选（端点键 profile:<id>）
                up = (upstreams or {}).get(cand.get("profile")) or {}
                openai_ok = bool(up)
                anthropic_ok = openai_ok   # openai 形绑定在场即经桥可服务
                efp = f"profile:{cand.get('profile')}"
                entries[cid] = {
                    "fingerprint": efp,
                    "target_fingerprint":
                        f"{efp}/{cand.get('model')}",
                    "serviceable": {"openai": openai_ok,
                                    "anthropic": anthropic_ok}}
            else:
                rec = (providers or {}).get(cand.get("provider")) or {}
                # 本注释面（N4 简化）= 协议可服务性「含桥」派生：正向桥既有
                # （anthropic 可经 openai 形端点服务）；0.1.19 S1 反向桥补齐
                # 对称面——openai 入站可经 anthropic_base 服务（反桥转发）。
                openai_ok = (bool(rec.get("openai_base"))
                             or bool(rec.get("anthropic_base")))
                anthropic_ok = bool(rec.get("anthropic_base")) or openai_ok
                efp = f"cloud:{cand.get('provider')}"
                entries[cid] = {
                    "fingerprint": efp,
                    "target_fingerprint":
                        f"{efp}/{cand.get('model_id')}",
                    "serviceable": {"openai": openai_ok,
                                    "anthropic": anthropic_ok}}
        out[pname] = entries
    return out


def _read_engines(root) -> dict:
    from . import config
    try:
        return config.read_engines(root)["engines"]
    except Exception:  # noqa: BLE001 — 视图构建失败不炸选择器（就绪层报因）
        return {}


def select_pool(pool_body: dict, cand_view: dict, req: RequestRequirements,
                runtime: RuntimeView) -> Selection:
    """IF select() 移植（N4 简化）。pool_body 为规范化池体（validate_pools 产）。"""
    name = pool_body.get("name") or ""
    if not pool_body.get("enabled"):
        return Selection(pool=name, error="pool_disabled")

    candidates = sorted(
        (c for c in pool_body.get("candidates") or [] if isinstance(c, dict)),
        key=lambda c: (c.get("priority", 0), c.get("id", "")))

    def static_reason(cand: dict) -> str | None:
        """静态兼容检查（位置/协议可服务性）——先于任何运行时状态过滤。"""
        if _candidate_location(cand) not in (pool_body.get("allowed_locations")
                                             or []):
            return "location_not_allowed"
        svc = (cand_view.get(cand.get("id")) or {}).get(
            "serviceable", {}).get(req.protocol)
        if not svc:
            return "no_evidence"  # AF 语义：协议不可服务（N4 简化）
        return None

    static_reasons = {c["id"]: static_reason(c) for c in candidates}

    # WS2：first_only 截断在确定性排序之后，只影响尝试链
    if pool_body.get("strategy") == "first_only":
        candidates = candidates[:1]

    # 跨位置回退默认关闭：home = 首个静态兼容候选的位置（就绪/冷却过滤之前）
    home_loc = None
    if not pool_body.get("allow_cross_location"):
        for cand in candidates:
            # MP06①：停用候选不锚定 home 位（其位置不参与跨域判定）
            if cand.get("enabled") is False:
                continue
            if static_reasons[cand["id"]] is None:
                home_loc = _candidate_location(cand)
                break

    decisions: list[CandidateDecision] = []
    chosen: dict | None = None
    ordered: list[dict] = []
    had_protocol_compatible = False
    compatible_count = 0

    for cand in candidates:
        cid = cand["id"]
        loc = _candidate_location(cand)
        sreason = static_reasons[cid]
        if cand.get("enabled") is False:
            # MP06①（#133 裁决）：候选级停用——网关侧排除（D6：停用退出尝试链、
            # 保留行与 ID、恢复回原位；显示/路由同源防脑裂——R2 家族教训）
            reason = "candidate_disabled"
        elif sreason is not None:
            reason = sreason
        elif home_loc is not None and loc != home_loc:
            reason = "cross_location_disabled"
        else:
            compatible_count += 1
            view = cand_view.get(cid) or {}
            cooling = runtime.cooling_fingerprints
            # S3 双键判定：端点键（401/403/熔断）或目标键（404 隔离）任一
            # 在冷却 → cooldown
            ep_fp = view.get("fingerprint")
            tg_fp = view.get("target_fingerprint")
            if ((ep_fp is not None and ep_fp in cooling)
                    or (tg_fp is not None and tg_fp in cooling)):
                reason = "cooldown"
            elif (cand.get("kind") == "local"
                  and cand.get("model_name") in runtime.local_pool_excluded):
                reason = "local_not_pool_managed"
            elif (cand.get("kind") == "local"
                  and _local_model_task(runtime, cand.get("model_name"))
                  != req.task):
                reason = "task_mismatch"
            elif (cand.get("kind") == "local"
                  and cand.get("model_name") not in runtime.active_services):
                reason = "local_not_ready"
            elif (cand.get("kind") == "cloud"
                  and f"{cand.get('provider')}/{cand.get('model_id')}"
                  not in runtime.cloud_models):
                reason = "cloud_model_missing"
            elif (cand.get("kind") == "cloud" and req.vision
                  and f"{cand.get('provider')}/{cand.get('model_id')}"
                  not in runtime.vision_known_yes):
                # Q37 翻转（2026-12-16 用户裁决）：带图请求 × 云候选未标
                # supports_vision=true → 视为不支持（允许名单制；未打标=
                # 不支持，显式 false 同判；云导入打标入口闭环——console
                # 视觉勾选/tag 动作；local/profile 面不适用）。reason 与原
                # 排除族同名（协议兼容排除族计数——全排除 → no_ready_target 同族）
                reason = "vision_unsupported"
            elif (cand.get("kind") == "profile"
                  and f"{cand.get('profile')}/{cand.get('model')}"
                  not in runtime.profile_models):
                # S5 D4：profile 未启用/未绑定或候选模型不在其声明内 → 不可就绪
                #（与 cloud_model_missing 同族：配置面在场性判定）
                reason = "profile_model_missing"
            else:
                reason = "ok"

        # 「协议兼容但未就绪」才计入 no_ready_target 面；cross_location_disabled
        # 的候选协议兼容，只是位置被策略关掉——计入未就绪类（IF 同判）；
        # vision_unsupported 同族（Q03 T4：显式声明排除，非协议面不可服务）
        if reason in ("local_not_ready", "local_not_pool_managed",
                      "task_mismatch",
                      "cloud_model_missing",
                      "profile_model_missing", "cooldown",
                      "cross_location_disabled", "candidate_disabled",
                      "vision_unsupported"):
            had_protocol_compatible = True

        included = reason == "ok"
        decisions.append(CandidateDecision(candidate_id=cid, included=included,
                                           reason=reason))
        if included:
            if chosen is None:
                chosen = cand
            ordered.append(cand)

    error = None
    if chosen is None:
        if not decisions:
            error = "no_compatible_target"
        elif had_protocol_compatible:
            error = ("fallback_disabled" if pool_body.get("strategy") == "first_only"
                     else "no_ready_target")
        else:
            error = "no_compatible_target"

    return Selection(pool=name, decisions=tuple(decisions), chosen=chosen,
                     error=error, ordered=tuple(ordered),
                     compatible_count=compatible_count)


def build_runtime_view(root, *, engine_states: dict | None = None,
                       cooling_fingerprints: frozenset = frozenset(),
                       engines=None, providers=None, upstreams=None) -> RuntimeView:
    """server 侧 RuntimeView 构建（T5 数据面接线复用）。

    engine_states: {engine_id: {"ownership": owned|foreign|stopped,
                                "sleeping": bool, "switching": bool,
                                "removing": bool}}（mgr 快照）；缺省读 engines
    配置并以全停机处理（dry-run 于未启动引擎 → local_not_ready）。
    local 就绪 = classify owned 且非 switching/sleeping/removing（方案 R3）；
    块9 O3 S7（D7① + F-A 定稿）+ S7b-1（fail-open 闭合）：engine_states.health
    须为新鲜 "healthy" 观测才吸池流量——None/过期/starting/unhealthy 一律
    not-ready（缺失/过期/失败不吸流，池自动落云备用；dry-run 显示
    local_not_ready 是诚实行径）。health 为独立节拍采集的快照读
    （EngineHealthMonitor），与候选/凭据同代事务互补不要求同时刻——路由决策
    容忍一个采集节拍的时滞（F-A③）。
    S5b #2：engines/providers/upstreams 显式传入时用调用方同事务快照
    （数据面单一事务代——就绪集与候选/凭据同记录），缺省自读（既有调用方）。
    """
    from . import config
    engines = config.read_engines(root)["engines"] if engines is None else engines
    active: set[str] = set()
    local_tasks: dict[str, str] = {}
    local_pool_excluded: set[str] = set()
    for eid, spec in engines.items():
        if not isinstance(spec, dict):
            continue
        eng_task = spec.get("task") or "llm"
        explicit_pool_off = spec.get("pool_managed") is False
        for m in spec.get("models") or []:
            if isinstance(m, str) and m not in local_tasks:
                local_tasks[m] = eng_task
            if isinstance(m, str) and explicit_pool_off:
                local_pool_excluded.add(m)
        if explicit_pool_off:
            continue
        st = (engine_states or {}).get(eid) or {}
        if st.get("ownership") != "owned":
            continue
        if st.get("sleeping") or st.get("switching") or st.get("removing"):
            continue
        if st.get("managed_eligible") is False:
            continue  # 0.1.73 P3：受管资格未通过（模型证据失配/换代过期/租约未就绪）不吸池流量
        if st.get("health") != "healthy":
            continue  # S7/S7b-1：非新鲜 healthy 观测不吸池流量（快照读）
        for m in spec.get("models") or []:
            if isinstance(m, str):
                active.add(m)
    cloud_models: set[str] = set()
    responses_native: set[str] = set()
    try:
        from . import cloud as cloud_mod
        provs = (cloud_mod.read_cloud(root)["providers"]
                 if providers is None else providers)
        for pname, rec in provs.items():
            if not isinstance(rec, dict) or not rec.get("enabled"):
                continue
            for m in rec.get("enabled_models") or []:
                cloud_models.add(f"{pname}/{m}")
            # Q38 契约 v1.7 激活：provider 级 native_responses 直发声明位
            if rec.get("native_responses") is True:
                responses_native.add(pname)
    except Exception:  # noqa: BLE001 — 云域损坏 = 全部云候选 cloud_model_missing
        cloud_models = set()
        responses_native = set()  # fail-closed：读失败=空集全量回桥（Q38）
    # Q37 翻转：允许名单集（caps supports_vision=true）——spec 键与
    # spec.model_id 双键都标（候选可引用任一形）；读失败=空名单（fail-closed
    # ——带图请求全排除，与翻转语义一致；Q37R-3 钉）。Q03 时代的
    # vision_known_no 填充块随允许名单翻转失去消费面，已删（Q37R-2）
    vision_known_yes: set[str] = set()
    try:
        from . import cloud as cloud_mod
        provs_v = (cloud_mod.read_cloud(root)["providers"]
                   if providers is None else providers)
        for pname, rec in provs_v.items():
            if not isinstance(rec, dict) or not rec.get("enabled"):
                continue
            for short, spec in (rec.get("model_specs") or {}).items():
                if not isinstance(spec, dict) or spec.get("supports_vision") is not True:
                    continue
                vision_known_yes.add(f"{pname}/{short}")
                mid = spec.get("model_id")
                if isinstance(mid, str) and mid and mid != short:
                    vision_known_yes.add(f"{pname}/{mid}")
    except Exception:  # noqa: BLE001 — 元数据读失败 = 名单空（翻转 fail-closed）
        vision_known_yes = set()
    # S5 D4：profiles∘bindings 有效上游在场集（enabled ∧ openai 端点绑定）；
    # 域损坏 = 全部 profile 候选 profile_model_missing（云域同判）
    profile_models: set[str] = set()
    try:
        from . import config as _config
        eff = (_config.read_effective_upstreams(root)["upstreams"]
               if upstreams is None else upstreams)
        for pid, spec in eff.items():
            for m in spec.get("models") or []:
                if isinstance(m, str):
                    profile_models.add(f"{pid}/{m}")
    except Exception:  # noqa: BLE001 — profiles 域损坏 = 全部 profile 候选不可就绪
        profile_models = set()
    return RuntimeView(active_services=frozenset(active),
                       cloud_models=frozenset(cloud_models),
                       profile_models=frozenset(profile_models),
                       cooling_fingerprints=cooling_fingerprints,
                       vision_known_yes=frozenset(vision_known_yes),
                       responses_native=frozenset(responses_native),
                       local_model_tasks=tuple(sorted(local_tasks.items())),
                       local_pool_excluded=frozenset(local_pool_excluded))


# ---------- 转发与回退（T4：IF pool_forward.py @35aeb10 移植，方案 R4） ----------

import math
import threading
import time as _time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

DEFAULT_COOLDOWN_TTL_S = 60.0       # 401/403 端点冷却
QUARANTINE_TTL_S = 1800.0           # 404 隔离（模型/路由不存在，长冷却）
DEFAULT_RETRY_WAIT_S = 10.0         # 429 无 Retry-After 头默认等待
MAX_RETRY_WAIT_S = 30.0             # Retry-After 上限：超过 → 直接切下候选（不缩短）

# S3 阶梯短熔断（#92 §2.1.2）：同一 endpoint_fingerprint 连续 2 次连接失败
#（phase=connect 类）或连续 3 次 502/503/504 → 短冷却 15→30→60s（封顶 60s，
# 窗口内递进）；到期走既有 claim_probe 半开单飞验证恢复，成功请求清零计数。
BREAKER_CONNECT_THRESHOLD = 2
BREAKER_HTTP5_THRESHOLD = 3
BREAKER_HTTP5_CODES = frozenset({502, 503, 504})
BREAKER_LADDER_S = (15.0, 30.0, 60.0)


def parse_retry_after(raw, *, now=None):
    """A-B4（块6 T9，IF forwarder.py:82-105 终审 #12 同构）：解析 Retry-After
    秒数；缺失/畸形 → None（调用方用默认值）。

    支持 RFC 7231 两种格式：延迟秒数（"120"，含小数）与 HTTP-date（部分
    provider 返回日期形式，float(int(...)) 解析会静默丢弃 → 池层拿不到等待
    时长，长等待窗内过早打同一候选）。HTTP-date 取 (date - now) 秒数。

    钳制语义（评审 2026-12-09 fail-open 处置，较 IF 字面收紧）：缺失/畸形/
    非有限值（inf/nan）/负值（过去时刻）→ None 回默认等待；0..3600 原值
    保留；超 3600 **钳到 3600 不折 None**——超长 Retry-After（含恶意上游）
    必须经 run_attempts 的 MAX_RETRY_WAIT_S 阈值切候选，不得折成默认 10s
    同目标重试打回限流上游。
    """
    if not raw:
        return None
    text = str(raw).strip()
    # delay-seconds 文法 = 1*DIGIT：任意精度 int 解析（不经过 float——天文数字
    # 串 float 溢出 inf 曾折 None 回默认 10s 同目标重试，fail-open；T9 收口：
    # 有效但超上限 → 钳 3600 恒触发 run_attempts 的 MAX_RETRY_WAIT_S 切候选）。
    if text.isascii() and text.isdigit():
        return float(min(int(text), 3600))
    try:
        val = float(text)
    except (TypeError, ValueError):
        # HTTP-date 形式（now 为 wall epoch 秒，测试可注入）
        try:
            dt = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError):
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now_dt = (datetime.now(timezone.utc) if now is None
                  else datetime.fromtimestamp(now, tz=timezone.utc))
        val = (dt - now_dt).total_seconds()
    # 非文法 float 字面量（inf/nan）与负值（过去时刻）= 畸形 → None 回默认
    if not math.isfinite(val) or val < 0:
        return None
    return val if val <= 3600 else 3600.0


# A-B5（块6 T9，IF dispatch.py@35aeb10:60 同名同集）：上游错误码 → 「候选能力
# 不匹配本请求」——本地引擎不支持请求中的某个 API 选项，换候选（云）可解。
# 真实畸形请求（其他 code / 无 code）不在此列——维持「终止不回退」既有语义
#（spec §6.2 不回退类不动）。
INCOMPATIBLE_UPSTREAM_CODES = frozenset({"parallel_tool_use_not_supported"})


def upstream_error_code(raw: bytes):
    """上游错误体 → error.code（IF forwarder._upstream_error_code 同构）。"""
    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 — 非 JSON 体无码
        return None
    err = parsed.get("error") if isinstance(parsed, dict) else None
    if isinstance(err, dict):
        code = err.get("code")
        if isinstance(code, str) and code:
            return code
    return None


@dataclass(frozen=True)
class AttemptCandidate:
    """run_attempts 的候选单元：候选体 + 双指纹（冷却键，T3 视图派生）。

    块7 O1 S3（#92 §2.1.2）：endpoint_fingerprint = 端点级冷却/熔断键
    （engine:<id> / cloud:<provider> / profile:<id>——S5 增 profile 类）；
    target_fingerprint = 目标级隔离键「<endpoint_fp>/<物理模型>」——404 隔离
    粒度，单失效模型不再连坐封全 provider。
    """
    candidate: dict
    endpoint_fingerprint: str
    target_fingerprint: str

    @property
    def fingerprint(self) -> str:
        """兼容别名 = endpoint_fingerprint（既有断言/调用面按端点键读取）。"""
        return self.endpoint_fingerprint

    @property
    def id(self) -> str:
        return self.candidate.get("id") or ""

    @property
    def physical_model(self) -> str | None:
        return (self.candidate.get("model_name")
                or self.candidate.get("model_id")
                or self.candidate.get("model"))

    @property
    def cloud_provider(self) -> str | None:
        return (self.candidate.get("provider")
                if self.candidate.get("kind") == "cloud" else None)


@dataclass(frozen=True)
class AttemptResult:
    """传输回调结果（server/T5 注入；客户端写只发生在传输回调内部）。
    phase：传输失败分类（S2 R-O1-3，connect/send/read）——status=None 且
    phase="connect" 计入熔断连接失败 streak（S3）。"""
    ok: bool = False
    committed: bool = False
    status: int | None = None
    error: str | None = None
    admitted: bool = True
    incompatible: bool = False
    retry_after: float | None = None
    usage: dict | None = None
    ttft_ms: int | None = None
    route: str | None = None
    phase: str | None = None
    # Q38-7（0.1.41 T3）：记账 direction 枚举（responses_native/
    # responses_bridge/chat/anthropic）——仅真实传输尝试行携带；
    # responses 面 native/桥自此在 ledger 可辨（Q38-3 残留收口）。
    direction: str | None = None
    # Phase 6 N3：出口阶段归属（R3 摘要 + C1 计量对账；脱敏固定码，零明文 URL/凭据）
    egress_route: str | None = None
    egress_stage: str | None = None
    egress_revision: int | None = None
    egress_reason: str | None = None
    egress_proxy_id: str | None = None


@dataclass(frozen=True)
class AttemptRecord:
    ordinal: int
    candidate_id: str
    route: str | None = None
    status: int | None = None
    error: str | None = None
    committed: bool = False
    ok: bool = False
    retry_after: float | None = None
    incompatible: bool = False
    admitted: bool = True
    duration_ms: float = 0.0
    stream_state: str | None = None
    ttft_ms: int | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    usage_known: bool = False
    wait_ms: float = 0.0
    switch: str | None = None
    cache_read: int | None = None
    cache_creation: int | None = None
    egress_route: str | None = None
    egress_stage: str | None = None
    egress_revision: int | None = None
    egress_reason: str | None = None
    egress_proxy_id: str | None = None


# R3 · T-15：切换原因固定码枚举（C1 纪律——解释按当时动作表分支落码，
# 不落上游原文；console 按码渲染人话）。None = 首记录。
_SWITCH_CODES = frozenset({
    "retry_same_target",      # 429 Retry-After 等待后同目标重试
    "retry_5xx",              # 5xx 未提交同目标重试 1 次
    "prev_cooldown_skip",     # 上一候选冷却/半开准入拒绝（未发上游）
    "prev_not_admitted",      # 上一候选传输回调判定准入失败
    "prev_connect_failure",   # 上一候选连接失败/传输异常
    "prev_rate_limited",      # 上一候选 429：等待超上限/超预算/已重试 → 切
    "prev_upstream_5xx",      # 上一候选 5xx：同目标重试已用尽 → 切
    "prev_auth_rejected",     # 上一候选 401/403（端点冷却 + 切）
    "prev_incompatible",      # 上一候选 400 能力不匹配 → 切下一候选
    "prev_unclassified",      # 未归类未提交失败 → 保守切换
})

# R3 · T-15/T-17：摘要轨迹长度上限 + 配置面字符串钳制（candidate_id 等
# 用户可控值——写面钳制，读面白名单同规纵深）。
SUMMARY_ATTEMPTS_CAP = 64
_SUMMARY_STR_CAP = 120


def _cap_str(value, cap: int = _SUMMARY_STR_CAP) -> str | None:
    if value is None:
        return None
    s = str(value)
    return s if len(s) <= cap else s[:cap]


@dataclass(frozen=True)
class AttemptOutcome:
    ok: bool = False
    committed: bool = False
    status: int | None = None
    error: str | None = None
    error_code: str | None = None
    candidate_id: str | None = None
    route: str | None = None
    physical_model: str | None = None
    cloud_provider: str | None = None
    usage: dict | None = None
    ttft_ms: int | None = None
    attempts: tuple = ()
    cooldown_events: tuple = ()   # S3 熔断诊断事件（server 数据面发射）
    direction: str | None = None   # Q38-7：记账 direction（见 AttemptResult）


class CooldownStore:
    """端点/目标冷却（内存，进程内）：键 = 指纹串，带过期 + 半开单飞。

    键位（S3 双指纹）：endpoint_fingerprint（401/403 冷却 60s + 熔断短冷却）
    与 target_fingerprint（404 隔离 1800s）共一张 _until 表——键串自区分，
    上报 cooling_fingerprints 由 selector 按候选双键匹配。
    半开单飞：到期条目不被扫描清除，claim_probe 单飞验证，失败重新冷却、
    成功完全恢复；到期不上报 cooling_fingerprints——被动恢复语义不变。
    熔断 streak（S3）：note_failure 按类（connect / http5xx）独立计数，达
    阈值触发阶梯短冷却并清零 streak、递进 level；note_success 清零 streak
    与 level。诊断事件以返回值交 run_attempts 汇入 AttemptOutcome（本层
    无事件面，A-PS6 同判）。
    """

    def __init__(self, ttl_s: float = DEFAULT_COOLDOWN_TTL_S,
                 quarantine_ttl_s: float = QUARANTINE_TTL_S,
                 wall: Callable[[], float] | None = None):
        self._ttl = float(ttl_s)
        self._quarantine_ttl = float(quarantine_ttl_s)
        self._until: dict[str, float] = {}
        self._probing: set[str] = set()
        self._conn_streak: dict[str, int] = {}
        self._h5_streak: dict[str, int] = {}
        self._breaker_level: dict[str, int] = {}
        # R1 · T-10 健康证据记账（只读投影的事实源；零新写口——note_* 顺带记）
        self._wall = wall if wall is not None else _time.time
        self._last_success: dict[str, tuple[float, float]] = {}   # fp -> (mono, wall)
        self._last_failure: dict[str, tuple[float, float, str]] = {}  # fp -> (mono, wall, kind)
        self._lock = threading.Lock()

    @staticmethod
    def _now(now: float | None) -> float:
        return _time.monotonic() if now is None else now

    def add(self, fingerprint: str, now: float | None = None,
            ttl: float | None = None) -> None:
        with self._lock:
            t = self._now(now)
            self._until[fingerprint] = t + (ttl if ttl is not None else self._ttl)
            self._probing.discard(fingerprint)

    def quarantine(self, fingerprint: str, now: float | None = None) -> None:
        """404 隔离：长 TTL 冷却（模型/路由已不存在，换请求也无解）。
        S3：键 = target_fingerprint（仅该物理模型，不连坐端点）。"""
        self.add(fingerprint, now=now, ttl=self._quarantine_ttl)

    def is_cooling(self, fingerprint: str, now: float | None = None) -> bool:
        with self._lock:
            until = self._until.get(fingerprint)
            return until is not None and self._now(now) < until

    def cooling_fingerprints(self, now: float | None = None) -> frozenset:
        with self._lock:
            t = self._now(now)
            return frozenset(fp for fp, until in self._until.items() if t < until)

    def claim_probe(self, fingerprint: str, now: float | None = None) -> bool:
        """半开单飞探测权：冷却中 False；到期且无探测在途 True（注册）；
        无条目（健康端点）True（放行不注册）。"""
        with self._lock:
            until = self._until.get(fingerprint)
            if until is None:
                return True
            if self._now(now) < until:
                return False
            if fingerprint in self._probing:
                return False
            self._probing.add(fingerprint)
            return True

    def release_probe(self, fingerprint: str, now: float | None = None) -> None:
        with self._lock:
            self._probing.discard(fingerprint)

    def finish_probe(self, fingerprint: str, ok: bool,
                     now: float | None = None) -> None:
        """探测回写：失败重新冷却，成功完全恢复。健康端点未注册探测 →
        no-op（其成败不影响他方写入的冷却状态）。熔断条目按当前阶梯级
        TTL 重冷（窗口内递进保持），其余按默认全 TTL。"""
        with self._lock:
            if fingerprint not in self._probing:
                return
            self._probing.discard(fingerprint)
            if ok:
                self._until.pop(fingerprint, None)
            else:
                level = self._breaker_level.get(fingerprint, 0)
                ttl = (BREAKER_LADDER_S[level - 1] if level else self._ttl)
                self._until[fingerprint] = self._now(now) + ttl

    def note_failure(self, fingerprint: str, kind: str,
                     now: float | None = None) -> dict | None:
        """瞬态失败记账（S3 熔断 streak，kind="connect"|"http5xx"）：达阈值
        → 阶梯短冷却（15→30→60s 封顶，窗口内递进）并清零双 streak，返回
        pool_breaker_open 事件；未触发返回 None。"""
        with self._lock:
            streaks = self._conn_streak if kind == "connect" else self._h5_streak
            threshold = (BREAKER_CONNECT_THRESHOLD if kind == "connect"
                         else BREAKER_HTTP5_THRESHOLD)
            streaks[fingerprint] = streaks.get(fingerprint, 0) + 1
            t = self._now(now)
            self._last_failure[fingerprint] = (t, self._wall(), kind)
            if streaks[fingerprint] < threshold:
                return None
            level = min(self._breaker_level.get(fingerprint, 0) + 1,
                        len(BREAKER_LADDER_S))
            self._breaker_level[fingerprint] = level
            self._conn_streak.pop(fingerprint, None)
            self._h5_streak.pop(fingerprint, None)
            ttl = BREAKER_LADDER_S[level - 1]
            self._until[fingerprint] = self._now(now) + ttl
            self._probing.discard(fingerprint)
            return {"code": "pool_breaker_open", "fingerprint": fingerprint,
                    "kind": kind, "level": level, "ttl_s": ttl}

    def note_success(self, fingerprint: str,
                     now: float | None = None) -> dict | None:
        """成功请求清零 streak 与熔断阶梯（S3「成功即清零计数」）；该端点
        曾处熔断状态 → 返回 pool_breaker_recovered 事件。"""
        with self._lock:
            self._last_success[fingerprint] = (self._now(now), self._wall())
            self._conn_streak.pop(fingerprint, None)
            self._h5_streak.pop(fingerprint, None)
            level = self._breaker_level.pop(fingerprint, 0)
            if level:
                return {"code": "pool_breaker_recovered",
                        "fingerprint": fingerprint, "level": level}
            return None

    def evidence_snapshot(self, now: float | None = None) -> dict:
        """R1 · T-10 只读证据快照（同一观察时点一次性派生；零写副作用）。

        每指纹：until_mono（生效冷却截止，无则 None）、remaining_ms、
        probe_in_flight、last_success_at（墙钟）、last_success_mono、
        last_failure_at、last_failure_mono、last_failure_kind。
        remaining_ms 由注入 now 与单调截止推导（API 返回观察时间与剩余
        毫秒——浏览器倒计时归零后请求新快照，内部单调钟不出网关）。"""
        with self._lock:
            t = self._now(now)
            out: dict[str, dict] = {}
            keys = set(self._until) | set(self._last_success) \
                | set(self._last_failure) | self._probing
            for fp in keys:
                until = self._until.get(fp)
                # until_mono 如实保留（含已到期条目——半开语义：到期条目不被
                # 扫描清除，投影据此区分「曾冷却已到期=可试探」与「从未冷却」）
                cooling = until is not None and t < until
                ls = self._last_success.get(fp)
                lf = self._last_failure.get(fp)
                out[fp] = {
                    "until_mono": until,
                    "remaining_ms": (max(0.0, until - t) * 1000.0) if cooling else 0,
                    "probe_in_flight": fp in self._probing,
                    "last_success_at": ls[1] if ls else None,
                    "last_success_mono": ls[0] if ls else None,
                    "last_failure_at": lf[1] if lf else None,
                    "last_failure_mono": lf[0] if lf else None,
                    "last_failure_kind": lf[2] if lf else None,
                }
            return out


def _is_non_fallback(status: int | None) -> bool:
    """确定性错误：换候选无解 → 终止（§6.2 不回退类，不可配置放开）。"""
    if status is None:
        return False
    if status in (401, 403, 429):
        return False
    if 400 <= status < 500:
        return True          # 400/404/422/内容安全…
    if status == 501:
        return True          # 协议/能力不匹配——先于 5xx 分支判定
    return False


def _cooldown_keys(cand: "AttemptCandidate") -> tuple:
    """候选的冷却键序（S3 双指纹）：端点键恒在；目标键异于端点键时附加。
    准入（claim/release/finish）双键同治，404 隔离只落目标键。"""
    keys = [cand.endpoint_fingerprint]
    tfp = cand.target_fingerprint
    if tfp and tfp != cand.endpoint_fingerprint:
        keys.append(tfp)
    return tuple(keys)


def run_attempts(pool: dict, candidates: list, transport, cooldowns=None, *,
                 monotonic=None, sleep=None, deadline_start=None) -> AttemptOutcome:
    """按候选序（调用方经 select_pool 排序/过滤）在预算内执行传输并按动作表回退。

    预算语义（§6.3）：max_attempts 计「不同候选的首试」；同目标重试（429
    等待 / 5xx 一次）不占槽位（retried 集每候选全程 ≤1 次）；循环尝试总数
    ≤ 2×max_attempts；deadline 全局硬上限（Retry-After 等待与已耗时计入；
    remaining 下发传输层约束超时）。transport(candidate, remaining) ->
    AttemptResult；客户端写只发生在传输回调内部。

    动作表（§6.2 固定，不可配置放开）：连接失败→切；429→Retry-After 等待
    同目标重试（>30s 或超剩余预算或已重试过→切）；5xx 未提交→同目标重试
    1 次后切；401/403→冷却端点键+切；400/404/422/501→终止不回退（404 另加
    目标键隔离——S3 只封 <endpoint_fp>/<模型> 不连坐端点）；已提交任何字节→
    永不重试/切换（§6.4）。S3 熔断：连接失败（phase=connect）与 502/503/504
    按 endpoint_fingerprint 计 streak，达阈值短冷却并只影响新尝试准入
    （A-B5 incompatible 不冷却不动、post-commit 语义不动）。
    """
    mono = monotonic or _time.monotonic
    do_sleep = sleep or _time.sleep
    max_attempts = max(1, int(pool.get("max_attempts") or 1))
    # A-PS6 生效路径（磁盘存量容忍）：池体全量候选数 > max_attempts → 有效
    # 槽位扩展到全覆盖（写侧归一后的运行时兜底防线；fabric-max 事故语义，
    # IF config.py@35aeb10:298-309 同构）。告警由数据面发射（本层无事件面）。
    n_all = len([c for c in (pool.get("candidates") or [])
                 if isinstance(c, dict)])
    if n_all > max_attempts:
        max_attempts = n_all
    deadline = ((deadline_start if deadline_start is not None else mono())
                + (pool.get("deadline_ms") or 60000) / 1000.0)

    queue = list(candidates)
    retried: set[str] = set()
    tried: set[str] = set()
    records: list[AttemptRecord] = []
    cd_events: list[dict] = []
    last = AttemptResult()
    last_cand = None
    # R3 · T-15：待记切换归因/等待——在「让位」分支落码，随下一条记录入账
    #（解释按当时的动作表分支，不事后补算）。
    pending = {"switch": None, "wait_ms": 0.0}

    def add_record(**kw) -> None:
        records.append(AttemptRecord(
            ordinal=len(records) + 1,
            switch=pending["switch"], wait_ms=pending["wait_ms"], **kw))
        pending["switch"] = None
        pending["wait_ms"] = 0.0

    while queue:
        remaining = deadline - mono()
        if remaining <= 0:
            break
        cand = queue[0]
        last_cand = cand

        # 预算/次数已尽先于探测领取（不把探测权困在已耗尽的循环里）；
        # 同目标重试不占槽位，跳过本检查
        if cand.id not in tried and len(tried) >= max_attempts:
            break

        # 准入 1/2 — 冷却/半开单飞（S3 双键：端点键 + 目标键任一在冷却或
        # 已有并发探测在途 → 跳过；准入失败不是真实上游调用，不消耗预算）
        if cooldowns is not None:
            claimed: list[str] = []
            blocked = False
            for key in _cooldown_keys(cand):
                if cooldowns.claim_probe(key, now=mono()):
                    claimed.append(key)
                else:
                    blocked = True
                    break
            if blocked:
                for key in claimed:
                    cooldowns.release_probe(key, now=mono())
                add_record(candidate_id=cand.id,
                           error="cooldown_admission", admitted=False)
                queue.pop(0)
                pending["switch"] = "prev_cooldown_skip"
                continue

        t0 = mono()
        try:
            res = transport(cand, remaining)
        except Exception as e:  # noqa: BLE001 — 终审 I7：异常=可能已发出的真实尝试
            if cooldowns is not None:
                for key in _cooldown_keys(cand):
                    cooldowns.release_probe(key, now=mono())
            tried.add(cand.id)   # 保守计入首试（连接失败与发送后超时不可区分）
            add_record(candidate_id=cand.id,
                       error=f"transport error: {e}", admitted=True,
                       duration_ms=(mono() - t0) * 1000.0)
            # S3：异常 phase 不可辨 → 不计熔断 streak（保守不误触发）
            queue.pop(0)
            pending["switch"] = "prev_connect_failure"
            continue

        # 传输耗时已消耗预算：重算剩余（429 等待/后续决策不用 stale remaining）
        remaining = deadline - mono()

        # 准入 2/2 — 传输回调判定准入失败：不消耗预算，切下一候选
        if not res.admitted:
            if cooldowns is not None:
                for key in _cooldown_keys(cand):
                    cooldowns.release_probe(key, now=mono())
            add_record(candidate_id=cand.id,
                       route=res.route, error=res.error or "not_admitted",
                       admitted=False, duration_ms=(mono() - t0) * 1000.0,
                       egress_route=res.egress_route,
                       egress_stage=res.egress_stage,
                       egress_revision=res.egress_revision,
                       egress_reason=res.egress_reason,
                       egress_proxy_id=res.egress_proxy_id)
            queue.pop(0)
            pending["switch"] = "prev_not_admitted"
            continue

        tried.add(cand.id)   # 首试消耗槽位（重试到达此处时 set 幂等）
        last = res
        # C1 · T-18：逐尝试用量入账（真实上游调用行）——usage 缺席=未知
        #（tokens None 不冒认零）；tokens_in 恒总输入，缓存分列透传。
        u = res.usage or {}
        add_record(candidate_id=cand.id, route=res.route,
                   status=res.status, error=res.error, committed=res.committed,
                   ok=res.ok, retry_after=res.retry_after,
                   incompatible=res.incompatible,
                   duration_ms=(mono() - t0) * 1000.0,
                   stream_state=None, ttft_ms=res.ttft_ms,
                   usage_known=bool(res.usage),
                   tokens_in=(u.get("tokens_in") if u else None),
                   tokens_out=(u.get("tokens_out") if u else None),
                   cache_read=(u.get("cache_read") if u else None),
                   cache_creation=(u.get("cache_creation") if u else None),
                   egress_route=res.egress_route,
                   egress_stage=res.egress_stage,
                   egress_revision=res.egress_revision,
                   egress_reason=res.egress_reason,
                   egress_proxy_id=res.egress_proxy_id)

        # Phase 6 N3（AC-29b/e）：明文正向代理 502/503/504 来源/写入状态不明，
        # 保留 ambiguous 证据，绝不重放、绝不污染模型冷却/熔断。
        if res.egress_stage == "ambiguous":
            if cooldowns is not None:
                for key in _cooldown_keys(cand):
                    cooldowns.release_probe(key, now=mono())
            return AttemptOutcome(ok=False, committed=False, status=res.status,
                                  error="ambiguous",
                                  error_code="ambiguous_proxy_response",
                                  candidate_id=cand.id,
                                  route=res.route,
                                  physical_model=cand.physical_model,
                                  cloud_provider=cand.cloud_provider,
                                  attempts=tuple(records),
                                  cooldown_events=tuple(cd_events),
                                  direction=res.direction)

        # 半开探测回写（健康端点未注册 → no-op）；incompatible 视作探测通过
        #（端点有应答、只是拒绝该请求形状——不得把健康端点续冷一整个 TTL）
        if cooldowns is not None:
            probe_ok = bool(res.ok or res.incompatible)
            for key in _cooldown_keys(cand):
                cooldowns.finish_probe(key, probe_ok, now=mono())

        if res.ok:
            # S3：成功请求清零 streak 与阶梯（曾有熔断状态 → 恢复事件）
            if cooldowns is not None:
                ev = cooldowns.note_success(cand.endpoint_fingerprint,
                                            now=mono())
                if ev:
                    cd_events.append(ev)
            return AttemptOutcome(ok=True, committed=True,
                                  status=res.status or 200,
                                  candidate_id=cand.id, route=res.route,
                                  physical_model=cand.physical_model,
                                  cloud_provider=cand.cloud_provider,
                                  usage=res.usage, ttft_ms=res.ttft_ms,
                                  attempts=tuple(records),
                                  cooldown_events=tuple(cd_events),
                                  direction=res.direction)
        if res.committed:
            # 响应已提交（含流中断）→ 终止，不重试不切换（§6.4）
            return AttemptOutcome(ok=False, committed=True, status=res.status,
                                  error=res.error, candidate_id=cand.id,
                                  route=res.route,
                                  physical_model=cand.physical_model,
                                  cloud_provider=cand.cloud_provider,
                                  usage=res.usage, ttft_ms=res.ttft_ms,
                                  attempts=tuple(records),
                                  cooldown_events=tuple(cd_events),
                                  direction=res.direction)
        if res.incompatible and res.status == 400:
            # 能力不匹配本请求（引擎 400 parallel_tool_use 类）→ 切下一候选，
            # 不冷却端点。状态守卫：incompatible 只对 400 生效——带它的
            # 429/5xx/401 继续走下方动作表，绝不允许绕过 Retry-After/重试。
            # S3：不计熔断 streak 亦不清零（A-B5 语义「不动」）。
            queue.pop(0)
            pending["switch"] = "prev_incompatible"
        elif res.status in (401, 403):
            if cooldowns is not None:
                # S3：冷却键 = endpoint_fingerprint（端点级，语义保持）
                cooldowns.add(cand.endpoint_fingerprint, now=mono())
            queue.pop(0)
            pending["switch"] = "prev_auth_rejected"
        elif res.status == 429:
            want = (res.retry_after if res.retry_after is not None
                    else DEFAULT_RETRY_WAIT_S)
            # Retry-After 不得缩短：超上限或超剩余预算或已重试过 → 切下一候选
            if (want > MAX_RETRY_WAIT_S or want > remaining
                    or cand.id in retried):
                queue.pop(0)
                pending["switch"] = "prev_rate_limited"
            else:
                retried.add(cand.id)
                # R3 · T-15：同目标重试——实际等待入账（兑现值，非宣称值）
                w0 = mono()
                do_sleep(want)   # 同目标重试（不计槽位）
                pending["switch"] = "retry_same_target"
                pending["wait_ms"] = (mono() - w0) * 1000.0
        elif _is_non_fallback(res.status):
            # 确定性错误（4xx/501）→ 终止不回退（先于 5xx 分支；404 另加
            # 目标键隔离——S3 仅封 <endpoint_fp>/<模型>，不连坐端点）
            if res.status == 404 and cooldowns is not None:
                cooldowns.quarantine(
                    cand.target_fingerprint or cand.endpoint_fingerprint,
                    now=mono())
            return AttemptOutcome(ok=False, committed=False, status=res.status,
                                  error=res.error, candidate_id=cand.id,
                                  route=res.route,
                                  physical_model=cand.physical_model,
                                  cloud_provider=cand.cloud_provider,
                                  attempts=tuple(records),
                                  cooldown_events=tuple(cd_events))
        elif res.status is None:
            # 连接失败/不可达 → 立即切下一候选；phase=connect 类计入熔断
            # streak（S3——读/写阶段失败不计，异常路径 phase 不可辨亦不计）
            if cooldowns is not None and res.phase == "connect":
                ev = cooldowns.note_failure(cand.endpoint_fingerprint,
                                            "connect", now=mono())
                if ev:
                    cd_events.append(ev)
            queue.pop(0)
            pending["switch"] = "prev_connect_failure"
        elif 500 <= res.status < 600:
            # S3：502/503/504 计入熔断 streak（含同目标重试的每一次）
            if cooldowns is not None and res.status in BREAKER_HTTP5_CODES:
                ev = cooldowns.note_failure(cand.endpoint_fingerprint,
                                            "http5xx", now=mono())
                if ev:
                    cd_events.append(ev)
            if cand.id in retried:
                queue.pop(0)     # 5xx 已重试原目标 1 次 → 切换
                pending["switch"] = "prev_upstream_5xx"
            else:
                retried.add(cand.id)
                pending["switch"] = "retry_5xx"
        else:
            queue.pop(0)         # 未归类的未提交失败 → 保守切下一候选
            pending["switch"] = "prev_unclassified"

    return AttemptOutcome(ok=False, committed=False, status=None,
                          error=last.error or "all candidates failed",
                          error_code="pool_unavailable",
                          candidate_id=last_cand.id if last_cand else None,
                          route=last.route,
                          physical_model=last_cand.physical_model if last_cand else None,
                          cloud_provider=last_cand.cloud_provider if last_cand else None,
                          attempts=tuple(records),
                          cooldown_events=tuple(cd_events))


_EGRESS_SAFE_ERRORS = frozenset({
    "proxy_auth", "proxy_connect", "proxy_denied", "proxy_handshake",
    "target_tls", "shared_proxy_failed", "ambiguous", "policy_not_supported",
    "proxy_missing", "invalid_ca_bundle", "invalid_proxy_uri",
    "invalid_proxy_credential", "config_invalid", "env_conflict",
    "invalid_no_proxy", "invalid_mode", "pool_budget_timeout",
})


def _safe_attempt_error(r: AttemptRecord) -> str | None:
    """C1 纪律：摘要只落固定码，上游错误体原文不入 RequestLog metadata。"""
    if r.error == "cooldown_admission":
        return "cooldown_admission"
    if r.error in _EGRESS_SAFE_ERRORS:
        return r.error
    if not r.admitted:
        return "not_admitted"
    if r.error and r.error.startswith("transport error"):
        return "transport_error"
    if r.ok:
        return None
    if r.status is not None:
        return f"upstream_{r.status}"
    return "connection_failure"


def build_pool_summary(outcome: AttemptOutcome, *, pool_name: str,
                       protocol: str, config_revision: int,
                       requested_model: str, candidates=(),
                       decisions=(), total_elapsed_ms: float | None = None) -> dict:
    """AttemptOutcome → metadata.pool_summary v1（N7，IF build_pool_summary 同构）。

    attempt_count 只数真实上游调用（admitted=True）；retry_count=同目标连续
    再调用；fallback_count=切换目标后再调用；first/final 取首/末 admitted 的
    候选身份（无 admitted → 明确 null 不冒认）；逐 attempt 精简记录，错误
    固定码（C1），stream/tokens 未贯通前明确 null 不伪造 0。

    R3 · T-15 历史轨迹（FR-15，附加键不破坏 v1 读取）：
      candidate_order = 选择代候选全序快照（decisions 序——含未尝试候选，
        disposition=attempted|blocked|skipped + 固定码原因；无 decisions 入参
        时从尝试记录派生，不冒认 skipped）；
      retry_wait_ms = 逐跳实际等待合计；total_elapsed_ms = 尝试链端到端耗时
        （调用方注入——本层无钟）；truncated/attempts_total = 轨迹截断标志。
    R3 · T-17（FR-17）：配置面字符串（candidate_id 等）写面长度钳制。
    """
    admitted = [r for r in outcome.attempts if r.admitted]
    retry_count = fallback_count = 0
    prev = None
    for r in admitted:
        if prev is not None:
            if r.candidate_id == prev:
                retry_count += 1
            else:
                fallback_count += 1
        prev = r.candidate_id

    cands = {c.id: c for c in candidates or []}

    def _target(cid: str | None) -> dict | None:
        if cid is None:
            return None
        c = cands.get(cid)
        if c is None:
            return {"candidate_id": _cap_str(cid)}
        # v1 身份：candidate_id/provider/requested_model_id/actual_model_id
        #（本层未区分请求别名，二者同值；T5 结构化传输接续细化）
        return {"candidate_id": _cap_str(cid), "provider": _cap_str(c.cloud_provider),
                "requested_model_id": _cap_str(c.physical_model),
                "actual_model_id": _cap_str(c.physical_model)}

    if not outcome.ok:
        if outcome.committed:
            outcome_name = "committed_error"
        elif outcome.status is not None:
            outcome_name = "upstream_error"
        else:
            outcome_name = "pool_unavailable"
    else:
        outcome_name = "ok"

    # R3 · T-15：候选顺序（选择代快照）。decisions 序为权威全序；尝试记录
    # 提供 attempted/blocked 归位（admitted 任一记录=attempted；仅准入拒绝
    # 记录=blocked）；decisions 缺席（旧调用面）从记录派生，不冒认 skipped。
    admitted_ids = {r.candidate_id for r in admitted}
    blocked_reason = {r.candidate_id: _safe_attempt_error(r)
                      for r in outcome.attempts if not r.admitted}
    candidate_order: list[dict] = []
    seen: set[str] = set()

    def _order_entry(cid: str, disposition: str, reason: str | None) -> dict:
        return {"candidate_id": _cap_str(cid), "disposition": disposition,
                "reason": reason}

    if decisions:
        for d in decisions:
            cid = d.candidate_id
            seen.add(cid)
            if cid in admitted_ids:
                candidate_order.append(_order_entry(cid, "attempted", None))
            elif cid in blocked_reason:
                candidate_order.append(_order_entry(cid, "blocked",
                                                    blocked_reason[cid]))
            else:
                candidate_order.append(_order_entry(cid, "skipped",
                                                    d.reason))
    else:
        for r in outcome.attempts:
            if r.candidate_id in seen:
                continue
            seen.add(r.candidate_id)
            if r.admitted:
                candidate_order.append(_order_entry(r.candidate_id,
                                                    "attempted", None))
            else:
                candidate_order.append(_order_entry(r.candidate_id, "blocked",
                                                    blocked_reason.get(
                                                        r.candidate_id)))

    # R3 · T-15：轨迹长度上限 + 截断标志（保首序，final 身份另在
    # final_target 字段——截断不丢落点事实）。C1 · T-18：逐尝试用量与
    # 供应方/实际模型随行（计量投影数据源；usage 未知行 None 不冒认零）。
    attempts_all = [{
        "ordinal": r.ordinal, "candidate_id": _cap_str(r.candidate_id),
        "route": _cap_str(r.route), "status": r.status,
        "error": _safe_attempt_error(r),
        "committed": r.committed, "ok": r.ok, "admitted": r.admitted,
        "duration_ms": r.duration_ms,
        "stream": r.stream_state, "ttft_ms": r.ttft_ms,
        "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
        "cache_read": r.cache_read, "cache_creation": r.cache_creation,
        "usage_known": r.usage_known,
        "provider": _cap_str(cands[r.candidate_id].cloud_provider
                             if r.candidate_id in cands else None),
        "physical_model": _cap_str(cands[r.candidate_id].physical_model
                                   if r.candidate_id in cands else None),
        "wait_ms": r.wait_ms, "switch": r.switch,
        **({
            "egress_route": _cap_str(r.egress_route),
            "egress_stage": _cap_str(r.egress_stage),
            "egress_revision": r.egress_revision,
            "egress_reason": _cap_str(r.egress_reason),
            "egress_proxy_id": _cap_str(r.egress_proxy_id),
        } if (r.egress_route is not None or r.egress_stage is not None) else {}),
    } for r in outcome.attempts]
    truncated = len(attempts_all) > SUMMARY_ATTEMPTS_CAP

    return {
        "v": 1,
        "pool": pool_name,
        "protocol": protocol,
        "config_revision": config_revision,
        "requested_model": requested_model,
        "first_attempted": _target(admitted[0].candidate_id if admitted else None),
        "final_target": _target(admitted[-1].candidate_id if admitted else None),
        "attempt_count": len(admitted),
        "retry_count": retry_count,
        "fallback_count": fallback_count,
        "outcome": outcome_name,
        # R3 · T-15 附加键（旧摘要行缺键 = 历史未记录，读面不补算）
        "candidate_order": candidate_order,
        "retry_wait_ms": sum(r.wait_ms for r in outcome.attempts),
        "total_elapsed_ms": total_elapsed_ms,
        "truncated": truncated,
        "attempts_total": len(attempts_all),
        "attempts": attempts_all[:SUMMARY_ATTEMPTS_CAP],
    }
