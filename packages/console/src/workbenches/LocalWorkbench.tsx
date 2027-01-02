// S7-③ 本地推理工作台（O5 设计 §3.3）：专职管理本机硬件推理。
// - Master-Detail：左列实例（名称/模型/端口/ctx/健康徽标/需重启徽标）；
//   右侧生命周期（启动/停止/休眠释放/重启生效——映射既有
//   POST /admin/engines/<id>/{start,stop,sleep} 零新生命周期语义）。
// - 参数表单：port / ctx（params.ctx_size）/ batch_size / gpu_role /
//   idle_timeout_s / 模型库（只读）/ anthropic_native；高级 launch.argv +
//   Docker env 折叠。保存 = PUT /admin/engines 域级 CAS（声明≠运行值契约：
//   只写 engines.json 不打断在途流，运行中实例标「需重启」引导显式重启）。
//   docker 形 params 编辑禁用（惰性字段——容器发射参数由 image/env 表达）。
//   argv 含对应硬值与 params 双源并存 → 「需检查」标注（P-O5-4）。
// - 能力包目录平台过滤：默认仅本机兼容条目 +「显示非当前平台」复选；
//   消费 /admin/deploy/options platform_note / native_packs；占位条目安装
//   带 image_override 输入（R-O3-2 真镜像不落公开 catalog）。
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card } from "@atlaswork/ui-kit";
import {
  engineAction,
  fetchEngineRsi,
  fetchEnginesConfig,
  fetchEnginesRuntime,
  type EngineRuntime,
  type EngineSpec,
} from "../api/af/engines";
import { fetchGatewayStatus } from "../api/af/status";
import { fetchPacksCatalog } from "../api/packs";
import { apiErrorMessage } from "../api/client";
import { useSaveGuard, withWriteTimeout, WRITE_CONFIG, type VerifyOutcome } from "../lib/useSaveGuard";
import { setRouteDirty } from "../lib/dirtyForm";
import { SectionLinks, WorkbenchSection } from "./WorkbenchSections";
import { AtlasInferPresetImportCard, AtlasInferScenarioSwitcher } from "./LocalPresetPanels";
import { SceneSwitcherBar } from "./SceneSwitcherBar";
import "./workbenches.css";
import "./workbenchLayout.css";

type PacksCatalogEntry = {
  pack_id: string;
  display_name?: string;
  capability?: string;
  platforms?: string[];
  synthetic_placeholder?: boolean;
  summary?: string;
  manifest?: { runtime?: { engine?: string }; model?: { id?: string } };
};

/** P-O5-4：argv 硬值旗标清单（params 双源并存 → 「需检查」）。 */
const CTX_HARD_FLAGS = ["--ctx-size", "--ctx_size", "--max-model-len", "--max_model_len", "--ctx", "-c"];
const BATCH_HARD_FLAGS = ["--batch-size", "--batch_size", "--max-batch-size", "-b"];

function argvHasHardFlag(argv: string[], flags: string[]): boolean {
  return argv.some((a) => flags.includes(a));
}

const RESTART_FLAGS_KEY = "local-restart-flags";

function readRestartFlags(): Record<string, boolean> {
  try {
    return JSON.parse(window.localStorage.getItem(RESTART_FLAGS_KEY) ?? "{}") as Record<string, boolean>;
  } catch {
    return {};
  }
}

function writeRestartFlags(flags: Record<string, boolean>): void {
  try {
    window.localStorage.setItem(RESTART_FLAGS_KEY, JSON.stringify(flags));
  } catch { /* 会话内仍生效 */ }
}

export function LocalWorkbench() {
  const qc = useQueryClient();
  const statusQ = useQuery({ queryKey: ["af-status"], queryFn: fetchGatewayStatus, refetchInterval: 5000 });
  const configQ = useQuery({ queryKey: ["af-engines-config"], queryFn: fetchEnginesConfig });
  const runtimeQ = useQuery({ queryKey: ["af-engines-runtime"], queryFn: fetchEnginesRuntime, refetchInterval: 5000 });
  const deployQ = useQuery({ queryKey: ["af-deploy-options"], queryFn: async () => {
    return await fetch("/admin/deploy/options").then((r) => r.json()) as {
      platform_note?: string; native_packs?: string[]; platform?: { os?: string };
    };
  } });
  const packsQ = useQuery({ queryKey: ["af-packs-catalog"], queryFn: fetchPacksCatalog });

  const engineDomain = statusQ.data?.capabilities ? statusQ.data.capabilities.engine_domain : null;

  const [selected, setSelected] = useState<string | null>(null);
  const [restartFlags, setRestartFlags] = useState<Record<string, boolean>>(() => readRestartFlags());
  // S7h-2 草稿 CAS 纪律：草稿携带创建时的 engineId + revision——提交体用
  // **草稿创建时**的 expected_revision（后台视图被推进不静默换基）；409 →
  // 保留未保存编辑 + 提示刷新合并。
  const [draft, setDraft] = useState<{
    engineId: string; revision: number;
    port: string; ctx: string; batch: string; idle: string;
    gpuRole: string; anthropicNative: boolean; poolManaged: boolean; argvJson: string; envJson: string;
  } | null>(null);
  const [saveNote, setSaveNote] = useState<string | null>(null);
  const [restartNote, setRestartNote] = useState<string | null>(null);
  const [showOtherPlatforms, setShowOtherPlatforms] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [installNote, setInstallNote] = useState<string | null>(null);

  const engineSpecs = configQ.data?.engines;
  const specs = engineSpecs ?? {};
  const runtime = runtimeQ.data?.engines ?? {};
  const ids = useMemo(() => Object.keys(engineSpecs ?? {}).sort(), [engineSpecs]);
  const activeId = selected && specs[selected] ? selected : ids[0] ?? null;

  // W3（FR-23）：保存守卫（模块级注册表锁+待核验四分类）+ 冲突态 + 脏注册
  const guard = useSaveGuard();
  const [conflict, setConflict] = useState<{ currentRevision: number | null } | null>(null);
  const [showConflictDiff, setShowConflictDiff] = useState(false);
  const draftSnapshotRef = useRef<string | null>(null);
  const verifyCtxRef = useRef<{ baselineRevision: number; expected: string; engineId: string } | null>(null);
  useEffect(() => {
    // 引擎被删/未选 → 草稿复位（脏随之清）
    setDraft(null);
    setSaveNote(null);
    setConflict(null);
    setShowConflictDiff(false);
  }, [activeId]);
  // 脏判定：草稿快照对比（编辑未保存=脏；保存成功/载入即清）→ 注册给 Shell 守卫
  useEffect(() => {
    const d = draft != null && draftSnapshotRef.current != null
      && JSON.stringify(draft) !== draftSnapshotRef.current;
    setRouteDirty("local", activeId ?? "-", d);
    return () => setRouteDirty("local", activeId ?? "-", false);
  }, [draft, activeId]);

  if (engineDomain === false) {
    return (
      <div className="af-product" data-testid="workbench-local">
        <Card title="本地推理">
          <p className="af-product__muted" data-testid="local-offline">
            本机未启用——引擎域未启用，实例与能力包面板折叠。
          </p>
        </Card>
      </div>
    );
  }

  const spec: EngineSpec | null = activeId ? specs[activeId] ?? null : null;
  const rt: EngineRuntime | undefined = activeId ? runtime[activeId] : undefined;
  const running = !!rt && rt.ownership !== "stopped" && rt.ownership !== "unknown";

  const loadDraft = () => {
    if (!spec || !activeId || !configQ.data) return;
    const nextDraft = {
      engineId: activeId,
      revision: configQ.data.revision,   // S7h-2：草稿创建时锚定基版本
      port: String(spec.port ?? ""),
      ctx: spec.params?.ctx_size != null ? String(spec.params.ctx_size) : "",
      batch: spec.params?.batch_size != null ? String(spec.params.batch_size) : "",
      idle: spec.idle_timeout_s != null ? String(spec.idle_timeout_s) : "",
      gpuRole: spec.gpu_role ?? "none",
      anthropicNative: spec.anthropic_native === true,
      poolManaged: spec.pool_managed === true,
      // S7h-3：argv/env 结构化真值 JSON 形态（join/split 往返破坏含空白/
      // 换行的元素）；保存时 parse 校验，非法 JSON 阻断保存。
      argvJson: JSON.stringify(spec.launch?.argv ?? [], null, 2),
      envJson: JSON.stringify(spec.launch?.env ?? {}, null, 2),
    };
    setDraft(nextDraft);
    draftSnapshotRef.current = JSON.stringify(nextDraft);
    setConflict(null);
    setShowConflictDiff(false);
  };
  // 选中即装载草稿（无草稿或草稿属其他引擎时）
  if (spec && activeId && (!draft || draft.engineId !== activeId)) loadDraft();
  const saveKey = activeId ? `engine-save:${activeId}` : "engine-save:-";

  const verifyNote = (o: VerifyOutcome): string =>
    o === "applied" ? "核对：已应用（revision 已推进，字段与本次保存一致）。"
    : o === "unchanged" ? "核对：未变化（revision 未推进——本次写入未生效，可重新保存）。"
    : o === "other_changes" ? "核对：其他更改（revision 已推进但字段与本次草稿不一致——请载入最新后编辑）。"
    : "核对：无法确认——保持待核验，保存已禁用；可用「重新核对」（只读）。";

  const readbackVerify = async (): Promise<VerifyOutcome> => {
    const ctx = verifyCtxRef.current;
    if (!ctx) return "unconfirmed";
    const cfg = await fetchEnginesConfig();
    if (cfg.revision === ctx.baselineRevision) return "unchanged";
    const spec2 = cfg.engines[ctx.engineId];
    return spec2 != null && JSON.stringify(spec2) === ctx.expected ? "applied" : "other_changes";
  };

  const save = async () => {
    if (!draft || draft.engineId !== activeId || !configQ.data) return;
    // S7h-3：JSON parse 校验（非法阻断保存并标注）
    let argv: string[] | undefined;
    let env: Record<string, string> | undefined;
    try {
      const parsedArgv = JSON.parse(draft.argvJson) as unknown;
      if (!Array.isArray(parsedArgv) || !parsedArgv.every((a) => typeof a === "string")) {
        setSaveNote("argv 须为字符串数组的 JSON（非法 JSON 已阻断保存）。");
        return;
      }
      argv = parsedArgv;
      const parsedEnv = JSON.parse(draft.envJson) as unknown;
      if (parsedEnv === null || typeof parsedEnv !== "object"
          || Array.isArray(parsedEnv)
          || !Object.values(parsedEnv).every((v) => typeof v === "string")) {
        setSaveNote("env 须为字符串到字符串对象的 JSON（非法 JSON 已阻断保存）。");
        return;
      }
      env = parsedEnv as Record<string, string>;
    } catch {
      setSaveNote("argv/env JSON 解析失败——非法 JSON 已阻断保存（请修正后重试）。");
      return;
    }
    const next = JSON.parse(JSON.stringify(configQ.data.engines)) as Record<string, EngineSpec>;
    const target = next[activeId];
    if (!target) return;
    target.port = Number(draft.port);
    if (target.type === "docker") {
      // 惰性字段：docker 不消费 params——表单禁用且不落写
    } else {
      const ctx = Number(draft.ctx);
      const batch = Number(draft.batch);
      if (draft.ctx.trim() && draft.batch.trim() && Number.isInteger(ctx) && ctx > 0
          && Number.isInteger(batch) && batch > 0) {
        target.params = { ctx_size: ctx, batch_size: batch };
      } else {
        delete target.params;
      }
    }
    target.gpu_role = draft.gpuRole as EngineSpec["gpu_role"];
    if (draft.idle.trim()) target.idle_timeout_s = Number(draft.idle);
    else delete target.idle_timeout_s;
    target.anthropic_native = draft.anthropicNative;
    const isLlmTask = !target.task || target.task === "llm";
    if (isLlmTask) {
      if (draft.poolManaged) target.pool_managed = true;
      else if ("pool_managed" in target) target.pool_managed = false;
    } else {
      delete target.pool_managed;
    }
    if (target.type !== "docker") target.launch = { ...target.launch, argv };
    if (Object.keys(env).length) target.launch = { ...target.launch, env };
    else if (target.launch) delete target.launch.env;
    const prevDraft = draftSnapshotRef.current
      ? JSON.parse(draftSnapshotRef.current) as typeof draft
      : null;
    const stripPoolManaged = (d: typeof draft) => {
      const { poolManaged: _pm, ...rest } = d;
      return JSON.stringify(rest);
    };
    const onlyPoolManagedChanged = prevDraft != null
      && stripPoolManaged(prevDraft) === stripPoolManaged(draft)
      && prevDraft.poolManaged !== draft.poolManaged;
    // W3（P3+A2 修订）：同步注册表锁在**全部校验通过后**才获取，acquire 后
    // 所有路径进单一 try/finally（校验失败提前 return 不再绕开 release 死锁）。
    if (!guard.acquire(saveKey)) return;   // acquire 后所有路径经下方 finally 释放
    verifyCtxRef.current = { baselineRevision: draft.revision, expected: JSON.stringify(target), engineId: activeId };
    try {
      let res: Response;
      try {
        res = await withWriteTimeout(fetch("/admin/engines", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          // S7h-2：expected_revision = 草稿创建时的基版本
          body: JSON.stringify({ engines: next, expected_revision: draft.revision }),
        }), WRITE_CONFIG.timeoutMs);
      } catch {
        // W3（P4）：网络类失败（断网/连接断）→ 待核验四分类读回（只读）；
        // 红线：不自动重发写请求，重提必须用户手动再点保存。
        const outcome = await guard.verifyWrite(saveKey, "保存", readbackVerify);
        setSaveNote(`网络错误：${apiErrorMessage(new Error("network"))}——${verifyNote(outcome)}`);
        return;
      }
      const body = await res.json().catch(() => ({})) as {
        issues?: string[]; error?: string; current_revision?: number;
      };
      if (res.status === 409) {
        // S7h-2+W3（P2）：不静默覆盖——保留未保存编辑 + 冲突处置三动作
        //（重锚/弃稿/对比差异，均不自动重发写请求；重提由用户再点保存）。
        setConflict({ currentRevision: body.current_revision ?? null });
        setSaveNote(`配置冲突：他端已更新（当前 revision ${body.current_revision ?? "未知"}）——`
          + "未保存编辑已保留，请选择下方处置动作。");
        await qc.invalidateQueries({ queryKey: ["af-engines-config"] });
        return;
      }
      if (res.status >= 500) {
        // W3（P4）：请求已抵网关可能已写入 → 待核验四分类读回
        const outcome = await guard.verifyWrite(saveKey, "保存", readbackVerify);
        setSaveNote(`保存失败（HTTP ${res.status}）——${verifyNote(outcome)}`);
        return;
      }
      if (!res.ok) {
        // 4xx（非 409）：请求确定未写入（服务端校验拒绝）——如实呈现，非待核验
        setSaveNote(body.issues?.length ? `校验拒绝：${body.issues.join("；")}` : `保存失败（HTTP ${res.status}）`);
        return;
      }
      setConflict(null);
      setShowConflictDiff(false);
      draftSnapshotRef.current = JSON.stringify(draft);   // 保存成功清脏
      if (onlyPoolManagedChanged) {
        setSaveNote("已保存（模型池纳入状态立即生效，无需重启引擎）。");
      } else {
        setSaveNote("已保存（声明≠运行值——运行中实例需重启生效）。");
        const flags = { ...readRestartFlags() };
        if (running) flags[activeId] = true;
        else delete flags[activeId];
        writeRestartFlags(flags);
        setRestartFlags(flags);
      }
      await qc.invalidateQueries({ queryKey: ["af-engines-config"] });
      await qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
      await qc.invalidateQueries({ queryKey: ["af-pools-catalog"] });
      await qc.invalidateQueries({ queryKey: ["af-pools-status"] });
    } finally {
      guard.release(saveKey);
    }
  };

  const reverify = async (): Promise<void> => {
    // W3（P4）：「重新核对」只读动作——不重发写请求
    await guard.verifyWrite(saveKey, "重新核对", readbackVerify);
  };

  const reanchorConflict = (): void => {
    // W3（P2）：以我为准=重锚新 expected revision+保留草稿 → 回编辑态重出确认行；
    // 重提由用户再点保存（不自动重发）。
    if (!conflict || !draft) return;
    setDraft({ ...draft, revision: conflict.currentRevision ?? draft.revision });
    setConflict(null);
    setShowConflictDiff(false);
    setSaveNote(`已重锚到 revision ${conflict.currentRevision ?? draft.revision}——请核对变更后重新保存。`);
  };

  const discardDraft = (): void => {
    // W3（P2）：以远端为准=弃稿载入最新
    setConflict(null);
    setShowConflictDiff(false);
    setSaveNote(null);
    loadDraft();
  };

  // Q04 T3（D2/收编②）：旗标清除双门=动作 verdict.ok ∧ 服务端 spec_match=="match"。
  // unknown/drift/缺字段 → 保留（unknown≠match 防假清——升级前存量/adopted 前代；
  // 服务端真值自愈，localStorage 陈旧旗标仅提示性）。
  // W3（B2 修订）：引擎动作互斥锁（锁键表 engine-action:<kind>:<id>——
  // Q04 语义沿用，仅经注册表挂锁防并发重复动作）。
  const actLock = async (kind: string, fn: () => Promise<void>): Promise<void> => {
    const key = activeId ? `engine-action:${kind}:${activeId}` : null;
    if (!key || !guard.acquire(key)) return;
    try { await fn(); } finally { guard.release(key); }
  };

  const clearFlagIfTakenOver = async (id: string): Promise<boolean> => {
    try {
      const runtime = await fetchEnginesRuntime();
      if (runtime.engines[id]?.spec_match !== "match") return false;
    } catch {
      return false;  // 运行态读失败=证据未确认 → 保留
    }
    const flags = { ...readRestartFlags() };
    delete flags[id];
    writeRestartFlags(flags);
    setRestartFlags(flags);
    return true;
  };

  const act = (action: "start" | "stop" | "sleep"): Promise<void> =>
    actLock(action, async () => {
      await actInner(action);
    });

  const actInner = async (action: "start" | "stop" | "sleep") => {
    if (!activeId) return;
    const verdict = await engineAction(activeId, action);
    if (action === "stop" && verdict.ok) {
      // 停止=无运行实例，旗标失义即清（save() 同语义）
      const flags = { ...readRestartFlags() };
      delete flags[activeId];
      writeRestartFlags(flags);
      setRestartFlags(flags);
    } else if (action === "start") {
      // Q04 T3：verdict.ok ∧ spec_match==match 才清（F03 误清根因收敛）
      if (verdict.ok) await clearFlagIfTakenOver(activeId);
    }
    await qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
    await qc.invalidateQueries({ queryKey: ["af-gpu"] });
  };

  const restart = (): Promise<void> => actLock("restart", async () => { await restartInner(); });

  const restartInner = async () => {
    if (!activeId) return;
    // Q04 T3（D1）：restart=服务端原子动作（stop→start 组合在 mgr 内，docker/
    // foreign/sleeping/回滚语义全继承）；单一 verdict。S7h-1 fail-open 语义随
    // 组合下沉服务端——console 面只按 verdict 分流呈现。
    const verdict = await engineAction(activeId, "restart");
    if (verdict.ok) {
      const taken = await clearFlagIfTakenOver(activeId);
      setRestartNote(taken ? null
        : "重启完成但接管证据未确认（spec_match 未达 match）——需重启警示保留。");
    } else if (verdict.kind === "conflict") {
      // Review Focus：restart 长窗撞生命周期并发 → 呈「重启中」非错误横幅
      setRestartNote(`重启中（生命周期操作并发，稍后重试）：${verdict.detail ?? verdict.error}`);
    } else {
      const why = verdict.kind === "invalid" ? verdict.issues.join("；")
        : verdict.message;
      setRestartNote(`重启失败（${why}）——需重启警示保留，请处理后重试。`);
    }
    await qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
    await qc.invalidateQueries({ queryKey: ["af-gpu"] });
  };

  const hostOs = deployQ.data?.platform?.os ?? "";
  const nativePacks = new Set(deployQ.data?.native_packs ?? []);
  const entries = (packsQ.data?.packs ?? []) as PacksCatalogEntry[];
  const compatible = (e: PacksCatalogEntry) =>
    !e.platforms?.length || (hostOs && e.platforms.includes(hostOs));
  const visiblePacks = entries.filter((e) => showOtherPlatforms || compatible(e));

  return (
    <div className="af-product wb-wide" data-testid="workbench-local">
      <SectionLinks label="本地推理分区" sections={[
        { id: "local-scenes", label: "场景切换" },
        { id: "local-engines", label: "引擎实例" },
        { id: "local-presets", label: "场景化典配" },
        { id: "local-packs", label: "能力包目录" },
      ]} />
      <WorkbenchSection id="local-scenes" title="场景快捷控制">
        <SceneSwitcherBar />
      </WorkbenchSection>
      <WorkbenchSection id="local-engines" title="引擎实例">
        <Card actions={configQ.isSuccess && <Badge tone="neutral">{ids.length} 个引擎</Badge>}>
          <p className="wb-note">选择引擎，查看运行状态、操作实例或编辑启动配置。</p>
          {runtimeQ.isError && <p className="wb-note" role="status">运行状态读取失败，暂无法确认实例状态。</p>}
          {configQ.isError ? (
            <p className="af-product__muted" role="alert">读取引擎配置失败：{apiErrorMessage(configQ.error)}</p>
          ) : configQ.isPending ? (
            <p className="wb-note">正在读取引擎…</p>
          ) : ids.length === 0 ? (
            <p className="af-product__muted">
              尚无引擎声明。请在下方选择适配本机的能力包，安装后即可配置模型。
            </p>
          ) : (
            <div className="af-md wb-master" data-testid="local-master">
              <div className="af-md__list">
                {ids.map((id) => {
                  const s = specs[id];
                  const r = runtime[id];
                  return (
                    <button
                      key={id}
                      type="button"
                      className={`af-md__item${activeId === id ? " is-active" : ""}`}
                      aria-pressed={activeId === id}
                      data-testid={`engine-item-${id}`}
                      onClick={(event) => {
                        setSelected(id);
                        const detail = event.currentTarget.closest(".af-md")?.lastElementChild;
                        if (window.innerWidth <= 900) requestAnimationFrame(() => detail?.scrollIntoView?.({ block: "start" }));
                      }}
                    >
                      <span className="af-md__title">
                        {id}
                        {restartFlags[id] && <Badge tone="warn">需重启</Badge>}
                      </span>
                      <span className="af-md__meta">
                        {(s.models ?? []).join(", ") || "—"} · 端口 {s.port}
                        {s.params?.ctx_size ? ` · ctx ${s.params.ctx_size}` : ""}
                        {s.preset_meta?.preset_id ? ` · ${s.preset_meta.preset_id.split("/")[1] ?? s.preset_meta.preset_id}` : ""}
                      </span>
                      <span className="wb-badges" data-testid={`engine-health-${id}`}>
                        <HealthBadge runtime={runtimeQ.isError ? undefined : r} />
                        {s.pool_managed === true && <Badge tone="info">已入模型池</Badge>}
                        {r?.ownership === "foreign" && !runtimeQ.isError && <Badge tone="info">外部托管</Badge>}
                        {r?.ownership === "owned" && !runtimeQ.isError && <Badge tone="info">AtlasFabric 管理</Badge>}
                      </span>
                    </button>
                  );
                })}
              </div>
              {spec && activeId && (
                <div className="wb-master-detail" data-testid={`engine-detail-${activeId}`}>
                  <div className="wb-detail-heading">
                    <h4>{activeId}</h4>
                    <span className="wb-note">{spec.models?.length ? spec.models.join("、") : "暂无声明模型"}</span>
                  </div>
                  <div className="af-sb__toolbar">
                    <button type="button" className="af-btn af-btn--primary" data-testid="engine-action-start" onClick={() => void act("start")}>启动</button>
                    <button type="button" className="af-btn" data-testid="engine-action-stop" onClick={() => void act("stop")}>停止</button>
                    {rt?.sleep_supported && (
                      <button type="button" className="af-btn" data-testid="engine-action-sleep" onClick={() => void act("sleep")}>休眠释放</button>
                    )}
                    <button type="button" className="af-btn" data-testid="engine-action-restart" onClick={() => void restart()}>重启生效</button>
                    {restartFlags[activeId] && <Badge tone="warn" title="声明已改，运行值待重启接管">需重启</Badge>}
                    {/* W3（P1）：生效态徽章——ownership/spec_match 口径（运行态无实例
                        revision，禁止拿配置 revision 自比伪造「已生效」） */}
                    <span data-testid={`engine-effective-${activeId}`}>
                      <EffectiveBadge runtime={rt} restartFlag={!!restartFlags[activeId]} />
                    </span>
                    {rt?.model_evidence && (
                      <span data-testid={`engine-model-evidence-${activeId}`}>
                        <Badge
                          tone={rt.model_evidence.state === "matched" ? "ok" : rt.model_evidence.state === "mismatch" ? "crit" : "warn"}
                          title={rt.model_evidence.reason ?? undefined}
                        >
                          {rt.model_evidence.state === "matched"
                            ? `模型就绪: ${rt.model_evidence.served_name ?? "已匹配"}`
                            : rt.model_evidence.state === "mismatch"
                              ? "模型不匹配"
                              : "模型未核验"}
                        </Badge>
                      </span>
                    )}
                    {rt?.admin_plane && rt.admin_plane.state !== "unconfigured" && (
                      <span data-testid={`engine-admin-plane-${activeId}`}>
                        <Badge tone={rt.admin_plane.state === "ok" ? "ok" : "warn"}>
                          {rt.admin_plane.state === "ok" ? "管理口正常" : "管理口降级"}
                        </Badge>
                      </span>
                    )}
                    {rt?.metal_evidence?.verified && (
                      <span data-testid={`engine-metal-evidence-${activeId}`}>
                        <Badge tone="ok">
                          Metal {rt.metal_evidence.offloaded_layers ?? "?"}/{rt.metal_evidence.total_layers ?? "?"} 层
                        </Badge>
                      </span>
                    )}
                    <button type="button" className="af-btn" data-testid="engine-requery"
                      onClick={() => {
                        // W3（P1）：phase-4 local 行「允许重新查询」——只读刷新
                        void qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
                        void qc.invalidateQueries({ queryKey: ["af-engines-config"] });
                      }}>重新查询</button>
                  </div>
                  <span data-testid={`engine-restart-flag-${activeId}`} style={{ display: restartFlags[activeId] ? undefined : "none" }} />
                  {spec.managed_adapter === "atlasinfer" && (
                    <AtlasInferScenarioSwitcher
                      engineId={activeId}
                      spec={spec}
                      revision={configQ.data?.revision ?? 0}
                      running={running}
                      onSwitched={() => {
                        const flags = { ...readRestartFlags() };
                        delete flags[activeId];
                        writeRestartFlags(flags);
                        setRestartFlags(flags);
                      }}
                    />
                  )}
                  {spec.managed_adapter === "atlasinfer" && (
                    <AtlasInferRsiPanel engineId={activeId} />
                  )}
                  <div className="af-product__form">
                    <label>
                      监听端口 (port)
                      <input className="af-input" data-testid="param-port" type="number" value={draft?.port ?? ""}
                        onChange={(e) => setDraft((d) => d ? { ...d, port: e.target.value } : d)} />
                    </label>
                    <label>
                      上下文长度 (ctx / max_model_len)
                      <input className="af-input" data-testid="param-ctx" type="number"
                        disabled={spec.type === "docker"}
                        value={draft?.ctx ?? ""}
                        onChange={(e) => setDraft((d) => d ? { ...d, ctx: e.target.value } : d)} />
                    </label>
                    <label>
                      批处理大小 (batch_size)
                      <input className="af-input" data-testid="param-batch" type="number"
                        disabled={spec.type === "docker"}
                        value={draft?.batch ?? ""}
                        onChange={(e) => setDraft((d) => d ? { ...d, batch: e.target.value } : d)} />
                    </label>
                    <label>
                      资源角色 (gpu_role)
                      <select className="af-select" data-testid="param-gpu-role" value={draft?.gpuRole ?? "none"}
                        onChange={(e) => setDraft((d) => d ? { ...d, gpuRole: e.target.value } : d)}>
                        <option value="exclusive">exclusive（独占）</option>
                        <option value="shared">shared（共享）</option>
                        <option value="none">none（无 GPU）</option>
                      </select>
                    </label>
                    <label>
                      空闲自动释放 (idle_timeout_s)
                      <input className="af-input" data-testid="param-idle" type="number" value={draft?.idle ?? ""}
                        onChange={(e) => setDraft((d) => d ? { ...d, idle: e.target.value } : d)} />
                    </label>
                    <label className="af-conn__check af-conn__row">
                      <input type="checkbox" data-testid="param-anthropic-native"
                        checked={draft?.anthropicNative ?? false}
                        onChange={(e) => setDraft((d) => d ? { ...d, anthropicNative: e.target.checked } : d)} />
                      anthropic_native（/v1/messages verbatim 直通）
                    </label>
                    <label className="af-conn__check af-conn__row">
                      <input type="checkbox" data-testid="param-pool-managed"
                        disabled={spec.task != null && spec.task !== "llm"}
                        checked={spec.task != null && spec.task !== "llm" ? false : (draft?.poolManaged ?? false)}
                        onChange={(e) => setDraft((d) => d ? { ...d, poolManaged: e.target.checked } : d)} />
                      纳入模型池管理（供多 Coding Agent 编排；配置完成即可选入，无需预先启动）
                    </label>
                    {spec.task != null && spec.task !== "llm" && (
                      <p className="af-sb__hint af-product__muted" data-testid="param-pool-managed-note">
                        仅 task=llm 引擎可纳入模型池管理（当前任务类型：{spec.task}）。
                      </p>
                    )}
                    <p className="af-sb__hint af-product__muted">
                      模型库（只读）：{(spec.models ?? []).join("、") || "—"}
                      {spec.type === "docker" && spec.image ? ` · 镜像 ${spec.image}` : ""}
                    </p>
                    {spec.type === "docker" && (
                      <p className="af-sb__hint af-product__muted" data-testid="param-lazy-note">
                        docker 形引擎推理参数为惰性字段（本版本容器发射参数由 image/env 表达）——ctx/batch 编辑禁用。
                      </p>
                    )}
                    {spec.type !== "docker" && spec.params
                      && ((spec.params.ctx_size != null && argvHasHardFlag(spec.launch?.argv ?? [], CTX_HARD_FLAGS))
                          || (spec.params.batch_size != null && argvHasHardFlag(spec.launch?.argv ?? [], BATCH_HARD_FLAGS))) && (
                      <p className="af-product__warn af-sb__hint" data-testid={`param-hardvalue-flag-${activeId}`}>
                        需检查：launch.argv 含硬值旗标，与 params 双源并存（占位符替换不碰硬值，P-O5-4）。
                      </p>
                    )}
                    <button type="button" className="af-fold__toggle" data-testid="param-advanced"
                      aria-expanded={advancedOpen}
                      onClick={() => setAdvancedOpen((v) => !v)}>
                      {advancedOpen ? "▾" : "▸"} 高级：launch.argv / Docker 环境变量
                    </button>
                    {advancedOpen && (
                      <div className="af-fold__body">
                        <label>
                          launch.argv（JSON 字符串数组——结构化真值无损编辑；{"{port}/{ctx}/{batch_size}"} 占位符在发射沿替换）
                          <textarea className="af-input" data-testid="param-argv" rows={5} value={draft?.argvJson ?? ""}
                            onChange={(e) => setDraft((d) => d ? { ...d, argvJson: e.target.value } : d)} />
                        </label>
                        <label>
                          Docker 环境变量（JSON 对象 KEY→VALUE）
                          <textarea className="af-input" data-testid="param-env" rows={3} value={draft?.envJson ?? ""}
                            onChange={(e) => setDraft((d) => d ? { ...d, envJson: e.target.value } : d)} />
                        </label>
                      </div>
                    )}
                    {draft && (
                      <p className="af-sb__hint af-product__muted" data-testid="local-confirm-row">
                        将写入 engine {draft.engineId}（基线 revision {draft.revision}）——保存后需重启生效；
                        换选引擎将重载草稿并重出本行（D1）。
                      </p>
                    )}
                    <div className="af-conn__row">
                      <button type="button" className="af-btn af-btn--primary" data-testid="param-save"
                        disabled={!draft || conflict != null || guard.isLocked(saveKey)
                          || guard.verifyOf(saveKey)?.outcome === "unconfirmed"}
                        onClick={() => void save()}>保存配置</button>
                      <span className="af-sb__hint af-product__muted" data-testid="param-save-note">{saveNote ?? ""}</span>
                      <span className="af-sb__hint af-product__muted" data-testid="engine-restart-note">{restartNote ?? ""}</span>
                    </div>
                    {guard.verifyOf(saveKey) && (
                      <div className="af-conn__row" data-testid="local-verify-banner">
                        <span className={`af-sb__hint ${guard.verifyOf(saveKey)!.outcome === "unconfirmed" ? "af-product__warn" : "af-product__muted"}`}>
                          {guard.verifyOf(saveKey)!.detail}：{verifyNote(guard.verifyOf(saveKey)!.outcome)}
                        </span>
                        {guard.verifyOf(saveKey)!.outcome === "unconfirmed" && (
                          <button type="button" className="af-btn" data-testid="local-reverify"
                            onClick={() => void reverify()}>重新核对</button>
                        )}
                      </div>
                    )}
                    {conflict && draft && (
                      <div className="af-product__form" data-testid="local-conflict-panel">
                        <p className="af-product__warn">冲突处置（三选一，均不自动重发写请求——重提请手动点保存）：</p>
                        <div className="af-conn__row">
                          <button type="button" className="af-btn" data-testid="local-conflict-reanchor"
                            onClick={reanchorConflict}>重锚到新版本并保留草稿</button>
                          <button type="button" className="af-btn" data-testid="local-conflict-discard"
                            onClick={discardDraft}>放弃草稿，载入最新</button>
                          <button type="button" className="af-btn" data-testid="local-conflict-diff"
                            aria-expanded={showConflictDiff}
                            onClick={() => setShowConflictDiff((v) => !v)}>对比差异</button>
                        </div>
                        {showConflictDiff && (
                          <div className="af-fold__body" data-testid="local-conflict-diff-body">
                            <LocalConflictDiff draft={draft} spec={spec} />
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
        </Card>

      </WorkbenchSection>

      <WorkbenchSection id="local-presets" title="场景化典配">
        <AtlasInferPresetImportCard
          revision={configQ.data?.revision ?? 0}
          onImported={(newId) => setSelected(newId)}
        />
      </WorkbenchSection>

      <WorkbenchSection id="local-packs" title="能力包目录">
        <Card>
          <p className="wb-note">选择适配本机平台的能力包。需要自定义镜像时可在安装前填写。</p>
          {deployQ.data?.platform_note && (
            <p className="af-sb__hint af-product__muted" data-testid="platform-note">{deployQ.data.platform_note}</p>
          )}
          <label className="af-conn__check af-conn__row">
            <input type="checkbox" data-testid="packs-show-other-platforms"
              checked={showOtherPlatforms}
              onChange={(e) => setShowOtherPlatforms(e.target.checked)} />
            显示非当前平台条目（{hostOs || "—"}）
          </label>
          <div className="af-sb" data-testid="packs-panel">
            {packsQ.isPending ? <p className="wb-note">正在读取能力包目录…</p>
              : packsQ.isError ? <p className="wb-note" role="alert">能力包目录读取失败。</p>
              : visiblePacks.length === 0 ? (
              <p className="af-product__muted">目录为空。</p>
            ) : visiblePacks.map((e) => (
              <div key={e.pack_id} className="af-sb__row" data-testid={`pack-entry-${e.pack_id}`}>
                <div>
                  <div className="af-sb__name">
                    {e.display_name ?? e.pack_id}
                    {nativePacks.has(e.pack_id) && (
                      <span data-testid={`pack-native-flag-${e.pack_id}`}>
                        <Badge tone="info">原生推荐</Badge>
                      </span>
                    )}
                    {e.synthetic_placeholder && <Badge tone="warn">需指定镜像</Badge>}
                  </div>
                  <div className="af-sb__hint af-product__muted">
                    {e.pack_id} · 平台 {(e.platforms ?? ["全平台"]).join("/")} · {e.summary ?? ""}
                  </div>
                </div>
                <input
                  className="af-input"
                  style={{ width: 200 }}
                  placeholder="镜像地址（按需填写）"
                  aria-label={`image_override ${e.pack_id}`}
                  data-testid={`pack-override-${e.pack_id}`}
                  value={overrides[e.pack_id] ?? ""}
                  onChange={(ev) => setOverrides((prev) => ({ ...prev, [e.pack_id]: ev.target.value }))}
                />
                <button
                  type="button"
                  className="af-btn af-btn--primary"
                  data-testid={`pack-install-${e.pack_id}`}
                  onClick={() => void installPack(e)}
                >
                  安装
                </button>
              </div>
            ))}
          </div>
          {installNote && <p className="af-sb__hint af-product__muted" role="alert">{installNote}</p>}
        </Card>
      </WorkbenchSection>
    </div>
  );

  async function installPack(e: PacksCatalogEntry) {
    const body: Record<string, unknown> = { pack_id: e.pack_id };
    const override = overrides[e.pack_id]?.trim();
    if (override) body.image_override = override;
    try {
      const res = await fetch("/admin/packs/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const out = await res.json().catch(() => ({})) as { error?: string; message?: string; status?: string };
      if (!res.ok) {
        setInstallNote(`安装被拒：${out.message ?? out.error ?? `HTTP ${res.status}`}`);
        return;
      }
      setInstallNote(`${e.pack_id}：${out.status ?? "preflight"}——状态见 /admin/packs/status。`);
      await qc.invalidateQueries({ queryKey: ["af-packs-status"] });
      await qc.invalidateQueries({ queryKey: ["af-engines-config"] });
    } catch (err) {
      setInstallNote(`网络错误：${apiErrorMessage(err)}`);
    }
  }
}

/** W3（P1）：生效态三态+未知——ownership/spec_match 口径（配合本地重启旗标）。 */
function EffectiveBadge({ runtime, restartFlag }: { runtime?: EngineRuntime; restartFlag: boolean }) {
  if (!runtime || runtime.ownership === "stopped")
    return <Badge tone="neutral">已保存·运行未就绪/未运行</Badge>;
  if (runtime.ownership === "unknown")
    return <Badge tone="neutral">状态未知（无法确认）</Badge>;
  if (runtime.spec_match !== "match" || restartFlag)
    return <Badge tone="warn">已保存·待生效（重启后核对）</Badge>;
  return <Badge tone="ok">已生效</Badge>;
}

/** 0.1.74 P4（L04）：仅对 managed_adapter === "atlasinfer" 渲染的只读 9 字段 RSI 诊断面板。
 * Mac 工作台或非 AtlasInfer 实例完全不挂载（不发起任何 RSI 请求）；绝不含任何调优/写操作按钮。 */
function AtlasInferRsiPanel({ engineId }: { engineId: string }) {
  const rsiQ = useQuery({
    queryKey: ["af-engine-rsi", engineId],
    queryFn: () => fetchEngineRsi(engineId),
    refetchInterval: 10000,
  });
  const data = rsiQ.data;
  const tone = data?.collection_state === "ok"
    ? "ok"
    : data?.collection_state === "degraded" || data?.collection_state === "stale_generation"
      ? "warn"
      : "neutral";
  return (
    <div className="af-fold__body" data-testid={`engine-rsi-panel-${engineId}`}>
      <div className="af-conn__row">
        <strong>AtlasInfer 只读 RSI 诊断</strong>
        <Badge tone={tone} data-testid={`engine-rsi-state-${engineId}`}>
          {rsiQ.isLoading ? "采集中" : (data?.collection_state ?? "unavailable")}
        </Badge>
        <button type="button" className="af-btn" data-testid={`engine-rsi-refresh-${engineId}`}
          onClick={() => { void rsiQ.refetch(); }}>
          刷新 RSI
        </button>
      </div>
      {data && (
        <p className="af-sb__hint af-product__muted" data-testid={`engine-rsi-fields-${engineId}`}>
          版本：{data.engine_version ?? "未知"}
          {" · "}运行态：{data.runtime_state ?? "未知"}
          {" · "}服务模型：{data.served_model ?? "未知"}
          {" · "}排队：{data.queue_depth ?? "未知"}
          {" · "}运行代：{data.runtime_generation ?? "未知"}
          {data.reason_code ? ` · 原因：${data.reason_code}` : ""}
        </p>
      )}
    </div>
  );
}

/** W3（P2）：冲突差异——字段名级呈现；env 只报键名集合差异，不打印值明文。 */
function LocalConflictDiff({ draft, spec }: {
  draft: { port: string; ctx: string; batch: string; idle: string; gpuRole: string;
    anthropicNative: boolean; argvJson: string; envJson: string };
  spec: EngineSpec | null;
}) {
  if (!spec) return <p className="af-product__muted">远端已无此引擎。</p>;
  const rows: string[] = [];
  const curPort = String(spec.port ?? "");
  if (curPort !== draft.port) rows.push(`port：远端 ${curPort || "—"} / 草稿 ${draft.port || "—"}`);
  const curCtx = spec.params?.ctx_size != null ? String(spec.params.ctx_size) : "";
  if (curCtx !== draft.ctx) rows.push(`ctx_size：远端 ${curCtx || "—"} / 草稿 ${draft.ctx || "—"}`);
  const curBatch = spec.params?.batch_size != null ? String(spec.params.batch_size) : "";
  if (curBatch !== draft.batch) rows.push(`batch_size：远端 ${curBatch || "—"} / 草稿 ${draft.batch || "—"}`);
  const curIdle = spec.idle_timeout_s != null ? String(spec.idle_timeout_s) : "";
  if (curIdle !== draft.idle) rows.push(`idle_timeout_s：远端 ${curIdle || "—"} / 草稿 ${draft.idle || "—"}`);
  const curGpu = spec.gpu_role ?? "none";
  if (curGpu !== draft.gpuRole) rows.push(`gpu_role：远端 ${curGpu} / 草稿 ${draft.gpuRole}`);
  const curNative = spec.anthropic_native === true;
  if (curNative !== draft.anthropicNative) rows.push(`anthropic_native：远端 ${curNative} / 草稿 ${draft.anthropicNative}`);
  const curArgv = JSON.stringify(spec.launch?.argv ?? [], null, 2);
  if (curArgv !== draft.argvJson) rows.push("launch.argv：远端与草稿不一致（进入高级面板查看）");
  const curEnvKeys = Object.keys(spec.launch?.env ?? {}).sort().join(",");
  const draftEnvKeys = (() => { try { return Object.keys(JSON.parse(draft.envJson) as Record<string, string>).sort().join(","); } catch { return "?"; } })();
  if (curEnvKeys !== draftEnvKeys) rows.push(`launch.env 键集：远端 [${curEnvKeys || "无"}] / 草稿 [${draftEnvKeys || "无"}]（值不展示）`);
  if (!rows.length) return <p className="af-product__muted">无字段级差异（仅 revision 推进）。</p>;
  return <ul>{rows.map((r) => <li key={r} className="af-sb__hint">{r}</li>)}</ul>;
}

function HealthBadge({ runtime }: { runtime?: EngineRuntime }) {
  if (!runtime || runtime.ownership === "unknown") return <Badge tone="neutral">状态未知</Badge>;
  if (runtime.ownership === "stopped") return <Badge tone="neutral">已停止</Badge>;
  if (runtime.sleeping) return <Badge tone="info">休眠中</Badge>;
  if (runtime.health === "healthy") return <Badge tone="ok">运行正常</Badge>;
  if (runtime.health === "starting") return <Badge tone="info">启动中</Badge>;
  if (runtime.health === "unreachable") return <Badge tone="crit">无法访问</Badge>;
  return <Badge tone="neutral">运行状态待确认</Badge>;
}
