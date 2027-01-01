"""云端 provider/OAuth 处理域（P0-3 G3 拆分——cloud_handlers）。

内容=server.py A 块（_cloud_body.._handle_cloud_provider_alias）+模块级 cloud
helper/常量+_CloudHttpError+_resolve_direct_target+_cloud_probe_model——**纯机械
搬移**（T3_TRANSFORM 证据：docs/sdd/2026-12-15-p03-server-split/t3_extract.py）；
行为逐字同由 p03-split-parity.sh 钉。改写面仅注入前缀（injection-ledger.json）：
闭包局部态 → self.deps.X / self.cloud_rt.X。import 方向不变量：本模块**禁止**
import server（pools_http→本模块单向允许）；跨域调用经 self. 或既有 cloud_mod。
写者：线 A（Mac）——门禁清单 T6 收编。
"""
from . import cloud
from . import config
from . import egress_policy
from . import engines as engine_mod
from . import oauth
from . import quota
import fnmatch
import json
import os
import re
import time
import urllib

from . import __version__
from . import cloud as cloud_mod
from . import oauth as oauth_mod
from . import quota as quota_mod

# 协议路径常量（单一定义源回流：server.py 经 from .cloud_handlers import 消费）
ANTHROPIC_MESSAGES = "/v1/messages"


def _cloud_probe_model(rec: dict, payload: dict) -> str | None:
    """0.1.29 F08（#128 评审）：探针模型单写口——显式参数 > 厂家 enabled_models
    首个（别名/model_specs 短名解析到实际 model_id）> None（listing-only）。
    终点绝不落公共模型名（硬编码三处收敛于此：provider-test/provider-update/
    cloud.probe 签名）。"""
    m = payload.get("probe_model")
    if not m:
        enabled = rec.get("enabled_models") or []
        m = enabled[0] if enabled else None
    if not m:
        return None
    specs = rec.get("model_specs") or {}
    target = (rec.get("aliases") or {}).get(m, m)
    spec = specs.get(target) or {}
    return spec.get("model_id") or target

CLOUD_USER_AGENT = f"atlasfabric-gateway/{__version__}"

CLOUD_DIRECT_RETRIES = 3

CLOUD_BACKOFF_BASE_S = 0.5

CLOUD_BACKOFF_MAX_S = 2.0

CLOUD_RETRY_WINDOW_S = 610.0

def _anthropic_messages_path(base_url: str) -> str:
    """A-B11（块6 T9，IF forwarder.py:375-379 同构）：云 anthropic base 双约定
    兼容（Anthropic SDK 行业惯例）——base 尾带 /v1（预设惯例）→ 拼 /messages；
    裸 base（用户照抄厂商文档）→ 拼 /v1/messages。无条件拼 /messages 对裸
    base 拼出错误 URL（直路与池路径同病）。"""
    stripped = (base_url or "").rstrip("/")
    return "/messages" if stripped.endswith("/v1") else "/v1/messages"

def _openai_chat_path(base_url: str) -> str:
    """审计 D2（2026-12-15）：云 openai base 双约定的 chat 补全面路径——
    与 _anthropic_messages_path 同构（尾 /v1 → +/chat/completions；
    裸 base → +/v1/chat/completions）。此前直路云分支无条件裸拼
    /chat/completions：裸 base 上游 404（M1 实证），改无条件 CHAT_COMPLETIONS
    又对尾 /v1 base 双写前缀（test_cloud_routing_and_upstream_precedence 钉）。
    池云候选分支同病为 A2 发现，归 G1 契约协调，不在本修复范围。"""
    stripped = (base_url or "").rstrip("/")
    return "/chat/completions" if stripped.endswith("/v1") else "/v1/chat/completions"

def _split_source_address(model):
    """`<source>/<model>` 显式寻址解析（D4 S5；S5b #3 扩展）：按首段 '/'
    分割返回 (source, name)——name 段可含 '/'（碰撞字面 ID 的 source 限定形
    如 local/<lit>、声明名含 '/' 的远程模型限定寻址因此可路由）；空段 →
    None。寻址只影响转发目标选择，不写任何配置域。解析序（S5b #3 共享
    契约）：调用方先整串精确字面，未命中才走本寻址。"""
    if not isinstance(model, str) or "/" not in model:
        return None
    src, _, name = model.partition("/")
    if not src or not name:
        return None
    return src, name

def _cloud_provider_model(crec, name):
    """<provider>/<model> 显式寻址的 provider 内解析（resolve_cloud_model 的
    单 provider 投影）：别名→规范形同则、spec 短名归一 model_id、可达地板
    （floor_models）命中；未命中 → None。"""
    floor = cloud_mod.floor_models(crec)
    target = (crec.get("aliases") or {}).get(name)
    if target:
        spec = (crec.get("model_specs") or {}).get(target)
        if spec and spec.get("model_id"):
            target = spec["model_id"]
        return target if target in floor else None
    spec = (crec.get("model_specs") or {}).get(name)
    if spec and spec.get("model_id"):
        return spec["model_id"]
    return name if name in floor else None

class _CloudHttpError(Exception):
    """云端管理面处理器内短路错误（http 状态 + 响应载荷）。"""

    def __init__(self, http: int, payload: dict):
        self.http = http
        self.payload = payload
        super().__init__(payload.get("error", ""))



class CloudHandlersMixin:
    """A 块云端/OAuth Handler 方法（逐字搬移+注入前缀改写）。"""

    _SPEC_ATTRS = (("supports_vision", bool), ("supports_tools", bool),
                   ("context_window", int), ("max_output_tokens", int),
                   ("price_input", float), ("price_output", float),
                   ("price_cache_hit", float))

    def _resolve_direct_target(self, model, engines_cfg, upstreams,
                               cproviders):
        """D4 对等模型源直路由解析（块7 O1 S5，#92 §2.2.2 + D4 裁决行；
        S5b #3 共享解析器——与 /v1/models 发布面同一内外 ID 契约）。

        返回 ("engine", eid, spec, target_model) |
        ("upstream", uid, spec, target_model) |
        ("cloud", provider, target_model, crec) | None（无命中 → 既有
        404 no_route）。寻址解析只影响转发目标选择，不写任何配置域；
        target_model = 上游声明形（寻址形态由调用方改写转发模型名）。

        解析序（S5b #3：发现/路由同一序，字面 ID 与 <source>/<model>
        寻址串碰撞时不再各说各话）：
        1) 整串精确字面（既有裸名确定性解析）：本地就绪引擎（tier1）>
           显式 default_route 启用远程源（tier2）> 字典序首启用 profile
           源（tier3；profile 域先于 cloud 域为既有契约，cloud 裸名沿用
           resolve_cloud_model 别名→规范形→可达地板解析）。仅停机/未就绪
           引擎声明且无远程命中 → 回落该引擎（既有引擎态错误语义如实
           呈现）。
        2) 字面未命中 → <source>/<name> 显式寻址（首段 '/' 分割，name 段
           可含 '/'——碰撞字面的 source 限定形因此可路由）：local/<m>
           精确本地引擎；<profile>/<m> 精确有效上游；<provider>/<m> 精确
           云端源。"local" 为本地源保留名。
        碰撞语义（S5b #3 裁决行）：字面 ID 与寻址串同形时字面胜出（存量
        无碰撞含斜杠 ID 行为不变——字面未命中才寻址，既有 D4 寻址回归钉
        不动）；发现面把碰撞字面只以 source 限定形发布（_merged_model_view
        同一序）。"""
        if not isinstance(model, str) or not model:
            return None
        # ---- 1) 整串精确字面（裸名确定性解析） ----
        stalled = None
        managed_hit = None
        for eid, es in engines_cfg.items():
            if isinstance(es, dict) and model in (es.get("models") or []):
                if engine_mod.is_managed_spec(es):
                    if managed_hit is None:
                        managed_hit = (eid, es)
                    if self._engine_ready(eid, es):
                        return ("engine", eid, es, model)  # tier1：受管本地就绪引擎
                else:
                    if stalled is None:
                        stalled = (eid, es)
                    if self._engine_ready(eid, es):
                        return ("engine", eid, es, model)  # tier1：本地就绪引擎
        if managed_hit is not None:
            # 0.1.73 P3（K07/K08 零出站保证）：受管本地引擎声明的裸名无论
            # 停机、未就绪、模型证据失配、换代过期还是任务不匹配，一律锁定
            # 回落该受管本地引擎，绝不静默漂移至同名远程 upstream 或 cloud。
            return ("engine", managed_hit[0], managed_hit[1], model)
        # tier2+tier3：启用远程源——default_route 优先，其后字典序
        route_pids = sorted(
            (uid for uid, spec in (upstreams or {}).items()
             if isinstance(spec, dict)
             and model in (spec.get("models") or [])),
            key=lambda uid: (not upstreams[uid].get("default_route", False),
                             uid))
        if route_pids:
            uid = route_pids[0]
            return ("upstream", uid, upstreams[uid], model)
        hit = cloud_mod.resolve_cloud_model(cproviders, model)
        if hit is not None:
            provider_name, target_model = hit
            return ("cloud", provider_name, target_model,
                    cproviders[provider_name])
        if stalled is not None:
            # 无远程源命中：回落声明引擎（既有引擎态 503 语义保留）
            return ("engine", stalled[0], stalled[1], model)
        # ---- 2) 字面未命中 → <source>/<name> 显式寻址 ----
        addr = _split_source_address(model)
        if addr is not None:
            src, name = addr
            if src == "local":
                hit = next(((eid, es) for eid, es in engines_cfg.items()
                            if isinstance(es, dict)
                            and name in (es.get("models") or [])), None)
                return ("engine", hit[0], hit[1], name) if hit else None
            up = (upstreams or {}).get(src)
            if isinstance(up, dict) and name in (up.get("models") or []):
                return ("upstream", src, up, name)
            crec = (cproviders or {}).get(src)
            if isinstance(crec, dict) and crec.get("enabled", True):
                t = _cloud_provider_model(crec, name)
                if t is not None:
                    return ("cloud", src, t, crec)
        return None

    def _cloud_body(self) -> dict:
        data = cloud_mod.read_cloud(self.deps.root)
        return {"providers": data["providers"], "retired_aliases": data["retired_aliases"],
                "revision": data["revision"]}

    def _cloud_mutate(self, fn) -> None:
        """读-改-写（进程内 CAS 重试；gateway.lock 保证跨进程单写者）。"""
        last: Exception | None = None
        for _ in range(3):
            body = self._cloud_body()
            fn(body)
            try:
                cloud_mod.write_cloud(self.deps.root, {"providers": body["providers"],
                                             "retired_aliases": body["retired_aliases"]},
                                      body["revision"])
                return
            except config.RevisionConflict as exc:
                last = exc
        raise RuntimeError(f"cloud config CAS retry exhausted: {last}")

    def _cloud_view(self) -> dict:
        body = self._cloud_body()
        return cloud_mod.serialize_providers(
            body["providers"], cloud_mod.secrets_all(self.deps.root),
            self.cloud_rt._cloud_candidates, self.cloud_rt._cloud_last_discovery[0])

    def _cloud_key(self, rec: dict) -> str:
        env_name = rec.get("key_env_var") or ""
        if not env_name:
            return ""
        return cloud_mod.secrets_get(self.deps.root, env_name) or os.environ.get(env_name) or ""

    def _cloud_oauth_pick(self, provider_name: str) -> dict | None:
        """S3 选号（注入层内部，R-O4-1）：该 provider 未冷却未过期账号
        按余量降序取一（quota_hints 由 S4 余量视图供给——Codex 窗口
        remaining）；无候选 → None。oauth/quota 域故障（账号文件损坏等）
        fail-open 回静态 key——选号面不阻断云转发。"""
        try:
            hints = self.deps._quota_store.hints(provider_name)
        except Exception:  # noqa: BLE001 — hints 故障按无数据
            hints = None
        try:
            return quota_mod.select_account(self.deps.root, provider_name,
                                            ledger=self.deps._oauth_ledger,
                                            quota_hints=hints)
        except Exception as exc:  # noqa: BLE001 — oauth 域故障不拦云转发
            # S6b-3：fail-open 行为不变（回退静态 key），异常账发射使
            # 降级可观测——detail 只含异常类型名（不透传异常文本）
            self._emit("cloud", "warning", None, None,
                       "oauth_selector_fallback",
                       "OAuth 选号器故障，已回退静态 key（检查账号文件）",
                       f"selector_error={type(exc).__name__}")
            return None

    def _cloud_credential(self, provider_name: str,
                          rec: dict) -> tuple[str, str | None]:
        """S3 注入点（cloud 转发凭据唯一入口，直路/池路径同面调用）：
        OAuth 账号池有可用账号时其 access_token **替换**静态 api_key 注入
        （D2 双凭据）；无号 → 静态 key 既有语义不变（不制造新错误码）。
        返回 (credential, oauth_account_id|None)。"""
        picked = self._cloud_oauth_pick(provider_name)
        if picked is not None:
            return picked["access_token"], picked["account_id"]
        return self._cloud_key(rec), None

    @staticmethod
    def _set_auth_header(headers: dict, bridge, path: str,
                         credential: str,
                         anthropic_auth: str | None = None) -> None:
        """S3 切号：按转发形态改写凭据头——Q03 #21 起为四站单写口薄委托
        （cloud.apply_upstream_auth；scheme=本请求目标 record 的
        auth_scheme，缺省 x-api-key=现行为逐字节不变——bearer 时切号
        改写不再把 Bearer 回写成 x-api-key）。"""
        cloud_mod.apply_upstream_auth(headers, bridge,
                                      path == ANTHROPIC_MESSAGES,
                                      credential, anthropic_auth)

    def _handle_oauth_login(self, body: bytes) -> None:
        payload = self._cloud_parse(body) or {}
        provider = payload.get("provider") or oauth_mod.CODEX_PROVIDER
        if provider != oauth_mod.CODEX_PROVIDER:
            # ledger 非目标：首期仅 Codex
            self._json(400, {"error": "unsupported_provider",
                             "provider": provider})
            return
        try:
            ep = oauth_mod.endpoints_with(None)
        except oauth_mod.OAuthError as exc:
            self._json(502, {"error": "oauth_upstream_error",
                             "detail": str(exc)})
            return
        ok_eg, err_eg, _ = egress_policy.n2_guard_decision(
            self.deps.root, self.deps.egress_env,
            target_url=ep["device_code"], provider_id=provider,
            purpose="oauth", cli_proxy_mode=self.deps.cli_proxy_mode)
        if not ok_eg:
            self._json(503, {"error": err_eg or "egress_auxiliary_not_migrated_in_n2",
                             "purpose": "oauth"},
                       headers={"Cache-Control": "no-store"})
            return
        scope = payload.get("scope")
        try:
            flow = oauth_mod.start_device_flow(
                self.deps.root, provider=provider,
                scope=scope if isinstance(scope, str) and scope
                else oauth_mod.CODEX_DEFAULT_SCOPE)
        except oauth_mod.OAuthError as exc:
            # message 已脱敏（R-O4-2）；端点不可达按上游错误面出 502
            self._json(502, {"error": "oauth_upstream_error",
                             "detail": str(exc)})
            return
        self._json(200, flow, headers={"Cache-Control": "no-store"})

    def _handle_oauth_login_status(self, flow_id: str) -> None:
        try:
            ep = oauth_mod.endpoints_with(None)
        except oauth_mod.OAuthError:
            ep = None
        if ep is not None:
            ok_eg, err_eg, _ = egress_policy.n2_guard_decision(
                self.deps.root, self.deps.egress_env,
                target_url=ep["token"], provider_id=oauth_mod.CODEX_PROVIDER,
                purpose="oauth", cli_proxy_mode=self.deps.cli_proxy_mode)
            if not ok_eg:
                self._json(503, {"error": err_eg or "egress_auxiliary_not_migrated_in_n2",
                                 "purpose": "oauth"},
                           headers={"Cache-Control": "no-store"})
                return
        try:
            state = oauth_mod.poll_device_flow(self.deps.root, flow_id)
        except oauth_mod.OAuthError:
            self._json(404, {"error": "unknown_flow"})
            return
        except Exception:  # noqa: BLE001 — 端点异常不炸管理面（脱敏）
            self._json(502, {"error": "oauth_upstream_error"})
            return
        self._json(200, state, headers={"Cache-Control": "no-store"})

    def _handle_oauth_delete(self, account_id: str) -> None:
        try:
            ep = oauth_mod.endpoints_with(None)
        except oauth_mod.OAuthError:
            ep = None
        if ep is not None:
            ok_eg, err_eg, _ = egress_policy.n2_guard_decision(
                self.deps.root, self.deps.egress_env,
                target_url=ep["revoke"], provider_id=oauth_mod.CODEX_PROVIDER,
                purpose="oauth", cli_proxy_mode=self.deps.cli_proxy_mode)
            if not ok_eg:
                self._json(503, {"error": err_eg or "egress_auxiliary_not_migrated_in_n2",
                                 "purpose": "oauth"},
                           headers={"Cache-Control": "no-store"})
                return
        try:
            out = oauth_mod.revoke_account(self.deps.root, account_id)
        except ValueError:
            self._json(400, {"error": "invalid_account_id"})
            return
        except oauth_mod.OAuthError:
            self._json(404, {"error": "unknown_account"})
            return
        self._json(200, out)

    @staticmethod
    def _cloud_parse(body: bytes) -> dict | None:
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return None
        return payload if isinstance(payload, dict) else None

    def _handle_cloud_add(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        api_key = payload.get("api_key")
        if not isinstance(api_key, str) or not api_key:
            self._json(400, {"error": "api_key_required", "kind": "probe"})
            return
        presets = cloud_mod.load_presets(self.deps.root)
        if "preset" in payload:
            preset_id = payload.get("preset")
            preset = presets.get(preset_id) if isinstance(preset_id, str) else None
            if preset is None:
                self._json(400, {"error": "unknown_preset", "preset": preset_id})
                return
            name = preset_id
            rec = {"preset_id": preset_id,
                   "display_name": preset.get("display_name"),
                   "openai_base": preset.get("openai_base"),
                   "anthropic_base": preset.get("anthropic_base"),
                   "timeout": preset.get("timeout", 600),
                   "enabled": True,
                   "discovery_enabled": bool(preset.get("discovery", True)),
                   "key_env_var": preset.get("env_var") or cloud_mod.env_key_for_provider(name)}
        else:
            name = payload.get("name")
            if not isinstance(name, str) or not name:
                self._json(400, {"error": "missing_name"})
                return
            # 终审 C3：provider 名白名单（charset 保证 env 槽名合法且可往返）
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
                self._json(400, {"error": "invalid_name",
                                 "detail": "provider 名只允许字母数字与 - _（≤64 字符）"})
                return
            for attr in ("openai_base", "anthropic_base"):
                v = payload.get(attr)
                if v is not None and (not isinstance(v, str)
                                      or not v.startswith(("http://", "https://"))):
                    self._json(400, {"error": "invalid_base", "detail": attr})
                    return
            # Q03 #21 契约①：anthropic_auth 枚举 fail-closed（缺省不落字段）
            if payload.get("anthropic_auth") is not None:
                try:
                    cloud_mod.normalise_anthropic_auth(payload["anthropic_auth"])
                except ValueError as exc:
                    self._json(400, {"error": "invalid_config",
                                     "issues": [str(exc)]})
                    return
            rec = {"openai_base": payload.get("openai_base"),
                   "anthropic_base": payload.get("anthropic_base"),
                   "timeout": payload.get("timeout", 600),
                   "enabled": payload.get("enabled", True),
                   "discovery_enabled": payload.get("discovery_enabled", True),
                   "discovery_interval": payload.get("discovery_interval", 3600),
                   "include_pattern": payload.get("include_pattern"),
                   "key_env_var": cloud_mod.env_key_for_provider(name)}
            if payload.get("anthropic_auth") is not None:
                rec["anthropic_auth"] = payload["anthropic_auth"]
        if name in self._cloud_body()["providers"]:
            self._json(400, {"error": "duplicate_provider", "provider": name})
            return
        env_name = rec["key_env_var"]
        # 终审 C3：env 槽独占——两个 provider 名归一化到同一环境变量时后者拒绝
        # （否则第二家 secrets_set 会静默覆盖第一家的凭据）
        holder = next((p2 for p2, r2 in self._cloud_body()["providers"].items()
                       if r2.get("key_env_var") == env_name and p2 != name), None)
        if holder is not None:
            self._json(400, {"error": "secret_slot_conflict", "provider": name,
                             "detail": f"密钥环境槽 {env_name} 已被 provider {holder} 占用"})
            return
        old_secret = cloud_mod.secrets_get(self.deps.root, env_name) if env_name else None
        if env_name:
            # 先写 secret 后落配置（IF 顺序）：secret 写失败 → 配置不动
            try:
                cloud_mod.secrets_set(self.deps.root, env_name, api_key)
            except config.SecretTemplateError as exc:
                # H1（0.1.31 C3）：模板形态精判 400（先于泛 ValueError）
                self._json(400, {"error": "invalid_secret_template",
                                 "detail": str(exc)})
                return
            except ValueError as exc:
                self._json(400, {"error": "invalid_secret", "detail": str(exc)})
                return
            # A5：凭据代际号起点（独立无秘密版本号，指纹排除该字段）
            rec["cred_gen"] = 1

        def mutate(b: dict) -> None:
            if name in b["providers"]:  # 竞态后查：回滚本轮 secret 写
                if old_secret is None:
                    cloud_mod.secrets_delete(self.deps.root, env_name)
                else:
                    cloud_mod.secrets_set(self.deps.root, env_name, old_secret)
                raise _CloudHttpError(400, {"error": "duplicate_provider", "provider": name})
            b["providers"][name] = rec

        try:
            self._cloud_mutate(mutate)
        except _CloudHttpError as exc:
            self._json(exc.http, exc.payload)
            return
        except RuntimeError:
            self._json(500, {"error": "save_failed"})
            return
        self._json(200, {"status": "added", "provider": name})

    def _handle_cloud_delete(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        name = payload.get("name")
        found: dict | None = None

        def mutate(b: dict) -> None:
            nonlocal found
            rec = b["providers"].pop(name, None) if isinstance(name, str) else None
            if rec is not None:
                found = rec
                if rec.get("aliases"):
                    b["retired_aliases"].setdefault(name, {}).update(rec["aliases"])

        try:
            self._cloud_mutate(mutate)
        except RuntimeError:
            self._json(500, {"error": "save_failed"})
            return
        if found is None:
            self._json(404, {"error": "no_such_provider", "provider": name})
            return
        # P1 剪裁：AF 模型池尚无云端候选（kind=cloud），池级联清空为诚实零值（台账记）
        self._json(200, {"status": "deleted", "provider": name,
                         "pool_candidates_purged": 0, "pool_revision": None,
                         "pool_purge_error": None})

    def _handle_cloud_discover(self, body: bytes) -> None:
        payload = self._cloud_parse(body) or {}
        providers = self._cloud_body()["providers"]
        only = payload.get("provider")
        results: list[dict] = []
        errors: list[str] = []
        for name, rec in providers.items():
            if only and name != only:
                continue
            if not rec.get("enabled", True) or not rec.get("discovery_enabled", True):
                continue
            base = rec.get("openai_base")
            if not base:
                continue
            # 审计 D1（2026-12-15）：列模型路径经 upstream_face_path 归一——
            # 裸 base（尾段无 /v1，如 https://host/maas-api）此前裸拼 /models
            # → 上游 404（刷新模型失败）；尾 /v1 base 钉不双写前缀。
            url = cloud_mod.upstream_face_path(base, "/models")
            # Phase 6 N2（AC-28e）：发现辅助入口 N3 才迁，代理生效时显式阻止（零直连）
            ok_eg, err_eg, _ = egress_policy.n2_guard_decision(
                self.deps.root, self.deps.egress_env,
                target_url=url, provider_id=name,
                purpose="cloud_discover", cli_proxy_mode=self.deps.cli_proxy_mode)
            if not ok_eg:
                errors.append(f"{name}: {err_eg}")
                continue
            headers = {"Authorization": f"Bearer {self._cloud_key(rec)}"}
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers),
                                            timeout=min(rec.get("timeout", 600), 30)) as r:
                    ids = [m.get("id") for m in (json.loads(r.read()).get("data") or [])
                           if isinstance(m, dict) and m.get("id")]
            except Exception as exc:
                errors.append(f"{name}: {exc}")
                continue
            pat = rec.get("include_pattern")
            if pat:
                ids = [i for i in ids if fnmatch.fnmatch(i, pat)]
            self.cloud_rt._cloud_candidates[name] = ids
            now = int(time.time())
            # 终审 I-E9：线形状对齐 CloudDiscoverResponse——cloud_models=计数，
            # models=行数组（id/provider/openai/anthropic/discovered_at）
            results.extend({"id": i, "provider": name,
                            "openai": True,
                            # A1b：能力声明不再从 anthropic_base URL 推导——
                            # OpenAI-only provider 经网关桥也能服务 anthropic 入口
                            "anthropic": True,
                            "discovered_at": now}
                           for i in ids)
        self.cloud_rt._cloud_last_discovery[0] = config.now_iso()
        resp: dict = {"status": "ok", "cloud_models": len(results),
                      "models": results}
        if errors:
            resp["status"] = "error" if not results else "partial"
            resp["error"] = "; ".join(errors)
        self._json(200, resp)

    def _handle_cloud_test(self, body: bytes) -> None:
        payload = self._cloud_parse(body) or {}
        url = payload.get("url") or ""
        protocol = payload.get("protocol") or "openai"
        if protocol not in ("openai", "anthropic"):
            self._json(400, {"error": "invalid_protocol", "protocol": protocol})
            return
        ok_eg, err_eg, _ = egress_policy.n2_guard_decision(
            self.deps.root, self.deps.egress_env,
            target_url=url, provider_id=None,
            purpose="cloud_probe", cli_proxy_mode=self.deps.cli_proxy_mode)
        if not ok_eg:
            self._json(200, {"status": "error", "pass": False,
                             "protocol": protocol, "url": url,
                             "http_status": None, "model_count": 0,
                             "message": err_eg or "egress_auxiliary_not_migrated_in_n2"})
            return
        # 终审 I-E6：未带 probe_model → listing-only（onboarding 连通性不猜补全模型）
        try:
            result = cloud_mod.probe(url, payload.get("api_key") or "", protocol,
                                     payload.get("probe_model") or None)
        except Exception as exc:  # 探针永不抛（IF 语义：响应永不 throw）
            result = {"status": "error", "pass": False, "message": str(exc)}
        self._json(200, {"status": result["status"], "pass": result["pass"],
                         "protocol": protocol, "url": url,
                         "http_status": result.get("http_status"),
                         "model_count": result.get("model_count", 0),
                         "message": result.get("message", "")})

    def _handle_cloud_provider_test(self, body: bytes) -> None:
        payload = self._cloud_parse(body) or {}
        name = payload.get("name") or payload.get("provider")
        rec = self._cloud_body()["providers"].get(name)
        if rec is None:
            self._json(404, {"error": "no_such_provider", "provider": name})
            return
        key = self._cloud_key(rec)
        results = []
        probe_model = _cloud_probe_model(rec, payload)
        timeout = min(rec.get("timeout", 600), 60)
        if rec.get("openai_base"):
            ok_eg, err_eg, _ = egress_policy.n2_guard_decision(
                self.deps.root, self.deps.egress_env,
                target_url=rec["openai_base"], provider_id=name,
                purpose="cloud_probe", cli_proxy_mode=self.deps.cli_proxy_mode)
            if not ok_eg:
                results.append({"status": "error", "pass": False,
                                "message": err_eg or "egress_blocked",
                                "grade": "unavailable", "base": "openai"})
            else:
                results.append(dict(cloud_mod.probe(rec["openai_base"], key, "openai",
                                                    probe_model, timeout), base="openai"))
        if rec.get("anthropic_base"):
            ok_eg, err_eg, _ = egress_policy.n2_guard_decision(
                self.deps.root, self.deps.egress_env,
                target_url=rec["anthropic_base"], provider_id=name,
                purpose="cloud_probe", cli_proxy_mode=self.deps.cli_proxy_mode)
            if not ok_eg:
                results.append({"status": "error", "pass": False,
                                "message": err_eg or "egress_blocked",
                                "grade": "unavailable", "base": "anthropic"})
            else:
                results.append(dict(cloud_mod.probe(
                    rec["anthropic_base"], key, "anthropic",
                    probe_model, timeout,
                    anthropic_auth=rec.get("anthropic_auth")), base="anthropic"))
        if not results:
            results = [{"status": "error", "pass": False, "message": "未配置任何 base",
                        "grade": "unconfigured"}]
        # 0.1.29 F10：总体分级（all(pass) 不再是唯一呈现面——429≠正常）
        grades = [r.get("grade", "error") for r in results]
        if not grades:
            overall = "unconfigured"
        elif all(g == "available" for g in grades):
            overall = "available"
        elif any(g == "available" for g in grades):
            overall = "partial"
        elif all(g in ("unverified_inference", "unconfigured") for g in grades):
            overall = "unconfigured" if all(g == "unconfigured" for g in grades) else "unverified"
        elif any(g == "limited" for g in grades):
            overall = "limited"
        else:
            overall = "unavailable"
        self._json(200, {"provider": name, "key_set": bool(key), "results": results,
                         "ok": all(r["pass"] for r in results), "overall": overall})

    def _handle_cloud_provider_models(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        name = payload.get("provider")
        action = payload.get("action")
        model = payload.get("model")
        if action not in ("enable", "disable", "add", "remove", "tag"):
            self._json(400, {"error": "invalid_action", "action": action})
            return
        if not isinstance(model, str) or not model:
            self._json(400, {"error": "invalid_model"})
            return
        # A4-3a（2026-12-16）：模型属性写口全字段化——单写口校验前置
        # fail-closed。未知字段 400 unknown_field（H2 同族，此前静默假成功）；
        # 类型错 400 invalid_config；null=显式清除；0/false 原样存储可区分；
        # 校验先于 CAS——拒绝路径零部分写。
        known_attrs = {a for a, _ in self._SPEC_ATTRS}
        unknown = sorted(set(payload) - {"provider", "action", "model"} - known_attrs)
        if unknown:
            self._json(400, {"error": "unknown_field", "fields": unknown})
            return
        attrs: dict = {}
        issues: list = []
        for attr, cast in self._SPEC_ATTRS:
            if attr not in payload:
                continue
            v = payload[attr]
            if v is None:
                attrs[attr] = None  # 显式清除
            elif cast is bool:
                if not isinstance(v, bool):
                    issues.append(f"{attr} must be a boolean or null")
                else:
                    attrs[attr] = v
            else:
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    issues.append(f"{attr} must be a number or null")
                else:
                    attrs[attr] = cast(v)
        if issues:
            self._json(400, {"error": "invalid_config", "issues": issues})
            return

        def mutate(b: dict) -> None:
            rec = b["providers"].get(name)
            if rec is None:
                raise _CloudHttpError(404, {"error": "no_such_provider", "provider": name})
            specs = rec.setdefault("model_specs", {})
            # Q09 #3（0.1.44）：disabled_models 写口——声明面（model_specs 键）
            # 停用进 disabled_models（地板退出但声明保留）；user-added 维持
            # 现状仅移出 enabled_models。enable/remove/add 同步清理，防僵尸
            # 停用项压制 re-add 后的可达性。
            if action == "enable":
                em = rec.setdefault("enabled_models", [])
                if model not in em:
                    em.append(model)
                rec["disabled_models"] = [
                    m for m in rec.get("disabled_models") or [] if m != model]
            elif action == "disable":
                rec["enabled_models"] = [m for m in rec.get("enabled_models") or [] if m != model]
                if model in specs:
                    dm = [m for m in rec.get("disabled_models") or [] if m != model]
                    dm.append(model)
                    rec["disabled_models"] = dm
            elif action == "add":
                spec: dict = {"model_id": model, "manual": True}
                for attr, v in attrs.items():
                    if v is not None:  # add 上 null=不设（创建面无清除语义）
                        spec[attr] = v
                specs[model] = spec
                rec["disabled_models"] = [
                    m for m in rec.get("disabled_models") or [] if m != model]
            elif action == "remove":
                spec = specs.get(model)
                if spec is None:
                    raise _CloudHttpError(404, {"error": "model_not_found", "model": model})
                if not spec.get("manual"):
                    raise _CloudHttpError(400, {"error": "not_manual", "model": model})
                del specs[model]
                rec["disabled_models"] = [
                    m for m in rec.get("disabled_models") or [] if m != model]
            elif action == "tag":
                spec = specs.setdefault(model, {"model_id": model, "manual": True})
                for attr, v in attrs.items():
                    if v is None:
                        spec.pop(attr, None)  # 显式清除（区别于 false/0）
                    else:
                        spec[attr] = v

        try:
            self._cloud_mutate(mutate)
        except _CloudHttpError as exc:
            self._json(exc.http, exc.payload)
            return
        except RuntimeError:
            self._json(500, {"error": "save_failed"})
            return
        rec = self._cloud_body()["providers"][name]
        self._json(200, {"status": "ok", "provider": name, "model": model, "action": action,
                         "routable_count": len(cloud_mod.floor_models(rec))})

    def _handle_cloud_provider_update(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        # H2（0.1.31 C2，Mac M1 实证）：未知字段 fail-closed——此前
        # 白名单外字段静默 no-op 回 200（IF 时代字段名 replace_key/
        # new_key 假成功），契约错误必须显性暴露。
        _known = {"name", "expected_config_fingerprint", "enabled",
                  "display_name", "timeout", "discovery_enabled",
                  "discovery_interval", "openai_base", "anthropic_base",
                  "anthropic_auth",
                  "include_pattern", "key_action", "api_key", "probe_model"}
        unknown = sorted(set(payload) - _known)
        if unknown:
            self._json(400, {"error": "unknown_field", "fields": unknown})
            return
        name = payload.get("name")
        body_now = self._cloud_body()
        rec = body_now["providers"].get(name)
        if rec is None:
            self._json(404, {"error": "no_such_provider", "provider": name})
            return
        current_fp = cloud_mod.provider_fingerprint(rec)
        # A5：凭据代际快照——probe 窗口内他方轮转凭据（gen 变、指纹不变）
        # 由 CAS 闭包内 gen 复查捕获（fp 排除 cred_gen 后的补位判据）
        gen_probe = rec.get("cred_gen") or 0
        if payload.get("expected_config_fingerprint") != current_fp:
            self._json(409, {"error": "config_conflict", "config_fingerprint": current_fp})
            return
        if "enabled" in payload and not isinstance(payload["enabled"], bool):
            self._json(400, {"error": "invalid_config",
                             "issues": ["enabled must be a boolean"]})
            return
        for attr in ("openai_base", "anthropic_base"):
            v = payload.get(attr)
            if v is not None and (not isinstance(v, str)
                                  or not v.startswith(("http://", "https://"))):
                self._json(400, {"error": "invalid_base", "detail": attr})
                return
        # Q03 #21 契约①：anthropic_auth 枚举 fail-closed（缺省 x-api-key）
        if "anthropic_auth" in payload:
            try:
                cloud_mod.normalise_anthropic_auth(payload["anthropic_auth"])
            except ValueError as exc:
                self._json(400, {"error": "invalid_config",
                                 "issues": [str(exc)]})
                return
        # 终审 I-E7：enabled 入白名单（此前被静默丢弃）
        changes = {attr: payload[attr] for attr in
                   ("display_name", "timeout", "discovery_enabled", "discovery_interval",
                    "openai_base", "anthropic_base", "anthropic_auth",
                    "include_pattern", "enabled")
                   if attr in payload and payload[attr] != rec.get(attr)}
        base_changed = any(a in changes for a in ("openai_base", "anthropic_base"))
        key_action = payload.get("key_action") or "keep"
        if key_action not in ("keep", "replace", "none"):
            self._json(400, {"error": "invalid_config",
                             "issues": ["key_action 须为 keep|replace|none"]})
            return
        replace_key = key_action == "replace"
        clear_key = key_action == "none"
        new_key = payload.get("api_key")
        if replace_key:
            if not isinstance(new_key, str) or not new_key:
                self._json(400, {"error": "api_key_required", "kind": "probe"})
                return
            if "${" in new_key:
                # H1（0.1.31 C3）：模板形态 probe 前 fail-fast（不发网）
                self._json(400, {"error": "invalid_secret_template",
                                 "detail": "secret 值含 ${ 模板形态"
                                           "（IF 代模板串，AF 不解析）——"
                                           "请写入明文密值或在 IF 侧展开后再录入"})
                return
            if cloud_mod.key_source_of(rec, cloud_mod.secrets_all(self.deps.root)) == "external":
                self._json(400, {"error": "external_key_managed", "kind": "probe",
                                 "detail": "key 由环境变量管理（secrets 未接管），请经环境侧更换"})
                return
        if clear_key:
            if not rec.get("key_env_var"):
                clear_key = False  # 无 key 槽：置空即无操作
            elif cloud_mod.key_source_of(rec, cloud_mod.secrets_all(self.deps.root)) == "external":
                self._json(400, {"error": "external_key_managed", "kind": "probe",
                                 "detail": "key 由环境变量管理，网关侧无 secret 可置空"})
                return

        # 拟应用密钥（写后视角，终审 C1）：replace → 新值；none → 环境回退
        # （secrets 移除后 provider 实际会用的值）；keep → 现值
        def eff_key() -> str:
            if replace_key:
                return new_key
            env_name = rec.get("key_env_var") or ""
            if clear_key:
                return os.environ.get(env_name, "") if env_name else ""
            return self._cloud_key(rec)

        # 终审 C1 门禁：换域 + 沿用旧 Key + 旧 Key 在管 → 旧凭据绝不自动发往新域
        # 块13 #3（评审定见：removal-only 只放行该形态）：纯端点移除豁免——
        # 门禁防的是「旧凭据发往新域」，移除不产生新域（无泄漏向量）；
        # external key（_cloud_key env 回退）+ 移除原三路径全 400 死锁
        # （O5 已知限制③）。混合形态（一移除一重指向）不豁免（保守）。
        removal_only = all(
            not changes.get(a)
            for a in ("openai_base", "anthropic_base") if a in changes)
        if (base_changed and key_action == "keep" and self._cloud_key(rec)
                and not removal_only):
            self._json(400, {"error": "destination_key_unconfirmed", "kind": "probe",
                             "message": "换域但沿用旧 Key——旧凭据绝不自动发往新域；"
                                        "请用 key_action=replace 提交新 Key",
                             "config_fingerprint": current_fp})
            return
        # 探针门：换域/换 key 时对每个受影响目的地用拟应用值探测（任一失败零写入）
        changed_protocols = {a[:-5] for a in ("openai_base", "anthropic_base") if a in changes}
        if replace_key or clear_key:
            changed_protocols |= {p for p in ("openai", "anthropic") if rec.get(f"{p}_base")}
        probe_model = _cloud_probe_model(rec, payload)
        timeout = min(rec.get("timeout", 600), 60)
        for proto in ("openai", "anthropic"):
            if proto not in changed_protocols:
                continue
            post_base = changes.get(f"{proto}_base", rec.get(f"{proto}_base"))
            if not post_base:
                continue
            ok_eg, err_eg, _ = egress_policy.n2_guard_decision(
                self.deps.root, self.deps.egress_env,
                target_url=post_base, provider_id=name,
                purpose="cloud_probe", cli_proxy_mode=self.deps.cli_proxy_mode)
            if not ok_eg:
                self._json(400, {"error": "probe_failed", "kind": "probe",
                                 "probe": {"status": "error", "pass": False,
                                           "message": err_eg or "egress_auxiliary_not_migrated_in_n2",
                                           "grade": "unavailable"},
                                 "protocol": proto,
                                 "config_fingerprint": current_fp})
                return
            result = cloud_mod.probe(post_base, eff_key(), proto, probe_model,
                                     timeout=timeout)
            result["cred_gen"] = gen_probe  # A5：探测代际快照（D5 聚合消费面）
            if not cloud_mod.probe_passes_for_update(result):
                self._json(400, {"error": "probe_failed", "kind": "probe",
                                 "probe": result, "protocol": proto,
                                 "config_fingerprint": current_fp})
                return
        def mutate(b: dict) -> None:
            r = b["providers"].get(name)
            if r is None:
                raise _CloudHttpError(404, {"error": "no_such_provider", "provider": name})
            # 终审 I-B：指纹在提交闭包内重查（预检查与写入间不设窗）
            fp_now = cloud_mod.provider_fingerprint(r)
            if fp_now != current_fp:
                raise _CloudHttpError(409, {"error": "config_conflict",
                                            "config_fingerprint": fp_now})
            # A5：凭据代际复查——probe 窗口内他方轮转凭据（仅 gen 变）→ 409
            if (r.get("cred_gen") or 0) != gen_probe:
                raise _CloudHttpError(409, {"error": "cred_generation_conflict",
                                            "cred_gen": r.get("cred_gen") or 0})
            r.update(changes)
            if replace_key or clear_key:
                r["cred_gen"] = (r.get("cred_gen") or 0) + 1

        try:
            self._cloud_mutate(mutate)
        except _CloudHttpError as exc:
            self._json(exc.http, exc.payload)
            return
        except RuntimeError:
            self._json(500, {"error": "save_failed"})
            return
        # A5（2026-12-16）：凭据写移入 CAS 成功后提交段——拒绝路径（预检
        # 409/probe 400/CAS 复查 409）零凭据副作用（#151 实测：被拒请求
        # 不得轮换活跃凭据）。SecretTemplateError 经 :702 H1 fail-fast
        # 后理论不可达，防御保留：此时 CAS 已提交，槽写失败 → 500 明示
        # 半提交态（fail-closed 诚实面）。
        if replace_key and rec.get("key_env_var"):
            try:
                cloud_mod.secrets_set(self.deps.root, rec["key_env_var"], new_key)
            except config.SecretTemplateError as exc:
                self._json(500, {"error": "credential_commit_failed",
                                 "detail": str(exc)})
                return
        if clear_key and rec.get("key_env_var"):
            cloud_mod.secrets_delete(self.deps.root, rec["key_env_var"])
        new_fp = cloud_mod.provider_fingerprint(self._cloud_body()["providers"][name])
        self._json(200, {"status": "updated", "provider": name,
                         "config_fingerprint": new_fp})

    def _handle_cloud_provider_alias(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        name = payload.get("provider")
        model_id = payload.get("model_id")
        alias = payload.get("alias")
        body_now = self._cloud_body()
        rec = body_now["providers"].get(name)
        if rec is None:
            self._json(404, {"error": "no_such_provider", "provider": name})
            return
        current_fp = cloud_mod.provider_fingerprint(rec)
        if payload.get("expected_config_fingerprint") != current_fp:
            self._json(409, {"error": "config_conflict", "config_fingerprint": current_fp})
            return
        status: str
        if not alias:  # 空别名 = 移除该模型行（幂等）
            had = model_id in (rec.get("aliases") or {}).values()
            status = "removed" if had else "not_set"

            def mutate(b: dict) -> None:
                r = b["providers"].get(name)
                if r is None:
                    raise _CloudHttpError(404, {"error": "no_such_provider",
                                                "provider": name})
                _fp_now = cloud_mod.provider_fingerprint(r)
                if _fp_now != current_fp:
                    raise _CloudHttpError(409, {"error": "config_conflict",
                                                "config_fingerprint": _fp_now})
                r["aliases"] = {a: m for a, m in (r.get("aliases") or {}).items()
                                if m != model_id}
        else:
            floor = cloud_mod.floor_models(rec)
            if model_id not in floor:
                self._json(400, {"error": "model_not_routable", "model": model_id})
                return
            all_providers = body_now["providers"]
            local_names = {m for s in config.read_engines(self.deps.root)["engines"].values()
                           for m in s.get("models", [])}
            local_names |= {m for s in config.read_profiles(self.deps.root)["profiles"].values()
                            for m in s.get("models", [])}
            other_aliases = {a for p in all_providers.values()
                             for a in (p.get("aliases") or {})}
            other_aliases -= {a for a, m in (rec.get("aliases") or {}).items()
                              if m == model_id}
            retired = {a for m in body_now["retired_aliases"].values()
                       for a in m}
            # 终审 I-E8：显式重设与退役条目同名 = 用户确认（契约），放行并出退役区；
            # 其余退役名仍拒绝
            reason = cloud_mod.validate_alias(
                alias, local_names=local_names, pool_names=set(),
                provider_floor=set(floor), other_aliases=other_aliases,
                retired_aliases=retired - {alias})
            if reason:
                self._json(400, {"error": "invalid_alias", "detail": reason})
                return
            status = "updated"

            def mutate(b: dict) -> None:
                r = b["providers"].get(name)
                if r is None:
                    raise _CloudHttpError(404, {"error": "no_such_provider",
                                                "provider": name})
                _fp_now = cloud_mod.provider_fingerprint(r)
                if _fp_now != current_fp:
                    raise _CloudHttpError(409, {"error": "config_conflict",
                                                "config_fingerprint": _fp_now})
                # 一行一别名：该 (provider, model_id) 行已有别名时重设即让位
                r["aliases"] = {a: m for a, m in (r.get("aliases") or {}).items()
                                if m != model_id}
                r.setdefault("aliases", {})[alias] = model_id
                # 显式确认 → 从退役区移除同名条目（不自动复活，须走本端点）
                ret_for = b["retired_aliases"].get(name)
                if isinstance(ret_for, dict) and alias in ret_for:
                    ret_for.pop(alias)
                    if not ret_for:
                        b["retired_aliases"].pop(name, None)
        try:
            self._cloud_mutate(mutate)
        except _CloudHttpError as exc:
            self._json(exc.http, exc.payload)
            return
        except RuntimeError:
            self._json(500, {"error": "save_failed"})
            return
        new_fp = cloud_mod.provider_fingerprint(self._cloud_body()["providers"][name])
        self._json(200, {"status": status, "provider": name, "model_id": model_id,
                         "config_fingerprint": new_fp})

