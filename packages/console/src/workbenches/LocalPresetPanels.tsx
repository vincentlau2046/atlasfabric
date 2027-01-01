/** AtlasInfer 分模型全长上下文典配面板（0.1.79）：
 * - AtlasInferScenarioSwitcher：挂于受管 AtlasInfer 引擎详情页，仅列出本模型专属长上下文场景，
 *   提供实时 VRAM/RAM/SSD 三层预算预览，支持「一键切换场景并启动」（自动停净独占 GPU 竞争引擎
 *   或原地重启生效）与「仅应用场景配置」。
 * - AtlasInferPresetImportCard：挂于 #/local 场景化典配分区，支持按模型联动选场景、三层预算预览、
 *   dry-run 预演与导入登记新受管引擎。 */
import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card } from "@atlaswork/ui-kit";
import {
  fetchEnginePresets,
  importEnginePreset,
  planEnginePreset,
  switchEnginePreset,
  type EnginePresetItem,
  type PresetPlanResult,
} from "../api/af/enginePresets";
import type { EngineSpec } from "../api/af/engines";
import { ApiError, apiErrorMessage } from "../api/client";

function formatGib(mib: number | null | undefined): string {
  if (typeof mib !== "number" || !Number.isFinite(mib)) return "—";
  return `${(mib / 1024).toFixed(1)} GiB`;
}

function formatCtx(ctx: unknown): string {
  const n = Number(ctx);
  if (!Number.isFinite(n) || n <= 0) return "—";
  if (n >= 1048576) return `${(n / 1048576).toFixed(n % 1048576 === 0 ? 0 : 1)}M`;
  return `${Math.round(n / 1024)}K`;
}

function presetErrorText(err: unknown): string {
  if (err instanceof ApiError) {
    try {
      const parsed = JSON.parse(err.body ?? "{}") as {
        error?: string;
        message?: string;
        detail?: string;
        current_revision?: number;
      };
      if (err.status === 409 && parsed.error === "revision_conflict") {
        return `配置版本冲突（409，当前 rev ${parsed.current_revision ?? "?"}），请刷新后重试。`;
      }
      if (parsed.message || parsed.detail) {
        return `${parsed.error ? `[${parsed.error}] ` : ""}${parsed.message ?? parsed.detail}`;
      }
    } catch {
      // fall through
    }
  }
  return apiErrorMessage(err);
}

function PlanBudgetPreview({ plan, testIdPrefix }: { plan: PresetPlanResult; testIdPrefix: string }) {
  const [showIni, setShowIni] = useState(false);
  const r = plan.resources;
  return (
    <div className="af-fold__body" data-testid={`${testIdPrefix}-plan`}>
      <div className="af-conn__row">
        <span data-testid={`${testIdPrefix}-plan-status`}>
          <Badge tone={plan.ok ? "ok" : "crit"}>
            {plan.ok ? "三层预算通过（零 Swap）" : "资源规划阻塞"}
          </Badge>
        </span>
        <span className="af-sb__hint af-product__muted">
          VRAM ~{r.estimated_vram_mib ?? "—"} MiB（余 ~{r.vram_free_mib ?? "—"} MiB）
          {" · "}流式 RAM {formatGib(r.ram_streamed_kv_mib)}
          {" · "}热 KV RAM {formatGib(r.ram_hot_kv_mib)}（安全上限 {formatGib(r.ram_safe_ceiling_mib)}）
          {" · "}SSD {r.disk_kv_gib} GiB
        </span>
      </div>
      {plan.blocking_errors.length > 0 && (
        <div role="alert" data-testid={`${testIdPrefix}-plan-errors`}>
          {plan.blocking_errors.map((e, i) => (
            <p key={`${e.code}-${i}`} className="af-product__warn af-sb__hint">
              阻塞 [{e.code}]：{e.message}
            </p>
          ))}
        </div>
      )}
      {plan.warnings.length > 0 && (
        <div data-testid={`${testIdPrefix}-plan-warnings`}>
          {plan.warnings.map((w, i) => (
            <p key={`${w.code}-${i}`} className="af-sb__hint af-product__muted">
              提示 [{w.code}]：{w.message}
            </p>
          ))}
        </div>
      )}
      <button
        type="button"
        className="af-fold__toggle"
        data-testid={`${testIdPrefix}-ini-toggle`}
        aria-expanded={showIni}
        onClick={() => setShowIni((v) => !v)}
      >
        {showIni ? "▾" : "▸"} 只读 tuning.conf 预览
      </button>
      {showIni && (
        <pre className="af-product__output" data-testid={`${testIdPrefix}-ini-body`}>
          {plan.tuning_ini}
        </pre>
      )}
    </div>
  );
}

/** 挂于已登记 AtlasInfer 引擎详情页的场景化一键切换与启动组件。 */
export function AtlasInferScenarioSwitcher({
  engineId,
  spec,
  revision,
  running,
  onSwitched,
}: {
  engineId: string;
  spec: EngineSpec;
  revision: number;
  running: boolean;
  onSwitched: () => void;
}) {
  const qc = useQueryClient();
  const catalogQ = useQuery({
    queryKey: ["af-engine-presets", "atlasinfer"],
    queryFn: () => fetchEnginePresets("atlasinfer"),
    retry: false,
  });

  const engineModels = useMemo(() => new Set(spec.models ?? []), [spec.models]);
  const modelPresets: EnginePresetItem[] = useMemo(() => {
    const builtins = catalogQ.data?.presets ?? [];
    const customs = catalogQ.data?.custom_presets ?? [];
    return [...builtins, ...customs].filter((p) => engineModels.has(p.model_id));
  }, [catalogQ.data, engineModels]);

  const currentPresetId = spec.preset_meta?.active_preset_id ?? spec.preset_meta?.preset_id ?? "";
  const [selectedPreset, setSelectedPreset] = useState("");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ tone: "ok" | "warn"; text: string } | null>(null);

  useEffect(() => {
    if (modelPresets.length === 0) {
      setSelectedPreset("");
      return;
    }
    const preferred =
      modelPresets.find((p) => p.preset_id === currentPresetId)?.preset_id ??
      modelPresets.find((p) => p.recommended)?.preset_id ??
      modelPresets[0].preset_id;
    setSelectedPreset(preferred);
    setFeedback(null);
  }, [engineId, currentPresetId, modelPresets]);

  const planQ = useQuery({
    queryKey: ["af-engine-preset-plan", selectedPreset],
    queryFn: () => planEnginePreset({ preset_id: selectedPreset }),
    enabled: Boolean(selectedPreset),
    retry: false,
  });

  if (catalogQ.isError || (!catalogQ.isPending && modelPresets.length === 0)) {
    return null;
  }

  const doSwitch = async (start: boolean) => {
    if (!selectedPreset || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const res = await switchEnginePreset({
        engine_id: engineId,
        preset_id: selectedPreset,
        expected_revision: revision,
        start,
      });
      const lcStatus = typeof res.lifecycle?.status === "string" ? res.lifecycle.status : null;
      setFeedback({
        tone: "ok",
        text: start
          ? `已切换至 ${res.preset_id}（rev ${res.revision}）并完成启动${lcStatus ? `（${lcStatus}）` : ""}。`
          : `已写入场景配置 ${res.preset_id}（rev ${res.revision}，未启动实例）。`,
      });
      await qc.invalidateQueries({ queryKey: ["af-engines-config"] });
      await qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
      await qc.invalidateQueries({ queryKey: ["af-gpu"] });
      onSwitched();
    } catch (err) {
      setFeedback({ tone: "warn", text: `场景切换失败：${presetErrorText(err)}` });
    } finally {
      setBusy(false);
    }
  };

  const canAct = Boolean(selectedPreset) && !busy && planQ.data?.ok !== false;

  return (
    <div className="af-fold__body" data-testid={`engine-scenario-switcher-${engineId}`}>
      <div className="af-conn__row">
        <strong>场景化一键切换与启动（全长上下文 Coding Agent）</strong>
        <span data-testid={`engine-current-preset-${engineId}`}>
          <Badge tone={currentPresetId ? "info" : "neutral"}>
            {currentPresetId ? `当前典配：${currentPresetId.split("/")[1] ?? currentPresetId}` : "尚未绑定典配"}
          </Badge>
        </span>
      </div>

      {catalogQ.isPending ? (
        <p className="af-sb__hint af-product__muted">正在加载该模型专属场景…</p>
      ) : (
        <>
          <div className="af-conn__row" data-testid={`engine-scenario-options-${engineId}`}>
            <label htmlFor={`scenario-select-${engineId}`}>选择本模型独立场景</label>
            <select
              id={`scenario-select-${engineId}`}
              className="af-select"
              data-testid={`engine-scenario-select-${engineId}`}
              value={selectedPreset}
              onChange={(e) => {
                setSelectedPreset(e.target.value);
                setFeedback(null);
              }}
            >
              {modelPresets.map((p) => (
                <option key={p.preset_id} value={p.preset_id}>
                  {p.name}
                  {p.recommended ? " ★推荐" : ""}
                  {`（${formatCtx(p.tuning["max-context"])} × BS=${p.tuning["max-concurrency"]}）`}
                </option>
              ))}
            </select>
          </div>

          {selectedPreset && (
            <p className="af-sb__hint af-product__muted">
              {modelPresets.find((p) => p.preset_id === selectedPreset)?.summary ?? ""}
            </p>
          )}

          {planQ.isPending && selectedPreset && (
            <p className="af-sb__hint af-product__muted">正在核算 VRAM / RAM / SSD 三层预算…</p>
          )}
          {planQ.isError && (
            <p className="af-product__warn af-sb__hint" role="alert">
              预算规划读取失败：{presetErrorText(planQ.error)}
            </p>
          )}
          {planQ.data && (
            <PlanBudgetPreview plan={planQ.data} testIdPrefix={`switcher-${engineId}`} />
          )}

          <div className="af-conn__row">
            <button
              type="button"
              className="af-btn af-btn--primary"
              data-testid={`preset-switch-and-start-${engineId}`}
              disabled={!canAct}
              onClick={() => void doSwitch(true)}
            >
              {busy ? "切换并启动中…" : running ? "一键切换场景并重启" : "一键切换场景并启动"}
            </button>
            <button
              type="button"
              className="af-btn"
              data-testid={`preset-switch-only-${engineId}`}
              disabled={!canAct}
              onClick={() => void doSwitch(false)}
            >
              仅应用场景配置
            </button>
          </div>
          {feedback && (
            <p
              className={feedback.tone === "warn" ? "af-product__warn af-sb__hint" : "af-sb__hint af-product__muted"}
              role={feedback.tone === "warn" ? "alert" : "status"}
              data-testid={`preset-switch-feedback-${engineId}`}
            >
              {feedback.text}
            </p>
          )}
        </>
      )}
    </div>
  );
}

/** 挂于 #/local 场景化典配分区：按模型浏览 8 档全长上下文典配、三层预算预览与一键导入新引擎。 */
export function AtlasInferPresetImportCard({
  revision,
  onImported,
}: {
  revision: number;
  onImported: (engineId: string) => void;
}) {
  const qc = useQueryClient();
  const catalogQ = useQuery({
    queryKey: ["af-engine-presets", "atlasinfer"],
    queryFn: () => fetchEnginePresets("atlasinfer"),
    retry: false,
  });

  const modelIds = useMemo(() => Object.keys(catalogQ.data?.models ?? {}), [catalogQ.data]);
  const [modelId, setModelId] = useState("");
  const [presetId, setPresetId] = useState("");
  const [importOpen, setImportOpen] = useState(false);

  const [engineId, setEngineId] = useState("");
  const [modelPath, setModelPath] = useState("");
  const [cacheDir, setCacheDir] = useState("");
  const [device, setDevice] = useState("0");
  const [port, setPort] = useState("18090");
  const [adminPort, setAdminPort] = useState("18091");
  const [ssdGib, setSsdGib] = useState("64");
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [importResult, setImportResult] = useState<{ tone: "ok" | "warn"; text: string } | null>(null);

  useEffect(() => {
    if (!modelId && modelIds.length > 0) {
      setModelId(modelIds[0]);
    }
  }, [modelId, modelIds]);

  const modelPresets = useMemo(() => {
    const all = catalogQ.data?.presets ?? [];
    return all.filter((p) => p.model_id === modelId);
  }, [catalogQ.data, modelId]);

  useEffect(() => {
    if (modelPresets.length === 0) {
      setPresetId("");
      return;
    }
    if (!modelPresets.some((p) => p.preset_id === presetId)) {
      const def = modelPresets.find((p) => p.recommended) ?? modelPresets[0];
      setPresetId(def.preset_id);
    }
  }, [modelPresets, presetId]);

  const planQ = useQuery({
    queryKey: ["af-engine-preset-plan", presetId, ssdGib],
    queryFn: () =>
      planEnginePreset({
        preset_id: presetId,
        ...(ssdGib.trim() !== "" && Number.isInteger(Number(ssdGib)) ? { disk_kv_gib: Number(ssdGib) } : {}),
      }),
    enabled: Boolean(presetId),
    retry: false,
  });

  const runImport = async (dryRun: boolean) => {
    if (!presetId || busy) return;
    setBusy(true);
    setImportResult(null);
    try {
      const res = await importEnginePreset({
        expected_revision: revision,
        preset_id: presetId,
        engine_id: engineId.trim(),
        model_path: modelPath.trim(),
        cache_dir: cacheDir.trim(),
        device: device.trim(),
        port: Number(port),
        admin_port: Number(adminPort),
        ...(ssdGib.trim() !== "" && Number.isInteger(Number(ssdGib)) ? { disk_kv_gib: Number(ssdGib) } : {}),
        overwrite,
        dry_run: dryRun,
      });
      if (dryRun) {
        setImportResult({
          tone: "ok",
          text: `预演通过（零写盘）：将写入 ${res.tuning_path} 并登记受管引擎 ${res.engine_id}（场景 ${res.scenario}）。`,
        });
      } else {
        setImportResult({
          tone: "ok",
          text: `已导入并登记引擎 ${res.engine_id}（rev ${res.revision}，场景 ${res.scenario}），可在上方一键启动。`,
        });
        await qc.invalidateQueries({ queryKey: ["af-engines-config"] });
        await qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
        onImported(res.engine_id);
      }
    } catch (err) {
      setImportResult({ tone: "warn", text: `导入失败：${presetErrorText(err)}` });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      title="AtlasInfer 分模型全长上下文典配（256K / 512K / 1M）"
      actions={
        catalogQ.data ? (
          <span data-testid="local-preset-count">
            <Badge tone="neutral">{catalogQ.data.presets.length} 档内置典配</Badge>
          </span>
        ) : null
      }
    >
      <div className="af-product" data-testid="local-preset-catalog">
        {catalogQ.isPending && <p className="wb-note">正在加载内置典配目录…</p>}
        {catalogQ.isError && (
          <p className="af-product__muted" role="alert" data-testid="local-preset-error">
            典配目录暂不可用：{presetErrorText(catalogQ.error)}
          </p>
        )}
        {catalogQ.data && (
          <>
            <p className="wb-note">
              每个模型独立定义长上下文 Coding Agent 场景与三层内存上限（零 Swap 不变量）；已登记的 AtlasInfer 引擎可在上方直接「一键切换场景并启动」。
            </p>
            <div className="af-conn__row">
              <label htmlFor="preset-import-model">① 选择模型</label>
              <select
                id="preset-import-model"
                className="af-select"
                data-testid="preset-catalog-model-select"
                value={modelId}
                onChange={(e) => setModelId(e.target.value)}
              >
                {modelIds.map((mid) => (
                  <option key={mid} value={mid}>
                    {catalogQ.data.models[mid]?.display_name ?? mid}
                  </option>
                ))}
              </select>
            </div>
            <div className="af-conn__row">
              <label htmlFor="preset-import-scenario">② 本模型独立场景</label>
              <select
                id="preset-import-scenario"
                className="af-select"
                data-testid="preset-catalog-preset-select"
                value={presetId}
                onChange={(e) => setPresetId(e.target.value)}
              >
                {modelPresets.map((p) => (
                  <option key={p.preset_id} value={p.preset_id}>
                    {p.name}
                    {p.recommended ? " ★推荐" : ""}
                    {`（${formatCtx(p.tuning["max-context"])} × BS=${p.tuning["max-concurrency"]}）`}
                  </option>
                ))}
              </select>
            </div>

            {planQ.data && <PlanBudgetPreview plan={planQ.data} testIdPrefix="catalog" />}

            <button
              type="button"
              className="af-fold__toggle"
              data-testid="preset-import-toggle"
              aria-expanded={importOpen}
              onClick={() => setImportOpen((v) => !v)}
            >
              {importOpen ? "▾" : "▸"} 从当前典配导入并登记新本地引擎
            </button>
            {importOpen && (
              <div className="af-product__form" data-testid="preset-import-form">
                <label>
                  引擎标识 (engine_id)
                  <input
                    className="af-input"
                    data-testid="preset-import-engine-id"
                    placeholder="atlasinfer-muse"
                    value={engineId}
                    onChange={(e) => setEngineId(e.target.value)}
                  />
                </label>
                <label>
                  宿主机模型绝对路径 (model_path)
                  <input
                    className="af-input"
                    data-testid="preset-import-model-path"
                    placeholder="/models/model.ninfer"
                    value={modelPath}
                    onChange={(e) => setModelPath(e.target.value)}
                  />
                </label>
                <label>
                  独立持久化缓存目录 (cache_dir，不得与模型目录嵌套)
                  <input
                    className="af-input"
                    data-testid="preset-import-cache-dir"
                    placeholder="/cache/atlasinfer-model"
                    value={cacheDir}
                    onChange={(e) => setCacheDir(e.target.value)}
                  />
                </label>
                <label>
                  独占 GPU (UUID 或索引)
                  <input
                    className="af-input"
                    data-testid="preset-import-device"
                    value={device}
                    onChange={(e) => setDevice(e.target.value)}
                  />
                </label>
                <label>
                  数据口 (port)
                  <input
                    className="af-input"
                    type="number"
                    data-testid="preset-import-port"
                    value={port}
                    onChange={(e) => setPort(e.target.value)}
                  />
                </label>
                <label>
                  管理口 (admin_port)
                  <input
                    className="af-input"
                    type="number"
                    data-testid="preset-import-admin-port"
                    value={adminPort}
                    onChange={(e) => setAdminPort(e.target.value)}
                  />
                </label>
                <label>
                  持久化 SSD 配额 (GiB)
                  <input
                    className="af-input"
                    type="number"
                    data-testid="preset-import-ssd"
                    value={ssdGib}
                    onChange={(e) => setSsdGib(e.target.value)}
                  />
                </label>
                <label className="af-conn__check af-conn__row">
                  <input
                    type="checkbox"
                    data-testid="preset-import-overwrite"
                    checked={overwrite}
                    onChange={(e) => setOverwrite(e.target.checked)}
                  />
                  覆盖同名已登记引擎（overwrite）
                </label>
                <div className="af-conn__row">
                  <button
                    type="button"
                    className="af-btn"
                    data-testid="preset-import-dryrun"
                    disabled={busy || !engineId.trim() || !modelPath.trim() || !cacheDir.trim()}
                    onClick={() => void runImport(true)}
                  >
                    预览配置 (dry-run)
                  </button>
                  <button
                    type="button"
                    className="af-btn af-btn--primary"
                    data-testid="preset-import-apply"
                    disabled={
                      busy || !engineId.trim() || !modelPath.trim() || !cacheDir.trim() || planQ.data?.ok === false
                    }
                    onClick={() => void runImport(false)}
                  >
                    导入并登记受管引擎
                  </button>
                </div>
                {importResult && (
                  <p
                    className={
                      importResult.tone === "warn" ? "af-product__warn af-sb__hint" : "af-sb__hint af-product__muted"
                    }
                    role={importResult.tone === "warn" ? "alert" : "status"}
                    data-testid="preset-import-feedback"
                  >
                    {importResult.text}
                  </p>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </Card>
  );
}
