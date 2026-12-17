"""security_handlers — 鉴权/密钥/导入域 Handler 方法（Q12 T1 第 2 步，0.1.47 工单 39cc）。

从 server.py 逐字搬移（parity-only）：SecurityHandlersMixin
_security_append_key/_security_write_policy/_handle_security_status/
_handle_security_enable/_handle_security_create_key/_handle_security_revoke/
_import_source_of/_import_domain_of/_handle_import_preview/_handle_import_apply
——经 `self.deps.*` 访问 make_server 闭包局部态（ServerDeps 纯前缀注入，
同 cloud_handlers/pools_http/config_handlers 先例）。

依赖纪律：本模块禁反向 import server（server → 本模块单向）。
"""
from __future__ import annotations

import json
import re
import secrets
from pathlib import Path  # _handle_import_preview 随迁引用
  # _handle_security_create_key 随迁引用（token_hex）

from . import config
from . import importer as importer_mod  # 导入面随迁引用
from .config_handlers import _key_effective, _parse_expires_at, _valid_key_name


class SecurityHandlersMixin:
    """鉴权/密钥/导入域 Handler 方法（逐字搬移+deps 注入前缀改写）。"""

    def _security_append_key(self, entry: dict, value: str) -> None:
        # A2：值外移 secrets/keys/<id>（0600），条目只存 ref + 识别摘要；
        # keys.json CAS 读-追加-写（进程锁内三着重试；单写者回环，冲突即退避）
        ref = f"keys/{entry['id']}"
        config.write_secret(self.deps.root, ref, value)
        stored = {k: v for k, v in entry.items()
                  if k not in ("key", "ref", "key_digest")}
        stored["ref"] = ref
        stored["key_digest"] = config.key_digest(value)
        for _ in range(3):
            view = config.read_keys(self.deps.root)
            try:
                config.write_keys(self.deps.root, list(view["keys"]) + [stored], view["revision"])
                return
            except config.RevisionConflict:
                continue
        raise RuntimeError("keys CAS contention")

    def _security_write_policy(self, policy: str) -> None:
        for _ in range(3):
            view = config.read_security(self.deps.root)
            try:
                config.write_security(self.deps.root, {"policy": policy}, view["revision"])
                return
            except config.RevisionConflict:
                continue
        raise RuntimeError("security CAS contention")

    def _handle_security_status(self) -> None:
        policy = config.read_security(self.deps.root)["security"].get("policy")
        keys = config.read_keys(self.deps.root).get("keys", [])
        self._json(200, {
            "active": policy is not None,
            "policy": policy,
            # 终审 I-D：null≡all（fail-closed）——enforced 语义对齐数据面实际
            # 行为（sec_policy != "off" 即强制），只有显式 off 才是免密。
            "enforced": policy != "off",
            "key_count": len(keys),
            "effective_keys": sum(1 for e in keys if _key_effective(e)),
            "password_set": False,  # D6：口令/会话套件裁掉（回环威胁模型）
            "keys": [{"id": e.get("id"), "name": e.get("name"),
                      "created_at": e.get("created_at")} for e in keys],
        })

    def _handle_security_enable(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        enforce = payload.get("enforce")
        if not isinstance(enforce, bool):
            self._json(400, {"error": "invalid request"})
            return
        key_name = payload.get("key_name")
        if key_name is not None and not _valid_key_name(key_name):
            self._json(400, {"error": "invalid key name"})
            return
        issued = None
        if enforce:
            if not config.read_keys(self.deps.root).get("keys"):
                issued = "sk-af-" + secrets.token_urlsafe(32)
                self._security_append_key({"id": secrets.token_hex(16),
                                           "name": key_name or "default",
                                           "created_at": config.now_iso()},
                                          issued)
            self._security_write_policy("all")
        else:
            self._security_write_policy("off")
        headers = {"Cache-Control": "no-store"} if issued else None
        self._json(200, {"status": "ok", "policy": "all" if enforce else "off",
                         "enforced": enforce, "key": issued}, headers=headers)

    def _handle_security_create_key(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        name = payload.get("name") or "default"
        if not _valid_key_name(name):
            self._json(400, {"error": "invalid key name"})
            return
        if any(e.get("name") == name for e in config.read_keys(self.deps.root).get("keys", [])):
            self._json(400, {"error": "key name already exists"})
            return
        key = "sk-af-" + secrets.token_urlsafe(32)
        self._security_append_key({"id": secrets.token_hex(16), "name": name,
                                   "created_at": config.now_iso()}, key)
        self._json(200, {"status": "ok", "key": key, "name": name},
                   headers={"Cache-Control": "no-store"})

    def _handle_security_revoke(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        kid = payload.get("id")
        if not isinstance(kid, str) or not kid:
            self._json(400, {"error": "invalid request"})
            return
        for _ in range(3):
            view = config.read_keys(self.deps.root)
            keys = view["keys"]
            if not any(e.get("id") == kid for e in keys):
                self._json(404, {"error": f"key {kid} 不存在"})
                return
            try:
                config.write_keys(self.deps.root, [e for e in keys if e.get("id") != kid],
                                  view["revision"])
                # 安全评审 #4：吊销即清明文槽位（ref 与 id 一一对应，余下
                # 条目不再引用）；kid 先过安全段校验再拼路径（不可穿越）。
                if config.secret_ref_valid(f"keys/{kid}"):
                    try:
                        (self.deps.root / "secrets" / "keys" / kid).unlink(missing_ok=True)
                    except OSError:
                        pass  # 残留不构成鉴权面（无条目引用）；全量替换兜底
                self._json(200, {"status": "ok"})
                return
            except config.RevisionConflict:
                continue
        raise RuntimeError("keys CAS contention")


    def _import_source_of(self, payload) -> str | None:
        source = payload.get("source_path")
        if not isinstance(source, str) or not source:
            self._json(400, {"error": "invalid_import_source",
                             "detail": "source_path 必须是非空字符串"})
            return None
        return source

    def _import_domain_of(self, payload) -> str | None:
        """可选 domain 字段：缺省 config（0.1.6 契约不变）；未知值 → None（400）。"""
        domain = payload.get("domain", "config")
        if domain not in importer_mod.IMPORT_DOMAINS:
            self._json(400, {"error": "invalid_import_domain",
                             "detail": f"domain 须为 {'/'.join(importer_mod.IMPORT_DOMAINS)}"})
            return None
        return domain

    def _handle_import_preview(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        source = self._import_source_of(payload)
        if source is None:
            return
        domain = self._import_domain_of(payload)
        if domain is None:
            return
        try:
            if domain == "observability":
                out = importer_mod.preview_observability(self.deps.root, Path(source))
            elif domain == "packs":
                out = importer_mod.preview_packs(self.deps.root, Path(source))
            else:
                out = importer_mod.preview(self.deps.root, source)
        except importer_mod.ImportSourceError as exc:
            self._json(400, {"error": "invalid_import_source",
                             "detail": str(exc)})
            return
        # 预览派生自含密钥的源文件：响应已剥值，仍按敏感面禁缓存
        self._json(200, out, headers={"Cache-Control": "no-store"})

    def _handle_import_apply(self, body: bytes) -> None:
        payload = self._cloud_parse(body)
        if payload is None:
            self._json(400, {"error": "invalid_json"})
            return
        source = self._import_source_of(payload)
        if source is None:
            return
        domain = self._import_domain_of(payload)
        if domain is None:
            return
        confirmed = payload.get("confirmed", False)
        overwrite = payload.get("overwrite", False)
        expected_fp = payload.get("expected_fingerprint")
        # B 导入分类：source_host 操作者声明来源机器（快照无主机名），
        # 仅作引擎条目 note 标注——限定安全字符，防控制字符注入台账。
        source_host = payload.get("source_host")
        if not isinstance(confirmed, bool) or not isinstance(overwrite, bool) \
                or not (expected_fp is None or isinstance(expected_fp, str)) \
                or not (source_host is None
                        or (isinstance(source_host, str) and source_host
                            and len(source_host) <= 100
                            and all(ord(c) >= 32 for c in source_host))):
            self._json(400, {"error": "invalid request"})
            return
        try:
            if domain == "observability":
                # metadata-only：无 overwrite/冲突语义（传入值忽略）
                out = importer_mod.apply_observability(
                    self.deps.root, Path(source), confirmed=confirmed,
                    expected_fingerprint=expected_fp)
            elif domain == "packs":
                out = importer_mod.apply_packs(
                    self.deps.root, Path(source), confirmed=confirmed,
                    expected_fingerprint=expected_fp)
            else:
                out = importer_mod.apply(self.deps.root, source, confirmed=confirmed,
                                         overwrite=overwrite,
                                         expected_fingerprint=expected_fp,
                                         source_host=source_host)
        except importer_mod.ImportConfirmationRequired:
            self._json(400, {"error": "confirmation_required"})
            return
        except importer_mod.ImportSourceError as exc:
            self._json(400, {"error": "invalid_import_source",
                             "detail": str(exc)})
            return
        except importer_mod.ImportConflict as exc:
            self._json(409, {"error": "import_conflict",
                             "conflicts": exc.conflicts})
            return
        self._json(200, out, headers={"Cache-Control": "no-store"})

    # ---------- P3 能力包：/admin/packs/*（console schema.ts 契约） ----------
