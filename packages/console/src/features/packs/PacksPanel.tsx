import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Button, Card } from "@atlaswork/atlasfabric";
import { ApiError } from "../../api/client";
import {
  fetchPacksCatalog,
  fetchPacksStatus,
  fetchPacksPolicy,
  savePacksPolicy,
  installPack,
  customInstallPack,
  previewUninstall,
  uninstallPack,
  packsErrorInfo,
  type PackStatusRecord,
  type AffectedPool,
  type PacksCapability,
} from "../../api/packs";
import "./packs.css";

/* P2 槽位3 — packs 岛（legacy packs.js 行为契约逐一延续）：
 * - 装机状态：阶段标签 9+1+3 全集，未知中性回退原文；绝不伪造下载
 *   字节数/百分比；failed 行自解释（原因+下一步；kind=download 给重试）；
 * - 目录：懒加载一次（激活刷新不重拉）；join status 判操作；
 * - 卸载：预览 → 显式确认（候选清单 + 重算声明）→ confirmed:true；
 *   预览失败绝不提交；409 只报错不自动重试；
 * - 安装：POST {pack_id}；在途防双击；401 专用提示；
 * - 策略：激活期间不回填聚焦中的输入（legacy activeElement 同款）；
 * - 自定义安装：capability 服务端只收 llm/vl/embedding（legacy 下拉
 *   7 项与之相悖，按服务端契约收敛——有意 delta）；
 * - 轮询：激活时 3s 重取 status，切出即停（legacy POLL_MS=3000 同值，
 *   头注释「2s」为 legacy 注释漂移，以代码为准）。
 * active prop（岛入口经 store.tab_active 派发）：false = 已切离本子页
 * ——停轮询、关确认弹窗。 */

const STAGE_LABELS: Record<string, string> = {
  preflight: "预检",
  staging: "暂存",
  downloading: "下载中",
  verifying: "校验中",
  preparing_runtime: "准备运行时",
  writing_config: "写入配置",
  isolated_healthcheck: "隔离健康检查",
  gateway_reload: "网关重载",
  installed: "已安装",
  failed: "失败",
  degraded: "降级运行",
  removed: "已移除",
  available: "可用",
};
const TERMINAL_STAGES = new Set(["installed", "failed", "degraded", "removed", "available"]);
const RESERVE_MIN = 1024, RESERVE_MAX = 65536;
const CUSTOM_CAPABILITIES: PacksCapability[] = ["llm", "vl", "embedding"];

interface StageDisplay {
  label: string;
  tone: "crit" | "ok" | "warn" | "neutral";
}

function stageDisplay(p: PackStatusRecord): StageDisplay {
  const failed = p.status === "failed" || p.stage === "failed";
  const installed = !failed && (p.status === "installed" || p.stage === "installed");
  const phase = p.stage || p.status;
  const terminal = !failed && !installed && TERMINAL_STAGES.has(phase ?? "");
  const inProgress = !failed && !installed && !terminal &&
    Object.prototype.hasOwnProperty.call(STAGE_LABELS, phase ?? "");
  if (failed) return { label: "失败", tone: "crit" };
  if (installed) return { label: "已安装", tone: "ok" };
  const known = STAGE_LABELS[phase ?? ""] ?? (phase ? String(phase) : "—");
  if (phase === "degraded" || inProgress) {
    return { label: (inProgress ? "安装中 · " : "") + known, tone: "warn" };
  }
  return { label: known, tone: "neutral" };
}

interface ConfirmState {
  packId: string;
  pools: AffectedPool[];
}

const CAPABILITY_LABELS: Record<string, string> = {
  llm: "llm", vl: "vl", embedding: "embedding", rerank: "rerank",
  asr: "asr", tts: "tts", ocr: "ocr",
};

export function PacksPanel({ active = true, activeSeq = 0, onOpenWizard }: {
  active?: boolean;
  /** 岛侧 tab_active 事件序号——切离（同值也）触发一次清理。 */
  activeSeq?: number;
  /** 槽位4：头部「部署向导」入口——岛入口打开 WizardPanel（条件渲染）。 */
  onOpenWizard?: () => void;
}) {
  const qc = useQueryClient();
  const statusQ = useQuery({
    queryKey: ["packs-status"],
    queryFn: fetchPacksStatus,
    retry: 1,
    refetchOnWindowFocus: false,
    refetchInterval: active ? 3000 : false, // 激活期间 3s 轮询；切出即停
  });
  // 目录：一次加载终身缓存（legacy loadCatalog `_catalog ||` 守卫同款；
  // 激活刷新不重拉——新自定义包按 legacy 同款待整页刷新后可见）
  const catalogQ = useQuery({
    queryKey: ["packs-catalog"],
    queryFn: fetchPacksCatalog,
    staleTime: Infinity,
    retry: 1,
    refetchOnWindowFocus: false,
  });
  const policyQ = useQuery({
    queryKey: ["packs-policy"],
    queryFn: fetchPacksPolicy,
    retry: 1,
    refetchOnWindowFocus: false,
  });

  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [note, setNote] = useState("");
  const [confirmState, setConfirmState] = useState<ConfirmState | null>(null);
  const [policyMaxB, setPolicyMaxB] = useState("");
  const [policyReserve, setPolicyReserve] = useState("");
  const [custom, setCustom] = useState<{ name: string; url: string; capability: PacksCapability; sha256: string }>({
    name: "", url: "", capability: "llm", sha256: "",
  });
  const maxBRef = useRef<HTMLInputElement>(null);
  const resRef = useRef<HTMLInputElement>(null);

  // 切离：关确认弹窗（预览候选可能已过期，回到本页重新预览）
  useEffect(() => {
    if (!active) setConfirmState(null);
  }, [activeSeq, active]);

  // 策略回填：不覆盖聚焦中的输入（legacy renderPolicy activeElement 守卫同款）
  useEffect(() => {
    const p = policyQ.data;
    if (!p) return;
    if (document.activeElement !== maxBRef.current) setPolicyMaxB(String(p.max_model_parameters_b));
    if (document.activeElement !== resRef.current) setPolicyReserve(String(p.system_reserved_memory_mb));
  }, [policyQ.data]);

  async function refetchStatus() {
    await qc.invalidateQueries({ queryKey: ["packs-status"] });
  }

  function withBusy(packId: string, fn: () => Promise<void>): Promise<void> {
    if (busy[packId]) return Promise.resolve();
    setBusy((b) => ({ ...b, [packId]: true }));
    return fn().finally(() => setBusy((b) => {
      const { [packId]: _drop, ...rest } = b;
      return rest;
    }));
  }

  async function doInstall(packId: string) {
    await withBusy(packId, async () => {
      try {
        await installPack(packId);
        setNote(`安装已开始：${packId}（进度见装机状态）`);
        await refetchStatus();
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setNote("401：请求被拒绝 — 请刷新页面后重试");
          return;
        }
        const info = packsErrorInfo(err);
        // issue #49：登记过的 reason 给人话 + 建议动作
        if (info.reason && info.reason !== "unknown") {
          setNote(`未能开始安装 — ${info.message}。下一步：${info.action ?? "见装机状态"}`);
        } else {
          setNote(`安装请求失败：${info.message}`);
        }
      }
    });
  }

  async function requestUninstall(packId: string) {
    await withBusy(packId, async () => {
      try {
        const pv = await previewUninstall(packId);
        setConfirmState({ packId, pools: pv.affected_pools ?? [] });
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setNote("401：请求被拒绝 — 请刷新页面后重试");
          return;
        }
        // 预览失败 → 绝不提交卸载
        setNote(`卸载预览失败，已取消：${packsErrorInfo(err).message}`);
      }
    });
  }

  async function doUninstall(packId: string) {
    setConfirmState(null);
    await withBusy(packId, async () => {
      try {
        await uninstallPack(packId);
        setNote(`已卸载：${packId}`);
        await refetchStatus();
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setNote("401：请求被拒绝 — 请刷新页面后重试");
          return;
        }
        const info = packsErrorInfo(err);
        // 409 = 执行时服务端重算出候选引用——只报错不自动重试
        const detail = info.affectedPools?.length
          ? `${info.message}（涉及候选：${info.affectedPools.map((p) => `${p.pool ?? "?"} ← ${p.model_name ?? "?"}`).join("；")}）`
          : info.message;
        setNote(`卸载未执行：${detail}`);
      }
    });
  }

  async function doCustomInstall() {
    if (!custom.name.trim() || !custom.url.trim()) {
      setNote("名称与下载 URL 必填");
      return;
    }
    try {
      await customInstallPack({
        name: custom.name.trim(), url: custom.url.trim(),
        capability: custom.capability,
        sha256: custom.sha256.trim() || undefined,
      });
      setNote("自定义包安装已开始（进度见装机状态）");
      await refetchStatus();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setNote("401：请求被拒绝 — 请刷新页面后重试");
        return;
      }
      setNote(`自定义安装请求失败：${packsErrorInfo(err).message}`);
    }
  }

  async function doSavePolicy() {
    const maxB = parseInt(policyMaxB, 10);
    const reserve = parseInt(policyReserve, 10);
    if (Number.isNaN(maxB) || maxB < 1) {
      setNote("最大模型参数量必须为 ≥1 的整数");
      return;
    }
    if (Number.isNaN(reserve) || reserve < RESERVE_MIN || reserve > RESERVE_MAX) {
      setNote(`系统保留内存必须在 [${RESERVE_MIN}, ${RESERVE_MAX}] MiB`);
      return;
    }
    try {
      await savePacksPolicy({ maxModelParametersB: maxB, systemReservedMemoryMb: reserve });
      setNote("装机策略已保存");
      await qc.invalidateQueries({ queryKey: ["packs-policy"] });
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setNote("401：请求被拒绝 — 请刷新页面后重试");
        return;
      }
      setNote(`策略保存失败：${packsErrorInfo(err).message}`);
    }
  }

  const records = statusQ.data?.packs ?? [];
  const catalog = catalogQ.data?.packs ?? [];
  const byId = new Map(records.map((p) => [p.pack_id, p]));

  return (
    <>
      <Card title="能力包" actions={
        <>
          {onOpenWizard && (
            <Button variant="primary" onClick={onOpenWizard}>部署向导</Button>
          )}
          <span className="af-packs__count">下载 · 装机 · 卸载 · 进度（不显示下载字节数）</span>
        </>
      }>
        <p className="af-packs__note" role="status" aria-live="polite">{note}</p>

        <h3 className="af-packs__subtitle">装机状态</h3>
        {statusQ.isPending && (
          <div className="af-packs__skeleton"><div className="af-packs__skeleton-row" /></div>
        )}
        {statusQ.error && (
          <p className="af-packs__hint">装机状态读取失败 — {packsErrorInfo(statusQ.error).message}</p>
        )}
        {!statusQ.isPending && !statusQ.error && records.length === 0 && (
          <p className="af-packs__hint">暂无装机记录。</p>
        )}
        <ul className="af-packs__list">
          {records.map((p) => {
            const d = stageDisplay(p);
            return (
              <li className="af-packs__item" key={p.pack_id}>
                <div className="af-packs__item-head">
                  <b className="af-packs__mono">{p.pack_id}</b>
                  <span className={`af-badge af-badge--${d.tone}`}>{d.label}</span>
                </div>
                <p className="af-packs__hint">
                  版本 {p.pack_version || "—"}
                  {p.install_path ? <> · <code className="af-packs__mono">{p.install_path}</code></> : null}
                </p>
                {p.status === "failed" && (p.message || p.error) && (
                  <p className="af-packs__hint af-packs__error">
                    原因：{p.message || p.error}{p.action ? `。下一步：${p.action}` : ""}
                  </p>
                )}
                {p.status === "failed" && p.kind === "download" && (
                  <Button variant="ghost" onClick={() => void doInstall(p.pack_id)} disabled={!!busy[p.pack_id]}>重试</Button>
                )}
              </li>
            );
          })}
        </ul>

        {/* 槽位4：pkCatalog 锚点——向导 packs-catalog 方式经岛入口滚动至此 */}
        <h3 className="af-packs__subtitle" id="pkCatalog">目录</h3>
        {catalogQ.isPending && (
          <div className="af-packs__skeleton"><div className="af-packs__skeleton-row" /></div>
        )}
        {catalogQ.error && (
          <p className="af-packs__hint">目录加载失败：{packsErrorInfo(catalogQ.error).message}</p>
        )}
        {!catalogQ.isPending && !catalogQ.error && catalog.length === 0 && (
          <p className="af-packs__hint">目录为空。</p>
        )}
        {catalog.length > 0 && (
          <table className="af-packs__table">
            <thead><tr><th>包</th><th>说明</th><th>能力</th><th>操作</th></tr></thead>
            <tbody>
              {catalog.map((p) => {
                const st = byId.get(p.pack_id);
                const installed = !!st && (st.status === "installed" || st.stage === "installed");
                return (
                  <tr key={p.pack_id}>
                    <td className="af-packs__mono">{p.pack_id}</td>
                    <td>
                      {p.display_name || p.pack_id}
                      {p.summary ? <br /> : null}
                      {p.summary ? <span className="af-packs__hint">{p.summary}</span> : null}
                    </td>
                    <td>
                      {p.capability ? <span className="af-badge af-badge--info">{CAPABILITY_LABELS[p.capability] ?? p.capability}</span> : null}
                      {" "}
                      {(p.tags ?? []).map((t) => <span key={t} className="af-badge">{t}</span>)}
                    </td>
                    <td>
                      {installed ? (
                        <Button variant="danger" onClick={() => void requestUninstall(p.pack_id)} disabled={!!busy[p.pack_id]}>卸载</Button>
                      ) : (
                        <Button variant="primary" onClick={() => void doInstall(p.pack_id)} disabled={!!busy[p.pack_id]}>安装</Button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>

      <Card title="装机策略" actions={<span className="af-packs__count">保存后对后续装机即时生效</span>}>
        <div className="af-packs__grid">
          <div>
            <label className="af-packs__label" htmlFor="af-packs-maxb">最大模型参数量（B）</label>
            <input id="af-packs-maxb" ref={maxBRef} type="number" min={1} step={1}
              className="af-packs__input" value={policyMaxB}
              onChange={(e) => setPolicyMaxB(e.target.value)} />
            <p className="af-packs__hint">≥1 的整数；超限模型不予装机。</p>
          </div>
          <div>
            <label className="af-packs__label" htmlFor="af-packs-reserve">系统保留内存（MiB）</label>
            <input id="af-packs-reserve" ref={resRef} type="number" min={RESERVE_MIN} max={RESERVE_MAX} step={1}
              className="af-packs__input" value={policyReserve}
              onChange={(e) => setPolicyReserve(e.target.value)} />
            <p className="af-packs__hint">范围 [1024, 65536] MiB；参与预算 B = RAM − 保留。</p>
          </div>
        </div>
        <Button variant="primary" onClick={() => void doSavePolicy()}>保存策略</Button>
      </Card>

      <Card title="自定义包安装" actions={<span className="af-packs__count">URL 拉取 → 校验链 → 隔离健康检查</span>}>
        <div className="af-packs__grid">
          <div>
            <label className="af-packs__label" htmlFor="af-packs-name">名称</label>
            <input id="af-packs-name" type="text" className="af-packs__input" placeholder="my-model-4b"
              value={custom.name} onChange={(e) => setCustom((c) => ({ ...c, name: e.target.value }))} />
          </div>
          <div>
            <label className="af-packs__label" htmlFor="af-packs-cap">能力</label>
            <select id="af-packs-cap" className="af-packs__input" aria-label="能力"
              value={custom.capability}
              onChange={(e) => setCustom((c) => ({ ...c, capability: e.target.value as PacksCapability }))}>
              {CUSTOM_CAPABILITIES.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
            <p className="af-packs__hint">服务端支持 llm / vl / embedding（需复用已装 llama.cpp 引擎）。</p>
          </div>
          <div>
            <label className="af-packs__label" htmlFor="af-packs-url">下载 URL</label>
            <input id="af-packs-url" type="text" className="af-packs__input" placeholder="https://…/model.gguf"
              value={custom.url} onChange={(e) => setCustom((c) => ({ ...c, url: e.target.value }))} />
          </div>
          <div>
            <label className="af-packs__label" htmlFor="af-packs-sha">SHA256（可选）</label>
            <input id="af-packs-sha" type="text" className="af-packs__input" placeholder="留空跳过强校验"
              value={custom.sha256} onChange={(e) => setCustom((c) => ({ ...c, sha256: e.target.value }))} />
          </div>
        </div>
        <Button variant="primary" onClick={() => void doCustomInstall()}>开始安装</Button>
      </Card>

      {confirmState && (
        <div className="af-packs__modal" role="dialog" aria-modal="true" aria-label="卸载确认">
          <Card title={`卸载能力包 ${confirmState.packId}`}
            actions={<span className="af-packs__count af-packs__danger-text">不可逆操作</span>}>
            <p className="af-packs__hint">
              将停止关联服务、删除受控配置与包目录（模型权重不删）。
              {confirmState.pools.length
                ? `将清除模型池候选：${confirmState.pools.map((p) => `${p.pool ?? "?"} ← ${p.model_name ?? "?"}`).join("；")}。`
                : "当前无关联模型池候选。"}
              最终候选引用以服务端执行时重新计算为准。
            </p>
            <div className="af-packs__modal-actions">
              <Button variant="danger" onClick={() => void doUninstall(confirmState.packId)}>确认卸载</Button>
              <Button variant="ghost" onClick={() => setConfirmState(null)}>取消</Button>
            </div>
          </Card>
        </div>
      )}
    </>
  );
}
