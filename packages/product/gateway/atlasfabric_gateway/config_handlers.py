"""config_handlers — 配置域 Handler 方法（Q12 T1 第 1 步，0.1.47 工单 39cc）。

从 server.py 逐字搬移（parity-only：状态码/错误体/锁序/时序零改动）：
- 方法（ConfigHandlersMixin）：_handle_put_profiles/_handle_put_bindings/
  _handle_put_keys/_handle_put_config——经 `self.deps.*` 访问 make_server
  闭包局部态（ServerDeps 纯前缀注入，同 cloud_handlers/pools_http 先例；
  字段名与原闭包名逐字同）；
- 模块级校验器：_extract_profile_key_channel/_validate_profiles/
  _validate_bindings/_validate_keys（组合提交与单域 PUT 同一门）。

依赖纪律：本模块禁反向 import server（server → 本模块单向）。
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from datetime import datetime, timezone  # 随迁助手引用面（_parse_expires_at/_key_effective）

from . import config
from .config import _fabric_namespace_conflicts  # 校验器同源（server 既有 import 同名）

_PROFILE_KINDS = ("engine", "cloud")
_PROFILE_SOURCES = ("builtin", "if-import", "user")
_PROFILE_KEYS = {"kind", "models", "credential_ref", "ingress", "enabled", "source", "note",
                 "default_route"}   # 块7 O1 S5（D4）：裸名解析 tier2 显式默认路由旗标
_BINDING_KEYS = {"openai_base_url", "anthropic_base_url", "host_scope",
                 "anthropic_auth"}   # Q03 #21：anthropic 面鉴权 scheme（枚举校验下同）


class ConfigHandlersMixin:
    """配置域 Handler 方法（逐字搬移+deps 注入前缀改写）。"""

    def _handle_put_profiles(self, body: bytes) -> None:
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
        # Task 6 前置（评审裁决）：write-only key 通道（A2 同则，与
        # /admin/keys 一致）——旧形输入契约携带明文 key，落盘只存 ref，
        # 明文进 secrets/upstreams/<pid>；CAS 先行、落盘在后，409 零副作用。
        # （通道抽取为模块级 _extract_profile_key_channel：与块1 T2 组合
        # 提交 /admin/config 共用同一契约。）
        specs = payload.get("profiles")
        keys_in: dict[str, str] = {}
        issues: list[str] = []
        if isinstance(specs, dict):
            stripped, keys_in, issues = _extract_profile_key_channel(specs)
            payload["profiles"] = stripped
        if issues:
            self._json(400, {"error": "invalid_config", "issues": issues})
            return
        # H1（0.1.31 C3）：模板形态 CAS 前整批拒（写入中途拒会留已提交无键态）
        tpl = config.scan_template_secrets(keys_in)
        if tpl:
            self._json(400, {"error": "invalid_config",
                             "issues": [f"secrets 值含 ${{ 模板形态"
                                        f"（IF 代模板串，AF 不解析）：{tpl}"]})
            return
        issues = _validate_profiles(payload.get("profiles"))
        if not issues:
            # 大小写歧义 id fail-closed（安全评审）：不区分大小写文件系统上
            # 会共写同一 secrets 槽位，静默交叉覆写凭据。
            amb = config.case_collisions(payload.get("profiles") or {})
            if amb:
                issues = [f"id 大小写歧义（secrets 槽位互撞风险）：{amb}"]
        # D4 裁决（#92；ledger S5）：跨域（engine×profile）与跨 profile 同名
        # 物理模型硬写禁已删除——同名消解走 <source>/<model> 寻址与裸名确定性
        # 解析；fabric- 前缀写禁与单源内唯一保留。
        if not issues:
            # 块4 评审 I3：fabric- 池名空间写禁。
            issues = _fabric_namespace_conflicts(payload.get("profiles"), "profile")
        if issues:
            self._json(400, {"error": "invalid_config", "issues": issues})
            return
        try:
            # 终审 C2：进程内互斥——CAS + 槽位写 + 孤儿清理对其他管理写原子。
            with self.deps._ADMIN_WRITE_LOCK:
                # 跨域一致（安全评审 F1，与 /admin/config 同则）：全量替换
                # 语义下 candidate 缺失的 id = 删除——仍被现有 bindings 引用
                # 的 profile 不得删（悬挂 binding）。先摘 binding，或改用
                # /admin/config 同代提交。
                unknown = sorted(set(config.read_bindings(self.deps.root)["bindings"])
                                 - set(payload["profiles"] or {}))
                if unknown:
                    self._json(400, {"error": "invalid_config",
                                     "issues": [f"profiles 删除后仍被现有 bindings 引用：{unknown}"
                                                f"（先摘 binding，或改用 /admin/config 同代提交）"]})
                    return
                revision = config.write_profiles(self.deps.root, payload["profiles"], expected)
                # A2 时序：CAS 成功后写槽位；中断 → 新值缺失/旧值仍在
                #（fail-closed：转发凭据解析 read_secret or "" → 上游 401 显性失败，
                # 与 /admin/keys 同一已裁决窗口；重试即收敛）。
                for pid, k in keys_in.items():
                    config.write_secret(self.deps.root, f"upstreams/{pid}", k)
                udir = self.deps.root / "secrets" / "upstreams"
                if udir.is_dir():
                    # 安全评审 #7-2：孤儿判定按「已提交 credential_ref 引用集」，
                    # 不按 profile id——他指共享槽位不被任何 id 命名，误删即静默丢凭据。
                    keep = {
                        str(spec.get("credential_ref")).split("/")[-1]
                        for spec in (payload.get("profiles") or {}).values()
                        if isinstance(spec, dict) and isinstance(spec.get("credential_ref"), str)
                    }
                    for p in udir.iterdir():
                        if p.is_file() and p.name not in keep:
                            p.unlink()
        except config.RevisionConflict as exc:
            self._json(409, {"error": "revision_conflict",
                             "current_revision": exc.current_revision})
            return
        # 快照钩子在响应前落盘：200 到达客户端即快照在场（读后写满载
        # 窗口消除，0.1.44 终验实证）；钩子全捕获不阻断提交。
        self._snapshot_hook()
        self._json(200, {"revision": revision})

    def _handle_put_bindings(self, body: bytes) -> None:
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
        issues = _validate_bindings(payload.get("bindings"))
        if issues:
            self._json(400, {"error": "invalid_config", "issues": issues})
            return
        try:
            revision = config.write_bindings(self.deps.root, payload["bindings"], expected)
        except config.RevisionConflict as exc:
            self._json(409, {"error": "revision_conflict",
                             "current_revision": exc.current_revision})
            return
        # 快照钩子在响应前落盘：200 到达客户端即快照在场（读后写满载
        # 窗口消除，0.1.44 终验实证）；钩子全捕获不阻断提交。
        self._snapshot_hook()
        self._json(200, {"revision": revision})

    def _handle_put_keys(self, body: bytes) -> None:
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
        issues = _validate_keys(payload.get("keys"))
        if issues:
            self._json(400, {"error": "invalid_config", "issues": issues})
            return
        keys_in = payload["keys"]
        # A2：id 重复/大小写歧义 → secrets/keys 槽位互撞风险，fail-closed
        #（与 profiles/导入写路径同则，安全评审 #8；终审 C1：精确重复
        # 同样共写一槽——disabled 值借 enabled 元数据复活）
        amb = config.case_collisions([e.get("id") for e in keys_in])
        if amb:
            self._json(400, {"error": "invalid_config",
                             "issues": [f"id 重复或大小写歧义（secrets 槽位互撞风险）：{amb}"]})
            return
        # H1（0.1.31 C3）：模板形态 CAS 前整批拒（同 profiles 面）
        tpl = config.scan_template_secrets(
            {e.get("id", "?"): e.get("key") for e in keys_in
             if isinstance(e, dict)})
        if tpl:
            self._json(400, {"error": "invalid_config",
                             "issues": [f"secrets 值含 ${{ 模板形态"
                                        f"（IF 代模板串，AF 不解析）：{tpl}"]})
            return
        # A2：管理面写路径 =「存引用 + 写 secrets」——输入契约不变
        #（条目仍带明文 key），落盘条目只存 ref + 识别摘要。
        # 安全评审 #1：keys.json CAS 先行提交，secrets 落盘在后——
        # 409 路径零副作用（被拒请求不得轮换活跃凭据）；CAS 成功后
        # 写槽位中断 → 新值缺失/旧值仍在（fail-closed，重试即收敛）。
        entries = []
        for e in keys_in:
            stored = {k: v for k, v in e.items()
                      if k not in ("key", "ref", "key_digest")}
            ref = f"keys/{e['id']}"
            stored["ref"] = ref
            stored["key_digest"] = config.key_digest(e["key"])
            entries.append(stored)
        try:
            # 终审 C2：进程内互斥——CAS + 槽位写 + 孤儿清理对其他管理写原子
            #（与 _handle_put_profiles 同则）。
            with self.deps._ADMIN_WRITE_LOCK:
                revision = config.write_keys(self.deps.root, entries, expected)
                for e, stored in zip(keys_in, entries):
                    config.write_secret(self.deps.root, stored["ref"], e["key"])
                # 全量替换：清掉不再在册的 secrets 槽位（防孤儿明文累积）
                keep = {e["ref"] for e in entries}
                kdir = self.deps.root / "secrets" / "keys"
                if kdir.is_dir():
                    for p in kdir.iterdir():
                        if p.is_file() and f"keys/{p.name}" not in keep:
                            p.unlink()
        except config.RevisionConflict as exc:
            self._json(409, {"error": "revision_conflict",
                             "current_revision": exc.current_revision})
            return
        # 快照钩子在响应前落盘：200 到达客户端即快照在场（读后写满载
        # 窗口消除，0.1.44 终验实证）；钩子全捕获不阻断提交。
        self._snapshot_hook()
        self._json(200, {"revision": revision})


    def _handle_put_prices(self, body: bytes) -> None:
        """C2 · T-19（FR-19，0.1.58）：价目 CAS 全量替换（config/prices.json）。

        校验 fail-closed 在 config.write_prices 内（重叠/已写入区间不可变/
        负数/非有限/币种 ISO 大写三字母/时间戳 UTC 规范形/价列字符串形
        Decimal）；PricesValidationError → 400 invalid_config（issue 原文
        用户可读）；CAS 冲突 → 409（零写入）。全量替换语义：整键缺席 = 删除
        （该键历史估值退化为缺价，规格明示）；单文件 CAS 与 bindings 同则，
        不占 _ADMIN_WRITE_LOCK。"""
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
        entries = payload.get("prices")
        if not isinstance(entries, list):
            self._json(400, {"error": "invalid_config",
                             "issues": ["prices must be a list"]})
            return
        try:
            revision = config.write_prices(self.deps.root, entries, expected)
        except config.PricesValidationError as exc:
            self._json(400, {"error": "invalid_config", "issues": [str(exc)]})
            return
        except config.RevisionConflict as exc:
            self._json(409, {"error": "revision_conflict",
                             "current_revision": exc.current_revision})
            return
        self._snapshot_hook()
        self._json(200, {"revision": revision})

    def _handle_put_budgets(self, body: bytes) -> None:
        """C3 · T-20（FR-20，0.1.59）：金额阈值 CAS 全量替换
        （config/budgets.json）。可变现行配置（评审 C3-C：不复用价目区间
        不可变机器）——阈值变更即时生效下次聚合；display_enabled 仅控制台
        展示开关（C3-B），API 读面按 detail 门独立返回。校验 fail-closed：
        threshold 字符串形 Decimal 有限非负、窗口白名单 {24h,7d,30d}、币种
        ISO 大写三字母、(provider,currency,window) 重复拒；
        BudgetsValidationError → 400 invalid_config；RevisionConflict → 409
        返回当前代。"""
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
        budgets = payload.get("budgets")
        if not isinstance(budgets, dict):
            self._json(400, {"error": "invalid_config",
                             "issues": ["budgets must be an object"]})
            return
        try:
            revision = config.write_budgets(self.deps.root, budgets, expected)
        except config.BudgetsValidationError as exc:
            self._json(400, {"error": "invalid_config", "issues": [str(exc)]})
            return
        except config.RevisionConflict as exc:
            self._json(409, {"error": "revision_conflict",
                             "current_revision": exc.current_revision})
            return
        self._snapshot_hook()
        self._json(200, {"revision": revision})

    def _handle_put_config(self, body: bytes) -> None:
        """组合提交：一次用户操作涉及的多域改动 = 一个受校验的提交。

        payload = {"expected": {域: revision}, "profiles"?, "bindings"?, "keys"?}
        出现的域按全量替换（与各单域 PUT 同形同校验），expected 只须给出提交
        域的 revision（保留各域 CAS；未提交域不受无关变更牵连）。
        校验失败 → 400 零写入；任一提交域 CAS 冲突 → 409 零写入或已写域
        回滚（回执带三域当前 revision）；成功回执含三域 revision 与有效代令牌。
        跨域 binding→profile 校验在锁内 CAS 预检后终审（安全评审 F1）：提交后
        的 bindings 全集（提交了 bindings 用 candidate，未提交则 current 原样
        保留）引用的 profile 必须存在于提交后的 profiles 全集——candidate 无
        即删除，不得留悬挂 binding。
        写序 profiles→bindings→keys 三域 JSON 先行（凭据发布域最后落笔：
        前两域冲突零写入，keys 冲突回滚已写域不留半代——安全评审 F2），
        明文与孤儿清理后置（破坏性动作只在三域 JSON 全部落定后执行；明文在
        后与单域 PUT 同一已裁决中断窗口：fail-closed、重试收敛）。"""
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid_json"})
            return
        expected = payload.get("expected")
        if not isinstance(expected, dict):
            self._json(400, {"error": "invalid_config",
                             "issues": ["expected 必须是 {域: revision} 对象"]})
            return
        # 提交域集合：payload 中非 null 的域；expected 只须覆盖提交域
        domains = [d for d in ("profiles", "bindings", "keys")
                   if payload.get(d) is not None]
        if not domains:
            self._json(400, {"error": "invalid_config",
                             "issues": ["提交为空：至少携带一个域"]})
            return
        bad_exp = [d for d in domains
                   if not isinstance(expected.get(d), int)
                   or isinstance(expected.get(d), bool)]
        if bad_exp:
            self._json(400, {"error": "invalid_config",
                             "issues": [f"expected.{d} 必须是整数" for d in bad_exp]})
            return
        # ---- 校验阶段（零写入）：域内形状 + write-only 通道 + 派生 + 跨域 ----
        issues: list[str] = []
        profiles_in = payload.get("profiles")
        bindings_in = payload.get("bindings")
        keys_in = payload.get("keys")
        stripped_profiles: dict | None = None
        prof_keys_in: dict[str, str] = {}
        if profiles_in is not None:
            if not isinstance(profiles_in, dict):
                issues.append("profiles must be an object")
            else:
                stripped_profiles, prof_keys_in, chan = \
                    _extract_profile_key_channel(profiles_in)
                issues += chan
        if bindings_in is not None and not isinstance(bindings_in, dict):
            issues.append("bindings must be an object")
        if keys_in is not None and not isinstance(keys_in, list):
            issues.append("keys must be a list")
        if not issues:
            if stripped_profiles is not None:
                issues += _validate_profiles(stripped_profiles)
            if isinstance(bindings_in, dict):
                issues += _validate_bindings(bindings_in)
            if isinstance(keys_in, list):
                issues += _validate_keys(keys_in)
        if not issues and stripped_profiles is not None:
            # 大小写歧义 id fail-closed（安全评审，与单域 PUT 同则）
            amb = config.case_collisions(stripped_profiles or {})
            if amb:
                issues.append(f"id 大小写歧义（secrets 槽位互撞风险）：{amb}")
        if not issues and isinstance(keys_in, list):
            amb = config.case_collisions([e.get("id") for e in keys_in])
            if amb:
                issues.append(f"id 重复或大小写歧义（secrets 槽位互撞风险）：{amb}")
        if not issues:
            # H1（0.1.31 C3）：模板形态整批预检（CAS 前拒，同两单域 PUT 面）
            kv: dict[str, str] = dict(prof_keys_in)
            if isinstance(keys_in, list):
                for e in keys_in:
                    if isinstance(e, dict) and isinstance(e.get("key"), str):
                        kv[f"keys/{e.get('id', '?')}"] = e["key"]
            tpl = config.scan_template_secrets(kv)
            if tpl:
                issues.append(f"secrets 值含 ${{ 模板形态"
                              f"（IF 代模板串，AF 不解析）：{tpl}")
        if not issues and stripped_profiles is not None:
            # D4 裁决（#92；ledger S5，与单域 PUT 同则）：跨域（engine×profile）
            # 与跨 profile 同名硬写禁已删除——寻址与裸名确定性解析消解；
            # 评审 I3 fabric- 池名空间写禁保留。
            issues += _fabric_namespace_conflicts(stripped_profiles, "profile")
        if issues:
            self._json(400, {"error": "invalid_config", "issues": issues})
            return
        # ---- CAS + 写入（进程内互斥；400 零副作用；CAS 冲突 → 预检 stale
        # 零写入 409，写入窗被外部抢先 → 已写域回滚后 409，见内层 F2 处置）----
        with self.deps._ADMIN_WRITE_LOCK:
                # 全部提交域 CAS 先行：任一 stale → 整笔拒绝、零写入
                for d in domains:
                    if self.deps._domain_revision(d) != expected[d]:
                        current = {dd: self.deps._domain_revision(dd)
                                   for dd in ("profiles", "bindings", "keys")}
                        self._json(409, {"error": "revision_conflict",
                                         "current": current})
                        return
                # T8 写门禁：未提交域存在「内容变、revision 未变」的坏候选
                # （external_unversioned）→ 有效代不可信，整笔拒绝并指名修复
                # 路径（同代提交该域以重建基线）。提交域全量替换天然重建基线，
                # 不受门禁约束；带版本的外部改动（external_versioned）合法可
                # 识别，不由本门禁拦截（CAS 按域 revision 照常保护）。
                tainted = [d for d in ("profiles", "bindings", "keys")
                           if d not in domains
                           and config.read_integrity(self.deps.root)[d]
                           == "external_unversioned"]
                if tainted:
                    self._json(400, {"error": "invalid_config", "issues": [
                        f"域 {tainted} 存在未带版本的外部修改（内容变、"
                        f"revision 未变），有效代不可信：先同代提交该域重建"
                        f"基线，再提交其余域"]})
                    return
                if stripped_profiles is not None or isinstance(bindings_in, dict):
                    # 跨域一致性（T2-c 终审 + 安全评审 F1，锁内判定）：提交后
                    # bindings 全集引用的 profile 必须存在于提交后的 profiles
                    # 全集——提交了 bindings 用 candidate，未提交则 current
                    # bindings 原样保留也须核对（profiles-only 删除同样不得
                    # 留悬挂 binding）；提交 profiles 即以 candidate 为准
                    # （全量替换：candidate 无 = 删除）。锁内读取 + 三域
                    # 组合提交写方持锁；其余管理写方（单域 bindings PUT、
                    # security/engines/packs/importer）不持锁、靠域文件 CAS
                    # 串行——楔入提交窗只会令后续域 CAS 失败走下方 F2 回滚
                    # （外部直改盘上文件见 T8 外部变更识别）。
                    if stripped_profiles is not None:
                        known = set(stripped_profiles or {})
                    else:
                        known = set(config.read_profiles(self.deps.root)["profiles"])
                    checked = (bindings_in if isinstance(bindings_in, dict)
                               else config.read_bindings(self.deps.root)["bindings"])
                    unknown = sorted(set(checked) - known)
                    if unknown:
                        if isinstance(bindings_in, dict):
                            msg = (f"bindings 引用未声明 profile：{unknown}"
                                   f"（同代提交须完整）")
                        else:
                            msg = (f"profiles 删除后仍被现有 bindings 引用：{unknown}"
                                   f"（同代提交须一并更新 bindings）")
                        self._json(400, {"error": "invalid_config",
                                         "issues": [msg]})
                        return
                # ---- JSON 域提交（CAS 序 profiles→bindings→keys：凭据发布
                # 域最后落笔——前两域被外部直改抢先冲突时零写入；keys 冲突时
                # 回滚已写域，不留半代。安全评审 F2）----
                written: list[tuple[str, object]] = []  # (域, 写前内容) 回滚材料
                conflict = False
                entries: list | None = None
                try:
                    if stripped_profiles is not None:
                        old = config.read_profiles(self.deps.root)["profiles"]
                        config.write_profiles(self.deps.root, stripped_profiles,
                                              expected["profiles"])
                        written.append(("profiles", old))
                    if isinstance(bindings_in, dict):
                        old = config.read_bindings(self.deps.root)["bindings"]
                        config.write_bindings(self.deps.root, bindings_in,
                                              expected["bindings"])
                        written.append(("bindings", old))
                    if keys_in is not None:
                        entries = []
                        for e in keys_in:
                            stored = {k: v for k, v in e.items()
                                      if k not in ("key", "ref", "key_digest")}
                            stored["ref"] = f"keys/{e['id']}"
                            stored["key_digest"] = config.key_digest(e["key"])
                            entries.append(stored)
                        old = config.read_keys(self.deps.root)["keys"]
                        config.write_keys(self.deps.root, entries, expected["keys"])
                        written.append(("keys", old))
                except config.RevisionConflict:
                    conflict = True
                if conflict:
                    # CAS 预检与写入间被外部手改抢先（进程锁不覆盖外部写）：
                    # 已写域回滚到写前内容（仍持锁，以磁盘现 revision 为 CAS
                    # 基）；回滚再被抢先 → 503 显性半代回执，指向版本令牌核对。
                    rollback_failed: list[str] = []
                    for d, old in written:
                        writer = {"profiles": config.write_profiles,
                                  "bindings": config.write_bindings,
                                  "keys": config.write_keys}[d]
                        try:
                            writer(self.deps.root, old, self.deps._domain_revision(d))
                        except config.RevisionConflict:
                            rollback_failed.append(d)
                    current = {dd: self.deps._domain_revision(dd)
                               for dd in ("profiles", "bindings", "keys")}
                    if rollback_failed:
                        self._json(503, {
                            "error": "partial_commit_rollback_failed",
                            "failed_rollback": rollback_failed,
                            "current": current,
                            "message": "外部直改与提交竞争致半代且回滚未竟，"
                                       "请以 GET /admin/config/version 核对后处置"})
                    else:
                        self._json(409, {"error": "revision_conflict",
                                         "current": current})
                    return
                # ---- 明文落盘与孤儿清理（后置：破坏性动作只在三域 JSON 全部
                # 落定后执行——后续写入被外部手改抢先作废整笔时，不留下已删
                # 槽位；明文在后与单域 PUT 同一已裁决中断窗口：fail-closed、
                # 重试收敛）----
                if entries is not None:
                    for e, stored in zip(keys_in, entries):
                        config.write_secret(self.deps.root, stored["ref"], e["key"])
                    keep = {e["ref"] for e in entries}
                    kdir = self.deps.root / "secrets" / "keys"
                    if kdir.is_dir():
                        for p in kdir.iterdir():
                            if p.is_file() and f"keys/{p.name}" not in keep:
                                p.unlink()
                if stripped_profiles is not None:
                    for pid, k in prof_keys_in.items():
                        config.write_secret(self.deps.root, f"upstreams/{pid}", k)
                    udir = self.deps.root / "secrets" / "upstreams"
                    if udir.is_dir():
                        # 孤儿判定按「已提交 credential_ref 引用集」（安全评审 #7-2）
                        keep = {
                            str(spec.get("credential_ref")).split("/")[-1]
                            for spec in stripped_profiles.values()
                            if isinstance(spec, dict)
                            and isinstance(spec.get("credential_ref"), str)
                        }
                        for p in udir.iterdir():
                            if p.is_file() and p.name not in keep:
                                p.unlink()
                # 回执快照与写入同锁（S-3，Mac 评审）：主锁释放后再取锁会让
                # 并发管理写楔入两锁之间——回执显示「本提交+他人」叠加代，
                # 极端边（楔入者致域损坏）甚至对已成功的提交回 500。
                meta = self.deps._generation_meta_locked()
        # 快照钩子在响应前落盘（同单域 PUT——200 即快照在场）。
        self._snapshot_hook()
        self._json(200, {"revisions": meta["revisions"],
                         "instance": meta["instance"],
                         "config_version": meta["config_version"]})

    # ---------- P2 安全深化：/admin/security/*（console schema.ts 契约） ----------


def _validate_profiles(profiles) -> list[str]:
    if not isinstance(profiles, dict):
        return ["profiles must be an object"]
    issues: list[str] = []
    for pid, spec in profiles.items():
        if not config.profile_id_valid(pid):
            issues.append(f"{pid}: profile id 非法（安全段：字母数字开头，限 [A-Za-z0-9._-]）")
            continue
        if not isinstance(spec, dict):
            issues.append(f"{pid}: profile must be an object")
            continue
        unknown = set(spec) - _PROFILE_KEYS
        if unknown:
            issues.append(f"{pid}: 未知字段 {sorted(unknown)}（fail-closed 拒收）")
            continue
        if spec.get("kind") not in _PROFILE_KINDS:
            issues.append(f"{pid}: kind must be one of {list(_PROFILE_KINDS)}")
        models = spec.get("models")
        if not isinstance(models, list) or not models or \
                not all(isinstance(m, str) and m for m in models):
            issues.append(f"{pid}: models must be a non-empty list of strings")
        ref = spec.get("credential_ref")
        if ref is not None and not (isinstance(ref, str) and config.secret_ref_valid(ref)
                                    and ref.startswith("upstreams/")):
            # 安全评审 #7：凭据命名空间隔离——keys/ 是网关鉴权域，上游
            # credential_ref 不得指向（否则上游写路径可覆写鉴权槽位）
            issues.append(f"{pid}: credential_ref 必须为 null 或 upstreams/ 域的"
                          " secrets 相对名（keys/ 为网关鉴权域，禁止上游引用）")
        ingress = spec.get("ingress")
        if not isinstance(ingress, dict) or \
                not isinstance(ingress.get("openai"), bool) or \
                not isinstance(ingress.get("anthropic"), bool):
            issues.append(f"{pid}: ingress 必须含 openai/anthropic 两个布尔（接入端声明，不从端点推导）")
        if not isinstance(spec.get("enabled"), bool):
            issues.append(f"{pid}: enabled must be a boolean")
        if spec.get("source") not in _PROFILE_SOURCES:
            issues.append(f"{pid}: source must be one of {list(_PROFILE_SOURCES)}")
        if not isinstance(spec.get("default_route", False), bool):
            # 块7 O1 S5（D4）：可选 bool——缺省 false；非 bool fail-closed 拒收
            issues.append(f"{pid}: default_route must be a boolean")
        note = spec.get("note", "")
        if not isinstance(note, str):
            issues.append(f"{pid}: note must be a string")
    return issues

def _validate_bindings(bindings) -> list[str]:
    if not isinstance(bindings, dict):
        return ["bindings must be an object"]
    issues: list[str] = []
    for pid, spec in bindings.items():
        if not config.profile_id_valid(pid):
            issues.append(f"{pid}: binding id 非法（须与 profile id 一致）")
            continue
        if not isinstance(spec, dict):
            issues.append(f"{pid}: binding must be an object")
            continue
        unknown = set(spec) - _BINDING_KEYS
        if unknown:
            issues.append(f"{pid}: 未知字段 {sorted(unknown)}（fail-closed 拒收）")
            continue
        base = spec.get("openai_base_url")
        if not isinstance(base, str) or not (base.startswith("http://") or base.startswith("https://")):
            issues.append(f"{pid}: openai_base_url must start with http:// or https://")
        anth = spec.get("anthropic_base_url")
        if anth is not None and not (isinstance(anth, str) and
                                     (anth.startswith("http://") or anth.startswith("https://"))):
            issues.append(f"{pid}: anthropic_base_url 缺省或 http(s)（双端点直通声明）")
        # Q03 #21 契约①：anthropic_auth 枚举（缺省 x-api-key=现行为）
        if spec.get("anthropic_auth") is not None:
            try:
                cloud_mod.normalise_anthropic_auth(spec.get("anthropic_auth"))
            except ValueError as exc:
                issues.append(f"{pid}: {exc}")
        if spec.get("host_scope") != "this-host":
            issues.append(f'{pid}: host_scope must be "this-host"（bindings 机器绑定）')
    return issues

def _extract_profile_key_channel(specs: dict) -> tuple[dict, dict[str, str], list[str]]:
    """write-only key 通道（A2 同则，与 /admin/keys 一致）——输入契约携带明文
    key，落盘只存 ref，明文进 secrets/upstreams/<pid>；CAS 先行、落盘在后，
    409 零副作用。单域 PUT /admin/profiles 与组合提交 /admin/config 共用
    （块1 T2）。调用方保证 specs 是 dict。返回 (stripped, keys_in, issues)。"""
    keys_in: dict[str, str] = {}
    issues: list[str] = []
    stripped: dict = {}
    for pid, spec in specs.items():
        if isinstance(spec, dict) and "key" in spec:
            k = spec.pop("key")
            if not isinstance(k, str) or not k or \
                    any(ord(c) < 32 or ord(c) == 127 for c in k):
                # 安全评审 #7-5：明文进 Authorization 头——空值与
                # 控制字符（含 CRLF 头注入形）写通道 fail-closed；
                # 错误信息只述形状不回显值本身。
                issues.append(f"{pid}: key 必须为不含控制字符的非空字符串（write-only 通道）")
                continue
            ref = spec.get("credential_ref")
            if ref is not None and ref != f"upstreams/{pid}":
                # key 通道只写本条目派生槽位；显式他指 ref 并存 → fail-closed
                issues.append(f"{pid}: key 与他指 credential_ref 不得并存")
                continue
            keys_in[pid] = k
            spec["credential_ref"] = f"upstreams/{pid}"
        stripped[pid] = spec
    return stripped, keys_in, issues

def _valid_key_name(name) -> bool:
    """P2（D1）：key 名称 1-100 字符、无控制字符（IF key_store 词族）。"""
    return (isinstance(name, str) and 0 < len(name) <= 100
            and not any(ord(c) < 32 or ord(c) == 127 for c in name))

def _parse_expires_at(value) -> datetime | None:
    """ISO 8601 且须 timezone-aware；不可解析返回 None（数据面按 fail-closed 处置）。"""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None

def _key_effective(e: dict) -> bool:
    """终审 I-D：该 key 此刻能否真实通过数据面闸（判据与 _handle_inference 逐字同源：
    停用 / 过期 / 过期时间非法（fail-closed）都算无效）。"""
    if e.get("enabled") is False:
        return False
    exp = _parse_expires_at(e.get("expires_at"))
    if exp is None and e.get("expires_at") is not None:
        return False
    if exp is not None and exp <= datetime.now(timezone.utc):
        return False
    return True


def _validate_keys(keys) -> list[str]:
    if not isinstance(keys, list):
        return ["keys must be a list"]
    issues: list[str] = []
    for i, entry in enumerate(keys):
        if not isinstance(entry, dict):
            issues.append(f"keys[{i}]: entry must be an object")
            continue
        if not isinstance(entry.get("id"), str) or not entry["id"]:
            issues.append(f"keys[{i}]: id must be a non-empty string")
        elif not config.profile_id_valid(entry["id"]):
            # 安全评审 #8：id 派生 secrets 槽位 keys/<id>——必须是单安全段
            #（拒嵌套/穿越/带空白 id，防 500 与越界槽位）
            issues.append(f"keys[{i}]: id 必须是单安全段"
                          "（字母数字开头，限 [A-Za-z0-9._-]）")
        if not isinstance(entry.get("key"), str) or not entry["key"]:
            issues.append(f"keys[{i}]: key must be a non-empty string")
        name = entry.get("name")
        if name is not None and not _valid_key_name(name):
            issues.append(f"keys[{i}]: name must be a string of 1-100 chars without control characters")
        if entry.get("expires_at") is not None and _parse_expires_at(entry.get("expires_at")) is None:
            issues.append(f"keys[{i}]: expires_at must be a timezone-aware ISO 8601 datetime")
        enabled = entry.get("enabled")
        if enabled is not None and not isinstance(enabled, bool):
            issues.append(f"keys[{i}]: enabled must be a boolean")
    return issues


# ---------------------------------------------------------------------------
# S2 跨机配置导入差异预览（FR-25/AC-25；s2-diff-preview-design.md v1.2 六钉
# +两链实现期澄清）。受保护零写端点的纯函数核+内存标识表；HTTP 壳在
# server.py do_POST（契约提取只扫该处路由字面，S2-P4）。锁外解析校验
# （S2-P3：413 按解析后 file_raw UTF-8 字节判，不按 Content-Length——
# JSON 转义膨胀不可作准），锁内读基线+分组+标识。

IMPORT_PREVIEW_LIMITS = {
    "max_bytes": 1_048_576,   # 与 S1 导出限值同源
    "max_entries": 500,
    "ttl_seconds": 900,       # 15 分钟；重启失效=进程内表随实例生灭
    "capacity": 256,          # 标识表容量上限（惰性清理+逐最旧，S2-P4）
}
_IMPORT_FILE_TOP_KEYS = {"atlasfabric_profile_export", "schema_version",
                         "source_version", "exported_at", "profiles"}
_IMPORT_ENTRY_KEYS = {"id", "kind", "models"}
_PREVIEW_GROUPS = ("added", "identical", "conflict", "blocked", "local_only")
# 组×允许 action 小表（S2-P2：静态归属+行级可行性；keep=显式保留本机）
_PREVIEW_ACTION_GROUPS = {
    "add": {"added"},
    "keep": {"conflict", "blocked"},
    "rename": {"added", "conflict", "blocked"},
    "replace": {"conflict"},
}


class ImportPreviewStore:
    """preview_id → 权威对账记录（仅内存；重启即失效=新实例新表）。
    值存完整服务端最终变更集+四域基线——S3 apply 仅凭 preview_id 取用，
    禁信前端回传 changeset（整体层实现期澄清③）。config_version 字符串
    只含四域 revision 数字，内容摘要分字段存（同澄清③）。"""

    def __init__(self, ttl_seconds: float = IMPORT_PREVIEW_LIMITS["ttl_seconds"],
                 capacity: int = IMPORT_PREVIEW_LIMITS["capacity"]):
        self._ttl = float(ttl_seconds)
        self._cap = int(capacity)
        self._data: dict[str, tuple[float, dict]] = {}

    @property
    def ttl_seconds(self) -> float:
        return self._ttl

    def _prune(self, now: float) -> None:
        stale = [k for k, (exp, _) in self._data.items() if exp <= now]
        for k in stale:
            del self._data[k]

    def put(self, value: dict) -> str:
        now = time.monotonic()
        self._prune(now)
        while len(self._data) >= self._cap:
            oldest = min(self._data, key=lambda k: self._data[k][0])
            del self._data[oldest]
        pid = "pv-" + secrets.token_hex(12)
        self._data[pid] = (now + self._ttl, value)
        return pid

    def peek(self, pid: str):
        now = time.monotonic()
        self._prune(now)
        rec = self._data.get(pid)
        return rec[1] if rec is not None else None

    def __len__(self) -> int:
        self._prune(time.monotonic())
        return len(self._data)


def _reject_dup_keys(pairs):
    """object_pairs_hook：重复对象键 fail-closed（浏览器 JSON.parse 会静默
    覆盖，服务端必须对原始文本执行相同校验——phase-5 §S1 文件定形）。"""
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"重复对象键 {k!r}（fail-closed 拒收）")
        out[k] = v
    return out


def preview_parse(payload):
    """锁外解析+文件校验（S2-P3：先于任何本机配置读取/取锁）。
    返回 (code, value, file_sha256)：code=200 时 value=parsed 文件对象；
    否则 value=错误体。J7 钉：400 首错格式={"error":"invalid_file",
    "issues":[<首错带字段路径>,...]}（沿用仓内 invalid_config+issues 惯例，
    UI 取 issues[0]）。"""
    if not isinstance(payload, dict):
        return 400, {"error": "invalid_file", "issues": ["请求体必须为对象"]}, None
    file_raw = payload.get("file_raw")
    if not isinstance(file_raw, str) or not file_raw:
        return 400, {"error": "invalid_file",
                     "issues": ["file_raw 必须为非空字符串"]}, None
    # ① 413 按解析后 file_raw 的 UTF-8 字节判（锁外）
    if len(file_raw.encode("utf-8")) > IMPORT_PREVIEW_LIMITS["max_bytes"]:
        return 413, {"error": "file_too_large",
                     "issues": [f"文件超过 {IMPORT_PREVIEW_LIMITS['max_bytes']} 字节上限"]}, None
    # ② 原始解析（重复对象键拒）+结构/字段/条目校验
    try:
        data = json.loads(file_raw, object_pairs_hook=_reject_dup_keys)
    except ValueError as exc:
        return 400, {"error": "invalid_file", "issues": [str(exc)]}, None
    if not isinstance(data, dict):
        return 400, {"error": "invalid_file", "issues": ["顶层必须为对象"]}, None
    unknown = set(data) - _IMPORT_FILE_TOP_KEYS
    if unknown:
        return 400, {"error": "invalid_file",
                     "issues": [f"未知顶层键 {sorted(unknown)}（fail-closed 拒收）"]}, None
    marker = data.get("atlasfabric_profile_export")
    if type(marker) is not int or marker != 1:
        # bool 是 int 子类——True 冒充 1 必须 type 级拒（整体层实现票顺手项）
        return 400, {"error": "invalid_file",
                     "issues": ["atlasfabric_profile_export 必须为 1"
                                "（旧名 atlasfabric_export 不受支持）"]}, None
    sv = data.get("schema_version")
    if type(sv) is not int or sv != 1:
        # 同 marker：bool 是 int 子类，type 级拒（整体层放行票顺手项①）
        return 400, {"error": "invalid_file",
                     "issues": ["未知 schema_version（本版仅支持 1）"]}, None
    for k in ("source_version", "exported_at"):
        if not isinstance(data.get(k), str) or not data[k]:
            return 400, {"error": "invalid_file",
                         "issues": [f"{k}: 必须为非空字符串（诊断字段）"]}, None
    profiles = data.get("profiles")
    if not isinstance(profiles, list) or not profiles:
        return 400, {"error": "invalid_file",
                     "issues": ["profiles: 必须为非空数组（空集拒）"]}, None
    if len(profiles) > IMPORT_PREVIEW_LIMITS["max_entries"]:
        return 400, {"error": "invalid_file",
                     "issues": [f"profiles: 条目数 {len(profiles)} 超上限 "
                                f"{IMPORT_PREVIEW_LIMITS['max_entries']}"]}, None
    seen: dict[str, int] = {}
    for i, entry in enumerate(profiles):
        if not isinstance(entry, dict):
            return 400, {"error": "invalid_file",
                         "issues": [f"profiles[{i}]: 必须为对象"]}, None
        unknown = set(entry) - _IMPORT_ENTRY_KEYS
        if unknown:
            return 400, {"error": "invalid_file",
                         "issues": [f"profiles[{i}]: 未知字段 {sorted(unknown)}"
                                    "（fail-closed 拒收）"]}, None
        pid = entry.get("id")
        if not isinstance(pid, str) or not config.profile_id_valid(pid):
            return 400, {"error": "invalid_file",
                         "issues": [f"profiles[{i}].id: 非法（安全段：字母数字开头，"
                                    "限 [A-Za-z0-9._-]）"]}, None
        folded = pid.lower()
        if folded in seen:
            return 400, {"error": "invalid_file",
                         "issues": [f"profiles[{i}].id: 与 profiles[{seen[folded]}].id "
                                    "大小写折叠重复"]}, None
        seen[folded] = i
        if entry.get("kind") not in _PROFILE_KINDS:
            return 400, {"error": "invalid_file",
                         "issues": [f"profiles[{i}].kind: must be one of "
                                    f"{list(_PROFILE_KINDS)}"]}, None
        models = entry.get("models")
        if not isinstance(models, list) or not models or \
                not all(isinstance(m, str) and m for m in models):
            return 400, {"error": "invalid_file",
                         "issues": [f"profiles[{i}].models: must be a non-empty "
                                    "list of strings"]}, None
        if len(set(models)) != len(models):
            return 400, {"error": "invalid_file",
                         "issues": [f"profiles[{i}].models: 条目内重复"
                                    "（S1 对齐 fail-closed）"]}, None
        if any(m.startswith("fabric-") for m in models):
            # R1（整体层实现票）：模型标识禁 fabric- 前缀——与 S1 客户端
            # 校验器同源（池命名空间保留，fail-closed）。
            return 400, {"error": "invalid_file",
                         "issues": [f"profiles[{i}].models: 模型标识禁 fabric- 前缀"
                                    "（池命名空间保留）"]}, None
    return 200, data, hashlib.sha256(file_raw.encode("utf-8")).hexdigest()


def _pool_refs(pools_view, pid: str, removed_models: set) -> list:
    """悬空依赖源（S2-P2 硬纠偏）：bindings 只绑 URL→profile ID（无 models
    字段，不引用模型）；真正引用模型的是 pools 中 kind=="profile" 候选
    （字段名 model，config.py 候选规范化同源）。启用中池（enabled）内启用中
    候选（cand.enabled 缺省 True=继承池）引用被删模型 → 阻断替换。"""
    refs = []
    for name, pool in (pools_view or {}).items():
        if not isinstance(pool, dict) or not pool.get("enabled"):
            continue
        for cand in pool.get("candidates") or []:
            if not isinstance(cand, dict):
                continue
            if cand.get("kind") == "profile" and cand.get("profile") == pid \
                    and cand.get("model") in removed_models \
                    and cand.get("enabled", True):
                refs.append({"pool": name, "candidate": cand.get("id"),
                             "model": cand.get("model")})
    return refs


def _completed_candidate(entry, local_spec=None):
    """本地补全（P3）：新增/改名=缺省合成（source=user/enabled=False/
    default_route=False/双 ingress=False/无凭据引用——J5 字段缺省不设键）；
    显式替换=本机对象浅拷贝只换 models——内存权威保留本机真实
    credential_ref（整体层澄清①：J5 不回显仅 UI 投影层，防 S3 apply
    覆盖丢凭据引用）。"""
    if local_spec is None:
        return {"kind": entry["kind"], "models": list(entry["models"]),
                "ingress": {"openai": False, "anthropic": False},
                "enabled": False, "source": "user", "default_route": False}
    spec = dict(local_spec)
    spec["models"] = list(entry["models"])
    return spec


def preview_compute(parsed, file_sha256, *, meta, integrity, local_profiles,
                    pools_view, bindings_view, keys_view, selections, store,
                    instance):
    """锁内计算（S2-P3）：409 完整性门→五组静态归属→selections 校验与
    处置→changeset+基线校验→标识落表。返回 (code, body)。基线漂移返回
    200+新代（S2-P5：preview 是只读重算，409 留给 S3 apply 锁内重验）。"""
    # 409 门：仅相关域（本实现读 profiles+bindings+pools）corrupted/
    # external_unversioned；unknown=文件未部署/无基线的正常态（S2-P1：不得
    # 挡死新实例）。（R4 顺手项：bindings 入门——changeset 核对引用面）
    gate_domains = ("profiles", "bindings", "pools")
    bad = {d: integrity.get(d) for d in gate_domains
           if integrity.get(d) in ("corrupted", "external_unversioned")}
    if bad:
        return 409, {"error": "integrity_degraded", "integrity": integrity}

    file_entries = {e["id"]: e for e in parsed["profiles"]}
    file_ids = set(file_entries)
    local_ids = set(local_profiles)

    # 五组静态唯一归属（S2-P2：条目落组与用户点击无关；仅比 id/kind/models）
    # R3①（整体层实现票）：identical 判定先于 builtin——受保护内置对象与本机
    # 同 kind/models 时属「无差异」而非 blocked（重复导入无差异语义优先）。
    groups = {g: [] for g in _PREVIEW_GROUPS}
    for pid in file_ids:
        entry = file_entries[pid]
        if pid not in local_ids:
            groups["added"].append(pid)
            continue
        spec = local_profiles[pid]
        if not isinstance(spec, dict):
            groups["blocked"].append(pid)
        elif spec.get("kind") == entry["kind"] \
                and list(spec.get("models") or []) == list(entry["models"]):
            groups["identical"].append(pid)   # 本机字段差异不计入（P2 口径）
        elif spec.get("source") == "builtin" or spec.get("kind") != entry["kind"]:
            groups["blocked"].append(pid)     # kind 不同/受保护内置=禁原位替换
        else:
            groups["conflict"].append(pid)
    groups["local_only"] = sorted(local_ids - file_ids)  # 不构成删除指令
    for g in _PREVIEW_GROUPS:
        groups[g].sort()

    # 行级影响与可行性（替换=只变 models，被删模型=本机有文件无）
    impacts: dict[str, dict] = {}
    for pid in groups["conflict"]:
        entry = file_entries[pid]
        removed = set(local_profiles[pid].get("models") or []) - set(entry["models"])
        refs = _pool_refs(pools_view, pid, removed) if removed else []
        impacts[pid] = {"default_action": "keep", "replace_allowed": not refs,
                        "pools_refs": refs}
    for pid in groups["blocked"]:
        impacts[pid] = {"default_action": "keep", "replace_allowed": False,
                        "pools_refs": []}

    # selections 校验（S2-P5 400 矩阵）+处置
    if selections is None:
        selections = []
    if not isinstance(selections, list):
        return 400, {"error": "invalid_file", "issues": ["selections: 必须为数组"]}
    seen_sel: set = set()
    rename_targets: set = set()
    renames: dict[str, str] = {}
    skipped_identical: list[str] = []
    for sel in selections:
        if not isinstance(sel, dict):
            return 400, {"error": "invalid_file",
                         "issues": ["selections[i]: 必须为对象"]}
        pid = sel.get("id")
        action = sel.get("action")
        if pid not in file_entries:
            return 400, {"error": "invalid_file",
                         "issues": [f"selections.id {pid!r}: 不在文件内"]}
        if pid in seen_sel:
            return 400, {"error": "invalid_file",
                         "issues": [f"selections: 重复选择 {pid}"]}
        seen_sel.add(pid)
        group = next((g for g in _PREVIEW_GROUPS if pid in groups[g]), None)
        if action not in _PREVIEW_ACTION_GROUPS or group not in _PREVIEW_ACTION_GROUPS[action]:
            return 400, {"error": "invalid_file",
                         "issues": [f"selections[{pid}].action {action!r}: "
                                    f"组 {group} 不允许该动作"]}
        if action == "replace" and not impacts[pid]["replace_allowed"]:
            return 400, {"error": "invalid_file",
                         "issues": [f"selections[{pid}].action replace: 存在启用中的"
                                    "池候选引用将被删除的模型（悬空依赖阻断）"]}
        if action == "rename":
            rid = sel.get("rename_to")
            if not isinstance(rid, str) or not config.profile_id_valid(rid):
                return 400, {"error": "invalid_file",
                             "issues": [f"selections[{pid}].rename_to: 非法 profile id"]}
            # R2（整体层实现票，AC-25a 尾段幂等规则）：rename_to 本机已存在且
            # kind/models 与源条目一致（非 builtin）→ 跳过不入 changeset
            # （重复预览幂等=无差异；撞不同内容才冲突）。phase-5 §AC-25a
            # 「使用已存在改名后对象的夹具按同一映射再次预览，应无差异」。
            hit = local_profiles.get(rid)
            if isinstance(hit, dict) and hit.get("source") != "builtin" \
                    and hit.get("kind") == file_entries[pid]["kind"] \
                    and list(hit.get("models") or []) == list(file_entries[pid]["models"]):
                skipped_identical.append(pid)
                rename_targets.add(rid)
                continue
            if rid.lower() in ({p.lower() for p in file_ids}
                               | {p.lower() for p in local_ids}
                               | {r.lower() for r in rename_targets}):
                return 400, {"error": "invalid_file",
                             "issues": [f"selections[{pid}].rename_to {rid}: "
                                        "与既有 id 大小写折叠冲突"]}
            rename_targets.add(rid)
            renames[pid] = rid
        elif sel.get("rename_to") is not None:
            return 400, {"error": "invalid_file",
                         "issues": [f"selections[{pid}]: 仅 rename 动作可带 rename_to"]}

    # changeset（内存权威对象：替换条目保留本机真实 credential_ref）
    changeset: dict[str, dict] = {}
    skipped_set = set(skipped_identical)
    for sel in selections:
        pid = sel["id"]
        if pid in skipped_set:
            continue   # R2：rename 幂等命中——目标已存在同内容，不入变更集
        action = sel["action"]
        entry = file_entries[pid]
        if action == "add":
            changeset[pid] = _completed_candidate(entry)
        elif action == "rename":
            changeset[renames[pid]] = _completed_candidate(entry)
        elif action == "replace":
            changeset[pid] = _completed_candidate(entry, local_profiles[pid])
        # keep → 显式保留本机，零变更
    target_map = dict(local_profiles)
    target_map.update(changeset)
    issues = _validate_profiles(target_map)
    if not issues:
        # R1（整体层实现票）：合并后全量图过命名空间/大小写互斥（fabric- 保留
        # 前缀+case collisions）——_validate_profiles 管不到跨条目歧义。
        amb = config.case_collisions(list(target_map))
        if amb:
            issues = [f"case collision: {a}" for a in amb]
        ns = _fabric_namespace_conflicts(target_map, "profile")
        if ns:
            issues = issues + list(ns)
    if issues:
        # 组装后过基线校验器 fail-closed（补全不得产出非法候选）
        return 400, {"error": "invalid_config", "issues": issues}
    differs = bool(changeset)

    # 标识落表（绑定完整四域基线；config_version 与内容摘要分字段存——澄清③）
    digests = {
        "profiles": config._content_digest(local_profiles),
        "bindings": config._content_digest(bindings_view),
        "keys": config._content_digest(keys_view),
        "pools": config._content_digest(pools_view),
    }
    preview_id = store.put({
        "file_sha256": file_sha256,
        "instance": instance,
        "config_version": meta["config_version"],
        "revisions": dict(meta["revisions"]),
        "digests": digests,
        "selections": selections,
        "changeset": changeset,
        "target_profiles": target_map,
    })
    body = {
        "preview_id": preview_id,
        "expires_in": int(store.ttl_seconds),
        "file_meta": {"file_sha256": file_sha256,
                      "exported_at": parsed["exported_at"],
                      "source_version": parsed["source_version"],
                      "entry_count": len(parsed["profiles"])},
        "target": {"instance": instance, "revisions": dict(meta["revisions"]),
                   "integrity": dict(integrity)},
        "groups": groups,
        "impacts": impacts,
        "changeset": changeset,
        "changeset_issues": [],
        "skipped_identical": sorted(skipped_identical),
        "differs": differs,
    }
    return 200, body
