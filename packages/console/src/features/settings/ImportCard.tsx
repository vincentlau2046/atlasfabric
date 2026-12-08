import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Button } from "@atlaswork/ui-kit";
import {
  applyImport,
  previewImport,
  type ApplyVerdict,
  type ImportDomain,
  type ImportObservabilityPreview,
  type ImportPacksPreview,
  type ImportPreview,
} from "../../api/af/import";
import { ApiError } from "../../api/client";
import "../packs/packs.css";
import "./settings.css";

/* 0.1.6 显式导入卡（共享组件）——设置页岛（SettingsPanel）与产品设置路由
 * （SettingsPage）双挂载。语义（delivery §5 + 终审修复）：
 * - 只读预览（响应无密钥值）→ 显式确认 → 写入 upstreams；
 * - 冲突清单显式呈现、不自动重试；覆盖导入仅 upstream 冲突可选；
 *   引擎模型冲突 fail-closed 不可旁路；
 * - 无效 provider（无 base/无模型/密钥引用不可解析）显示清单且禁用导入
 *   （网关侧同样拒写，双重 fail-closed）；
 * - 确认绑定预览指纹（expected_fingerprint，I7）：路径再编辑即作废预览，
 *   过期指纹由网关 400 拒写。
 * 0.1.8 ④：三域选择（配置 / 观测数据 / 已装能力包）。观测域为聚合摘要
 * （metadata-only，不搬原始行）；包域为清单 + AF catalog 比对 guidance
 * （不搬权重、不写引擎/密钥）。域切换即作废既有预览/裁决（I7 同型失效）；
 * 观测/包域无冲突语义，不渲染覆盖导入。 */

const IMPORT_DOMAINS: Array<{ id: ImportDomain; label: string }> = [
  { id: "config", label: "配置" },
  { id: "observability", label: "观测数据" },
  { id: "packs", label: "已装能力包" },
];

const DOMAIN_HINTS: Record<ImportDomain, string> = {
  config:
    "输入 InferFabric 配置根目录路径（含 cloud_provider.yaml 与 security.db），" +
    "先预览候选 upstream 与冲突，确认后写入 AF upstreams。密钥明文不可迁移（IF 仅存摘要）。",
  observability:
    "输入 InferFabric 根目录路径，预览观测数据聚合（请求日志/功耗/token 统计 + 密钥元数据），" +
    "确认后写入 AF 观测台账。仅聚合元数据（metadata-only），不搬原始行。",
  packs:
    "输入 InferFabric 根目录路径，预览已装能力包清单（packs/state.json）与 AF catalog 比对，" +
    "确认后写入 AF 包清单台账。仅记录（不搬权重、不写引擎/密钥）。",
};

function errMessage(err: unknown): string {
  if (!(err instanceof ApiError)) {
    const e = err as Error;
    return e?.message ? String(e.message) : String(err);
  }
  try {
    const raw = JSON.parse(err.body ?? "") as unknown;
    if (raw !== null && typeof raw === "object") {
      const o = raw as Record<string, unknown>;
      if (typeof o.error === "string" && o.error) return o.error;
      if (typeof o.message === "string" && o.message) return o.message;
    }
  } catch { /* 非 JSON body：回退原文 */ }
  return err.message.replace(/^API \d+:\s*/, "");
}

function isConfigPreview(p: unknown): p is ImportPreview {
  return !!p && typeof p === "object" && "upstreams" in p;
}

function isPacksPreview(p: unknown): p is ImportPacksPreview {
  return !!p && typeof p === "object" && "packs" in p;
}

function StatusBadge({ status }: { status: string }) {
  const ok = status === "installed" || status === "ready";
  return <span className={`af-badge${ok ? " af-badge--ok" : ""}`}>{status}</span>;
}

export function ImportCard() {
  const qc = useQueryClient();
  const [importDomain, setImportDomain] = useState<ImportDomain>("config");
  const [importPath, setImportPath] = useState("");
  const [importPreview, setImportPreview] = useState<ImportPreview | ImportObservabilityPreview | ImportPacksPreview | null>(null);
  const [importPreviewErr, setImportPreviewErr] = useState<string | null>(null);
  const [importBusy, setImportBusy] = useState<"" | "preview" | "apply">("");
  const [importVerdict, setImportVerdict] = useState<ApplyVerdict | null>(null);
  // 终审 I15：来源机器标注（操作者声明，快照无主机名）——引擎条目 note 标注用；
  // 留空不提交（不伪造来源）。不属于源内容，不改预览失效。
  const [sourceHost, setSourceHost] = useState("");
  // 终审 I4：在途请求序号——路径/域切换即作废，迟到的 preview/apply 响应不得回填
  const seqRef = useRef(0);

  async function runImportPreview() {
    if (!importPath.trim() || importBusy) return;
    const seq = ++seqRef.current;
    setImportBusy("preview");
    setImportVerdict(null);
    setImportPreviewErr(null);
    try {
      const out = await previewImport(importPath.trim(), importDomain);
      if (seq !== seqRef.current) return;   // 竞态：响应落在失效之后
      setImportPreview(out);
    } catch (err) {
      if (seq !== seqRef.current) return;
      setImportPreview(null);   // 失败不留旧预览
      setImportPreviewErr(errMessage(err));
    } finally {
      if (seq === seqRef.current) setImportBusy("");
    }
  }

  async function runImportApply(overwrite: boolean) {
    if (importBusy) return;
    const seq = ++seqRef.current;
    setImportBusy("apply");
    try {
      const v = await applyImport(importPath.trim(), overwrite, importPreview?.source_fingerprint,
        importDomain, sourceHost.trim() || undefined);
      if (seq !== seqRef.current) return;   // 竞态：裁决落在失效之后
      setImportVerdict(v);
      if (v.ok && importDomain === "config") {
        await qc.invalidateQueries({ queryKey: ["af-upstreams"] });
      }
    } finally {
      if (seq === seqRef.current) setImportBusy("");
    }
  }

  function invalidatePreview() {
    // 路径再编辑 / 域切换 = 预览与裁决全部作废（I7 UI 侧失效 + 终审 I4 竞态守卫）
    seqRef.current += 1;
    if (importPreview || importVerdict || importPreviewErr) {
      setImportPreview(null);
      setImportVerdict(null);
      setImportPreviewErr(null);
    }
  }

  function onPathChange(v: string) {
    setImportPath(v);
    invalidatePreview();
  }

  function onDomainChange(d: ImportDomain) {
    if (d === importDomain) return;
    setImportDomain(d);
    invalidatePreview();
  }

  const p = importPreview;
  const hasInvalid = isConfigPreview(p) && (p.invalid?.length ?? 0) > 0;
  const appliedCopy = (v: Extract<ApplyVerdict, { ok: true }>): string => {
    if (v.status === "noop") return "源未变化 — 已是最新（无副本写入）";
    if (importDomain === "observability") return "已写入观测数据台账（metadata-only，不搬原始行）";
    if (importDomain === "packs") return "已写入已装包清单台账（不搬权重、不写引擎/密钥）";
    return `已导入：${v.imported.join("、") || "（无变更）"} — 密钥不可迁移，请在 AF 重新发放`;
  };
  return (
    <>
      <div className="af-set__seg" role="group" aria-label="导入域">
        {IMPORT_DOMAINS.map((d) => (
          <button key={d.id} type="button" className="af-set__segbtn"
            aria-pressed={importDomain === d.id}
            onClick={() => onDomainChange(d.id)}>{d.label}</button>
        ))}
      </div>
      <p className="af-packs__hint">{DOMAIN_HINTS[importDomain]}</p>
      <div className="af-set__pwrow">
        <input className="af-packs__input" aria-label="IF 配置根路径"
          placeholder="/path/to/inferfabric 配置根目录"
          value={importPath} onChange={(e) => onPathChange(e.target.value)} />
        <Button variant="ghost" disabled={!importPath.trim() || importBusy !== ""}
          onClick={() => void runImportPreview()}>预览</Button>
      </div>
      {importPreviewErr && (
        <p className="af-packs__note" role="status">预览失败：{importPreviewErr}</p>
      )}
      {p && isConfigPreview(p) && (
        <>
          <p className="af-packs__hint">
            候选 {p.upstreams.length} 个 upstream · 冲突 {p.conflicts.length} ·
            {(p.skipped?.length ?? 0) > 0 ? ` 停用 ${p.skipped?.length}（IF 侧 enabled:false）·` : ""}
            密钥 {p.keys.count} 把（不可迁移）
          </p>
          <table className="af-set__import">
            <tbody>
              {p.upstreams.map((u) => (
                <tr key={u.name}>
                  <td>{u.name}</td>
                  <td className="af-packs__mono">{u.base_url}</td>
                  <td>{u.models.length} 模型</td>
                  <td>{u.has_key
                    ? <span className="af-badge af-badge--ok">有密钥</span>
                    : <span className="af-badge">无密钥</span>}</td>
                  {/* 终审 I15：导入决策字段显式呈现（分类/默认开关/anthropic 声明）；
                      自动评审 #9：开关如实报告落盘后状态（预览行 enabled，overwrite
                      保留管理员态时非分类默认），缺省回退分类默认（旧预览载荷兼容） */}
                  <td data-testid={`imp-cat-${u.name}`}>{(() => {
                    const postEnabled = typeof u.enabled === "boolean"
                      ? u.enabled : u.category !== "engine";
                    return u.category === "engine"
                      ? <span className="af-badge">引擎 · 导入后{postEnabled ? "启用" : "停用"}</span>
                      : <span className={postEnabled ? "af-badge af-badge--ok" : "af-badge"}>云 · 导入后{postEnabled ? "启用" : "停用"}</span>;
                  })()}</td>
                  <td data-testid={`imp-anth-${u.name}`}>{u.ingress_anthropic === false
                    ? <span className="af-badge">anthropic 关闭</span>
                    : <span className="af-badge">{u.anthropic_mode === "passthrough"
                      ? `anthropic 直通 ${u.anthropic_base_url ?? ""}`
                      : "anthropic 桥接"}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {p.unparseable.length > 0 && (
            <p className="af-packs__note" role="status">
              源不可解析：{p.unparseable.map((u) => `${u.file}（${u.error}）`).join("；")}
            </p>
          )}
          {hasInvalid && (
            <p className="af-packs__note" role="status">
              无效 provider（导入拒写）：{p.invalid?.map((i) => `${i.name}（${i.reason}）`).join("；")}
            </p>
          )}
          <div className="af-wiz__actions">
            <input className="af-packs__input" aria-label="来源机器标注（可选）"
              placeholder="来源机器标注（可选，引擎条目备注用）"
              value={sourceHost} onChange={(e) => setSourceHost(e.target.value)} />
            <Button variant="primary" disabled={importBusy !== "" || hasInvalid}
              onClick={() => void runImportApply(false)}>确认导入</Button>
            {hasInvalid && <span className="af-packs__hint">含无效 provider — 修复源后重新预览</span>}
          </div>
        </>
      )}
      {p && !isConfigPreview(p) && !isPacksPreview(p) && (() => {
        const o = p as ImportObservabilityPreview;
        const rl = o.request_log;
        return (
          <>
            <p className="af-packs__hint">
              {rl
                ? <>请求 {rl.rows} 条 · {rl.first_ts ?? "—"} → {rl.last_ts ?? "—"}{rl.truncated ? " · 模型聚合已截断" : ""}</>
                : "请求日志源缺席（无请求历史可聚合）"}
              {o.power ? ` · 功耗样本 设备 ${o.power.device_rows} / GPU ${o.power.gpu_rows}` : ""}
              {o.token_stats ? ` · token 统计 ${o.token_stats.sources.length} 源 ${o.token_stats.days} 天` : ""}
              · 密钥 {o.security.count} 把（不可迁移）
            </p>
            {rl && (
              <table className="af-set__import">
                <tbody>
                  {rl.models.map((m) => (
                    <tr key={m.model}>
                      <td>{m.model}</td>
                      <td>{m.requests} 请求</td>
                      <td>入 {m.tokens_in}（缓存 {m.tokens_in_cached}）</td>
                      <td>出 {m.tokens_out}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {o.partial.length > 0 && (
              <p className="af-packs__note" role="status">
                部分源成员读取降级：{o.partial.join("；")}
              </p>
            )}
            <div className="af-wiz__actions">
              <Button variant="primary" disabled={importBusy !== ""}
                onClick={() => void runImportApply(false)}>确认导入</Button>
            </div>
          </>
        );
      })()}
      {p && isPacksPreview(p) && (
        <>
          <p className="af-packs__hint">已装 {p.packs.length} 个能力包 · catalog 比对 {p.catalog_match.length} 项</p>
          <table className="af-set__import">
            <tbody>
              {p.packs.map((pk) => (
                <tr key={pk.pack_id}>
                  <td>{pk.pack_id}</td>
                  <td>{pk.pack_version ?? "—"}</td>
                  <td><StatusBadge status={pk.status} /></td>
                  <td>{pk.error
                    ? <span className="af-packs__hint">{pk.error}</span>
                    : (pk.installed_at ?? "")}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <ul className="af-packs__hint">
            {p.catalog_match.map((m) => (
              <li key={m.pack_id}>{m.pack_id}：{m.guidance}</li>
            ))}
          </ul>
          <div className="af-wiz__actions">
            <Button variant="primary" disabled={importBusy !== ""}
              onClick={() => void runImportApply(false)}>确认导入</Button>
          </div>
        </>
      )}
      {importVerdict?.ok && (
        <p className="af-packs__note" role="status">{appliedCopy(importVerdict)}</p>
      )}
      {importVerdict && !importVerdict.ok && importVerdict.kind === "conflict" && (
        <>
          <p className="af-packs__note" role="status">存在冲突 — 已停止，不自动重试：</p>
          <ul className="af-packs__hint">
            {importVerdict.conflicts.map((c, i) => (
              <li key={`${c.name}-${i}`}><strong>{c.name}</strong>（{c.kind}）：{c.reason}</li>
            ))}
          </ul>
          {importVerdict.conflicts.every((c) => c.kind === "upstream") ? (
            <div className="af-wiz__actions">
              <Button variant="primary" disabled={importBusy !== ""}
                onClick={() => void runImportApply(true)}>覆盖导入</Button>
            </div>
          ) : (
            <p className="af-packs__hint">含引擎模型冲突 — 覆盖导入不可旁路（fail-closed）。</p>
          )}
        </>
      )}
      {importVerdict && !importVerdict.ok && importVerdict.kind !== "conflict" && (
        <p className="af-packs__note" role="status">导入失败：{importVerdict.message}</p>
      )}
    </>
  );
}
