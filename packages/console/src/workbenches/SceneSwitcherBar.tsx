/** #/local 顶部「场景快捷控制栏」（PR #271 / REQ-AF-PRESET-12，0.1.79）：
 * - 宿主硬件态势条（GPU 型号、已用/总显存、宿主机物理 RAM）
 * - 当前在线场景横幅 + 漂移检测徽标 + [一键停止]
 * - 分模型模式预设胶囊行（内置 + 自定义模式 + 删除 + [+ 保存自定义模式] 抽屉）
 * - 点击非活跃模式胶囊弹出轻量切换确认框（含实时三层资源预算、过渡类型与自动回滚开关）
 * - 异步任务执行中内联阶段进度条（每 1.5s 轮询 GET /admin/engines/scenes/jobs/<job_id>） */
import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card } from "@atlaswork/ui-kit";
import {
  deleteCustomPreset,
  fetchSceneJob,
  fetchScenesStatus,
  planEnginePreset,
  saveCustomPreset,
  startScene,
  stopScene,
  switchScene,
  type SceneEngineStatus,
  type SceneJobSnapshot,
  type ScenePresetOption,
} from "../api/af/enginePresets";
import { ApiError, apiErrorMessage } from "../api/client";

const TERMINAL_STAGES = new Set(["committed", "rolled_back", "failed", "rollback_failed"]);

const STAGE_LABELS: Record<string, string> = {
  preflight: "预检",
  draining_source: "排空停机",
  releasing_lease: "释放 GPU 租约",
  applying_preset: "写入 0600 典配",
  starting_target: "启动容器",
  verifying_ready: "就绪核验",
  rolling_back: "自动回滚中",
  committed: "已就绪",
  rolled_back: "已回滚恢复",
  failed: "执行失败",
  rollback_failed: "回滚失败（需复核）",
};

const PIPELINE_STEPS = [
  "preflight",
  "draining_source",
  "releasing_lease",
  "applying_preset",
  "starting_target",
  "verifying_ready",
] as const;

function formatGib(mib: number | null | undefined): string {
  if (typeof mib !== "number" || !Number.isFinite(mib)) return "—";
  return `${(mib / 1024).toFixed(1)} GiB`;
}

function formatCtxShort(ctx: number | null | undefined): string {
  if (typeof ctx !== "number" || !Number.isFinite(ctx) || ctx <= 0) return "—";
  if (ctx >= 1048576) return `${(ctx / 1048576).toFixed(ctx % 1048576 === 0 ? 0 : 1)}M`;
  return `${Math.round(ctx / 1024)}K`;
}

function sceneErrText(err: unknown): string {
  if (err instanceof ApiError) {
    try {
      const p = JSON.parse(err.body ?? "{}") as { error?: string; message?: string; detail?: string };
      if (p.message || p.detail) {
        return `${p.error ? `[${p.error}] ` : ""}${p.message ?? p.detail}`;
      }
    } catch {
      // fall through
    }
  }
  return apiErrorMessage(err);
}

function makeRequestId(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function parseExtraPairs(raw: string): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {};
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const eq = trimmed.indexOf("=");
    if (eq <= 0) continue;
    const k = trimmed.slice(0, eq).trim();
    const v = trimmed.slice(eq + 1).trim();
    if (!k) continue;
    if (v.toLowerCase() === "true") out[k] = true;
    else if (v.toLowerCase() === "false") out[k] = false;
    else if (/^-?\d+$/.test(v)) out[k] = Number(v);
    else out[k] = v;
  }
  return out;
}

function SceneJobProgressBar({
  job,
  onDismiss,
}: {
  job: SceneJobSnapshot;
  onDismiss: () => void;
}) {
  const isTerminal = TERMINAL_STAGES.has(job.stage);
  const visited = useMemo(() => new Set((job.stages_history ?? []).map((h) => h.stage)), [job.stages_history]);
  const tone =
    job.stage === "committed"
      ? "ok"
      : job.stage === "rolled_back" || job.stage === "rolling_back"
        ? "warn"
        : job.stage === "failed" || job.stage === "rollback_failed"
          ? "crit"
          : "info";

  const visibleSteps =
    job.action === "stop"
      ? (["preflight", "draining_source", "releasing_lease"] as const)
      : job.transition_kind === "cold_start"
        ? (["preflight", "applying_preset", "starting_target", "verifying_ready"] as const)
        : PIPELINE_STEPS;

  return (
    <div className="af-scene-progress" data-testid="scene-job-progress" role="status">
      <div className="af-conn__row">
        <strong>
          {job.action === "stop"
            ? `停止场景：${job.source_scene_id ?? job.source_engine_id ?? ""}`
            : `切换场景：${job.target_scene_id ?? job.target_engine_id ?? ""}`}
        </strong>
        <span data-testid="scene-job-stage">
          <Badge tone={tone}>{STAGE_LABELS[job.stage] ?? job.stage}</Badge>
        </span>
        <span className="af-sb__hint af-product__muted">job {job.job_id}</span>
        {isTerminal && (
          <button
            type="button"
            className="af-btn af-btn--ghost"
            data-testid="scene-job-dismiss"
            onClick={onDismiss}
          >
            收起
          </button>
        )}
      </div>
      <div className="af-scene-steps">
        {visibleSteps.map((step) => {
          const active = job.stage === step;
          const done = !active && (visited.has(step) || job.stage === "committed");
          return (
            <span
              key={step}
              className={`af-scene-step${active ? " is-active" : done ? " is-done" : ""}`}
            >
              {done ? "✓ " : active ? "● " : ""}
              {STAGE_LABELS[step]}
            </span>
          );
        })}
        {(job.stage === "rolling_back" || job.stage === "rolled_back" || job.stage === "rollback_failed") && (
          <span className="af-scene-step is-warn">
            {job.stage === "rolled_back" ? "✓ " : "● "}
            {STAGE_LABELS[job.stage]}
          </span>
        )}
      </div>
      {job.error?.message && (
        <p className="af-product__warn af-sb__hint" role="alert" data-testid="scene-job-error">
          {job.error.code ? `[${job.error.code}] ` : ""}
          {job.error.message}
        </p>
      )}
    </div>
  );
}

export function SceneSwitcherBar() {
  const qc = useQueryClient();
  const statusQ = useQuery({
    queryKey: ["af-scenes-status"],
    queryFn: () => fetchScenesStatus(),
    refetchInterval: 5000,
    retry: false,
  });

  const [pendingTarget, setPendingTarget] = useState<{
    engine: SceneEngineStatus;
    preset: ScenePresetOption;
  } | null>(null);
  const [autoRollback, setAutoRollback] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [lastJobSnap, setLastJobSnap] = useState<SceneJobSnapshot | null>(null);
  const [bannerMsg, setBannerMsg] = useState<{ tone: "ok" | "warn"; text: string } | null>(null);

  // 自定义模式保存抽屉状态
  const [customOpenFor, setCustomOpenFor] = useState<string | null>(null);
  const [customName, setCustomName] = useState("");
  const [customBase, setCustomBase] = useState("");
  const [customConc, setCustomConc] = useState("");
  const [customCtx, setCustomCtx] = useState("");
  const [customSsd, setCustomSsd] = useState("64");
  const [customExtra, setCustomExtra] = useState("");
  const [customBusy, setCustomBusy] = useState(false);

  // 断线/刷新重连：自动拾取服务端在途场景任务
  useEffect(() => {
    const inFlight = statusQ.data?.active_jobs?.[0];
    if (inFlight && !activeJobId) {
      setActiveJobId(inFlight.job_id);
      setLastJobSnap(inFlight);
    }
  }, [statusQ.data, activeJobId]);

  const jobQ = useQuery({
    queryKey: ["af-scene-job", activeJobId],
    queryFn: () => fetchSceneJob(activeJobId!),
    enabled: Boolean(activeJobId),
    refetchInterval: (q) => {
      const st = q.state.data?.stage;
      return st && TERMINAL_STAGES.has(st) ? false : 1500;
    },
    retry: false,
  });

  useEffect(() => {
    if (!jobQ.data) return;
    setLastJobSnap(jobQ.data);
    if (TERMINAL_STAGES.has(jobQ.data.stage)) {
      void qc.invalidateQueries({ queryKey: ["af-scenes-status"] });
      void qc.invalidateQueries({ queryKey: ["af-engines-config"] });
      void qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
      void qc.invalidateQueries({ queryKey: ["af-gpu"] });
    }
  }, [jobQ.data, qc]);

  const confirmPlanQ = useQuery({
    queryKey: ["af-scene-confirm-plan", pendingTarget?.preset.preset_id],
    queryFn: () => planEnginePreset({ preset_id: pendingTarget!.preset.preset_id }),
    enabled: Boolean(pendingTarget),
    retry: false,
  });

  const data = statusQ.data;
  const activeScene = data?.active_scene ?? null;
  const currentJob = jobQ.data ?? lastJobSnap;
  const jobBusy = Boolean(currentJob && !TERMINAL_STAGES.has(currentJob.stage));

  const transitionHint = useMemo(() => {
    if (!pendingTarget) return null;
    if (!activeScene) {
      return {
        kind: "cold_start",
        label: "冷启动（预计 ~20s，加载模型并复用持久化 SSD 缓存）",
        submitLabel: "一键启动",
      };
    }
    if (activeScene.engine_id === pendingTarget.engine.engine_id) {
      return {
        kind: "same_model_mode",
        label: `同模型切模式（预计 ~20s，排空重启 ${activeScene.engine_id}，保留 SSD 缓存）`,
        submitLabel: "一键切换并启动",
      };
    }
    return {
      kind: "cross_model_exclusive",
      label: `跨模型独占热切换（预计 ~45s，自动排空停止当前 ${activeScene.model_display_name ?? activeScene.engine_id}）`,
      submitLabel: "一键切换并启动",
    };
  }, [pendingTarget, activeScene]);

  const handleStopActive = async () => {
    if (submitting || jobBusy) return;
    setSubmitting(true);
    setBannerMsg(null);
    try {
      const res = await stopScene({
        active: true,
        request_id: makeRequestId("stop"),
        wait: false,
      });
      if (res.status === "already_stopped") {
        setBannerMsg({ tone: "ok", text: "当前无运行场景，显存已处于空闲态。" });
      } else if (res.job_id) {
        setActiveJobId(res.job_id);
        setLastJobSnap(res);
      }
      await qc.invalidateQueries({ queryKey: ["af-scenes-status"] });
    } catch (err) {
      setBannerMsg({ tone: "warn", text: `停止场景失败：${sceneErrText(err)}` });
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirmSwitch = async () => {
    if (!pendingTarget || submitting || jobBusy) return;
    setSubmitting(true);
    setBannerMsg(null);
    try {
      const reqId = makeRequestId("scene");
      const res = !activeScene
        ? await startScene({
            scene_id: pendingTarget.preset.scene_id,
            request_id: reqId,
            wait: false,
          })
        : await switchScene({
            target_scene_id: pendingTarget.preset.scene_id,
            auto_rollback: autoRollback,
            expected_revision: data?.revision,
            request_id: reqId,
            wait: false,
          });
      if (res.job_id) {
        setActiveJobId(res.job_id);
        setLastJobSnap(res);
      } else if ((res as { status?: string }).status === "already_running") {
        setBannerMsg({ tone: "ok", text: `场景 ${pendingTarget.preset.scene_id} 已在线运行。` });
      }
      setPendingTarget(null);
      await qc.invalidateQueries({ queryKey: ["af-scenes-status"] });
    } catch (err) {
      setBannerMsg({ tone: "warn", text: `切换场景失败：${sceneErrText(err)}` });
    } finally {
      setSubmitting(false);
    }
  };

  const openCustomForm = (eng: SceneEngineStatus) => {
    if (customOpenFor === eng.engine_id) {
      setCustomOpenFor(null);
      return;
    }
    const baseOpt =
      eng.available_presets.find((p) => !p.custom && p.recommended) ??
      eng.available_presets.find((p) => !p.custom) ??
      eng.available_presets[0];
    setCustomOpenFor(eng.engine_id);
    setCustomName("");
    setCustomBase(baseOpt?.preset_id ?? "");
    setCustomConc(baseOpt?.max_concurrency ? String(baseOpt.max_concurrency) : "");
    setCustomCtx(baseOpt?.max_context ? String(baseOpt.max_context) : "");
    setCustomSsd(String(baseOpt?.recommended_disk_kv_gib ?? 64));
    setCustomExtra("");
    setBannerMsg(null);
  };

  const handleSaveCustom = async (eng: SceneEngineStatus) => {
    if (!eng.model_id || !customName.trim() || customBusy) return;
    setCustomBusy(true);
    setBannerMsg(null);
    try {
      const tuning = parseExtraPairs(customExtra);
      const res = await saveCustomPreset({
        model_id: eng.model_id,
        name: customName.trim(),
        base_preset_id: customBase || undefined,
        ...(customConc.trim() ? { max_concurrency: Number(customConc) } : {}),
        ...(customCtx.trim() ? { max_context: Number(customCtx) } : {}),
        ...(customSsd.trim() ? { disk_kv_gib: Number(customSsd) } : {}),
        ...(Object.keys(tuning).length > 0 ? { tuning } : {}),
      });
      setBannerMsg({ tone: "ok", text: `已保存自定义模式预设 ${res.preset.preset_id}，点击胶囊即可一键切换。` });
      setCustomOpenFor(null);
      await qc.invalidateQueries({ queryKey: ["af-scenes-status"] });
      await qc.invalidateQueries({ queryKey: ["af-engine-presets"] });
    } catch (err) {
      setBannerMsg({ tone: "warn", text: `保存自定义模式失败：${sceneErrText(err)}` });
    } finally {
      setCustomBusy(false);
    }
  };

  const handleDeleteCustom = async (presetId: string) => {
    if (customBusy || jobBusy) return;
    setCustomBusy(true);
    setBannerMsg(null);
    try {
      await deleteCustomPreset(presetId);
      setBannerMsg({ tone: "ok", text: `已删除自定义模式 ${presetId}。` });
      await qc.invalidateQueries({ queryKey: ["af-scenes-status"] });
      await qc.invalidateQueries({ queryKey: ["af-engine-presets"] });
    } catch (err) {
      setBannerMsg({ tone: "warn", text: `删除自定义模式失败：${sceneErrText(err)}` });
    } finally {
      setCustomBusy(false);
    }
  };

  const host = data?.host;

  return (
    <Card
      title="场景快捷控制（一键启停 / 原子切换）"
      actions={
        <span data-testid="scene-host-strip">
          <Badge tone={activeScene ? "ok" : "neutral"}>
            {host?.gpu_name
              ? `${host.gpu_name}${
                  typeof host.vram_used_mb === "number" && typeof host.vram_total_mb === "number"
                    ? ` · ${(host.vram_used_mb / 1024).toFixed(1)}/${(host.vram_total_mb / 1024).toFixed(1)} GiB`
                    : ""
                }`
              : "未检测到 NVIDIA GPU"}
            {typeof host?.host_ram_mib === "number" ? ` · ${formatGib(host.host_ram_mib)} RAM` : ""}
          </Badge>
        </span>
      }
    >
      <div className="af-product af-scene-bar" data-testid="scene-switcher-bar">
        {statusQ.isPending && <p className="wb-note">正在读取 GPU 与场景运行态势…</p>}
        {statusQ.isError && (
          <p className="af-product__warn af-sb__hint" role="alert" data-testid="scene-status-error">
            场景状态暂不可用：{sceneErrText(statusQ.error)}
          </p>
        )}

        {data && (
          <>
            {/* 当前活跃场景横幅 + 一键停止 */}
            <div className="af-scene-active" data-testid="scene-active-banner">
              <div className="af-conn__row">
                {activeScene ? (
                  <>
                    <span data-testid="scene-active-badge">
                      <Badge tone={activeScene.drift ? "warn" : "ok"}>
                        {activeScene.drift ? "在线（配置已漂移）" : "当前在线"}
                      </Badge>
                    </span>
                    <strong>
                      {activeScene.model_display_name ?? activeScene.engine_id} ·{" "}
                      {activeScene.scene_id ?? activeScene.preset_id ?? activeScene.engine_id}
                    </strong>
                    {activeScene.health && (
                      <span className="af-sb__hint af-product__muted">健康：{activeScene.health}</span>
                    )}
                  </>
                ) : (
                  <>
                    <span data-testid="scene-active-badge">
                      <Badge tone="neutral">显存空闲</Badge>
                    </span>
                    <span className="af-sb__hint af-product__muted">
                      当前无运行中的本地场景，点击下方任意模型模式即可一键启动。
                    </span>
                  </>
                )}
              </div>
              {activeScene && (
                <button
                  type="button"
                  className="af-btn"
                  data-testid="scene-stop-active"
                  disabled={submitting || jobBusy}
                  onClick={() => void handleStopActive()}
                >
                  {submitting ? "停止中…" : "一键停止（释放显存）"}
                </button>
              )}
            </div>

            {/* 异步阶段进度条 */}
            {currentJob && (
              <SceneJobProgressBar
                job={currentJob}
                onDismiss={() => {
                  setActiveJobId(null);
                  setLastJobSnap(null);
                }}
              />
            )}

            {bannerMsg && (
              <p
                className={bannerMsg.tone === "warn" ? "af-product__warn af-sb__hint" : "af-sb__hint af-product__muted"}
                role={bannerMsg.tone === "warn" ? "alert" : "status"}
                data-testid="scene-banner-feedback"
              >
                {bannerMsg.text}
              </p>
            )}

            {/* 分模型模式预设胶囊行 */}
            {data.engines.length === 0 ? (
              <p className="af-sb__hint af-product__muted" data-testid="scene-empty-engines">
                尚无已登记的 AtlasInfer 受管引擎。请先在下方「场景化典配」或 CLI 执行{" "}
                <code>atlasfabric preset import</code> 导入模型后，即可在此一键启停与切换场景。
              </p>
            ) : (
              <div className="af-scene-rows">
                {data.engines.map((eng) => {
                  const isEngRunning = eng.ownership === "owned";
                  const activePid = eng.running_preset_id ?? eng.declared_preset_id;
                  return (
                    <div
                      key={eng.engine_id}
                      className="af-scene-row"
                      data-testid={`scene-engine-row-${eng.engine_id}`}
                    >
                      <div className="af-scene-row__head">
                        <strong>{eng.model_display_name ?? eng.engine_id}</strong>
                        <span className="af-sb__hint af-product__muted">{eng.engine_id}</span>
                        {isEngRunning && (
                          <span data-testid={`scene-drift-${eng.engine_id}`}>
                            <Badge tone={eng.drift ? "warn" : "ok"}>
                              {eng.drift ? "需切换生效" : "零漂移"}
                            </Badge>
                          </span>
                        )}
                      </div>
                      <div className="af-scene-pills">
                        {eng.available_presets.map((opt) => {
                          const isCurrent = isEngRunning && activePid === opt.preset_id;
                          const isSelected = pendingTarget?.preset.scene_id === opt.scene_id;
                          const pillLabel = `${formatCtxShort(opt.max_context)}×${opt.max_concurrency ?? "?"} ${opt.name}`;
                          return (
                            <span key={opt.preset_id} className="af-scene-pill-wrap">
                              <button
                                type="button"
                                className={`af-pill${isCurrent || isSelected ? " is-active" : ""}`}
                                data-testid={`scene-pill-${eng.engine_id}-${opt.name}`}
                                aria-pressed={isCurrent}
                                disabled={isCurrent || jobBusy}
                                title={`${opt.display_name ?? opt.name} · VRAM ~${opt.estimated_vram_mib ?? "?"} MiB · RAM 热缓存 ${formatGib(opt.recommended_host_cache_mib)} · SSD ${opt.recommended_disk_kv_gib ?? 0} GiB`}
                                onClick={() => {
                                  setPendingTarget({ engine: eng, preset: opt });
                                  setAutoRollback(true);
                                  setBannerMsg(null);
                                }}
                              >
                                {isCurrent ? "● " : ""}
                                {pillLabel}
                                {opt.recommended ? " ★" : ""}
                                {opt.custom ? " · 自定义" : ""}
                              </button>
                              {opt.custom && !isCurrent && (
                                <button
                                  type="button"
                                  className="af-scene-pill-del"
                                  data-testid={`scene-custom-delete-${opt.name}`}
                                  aria-label={`删除自定义模式 ${opt.name}`}
                                  disabled={customBusy || jobBusy}
                                  onClick={() => void handleDeleteCustom(opt.preset_id)}
                                >
                                  ×
                                </button>
                              )}
                            </span>
                          );
                        })}
                        <button
                          type="button"
                          className="af-pill"
                          data-testid={`scene-custom-add-${eng.engine_id}`}
                          disabled={jobBusy}
                          onClick={() => openCustomForm(eng)}
                        >
                          + 保存自定义模式
                        </button>
                      </div>

                      {/* 自定义模式预设保存抽屉 */}
                      {customOpenFor === eng.engine_id && (
                        <div
                          className="af-scene-confirm"
                          data-testid={`scene-custom-form-${eng.engine_id}`}
                        >
                          <div className="af-conn__row">
                            <strong>保存自定义模式（{eng.model_display_name ?? eng.model_id}）</strong>
                            <span className="af-sb__hint af-product__muted">
                              落盘至 presets/custom/（0600），强制走白名单与零 Swap 校验
                            </span>
                          </div>
                          <div className="af-form-grid2">
                            <label>
                              自定义模式名称 (name)
                              <input
                                className="af-input"
                                data-testid={`scene-custom-name-${eng.engine_id}`}
                                placeholder="deep-512k-c4"
                                value={customName}
                                onChange={(e) => setCustomName(e.target.value)}
                              />
                            </label>
                            <label>
                              派生自内置典配
                              <select
                                className="af-select"
                                data-testid={`scene-custom-base-${eng.engine_id}`}
                                value={customBase}
                                onChange={(e) => setCustomBase(e.target.value)}
                              >
                                {eng.available_presets
                                  .filter((p) => !p.custom)
                                  .map((p) => (
                                    <option key={p.preset_id} value={p.preset_id}>
                                      {p.name}
                                    </option>
                                  ))}
                              </select>
                            </label>
                            <label>
                              最大并发 (max-concurrency)
                              <input
                                className="af-input"
                                type="number"
                                data-testid={`scene-custom-conc-${eng.engine_id}`}
                                value={customConc}
                                onChange={(e) => setCustomConc(e.target.value)}
                              />
                            </label>
                            <label>
                              最大上下文 (max-context，≥262144)
                              <input
                                className="af-input"
                                type="number"
                                data-testid={`scene-custom-ctx-${eng.engine_id}`}
                                value={customCtx}
                                onChange={(e) => setCustomCtx(e.target.value)}
                              />
                            </label>
                            <label>
                              SSD 持久化配额 (disk-kv-gib)
                              <input
                                className="af-input"
                                type="number"
                                data-testid={`scene-custom-ssd-${eng.engine_id}`}
                                value={customSsd}
                                onChange={(e) => setCustomSsd(e.target.value)}
                              />
                            </label>
                            <label>
                              额外调优键（每行 key=value，可选）
                              <input
                                className="af-input"
                                data-testid={`scene-custom-extra-${eng.engine_id}`}
                                placeholder="kv-page-budget=7168"
                                value={customExtra}
                                onChange={(e) => setCustomExtra(e.target.value)}
                              />
                            </label>
                          </div>
                          <div className="af-conn__row">
                            <button
                              type="button"
                              className="af-btn af-btn--primary"
                              data-testid={`scene-custom-submit-${eng.engine_id}`}
                              disabled={customBusy || !customName.trim()}
                              onClick={() => void handleSaveCustom(eng)}
                            >
                              {customBusy ? "保存中…" : "保存模式预设"}
                            </button>
                            <button
                              type="button"
                              className="af-btn"
                              onClick={() => setCustomOpenFor(null)}
                            >
                              取消
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {/* 轻量切换确认面板 */}
            {pendingTarget && transitionHint && (
              <div className="af-scene-confirm" data-testid="scene-confirm-panel">
                <div className="af-conn__row">
                  <strong>
                    切换场景：{activeScene?.scene_id ?? "空闲"} → {pendingTarget.preset.scene_id}
                  </strong>
                  <Badge tone="info">{transitionHint.kind}</Badge>
                </div>
                <p className="af-sb__hint af-product__muted">类型：{transitionHint.label}</p>
                {confirmPlanQ.isPending && (
                  <p className="af-sb__hint af-product__muted">正在核算三层资源预算（VRAM / RAM / SSD）…</p>
                )}
                {confirmPlanQ.data && (
                  <div className="af-conn__row" data-testid="scene-confirm-plan">
                    <Badge tone={confirmPlanQ.data.ok ? "ok" : "crit"}>
                      {confirmPlanQ.data.ok ? "零 Swap 预算通过" : "资源预算阻塞"}
                    </Badge>
                    <span className="af-sb__hint af-product__muted">
                      VRAM ~{confirmPlanQ.data.resources.estimated_vram_mib ?? "—"} MiB
                      {" · "}流式 RAM {formatGib(confirmPlanQ.data.resources.ram_streamed_kv_mib)}
                      {" · "}热 KV RAM {formatGib(confirmPlanQ.data.resources.ram_hot_kv_mib)}
                      {" · "}SSD {confirmPlanQ.data.resources.disk_kv_gib} GiB
                    </span>
                  </div>
                )}
                {confirmPlanQ.data?.blocking_errors?.map((e, idx) => (
                  <p key={`${e.code}-${idx}`} className="af-product__warn af-sb__hint" role="alert">
                    阻塞 [{e.code}]：{e.message}
                  </p>
                ))}
                <p className="af-sb__hint af-product__muted">
                  缓存保护：所有模型的独立持久化 NVMe SSD 缓存（/cache）均完整保留。
                </p>
                {activeScene && (
                  <label className="af-conn__check af-conn__row">
                    <input
                      type="checkbox"
                      data-testid="scene-confirm-rollback"
                      checked={autoRollback}
                      onChange={(e) => setAutoRollback(e.target.checked)}
                    />
                    若新场景启动失败自动回滚恢复当前场景
                  </label>
                )}
                <div className="af-conn__row">
                  <button
                    type="button"
                    className="af-btn"
                    data-testid="scene-confirm-cancel"
                    onClick={() => setPendingTarget(null)}
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    className="af-btn af-btn--primary"
                    data-testid="scene-confirm-submit"
                    disabled={submitting || jobBusy || confirmPlanQ.data?.ok === false}
                    onClick={() => void handleConfirmSwitch()}
                  >
                    {submitting ? "提交中…" : transitionHint.submitLabel}
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </Card>
  );
}
