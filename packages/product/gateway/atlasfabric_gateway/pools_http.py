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
from .config import now_iso
from . import cloud as cloud_mod
from . import config
from . import egress_policy
from . import engines as engine_mod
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




# 0.1.41 T2（工作单 39cc）：Responses 转换族迁 responses.py（parity-only）；
# 池域按名导入消费（本件不再持有协议转换实现）。
from .responses import (_openai_responses_path, ResponsesSseChain,
                        ChatSseToResponses, _new_responses_id,
                        _responses_status_of, chat_usage_to_responses,
                        _responses_error_envelope)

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


# ── Hint 首期投影（0.1.69，方案 docs/sdd/architecture-hints/plan.md §2/§3）──
# 只解释不拦截：dry-run 同一次已求值结果的可选投影。生产者仅产生登记动作
# （HINT_ACTION_WHITELIST），字段超限或体积超预算整条省略（原决策照常）；
# 零副作用语义不变（A06）——不消费试探、不发上游、不写配置。
HINT_RULE_LOCAL_NOT_READY = "routing.local_not_ready"
HINT_ACTION_WHITELIST = ("open_local_inference",)   # 生产者动作枚举（A03 双向一致源）
HINT_BYTE_BUDGET = 4096        # 单条 hint 紧凑 JSON 的 UTF-8 体积上限（plan §2）
_HINT_SUBJECT_MAX = 128        # subject.id / subject.pool 字符上限（plan §2 schema）
_HINT_PREVIEWED_AT_MAX = 40    # evidence.previewed_at 字符上限（plan §2 schema）


def _hint_json_bytes(obj) -> int:
    """单条 Hint 紧凑 JSON 的 UTF-8 体积（预算判定的同源测量：分隔符无空白、
    ensure_ascii=False 直接按 UTF-8 编码计字节数）。"""
    return len(json.dumps(obj, ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8"))


def _project_local_not_ready_hints(decisions, pool_name, previewed_at,
                                   config_revision) -> None:
    """0.1.69 Hint 首期：dry-run decisions[] 原地附加可选 hint（方案 §3
    生产者规则 1-5）。

    仅 ``reason=local_not_ready`` 且 ``included=false`` 的行投影——subject.id
    等于本行 candidate_id、subject.pool 等于响应池；evidence 的
    reason_code/included 取自本行，previewed_at/pool_revision 分别映射顶层
    时点与池配置代（后者缺源即整字段省略，rule 3）。首条规则 severity 恒
    warning；等级只用于展示，纳入与否仍由选择器判定（rule 5）。

    降级语义（方案 §2）：身份/时点超 schema 上限、revision 非非负 int、或
    紧凑 UTF-8 体积超 HINT_BYTE_BUDGET → 该行整条省略 hint，原决策字段与
    响应照常返回（省略的是可选扩展，不是决策）。"""
    for d in decisions if isinstance(decisions, list) else []:
        if not isinstance(d, dict):
            continue
        if d.get("reason") != "local_not_ready" or d.get("included") is not False:
            continue
        cid = d.get("candidate_id")
        if not isinstance(cid, str) or not cid or len(cid) > _HINT_SUBJECT_MAX:
            continue
        if (not isinstance(pool_name, str) or not pool_name
                or len(pool_name) > _HINT_SUBJECT_MAX):
            continue
        if (not isinstance(previewed_at, str) or not previewed_at
                or len(previewed_at) > _HINT_PREVIEWED_AT_MAX):
            continue
        evidence = {"kind": "routing_preview", "source": "pool_selector",
                    "reason_code": "local_not_ready", "included": False,
                    "previewed_at": previewed_at}
        if (isinstance(config_revision, int)
                and not isinstance(config_revision, bool)
                and config_revision >= 0):
            evidence["pool_revision"] = config_revision
        hint = {"rule_id": HINT_RULE_LOCAL_NOT_READY, "severity": "warning",
                "subject": {"kind": "pool_candidate", "id": cid,
                            "pool": pool_name},
                "evidence": evidence,
                "impact": "候选未进入本次预览",
                "next_step": {"action": "open_local_inference",
                              "label": "查看本地推理"}}
        try:
            over_budget = _hint_json_bytes(hint) > HINT_BYTE_BUDGET
        except UnicodeEncodeError:
            # 孤立代理等不可 UTF-8 编码的身份（写面合法、投影无效）——按行
            # 降级整条省略，绝不使 dry-run 500（生产者规则 1：字段无效保留
            # 已有响应；终审 Important #1 修复）。
            continue
        if over_budget:
            continue
        d["hint"] = hint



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
            health = self.deps.mgr.cached_health(eid, es)
            managed_eligible = True
            # Mac 8197805886④：候选/预览快照与准入同源（不等下一采集拍）
            # ——pending_verify/跨代/跨根失配时直路由拒而池快照亦按
            # not-ready 展示（S7b-1 同口径；非受管面 admission 恒 True）
            if kind == "owned" and not self.deps.mgr.admission_ready(eid):
                health = None
            # 0.1.73 P3（K07/K08 统一受管资格）：池快照/dry-run/实发与直路由
            # 共用同一 managed_eligibility 判据（required_task=None 保留
            # select_pool 的显式 task_mismatch 排除理由，不被 local_not_ready 掩盖）
            if engine_mod.is_managed_spec(es):
                elig = self.deps.mgr.managed_eligibility(
                    eid, es, required_task=None)
                managed_eligible = bool(elig["eligible"])
                if not managed_eligible:
                    health = None
            states[eid] = {
                "ownership": kind,
                "sleeping": self.deps.mgr.store.get_sleeping() == eid,
                "switching": self.deps.mgr.switch_target == eid,
                "removing": eid in removing,
                "managed_eligible": managed_eligible,
                # 块9 O3 S7：健康快照读（独立节拍采集缓存；S7b-2：绑当前
                # 实例代与 spec 身份核验）——本函数是快照组装点，绝不在此
                # 探活。None=无新鲜观测 → 池就绪门按 not-ready（S7b-1）
                "health": health,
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
        # Mac 同头票 8195660402①：直路由就绪门同源准入——受管对象须已
        # commit+完整发布+同代（reserved/候选形/待回收不开门，与池路由/
        # 采集拍统一口径）；探活到 healthy 也不采信
        if not self.deps.mgr.admission_ready(eid):
            return False
        # 0.1.73 P3（K07/K08/K09）：受管引擎须通过统一受管资格（含任务匹配
        # 与同代同实例模型级证据 matched）才视作直路由就绪。
        if engine_mod.is_managed_spec(es):
            elig = self.deps.mgr.managed_eligibility(
                eid, es, required_task="llm")
            if not elig["eligible"]:
                return False
        elif (es.get("task") or "llm") != "llm":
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
            # Phase 6 N3（AC-29c）：池实发本机回环自调用显式禁代理、不跟随重定向
            class _NoRedir(_ur.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    return None
            opener = _ur.build_opener(_ur.ProxyHandler({}), _NoRedir())
            with opener.open(req, timeout=90) as r:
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
        pools_now = config.read_pools(self.deps.root)
        pools_map = pools_now["pools"]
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
        # R3 · T-15（0.1.56，FR-15 预览面）：预览时间 + 当时代次——零副作用
        # 语义不变（不消费试探、不发上游）；标注本次快照的观察时点与池配置
        # revision（console 标「预览于 <ts> · 代次 <n>」）。
        out["previewed_at"] = now_iso()
        out["config_revision"] = pools_now.get("revision")
        # 0.1.69 Hint 首期（方案 §4 步1）：同一次已求值结果的可选投影——
        # 时点/代次入响应后按行附加；仅解释不改变选择，零副作用语义不变。
        _project_local_not_ready_hints(out.get("decisions") or [], pool_name,
                                       out["previewed_at"],
                                       out["config_revision"])
        self._json(200, out)

    def _handle_pools_status(self) -> None:
        """块4 T3：全池双协议决策表（同一选择函数；T5 接入 self.deps.mgr 运行态）。"""
        pools_map = config.read_pools(self.deps.root)["pools"]
        import time as _time
        mono_now = _time.monotonic()
        wall_now = _time.time()
        with self.deps._ADMIN_WRITE_LOCK:
            engines_cfg = config.read_engines(self.deps.root)["engines"]
            cproviders = cloud_mod.read_cloud(self.deps.root)["providers"]
            upstreams = config.read_effective_upstreams(self.deps.root)["upstreams"]
            cooling = self.deps._POOL_COOLDOWNS.cooling_fingerprints()
            # R1 · T-10：证据快照与冷却集合同一观察时点（同锁同代一次性派生）
            evidence = self.deps._POOL_COOLDOWNS.evidence_snapshot(now=mono_now)
            # 账号域证据（FR-10：OAuth 限流按账号记录）——provider→{total, cooled}
            from . import oauth as oauth_mod
            cooled_ids = self.deps._oauth_ledger.cooled_ids()
            accounts_by_provider: dict[str, dict] = {}
            for acct in oauth_mod.list_account_statuses(self.deps.root):
                prov = acct.get("provider")
                if not prov:
                    continue
                agg = accounts_by_provider.setdefault(prov, {"total": 0, "cooled": 0})
                agg["total"] += 1
                if acct.get("account_id") in cooled_ids:
                    agg["cooled"] += 1
        # Q37R follow-up（锁纪律同款 Q37R-1）：运行态组装（classify→
        # port_owner lsof/fuser timeout=5s/引擎）移出管理写锁——锁内零进程
        # spawn，只做配置快照；engines 快照同传入（S5b #2 同代语义保留）
        engine_states = self._engine_runtime_states(engines_cfg)
        runtime = pools_mod.build_runtime_view(
            self.deps.root, engine_states=engine_states, engines=engines_cfg,
            providers=cproviders, upstreams=upstreams,
            cooling_fingerprints=cooling)
        cand_view = pools_mod.build_candidates_view(self.deps.root, pools_map)
        from . import pool_health
        out = {}
        for pname, pool_body in pools_map.items():
            entry = {}
            for proto in ("openai", "anthropic"):
                sel = pools_mod.select_pool(
                    {**pool_body, "name": pname}, cand_view.get(pname, {}),
                    pools_mod.RequestRequirements(proto), runtime)
                entry[proto] = sel.as_dict()
            # R1 · T-10 可选 health 投影（附加字段——旧客户端只读协议键不受
            # 影响；准入仍由 select_pool 决定，本投影零写权限）
            cand_health = {}
            for cand in (pool_body.get("candidates") or []):
                if not isinstance(cand, dict) or not cand.get("id"):
                    continue
                # 指纹在候选视图（build_candidates_view 依上游配置派生），
                # 池体原始候选不带——投影按视图指纹对齐冷却证据
                cview = (cand_view.get(pname, {}) or {}).get(str(cand["id"])) or {}
                cand_h = {**cand,
                          "fingerprint": cview.get("fingerprint"),
                          "target_fingerprint": cview.get("target_fingerprint")}
                # 账号域证据按候选 provider 聚合（仅 kind=cloud 且该 provider
                # 有在册账号时附注；账号冷却不改变候选状态——准入语义不动）
                acct_note = accounts_by_provider.get(cand.get("provider")) \
                    if cand.get("kind") == "cloud" else None
                cand_health[str(cand["id"])] = pool_health.derive_candidate_health(
                    cand_h, evidence, now=mono_now, wall=wall_now,
                    accounts=acct_note)
            summary = {}
            for proto in ("openai", "anthropic"):
                decisions = entry[proto].get("decisions") or []
                available = sum(1 for d in decisions if d.get("included"))
                exclusions: dict[str, int] = {}
                for d in decisions:
                    if not d.get("included"):
                        exclusions[d.get("reason") or "?"] = (
                            exclusions.get(d.get("reason") or "?", 0) + 1)
                # R2：全部被排除时的「可知的最早机会」= 冷却候选的最小剩余
                # （无冷却候选 → null——不虚构恢复时间）
                cooling_left = [c["remaining_ms"] for c in cand_health.values()
                                if c.get("state") == "cooling"
                                and c.get("remaining_ms")]
                summary[proto] = {"available": available, "total": len(decisions),
                                  "exclusions": exclusions,
                                  "earliest_recovery_ms": (min(cooling_left)
                                                           if cooling_left else None)}
            entry["health"] = {"observed_at": wall_now,
                               "candidates": cand_health, "summary": summary}
            out[pname] = entry
        self._json(200, {"pools": out, "observed_at": wall_now})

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
                           local_engine_id: str | None = None,
                           req_net_cfg=None,
                           failed_proxy_ids: set | None = None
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
        row_direction = None  # Q38-7：记账 direction（云/桥候选分类处覆写；profile/local 行 None）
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
            # Q38-7（0.1.41 T3）：记账 direction 枚举——responses 面
            # native/桥可辨（Q38-3 残留收口）；非 responses 面行由 outcome
            # writer 按面写值（chat/anthropic），未达传输的 responses 行 NULL。
            row_direction = (("responses_native" if native else "responses_bridge")
                             if resp_mode else None)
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
            # 0.1.73 P3 纵深防线：选择与传输窗内若受管资格失效（如模型证据
            # 换代/任务不匹配），在实发前立即按未准入拦截，绝不误发。
            if engine_mod.is_managed_spec(es):
                elig = self.deps.mgr.managed_eligibility(
                    eng_id, es, required_task="llm")
                if not elig["eligible"]:
                    return pools_mod.AttemptResult(
                        status=None,
                        error=("task_mismatch"
                               if elig["reason"] == "task_mismatch"
                               else "local_not_ready"),
                        admitted=False)
            elif (es.get("task") or "llm") != "llm":
                return pools_mod.AttemptResult(
                    status=None, error="task_mismatch", admitted=False)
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
            elif path == CHAT_COMPLETIONS and es.get("anthropic_native") \
                    and not es.get("openai_native"):
                # 反向桥（0.1.19 S1）：OpenAI Chat 入站 × 仅 anthropic_native
                # 引擎候选（0.1.71 G4：openai_native=True 时双协议各自直通）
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
        _eg_dec = None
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
        elif c.get("kind") in ("cloud", "profile"):
            # Phase 6 N3（AC-29a–e）：按请求固定配置代与候选供应商覆盖求值；
            # 同请求共享出口已故障时跳过同出口后续候选（零直连、不污染模型冷却）。
            ok_eg, err_eg, _eg_dec = egress_policy.n3_guard_decision(
                self.deps.root, self.deps.egress_env,
                target_url=base_url,
                provider_id=(c.get("provider") or c.get("profile")),
                purpose="inference",
                cli_proxy_mode=self.deps.cli_proxy_mode,
                cfg=req_net_cfg)
            if not ok_eg:
                return pools_mod.AttemptResult(
                    status=None,
                    error=err_eg or "policy_not_supported",
                    admitted=False,
                    egress_route="blocked",
                    egress_stage="policy",
                    egress_revision=_eg_dec.revision,
                    egress_reason=err_eg or "policy_not_supported")
            if (_eg_dec.route == "proxy" and _eg_dec.proxy_id
                    and failed_proxy_ids is not None
                    and _eg_dec.proxy_id in failed_proxy_ids):
                return pools_mod.AttemptResult(
                    status=None,
                    error="shared_proxy_failed",
                    admitted=False,
                    egress_route="proxy",
                    egress_stage="proxy_skipped",
                    egress_revision=_eg_dec.revision,
                    egress_reason="shared_proxy_failed",
                    egress_proxy_id=_eg_dec.proxy_id)
        _eg_route = _eg_dec.route if _eg_dec is not None else "direct"
        _eg_rev = _eg_dec.revision if _eg_dec is not None else 0
        _eg_pxy = _eg_dec.proxy_id if _eg_dec is not None else None
        try:
            resp = None  # S9b-加3：转发前初始化——异常退出可关已获取响应
            try:
                if _eg_dec is not None and _eg_dec.route == "proxy":
                    resp = proxy.forward_with_egress(
                        base_url, upstream_path, upstream_body, headers,
                        decision=_eg_dec,
                        registry=self.deps.egress_registry,
                        timeout=remaining,
                        post_commit_idle=proxy.effective_post_commit_idle(remaining),
                    )
                else:
                    resp = proxy.forward(
                        base_url, upstream_path, upstream_body, headers,
                        timeout=remaining,
                        post_commit_idle=proxy.effective_post_commit_idle(remaining),
                        client=self.server.http_client)
            except proxy.UpstreamUnreachable as up:
                if up.proxy_error:
                    # Phase 6 N3（AC-29a）：仅 proxy 级故障记入同请求共享出口故障集；
                    # target 级拒绝（proxy_denied / target_tls）不影响同代理其他目标。
                    if (up.proxy_scope == "proxy" and up.proxy_id
                            and failed_proxy_ids is not None):
                        failed_proxy_ids.add(up.proxy_id)
                    return pools_mod.AttemptResult(
                        status=None,
                        error=up.error_kind or "proxy_error",
                        admitted=False,
                        egress_route=_eg_route,
                        egress_stage=up.egress_stage or up.error_kind or "proxy_handshake",
                        egress_revision=_eg_rev,
                        egress_reason=up.error_kind or "proxy_error",
                        egress_proxy_id=up.proxy_id or _eg_pxy,
                    )
                # S3：phase 透传（R-O1-3）——connect 类供熔断 streak 计数
                return pools_mod.AttemptResult(
                    status=None, error="unreachable", phase=up.phase,
                    egress_route=_eg_route, egress_stage="upstream",
                    egress_revision=_eg_rev, egress_proxy_id=_eg_pxy)
            if resp.egress_stage == "ambiguous":
                # Phase 6 N3（AC-29b/e）：明文正向代理 502/503/504 来源/写入不明，
                # 排空关闭、保留 ambiguous 证据，绝不重放、不污染模型冷却。
                for _chunk in resp.iter_chunks():
                    pass
                return pools_mod.AttemptResult(
                    status=resp.status, error="ambiguous", admitted=True,
                    direction=row_direction,
                    egress_route=_eg_route, egress_stage="ambiguous",
                    egress_revision=_eg_rev, egress_reason="ambiguous",
                    egress_proxy_id=_eg_pxy)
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
                if native:
                    # Q38-7（0.1.41 T3，方案 (a) 实现化）：native 非 200 =
                    # 该候选**终态原形透传**——不切发、不桥回（D-Q38-2 落地；
                    # 上游状态码与合规 JSON 错误体逐字达客户端；非 JSON/超长
                    # 体走脱敏信封兜底，上游体内容不回显）。429 账号冷却写口
                    # 保留如上（选号面状态，与响应整形正交）；探测面不回写
                    # 成功（probe_ok=False——上游确有报错）。
                    err_raw = bytes(err_body)
                    err_overflow = len(err_body) >= 65536
                    try:
                        err_obj = json.loads(
                            err_raw.decode("utf-8", "replace"))
                    except ValueError:
                        err_obj = None
                    compliant = (not err_overflow and isinstance(err_obj, (dict, list)))
                    self._pool_client_write = True
                    self.send_response(resp.status)
                    if compliant:
                        self.send_header(
                            "Content-Type", resp.content_type or "application/json")
                        ra_raw = resp.header("Retry-After")
                        if ra_raw:
                            # 上游 Retry-After 原值随终态透传（直路 M5 终态头先例）
                            self.send_header("Retry-After", ra_raw)
                        body_out = err_raw
                    else:
                        self.send_header("Content-Type", "application/json")
                        body_out = json.dumps(_responses_error_envelope(
                            f"upstream returned HTTP {resp.status}",
                            etype=_POOL_UPSTREAM_STATUS_TYPES.get(
                                resp.status, "api_error"),
                            code="upstream_error_body_dropped")).encode()
                    self.send_header("Content-Length", str(len(body_out)))
                    self.end_headers()
                    try:
                        self.wfile.write(body_out)
                        self.wfile.flush()
                    except OSError:
                        pass   # 客户端断连：终态已尽力，账面照记
                    return pools_mod.AttemptResult(
                        ok=False, committed=True, status=resp.status,
                        error="native_upstream_passthrough",
                        usage=(lambda d: ({"tokens_in": d["tokens_in"],
                                           "tokens_in_cached": d["cache_read"],
                                           "tokens_out": d["tokens_out"],
                                           "sent": 0,
                                           "cache_read": d["cache_read"],
                                           "cache_creation": d["cache_creation"]}
                                          if d else None))(
                            obs.parse_usage_detail(err_raw,
                                                   resp.content_type or "")),
                        direction=row_direction)
                # C1 · T-18（FR-18，0.1.57）：已发送的失败尝试保留上游报告的
                # 用量——失败体在 64KB 采样内照析 usage（缓存分列，评审 C1-1）；
                # 无 usage 形 → AttemptResult 无 usage（计量面 unknown，不冒认）。
                fail_usage = obs.parse_usage_detail(
                    bytes(err_body), resp.content_type or "")
                fail_usage_dict = None
                if fail_usage is not None:
                    fail_usage_dict = {
                        "tokens_in": fail_usage["tokens_in"],
                        "tokens_in_cached": fail_usage["cache_read"],
                        "tokens_out": fail_usage["tokens_out"],
                        "sent": 0,
                        "cache_read": fail_usage["cache_read"],
                        "cache_creation": fail_usage["cache_creation"]}
                return pools_mod.AttemptResult(status=resp.status,
                                               retry_after=retry_after,
                                               incompatible=incompatible,
                                               usage=fail_usage_dict,
                                               direction=row_direction,
                                               egress_route=_eg_route,
                                               egress_stage="upstream",
                                               egress_revision=_eg_rev,
                                               egress_proxy_id=_eg_pxy)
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
            # C1 · T-18（FR-18，评审 C1-1）：计量面缓存分列——Anthropic 写价
            # （cache_creation）与读价（cache_read）不压扁；usage 缺席=未知
            #（计量行 tokens None 不冒认零，AC-18 known-zero/unknown 分立）。
            if is_sse:
                if isinstance(scanner, obs.SseUsageScanner):
                    usage_detail = scanner.result_detail
                else:   # responses 原生 SSE：OpenAI 形无 creation
                    usage_detail = {"tokens_in": tokens_in,
                                    "cache_read": tokens_cached,
                                    "cache_creation": 0,
                                    "tokens_out": tokens_out}
            elif native:
                usage_detail = {"tokens_in": tokens_in,
                                "cache_read": tokens_cached,
                                "cache_creation": 0,
                                "tokens_out": tokens_out}
            else:
                usage_detail = (obs.parse_usage_detail(
                    bytes(acc), resp.content_type or "")
                    or {"tokens_in": tokens_in, "cache_read": tokens_cached,
                        "cache_creation": 0, "tokens_out": tokens_out})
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
            final_eg_stage = ("stream_broken" if (committed and error is not None)
                              else "upstream")
            return pools_mod.AttemptResult(
                ok=ok, committed=committed, status=rec_status, error=error,
                direction=row_direction,
                ttft_ms=scanner.ttft_ms,
                usage={"tokens_in": tokens_in, "tokens_in_cached": tokens_cached,
                       "tokens_out": tokens_out, "sent": sent,
                       "cache_read": usage_detail["cache_read"],
                       "cache_creation": usage_detail["cache_creation"]},
                egress_route=_eg_route, egress_stage=final_eg_stage,
                egress_revision=_eg_rev, egress_proxy_id=_eg_pxy)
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
                # R3 · T-15（0.1.56）：选择失败轨迹同形——候选顺序=选择代
                # 全 skipped 快照（当时事实，不冒认尝试）；等待/总耗时如实。
                "candidate_order": [
                    {"candidate_id": d.candidate_id,
                     "disposition": "skipped", "reason": d.reason}
                    for d in sel.decisions],
                "retry_wait_ms": 0,
                "total_elapsed_ms": self.deps._ms(t0),
                "truncated": False, "attempts_total": 0,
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
        # Phase 6 N3：单次池请求固定同一网络配置代，并在请求内跟踪共享代理故障集
        from . import network_config as _net_cfg_mod
        req_net_cfg = _net_cfg_mod.load_network_config(self.deps.root)
        failed_proxy_ids: set[str] = set()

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
                    local_engine_id=_pf_local_engine(cand),
                    req_net_cfg=req_net_cfg,
                    failed_proxy_ids=failed_proxy_ids)
            except Exception:
                # 终审 I7 保守语义的腐坏防线：落笔后异常 → committed 形态
                # 收场（绝不写第二响应）；未落笔异常照常交动作表
                if getattr(self, "_pool_client_write", False):
                    return pools_mod.AttemptResult(
                        ok=False, committed=True, status=200,
                        error="pool_transport_error")
                raise

        t_run0 = time.monotonic()
        out = pools_mod.run_attempts(
            {**pool_body, "name": model}, candidates, transport,
            cooldowns=self.deps._POOL_COOLDOWNS, monotonic=time.monotonic,
            deadline_start=t0)
        total_elapsed_ms = round((time.monotonic() - t_run0) * 1000.0, 1)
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
            candidates=candidates,
            decisions=sel.decisions,          # R3 · T-15：选择代候选全序
            total_elapsed_ms=total_elapsed_ms)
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
        # Q38-7（0.1.41 T3）：记账 direction——responses 面行 native/bridge
        # 可辨（传输真实尝试行携带，未达传输 responses 行 NULL 不造假值）；
        # chat/anthropic 面行恒写面值（枚举：chat/anthropic/responses_native/
        # responses_bridge）。
        row_direction = out.direction or (
            None if resp_mode else
            ("anthropic" if path == ANTHROPIC_MESSAGES else "chat"))
        if out.ok:
            self._record(acct_route, _acct_model(phys), upstream,
                         out.status or 200, self.deps._ms(t0),
                         len(body), int(usage.get("sent", 0)), None,
                         ttft_ms=out.ttft_ms,
                         tokens_in=int(usage.get("tokens_in", 0)),
                         tokens_in_cached=int(usage.get("tokens_in_cached", 0)),
                         tokens_out=int(usage.get("tokens_out", 0)),
                         pool_summary=summary,
                         provider=out.cloud_provider,
                         direction=row_direction)
            return
        if out.committed:
            # §6.4：已提交（含流中断）——客户端已收字节，不再写错误信封
            self._record(acct_route, _acct_model(phys), upstream,
                         out.status if out.status is not None else 200,
                         self.deps._ms(t0), len(body), int(usage.get("sent", 0)),
                         out.error or "committed_error", pool_summary=summary,
                         provider=out.cloud_provider,
                         direction=row_direction)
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
                     provider=out.cloud_provider,
                     direction=row_direction)
        detail_msg = f"upstream returned HTTP {status}"
        if path == ANTHROPIC_MESSAGES:
            self._json(status, {"type": "error", "error": {
                "type": _POOL_UPSTREAM_STATUS_TYPES.get(status, "api_error"),
                "message": detail_msg}})
        else:
            self._err_json(status, {"error": detail_msg,
                                    "status": out.error_code
                                    or "upstream_error"})

