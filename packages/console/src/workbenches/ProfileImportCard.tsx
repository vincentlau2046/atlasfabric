// S2（FR-25/AC-25/AC-25a）：profile 导入向导——文件选择→客户端预检（S1
// validateProfileExportFile 复用，预检失败不触网）→POST /admin/config/import/
// preview（受保护零写端点）→五组静态归属渲染→逐条选择（每次变更重发预览，
// 递增 seq 序号闸丢弃迟到响应——整体层澄清②：不取 useSaveGuard 锁，锁键留
// S3 apply）→确认行（对账四元组并排+J6 勾认）。零写入：提交按钮仅当
// differs 且有效标识可用，本版应用链路随 S3 交付（点击仅提示）。
// 失效三语义：换文件（重置空选择+自动重预览）/目标 revision 变化（轮询）/
// expires_in 过期 → 显式「预览已失效」并禁用提交。离开守卫经 dirtyForm
// 注册（settings×profile-import 键）。
import { useCallback, useEffect, useRef, useState } from "react";
import { Button, Card } from "@atlaswork/ui-kit";
import { ApiError, apiFetch, apiErrorMessage } from "../api/client";
import { useSaveGuard, withWriteTimeout } from "../lib/useSaveGuard";
import { validateProfileExportFile } from "../lib/profileExport";
import {
  allowedActions,
  buildSelections,
  defaultAction,
  type ApplyResponse,
  type ImportGroup,
  type ImportPreviewResponse,
  type RowState,
} from "../lib/importPreview";
import { setRouteDirty } from "../lib/dirtyForm";

const GROUP_LABELS: Record<ImportGroup, string> = {
  added: "新增（文件有、本机无）",
  identical: "相同（无差异）",
  conflict: "同名差异（保留 / 改名 / 替换）",
  blocked: "缺本机依赖或受保护（禁原位替换）",
  local_only: "仅本机存在（原样保留，不构成删除）",
};

const ACTION_LABELS: Record<string, string> = {
  none: "不导入",
  add: "导入（将导入为禁用条目，未写入）",
  keep: "保留本机",
  rename: "改名导入",
  replace: "显式替换（只变 models）",
};

// 可注入常量（测试用）：版本轮询间隔。
export const IMPORT_POLL_MS = 15000;

export function ProfileImportCard() {
  const [preview, setPreview] = useState<ImportPreviewResponse | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [rows, setRows] = useState<Record<string, RowState>>({});
  const [fileLoaded, setFileLoaded] = useState(false);
  const [alertMsg, setAlertMsg] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [stale, setStale] = useState<string | null>(null);
  const [ackSource, setAckSource] = useState(false);
  const [lastFileText, setLastFileText] = useState<string | null>(null);
  const [applyResult, setApplyResult] = useState<ApplyResponse | null>(null);
  const [reconcileBanner, setReconcileBanner] = useState<string | null>(null);
  const [lastRequestId, setLastRequestId] = useState<string | null>(null);
  const guard = useSaveGuard();
  const seqRef = useRef(0);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // 顺手项（整体层实现票）：行态经 ref 读——updateRow 闭包 rows 会串批。
  const rowsRef = useRef<Record<string, RowState>>({});
  rowsRef.current = rows;

  // 离开守卫：文件载入即注册脏态（选择状态离开即失）。
  useEffect(() => {
    setRouteDirty("settings", "profile-import", fileLoaded);
    return () => setRouteDirty("settings", "profile-import", false);
  }, [fileLoaded]);

  const runPreview = useCallback(async (fileText: string,
    currentRows: Record<string, RowState>): Promise<void> => {
    seqRef.current += 1;
    const my = seqRef.current;
    setPreviewing(true);
    setAlertMsg(null);
    try {
      const r = await apiFetch<ImportPreviewResponse>("/admin/config/import/preview", {
        method: "POST",
        json: { file_raw: fileText, selections: buildSelections(currentRows) },
      });
      if (my !== seqRef.current) return;   // seq 序号闸：迟到响应静默丢弃
      setPreview(r.data);
      setStale(null);
    } catch (e) {
      if (my !== seqRef.current) return;
      let msg = apiErrorMessage(e);
      // R4①（整体层实现票）：卡片本地解析 ApiError.body——按 error 码分派
      // 413/完整性专文案；其余 400 以 issues[0]（含字段路径）为首错明示。
      // 不改共享 apiErrorMessage。
      if (e instanceof ApiError) {
        try {
          const raw = JSON.parse(e.body ?? "") as { error?: string; issues?: string[] };
          if (raw.error === "file_too_large") msg = "文件超过 1 MiB 上限，整体拒绝。";
          else if (raw.error === "integrity_degraded") {
            msg = "目标实例完整性异常（corrupted/external_unversioned），拒绝预览——请先在状态页核对。";
          } else if (raw.issues?.length) msg = raw.issues[0];
        } catch { /* 非 JSON body 走原 msg */ }
      }
      setAlertMsg(`预览失败：${msg}`);
      setPreview(null);
    } finally {
      if (my === seqRef.current) setPreviewing(false);
    }
  }, []);

  const onFilePicked = useCallback(async (text: string): Promise<void> => {
    // 客户端预检（S1 校验器复用）：失败即短路，零网络。
    const v = validateProfileExportFile(text);
    if (!v.ok) {
      seqRef.current += 1;   // R3②：在飞旧 preview 迟到不得复活旧分组
      setAlertMsg(`文件校验未过：${v.error ?? "非法文件"}`);
      setFileLoaded(false);
      setPreview(null);
      setRows({});
      rowsRef.current = {};
      setLastFileText(null);
      return;
    }
    setFileLoaded(true);
    setRows({});          // 换文件=重置空选择（S2-P6）
    rowsRef.current = {};
    setStale(null);
    setNote(null);
    setAckSource(false);
    setLastFileText(text);
    await runPreview(text, {});
  }, [runPreview]);

  const updateRow = useCallback(async (id: string, next: RowState): Promise<void> => {
    if (lastFileText == null) return;
    const merged = { ...rowsRef.current, [id]: next };
    rowsRef.current = merged;
    setRows(merged);
    // rename_to 为空不派发预览（空值是非法 profile id——服务端必 400 且
    // 失败会卸载分组区，令进行中的 fill 死等元素；空值只存本地行态，
    // 待填入合法 id 再重发。全量并行负载会放大此窗口——2026-12-26 实发）。
    if (next.action === "rename" && next.renameTo.trim() === "") return;
    await runPreview(lastFileText, merged);   // 每次变更即重发（seq 闸防吞）
  }, [lastFileText, runPreview]);

  const repreview = useCallback(async (): Promise<void> => {
    if (lastFileText == null) return;
    await runPreview(lastFileText, rows);
  }, [lastFileText, rows, runPreview]);

  // 目标 revision 轮询：基线漂移 → 旧确认失效（S2-P5：preview 端点本身返
  // 200 新代，失效判定是 UI 层语义）。
  useEffect(() => {
    if (!fileLoaded || preview == null) return;
    const timer = setInterval(() => {
      void (async () => {
        try {
          const v = await apiFetch<{ revisions: Record<string, number | null> }>(
            "/admin/config/version");
          if (JSON.stringify(v.data.revisions) !== JSON.stringify(preview.target.revisions)) {
            setStale("目标配置已变化（四域 revision 漂移）——请重新预览。");
          }
        } catch { /* 诊断面不可达不打断预览态 */ }
      })();
    }, IMPORT_POLL_MS);
    return () => clearInterval(timer);
  }, [fileLoaded, preview]);

  // expires_in 过期 → 失效。
  useEffect(() => {
    if (preview == null || stale != null) return;
    const timer = setTimeout(() => {
      setStale("预览已过期（15 分钟）——请重新预览。");
    }, preview.expires_in * 1000);
    return () => clearTimeout(timer);
  }, [preview, stale]);

  const submitDisabled = preview == null || previewing || stale != null
    || !preview.differs || !ackSource;

  // S3：挂载查最近导入任务（断线恢复；localStorage 为 per-viewer 便利）
  useEffect(() => {
    let rid: string | null = null;
    try { rid = localStorage.getItem("af-import-last-request"); } catch { /* 忽略 */ }
    if (!rid) return;
    setLastRequestId(rid);
    void (async () => {
      try {
        const r = await apiFetch<import("../lib/importPreview").StatusResponse>(
          `/admin/config/import/status?request_id=${encodeURIComponent(rid)}`);
        if (r.data.state === "pending_reconcile") {
          setReconcileBanner("上次应用状态不明——请人工核对配置实况后，重新预览生成新任务（不提供自动恢复/重放）。");
        } else if (r.data.state === "applied" || r.data.state === "restored") {
          // 非阻断③：找回态不假造 applied_count——回执计数仅来自真实 apply 响应
          setApplyResult((prev) => prev ?? { request_id: rid!, result: r.data.state,
            revisions: (r.data as { receipt?: { revisions?: Record<string, number | null> } })
              .receipt?.revisions ?? {},
            applied_count: -1, skipped_identical_count: -1, recoverable: true });
        }
      } catch { /* 诊断面不可达不打断 */ }
    })();
  }, []);

  const onSubmit = (): void => {
    if (preview == null || submitDisabled) return;
    if (!guard.acquire("import-apply")) return;   // 双击恰一次（S3 真写取锁）
    void (async () => {
      const request_id = (crypto?.randomUUID?.() ??
        `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`);
      // R4①：request_id 在发 POST **之前**持久化——真断网/超时也能 status 找回
      try { localStorage.setItem("af-import-last-request", request_id); } catch { /* 忽略 */ }
      setLastRequestId(request_id);
      try {
        const r = await withWriteTimeout(
          apiFetch<ApplyResponse>("/admin/config/import/apply", {
            method: "POST",
            json: { preview_id: preview.preview_id, request_id },
          }));
        setApplyResult(r.data);
        setNote(null);
        // 应用后刷新：任务已消费（N1），过期 selections 不得随重预览重放——
        // 否则服务端按新分组校验旧动作（add→identical 必拒），
        // 成功回执旁挂「预览失败」假警报（2026-12-26 e2e 实发）
        setRows({});
        rowsRef.current = {};
        setAckSource(false);
        if (lastFileText != null) await runPreview(lastFileText, {});
      } catch (e) {
        let code = "";
        let first = "";
        if (e instanceof ApiError) {
          try {
            const raw = JSON.parse(e.body ?? "") as { error?: string; issues?: string[] };
            code = raw.error ?? "";
            first = raw.issues?.[0] ?? "";
          } catch { /* 走原 msg */ }
        }
        const msg = apiErrorMessage(e);
        if (code === "post_write_drift") {
          setReconcileBanner("写入后核对漂移——请人工核对配置实况（status 状态可查），不要直接重试。");
        } else if (code === "request_in_flight") {
          setAlertMsg(`该 request_id 有在途/未收口任务（${first || code}）——请换新任务重试（重试按钮自动换键）。`);
        } else if (code === "maintenance") {
          setAlertMsg("升级维护期，禁止写入——待维护结束后重试。");
        } else if (code === "backup_unavailable") {
          setAlertMsg("无法保证恢复点（快照缺失或空基线）——拒绝写入。");
        } else if (code === "revision_conflict") {
          setAlertMsg("基线已被并发编辑（revision 冲突，零写入）——预览可重试。");
        } else if (code.startsWith("preview_") || code === "baseline_changed"
          || code.startsWith("intent_mismatch") || code === "job_corrupt") {
          setAlertMsg(`应用被拒（${first || code}）——请重新预览生成新任务。`);
          setStale("应用被拒：预览状态不再有效。");
        } else {
          // R4①：网络/超时/5xx=结局未知——status 只读核验三分支呈现，不自动重放
          setAlertMsg(`应用结局未知（${first || msg}）——正在核验任务状态…`);
          void (async () => {
            try {
              const s = await apiFetch<import("../lib/importPreview").StatusResponse>(
                `/admin/config/import/status?request_id=${encodeURIComponent(request_id)}`);
              setAlertMsg(null);   // 核验已出结论——「正在核验」警报退场（非阻断③）
              if (s.data.state === "applied") {
                setReconcileBanner(null);
                // 核验找回：status 回执填真实计数（不假造——非阻断③整体层票）
                const rec = s.data.receipt;
                setApplyResult({ request_id, result: "applied",
                  revisions: rec?.revisions ?? {},
                  applied_count: rec?.applied_count ?? -1,
                  skipped_identical_count: rec?.skipped_identical_count ?? -1,
                  recoverable: true });
                setNote("核验确认：任务已应用。");
              } else if (s.data.state === "failed_no_write") {
                setNote("核验确认：任务未写入（可安全重试——重试将换新 request_id）。");
              } else if (s.data.state === "pending_reconcile") {
                setReconcileBanner("应用状态不明（待人工核对）——禁止自动重放，请人工核对配置实况。");
              } else if (s.data.state === "written_unverified") {
                setReconcileBanner("写入后核对漂移——请人工核对配置实况。");
              } else {
                // unknown：status 无法定性——落人工核对横幅（禁自动重放）
                setReconcileBanner("应用状态不明（status 无法定性）——请人工核对配置实况，禁止自动重放。");
              }
            } catch {
              // status 也不可达——无法核验，落人工核对横幅（非阻断③）
              setAlertMsg(null);
              setReconcileBanner("应用状态不明（诊断面不可达，无法核验）——请人工核对配置实况，禁止自动重放。");
            }
          })();
        }
      } finally {
        guard.release("import-apply");
      }
    })();
  };

  const onRestore = (): void => {
    if (lastRequestId == null) return;
    if (!guard.acquire("import-restore")) return;
    void (async () => {
      try {
        const r = await withWriteTimeout(
          apiFetch<ApplyResponse>("/admin/config/import/restore", {
            method: "POST", json: { request_id: lastRequestId },
          }));
        setApplyResult(r.data);
        setNote("已恢复到应用前内容（revision 单调推进，未回退）。");
        // 恢复后刷新：同 apply——过期 selections 不随重预览重放
        setRows({});
        rowsRef.current = {};
        setAckSource(false);
        if (lastFileText != null) await runPreview(lastFileText, {});
      } catch (e) {
        let code = "";
        if (e instanceof ApiError) {
          try { code = (JSON.parse(e.body ?? "") as { error?: string }).error ?? ""; } catch { /* 忽略 */ }
        }
        if (code === "edited_since_apply") {
          setAlertMsg("应用后配置已被编辑——自动恢复被拒（零写入），请人工处置差异。");
        } else if (code === "post_restore_drift") {
          setReconcileBanner("恢复后核对漂移——请人工核对配置实况（state=written_unverified）。");
        } else if (code === "job_corrupt") {
          setAlertMsg("任务记录损坏——禁止自动恢复，请人工核对 config/import-jobs/。");
        } else {
          setAlertMsg(`恢复失败：${apiErrorMessage(e)}`);
        }
      } finally {
        guard.release("import-restore");
      }
    })();
  };

  return (
    <Card title="Profile 导入（跨机恢复——手动文件交换）">
      <div className="af-conn__row">
        <input
          ref={fileInputRef}
          type="file"
          accept=".json,application/json"
          data-testid="profile-import-file"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f == null) return;
            void f.text().then((t) => {
              void onFilePicked(t);
              if (fileInputRef.current != null) fileInputRef.current.value = "";
            });
          }}
        />
        <Button data-testid="profile-import-repreview"
          disabled={!fileLoaded || previewing}
          onClick={() => { void repreview(); }}>重新预览</Button>
        {previewing && <span role="status" className="af-sb__hint"
          data-testid="profile-import-busy">预览中…</span>}
      </div>
      {alertMsg != null && <p role="alert" className="af-product__warn"
        data-testid="profile-import-alert">{alertMsg}</p>}
      {stale != null && <p role="alert" className="af-product__warn"
        data-testid="profile-import-stale">{stale}</p>}
      {reconcileBanner != null && <p role="alert" className="af-product__warn"
        data-testid="profile-import-reconcile">{reconcileBanner}</p>}
      {applyResult != null && (
        <div role="status" className="af-sb__hint" data-testid="profile-import-receipt">
          上次导入任务 {applyResult.request_id.slice(0, 13)}…：{applyResult.result}
          {applyResult.applied_count >= 0 && (<>（应用 {applyResult.applied_count} 条/跳过 {applyResult.skipped_identical_count} 条）</>)}
          {applyResult.note != null && <>——{applyResult.note}</>}
        </div>
      )}
      {applyResult != null && applyResult.result === "applied" && (
        <div className="af-conn__row">
          <Button data-testid="profile-import-restore"
            onClick={() => void onRestore()}>恢复到应用前</Button>
          <span className="af-sb__hint af-product__muted">
            恢复=以新 revision 写回应用前 profiles 内容（不回退版本号）。
          </span>
        </div>
      )}
      {note != null && <p role="status" className="af-sb__hint"
        data-testid="profile-import-note">{note}</p>}
      {preview != null && (
        <>
          <div data-testid="profile-import-groups">
            {(Object.keys(GROUP_LABELS) as ImportGroup[]).map((g) => {
              const list = preview.groups[g] ?? [];
              if (list.length === 0) return null;
              return (
                <fieldset key={g} role="group" aria-label={GROUP_LABELS[g]}
                  data-testid={`profile-import-group-${g}`}>
                  <legend className="af-sb__hint">{GROUP_LABELS[g]}</legend>
                  {list.map((id) => {
                    const row = rows[id] ?? {
                      action: defaultAction(g), renameTo: "",
                    };
                    const acts = allowedActions(g);
                    const impacts = preview.impacts[id];
                    return (
                      <div key={id} className="af-conn__row"
                        data-testid={`profile-import-row-${id}`}>
                        <span className="af-sb__hint">{id}</span>
                        {acts.length > 1 ? (
                          <select
                            data-testid={`profile-import-action-${id}`}
                            value={row.action}
                            aria-label={`${id} 处置`}
                            onChange={(e) => {
                              const action = e.target.value as RowState["action"];
                              void updateRow(id, { action, renameTo: row.renameTo });
                            }}>
                            {acts.map((a) => (
                              <option key={a} value={a}
                                disabled={a === "replace"
                                  && impacts != null && !impacts.replace_allowed}>
                                {ACTION_LABELS[a] ?? a}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <span className="af-sb__hint af-product__muted">
                            {g === "identical" ? "无差异" : "原样保留"}
                          </span>
                        )}
                        {row.action === "rename" && (
                          <input
                            data-testid={`profile-import-rename-${id}`}
                            placeholder="新 ID"
                            value={row.renameTo}
                            aria-label={`${id} 改名目标`}
                            onChange={(e) => {
                              void updateRow(id, { action: "rename", renameTo: e.target.value });
                            }} />
                        )}
                        {impacts != null && !impacts.replace_allowed
                          && impacts.pools_refs.length > 0 && (
                          <span className="af-sb__hint af-product__warn">
                            引用：{impacts.pools_refs
                              .map((r) => `${r.pool}/${r.model}`).join("、")}
                          </span>
                        )}
                        {g === "added" && row.action !== "none" && (
                          <span className="af-sb__hint af-product__muted">
                            将导入为禁用条目（未写入）
                          </span>
                        )}
                      </div>
                    );
                  })}
                </fieldset>
              );
            })}
          </div>
          <div data-testid="profile-import-confirm" className="af-sb__hint">
            <p>
              文件 SHA256：<code title={preview.file_meta.file_sha256}>
                {preview.file_meta.file_sha256.slice(0, 12)}</code>
              ｜导出时间：{preview.file_meta.exported_at}
              ｜源版本：{preview.file_meta.source_version}
              ｜条目：{preview.file_meta.entry_count}
            </p>
            <p>
              目标实例：{preview.target.instance}
              ｜基线 revision：{Object.entries(preview.target.revisions)
                .map(([k, v]) => `${k}=${v}`).join("/")}
            </p>
            <label className="af-conn__row" style={{ gap: 8 }}>
              <input
                type="checkbox"
                data-testid="profile-import-ack"
                checked={ackSource}
                onChange={(e) => setAckSource(e.target.checked)} />
              我已核对来源文件与目标实例的匹配（source_version 仅作诊断，系统不自动匹配）。
            </label>
          </div>
          <div className="af-conn__row">
            <Button data-testid="profile-import-submit" disabled={submitDisabled}
              onClick={onSubmit}>提交应用</Button>
            <span className="af-sb__hint af-product__muted" data-testid="profile-import-differs">
              {preview.differs ? "有变更待应用。"
                : (preview.skipped_identical?.length
                  ? "无差异（目标已存在且无差异）——无可提交变更。"
                  : "无差异（空选择）——无可提交变更。")}
            </span>
          </div>
        </>
      )}
      {preview == null && !previewing && alertMsg == null && fileLoaded && (
        <p className="af-sb__hint" data-testid="profile-import-empty">选择文件以开始预览。</p>
      )}
    </Card>
  );
}
