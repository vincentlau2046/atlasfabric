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
  - vision 软偏好（7.10.0）→ N13 延期：AF 无 VL 元数据源，不实现排序偏好；
    带图请求不排除候选（RequestRequirements.vision 保留形状，恒 False）。

排除原因（CandidateDecision.reason，与 IF 同名同义）：
  location_not_allowed / no_evidence / local_not_ready / cloud_model_missing /
  cooldown / cross_location_disabled
错误（Selection.error）：pool_disabled / no_ready_target / fallback_disabled /
  no_compatible_target（unknown_pool 在 dispatch/端点层产生）。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class RequestRequirements:
    protocol: str          # "openai" | "anthropic"
    vision: bool = False   # N13 延期：恒 False（无 VL 元数据源，不排序不排除）


@dataclass(frozen=True)
class RuntimeView:
    active_services: frozenset = frozenset()   # 就绪本地模型名（server 由 mgr 构建）
    cloud_models: frozenset = frozenset()      # "provider/model_id" 在场集
    cooling_fingerprints: frozenset = frozenset()  # T4 CooldownStore 注入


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
                          providers=None) -> dict:
    """候选拍卖视图：per-pool {candidate_id: {fingerprint, serviceable}}。

    协议可服务性（N1，配置面派生）：
      cloud  openai    = openai_base 在场
             anthropic = anthropic_base 或 openai_base 在场（经转换桥——
             不做 IF 曾犯的「声明=原生端点」限定，生产缺陷不复刻）
      local  双协议恒 True（anthropic 经块3 转换桥；anthropic_native 引擎直通）
    指纹：local = engine:<engine_id|missing>；cloud = cloud:<provider>（T4
    冷却按端点聚合）。engines/providers 缺省时从 root 读取（server 路径）。
    """
    if engines is None:
        engines = _read_engines(root)
    if providers is None:
        from . import cloud as cloud_mod
        providers = cloud_mod.read_cloud(root)["providers"]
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
                entries[cid] = {
                    "fingerprint": f"engine:{eid}",
                    "serviceable": {"openai": True, "anthropic": True}}
            else:
                rec = (providers or {}).get(cand.get("provider")) or {}
                openai_ok = bool(rec.get("openai_base"))
                anthropic_ok = bool(rec.get("anthropic_base")) or openai_ok
                entries[cid] = {
                    "fingerprint": f"cloud:{cand.get('provider')}",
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
        if sreason is not None:
            reason = sreason
        elif home_loc is not None and loc != home_loc:
            reason = "cross_location_disabled"
        else:
            compatible_count += 1
            fingerprint = (cand_view.get(cid) or {}).get("fingerprint")
            if fingerprint is not None and fingerprint in runtime.cooling_fingerprints:
                reason = "cooldown"
            elif (cand.get("kind") == "local"
                  and cand.get("model_name") not in runtime.active_services):
                reason = "local_not_ready"
            elif (cand.get("kind") == "cloud"
                  and f"{cand.get('provider')}/{cand.get('model_id')}"
                  not in runtime.cloud_models):
                reason = "cloud_model_missing"
            else:
                reason = "ok"

        # 「协议兼容但未就绪」才计入 no_ready_target 面；cross_location_disabled
        # 的候选协议兼容，只是位置被策略关掉——计入未就绪类（IF 同判）
        if reason in ("local_not_ready", "cloud_model_missing", "cooldown",
                      "cross_location_disabled"):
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
                       cooling_fingerprints: frozenset = frozenset()) -> RuntimeView:
    """server 侧 RuntimeView 构建（T5 数据面接线复用）。

    engine_states: {engine_id: {"ownership": owned|foreign|stopped,
                                "sleeping": bool, "switching": bool,
                                "removing": bool}}（mgr 快照）；缺省读 engines
    配置并以全停机处理（dry-run 于未启动引擎 → local_not_ready）。
    local 就绪 = classify owned 且非 switching/sleeping/removing（方案 R3）。
    """
    from . import config
    engines = config.read_engines(root)["engines"]
    active: set[str] = set()
    for eid, spec in engines.items():
        if not isinstance(spec, dict):
            continue
        st = (engine_states or {}).get(eid) or {}
        if st.get("ownership") != "owned":
            continue
        if st.get("sleeping") or st.get("switching") or st.get("removing"):
            continue
        for m in spec.get("models") or []:
            if isinstance(m, str):
                active.add(m)
    cloud_models: set[str] = set()
    try:
        from . import cloud as cloud_mod
        for pname, rec in cloud_mod.read_cloud(root)["providers"].items():
            if not isinstance(rec, dict) or not rec.get("enabled"):
                continue
            for m in rec.get("enabled_models") or []:
                cloud_models.add(f"{pname}/{m}")
    except Exception:  # noqa: BLE001 — 云域损坏 = 全部云候选 cloud_model_missing
        cloud_models = set()
    return RuntimeView(active_services=frozenset(active),
                       cloud_models=frozenset(cloud_models),
                       cooling_fingerprints=cooling_fingerprints)
