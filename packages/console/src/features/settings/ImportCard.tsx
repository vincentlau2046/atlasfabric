import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@atlaswork/ui-kit";
import { applyImport, previewImport, type ApplyVerdict, type ImportPreview } from "../../api/af/import";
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
 *   过期指纹由网关 400 拒写。 */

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

export function ImportCard() {
  const qc = useQueryClient();
  const [importPath, setImportPath] = useState("");
  const [importPreview, setImportPreview] = useState<ImportPreview | null>(null);
  const [importPreviewErr, setImportPreviewErr] = useState<string | null>(null);
  const [importBusy, setImportBusy] = useState<"" | "preview" | "apply">("");
  const [importVerdict, setImportVerdict] = useState<ApplyVerdict | null>(null);

  async function runImportPreview() {
    if (!importPath.trim() || importBusy) return;
    setImportBusy("preview");
    setImportVerdict(null);
    setImportPreviewErr(null);
    try {
      setImportPreview(await previewImport(importPath.trim()));
    } catch (err) {
      setImportPreview(null);   // 失败不留旧预览
      setImportPreviewErr(errMessage(err));
    } finally {
      setImportBusy("");
    }
  }

  async function runImportApply(overwrite: boolean) {
    if (importBusy) return;
    setImportBusy("apply");
    try {
      const v = await applyImport(importPath.trim(), overwrite, importPreview?.source_fingerprint);
      setImportVerdict(v);
      if (v.ok) await qc.invalidateQueries({ queryKey: ["af-upstreams"] });
    } finally {
      setImportBusy("");
    }
  }

  function onPathChange(v: string) {
    setImportPath(v);
    // 路径即源：再编辑 = 预览与裁决全部作废（I7 UI 侧失效）
    if (importPreview || importVerdict || importPreviewErr) {
      setImportPreview(null);
      setImportVerdict(null);
      setImportPreviewErr(null);
    }
  }

  const p = importPreview;
  const hasInvalid = (p?.invalid?.length ?? 0) > 0;
  return (
    <>
      <p className="af-packs__hint">
        输入 InferFabric 配置根目录路径（含 cloud_provider.yaml 与 security.db），
        先预览候选 upstream 与冲突，确认后写入 AF upstreams。密钥明文不可迁移（IF 仅存摘要）。
      </p>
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
      {p && (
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
            <Button variant="primary" disabled={importBusy !== "" || hasInvalid}
              onClick={() => void runImportApply(false)}>确认导入</Button>
            {hasInvalid && <span className="af-packs__hint">含无效 provider — 修复源后重新预览</span>}
          </div>
        </>
      )}
      {importVerdict?.ok && (
        <p className="af-packs__note" role="status">
          {importVerdict.status === "applied"
            ? `已导入：${importVerdict.imported.join("、") || "（无变更）"} — 密钥不可迁移，请在 AF 重新发放`
            : "源未变化 — 已是最新（无副本写入）"}
        </p>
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
