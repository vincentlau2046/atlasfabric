import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import {
  applyTune,
  fetchPoolIndex,
  fetchScenarios,
  fetchTunePreview,
  modelAction,
  type ModelAction,
  type PoolEntry,
  type TuneApplyResponse,
  type TunePreviewResponse,
  type TuneScenariosResponse,
} from "../../api/models";
import { apiErrorMessage } from "../../api/client";
import "./models.css";

/* P2 槽位8 — 模型工作台面板（legacy inference.js 836 行整段接管）。
 *
 * 数据源 = legacy store 快照（window.store.get：models / sleep_states /
 * services_info / status），不自行轮询——store 15s ETag 轮询 + sync_meta
 * 订阅驱动重渲染（legacy renderInference 同源同节奏）。
 *
 * legacy 契约逐一锚定（inference.js 行号为迁移基线）：
 * - 引擎页内 Tab（:254-394）：固定序 ENGINE_ORDER → 未知引擎字母序 → other
 *   → 云端恒末位；默认选中 = 固定序首个含运行/休眠模型的引擎 → 首个存在
 *   引擎 → cloud；会话选中态（ref）优先于 iff_models_tab 存储；切 Tab 零
 *   取数（纯 DOM 翻转 + 持久化）；单一分类（仅云端）隐藏 Tab 栏。
 * - 建议启动主色纪律（:421-433）：仅 GPU 空闲时推荐独占组首个停止卡，
 *   整页唯一 btn-pri；status 缺失按非空闲处理（宁可少推荐）。
 * - 模型卡（:103-218）：主名 = served_name（内部名进 title）；运行/休眠卡
 *   4 槽（端口/uptime/精度/场景）、停止卡塌缩 2 槽（模式/精度）；Sleep 仅
 *   vllm；场景徽标 default 灰显；uptime = 客户端会话时长（刷新归零，
 *   _startedAt 同款，快照重渲染时刻取样）。
 * - 在池索引（:445-473）：GET /admin/model-pools → kind=local 候选按
 *   target 建索引（云端候选绝不落本地卡）；失败静默 {}（提示性 UI）。
 * - 生命周期操作（:502-609）：显式确认弹窗（stop danger，文案 verbatim）；
 *   switch 200 内嵌失败（受管闸 hint/action、回滚 rollback:succeeded、
 *   落点不符）不报成功且回滚/落点不符强制快照；stop/sleep/wake 200 内嵌
 *   status:error 不能报成功、body 不可解析 = 结果无法确认；成功 forceRefresh。
 * - 场景弹窗（:623-778）三阶段：/admin/tune/scenarios → /admin/tune/preview
 *   → /admin/tune；应用成功本地刷新 scenario_active 徽标（服务端 15s TTL
 *   内同步且值一致）；失败文案 verbatim。
 * - 有意 delta（评审既定配方）：UI.toast → 页内 note 条（role=status，
 *   aria-live）；UI.confirm/#confirmModal → 岛内 React 弹窗（复用全局
 *   .if-modal* / .btn 类，零全局类名重定义）；UI.fmtDur/icon 算法内联
 *   （SVG symbol 引用 base.html 既有 defs）。
 * - 孤儿动作桥：云端组（cloud.js cloudRenderModels 渲染、继续在役）与部署
 *   入口的 data-action 委托原属 inference.js #tab-inference 根——岛接管
 *   引擎区后由本面板在 #tab-inference（缺省 document）上补委托桥：
 *   goto-deploy / goto-cloud-connect / cpm-toggle（label 双触发守卫同款）。
 *   岛内按钮不用 data-action，与桥零交集。 */

interface ModelRow {
  name?: string;
  mode?: string;
  type?: string;
  active?: boolean;
  quantization?: string | null;
  served_name?: string;
}

interface ServiceInfo {
  mode?: string;
  type?: string;
  port?: number | null;
}

interface SnapshotData {
  models: ModelRow[];
  sleepStates: Record<string, string>;
  servicesInfo: Record<string, ServiceInfo>;
  status: { gpu_mode?: string; scenario_active?: Record<string, string> };
}

interface CardData {
  m: ModelRow;
  info: ServiceInfo | null;
  sleep: string | null;
  scn: string;
  rec: boolean;
}

interface EngineGroup {
  id: string;
  label: string;
  cards: CardData[];
}

type Note = { kind: "ok" | "error" | "info"; text: string };

const ENGINE_LABEL: Record<string, string> = {
  vllm: "vLLM", sglang: "SGLang", ninfer: "NInfer",
  ollama: "Ollama", llama_cpp: "llama.cpp", comfyui: "ComfyUI",
  tts_server: "TTS", asr_server: "ASR",
};
const ENGINE_ORDER = ["ninfer", "vllm", "sglang", "llama_cpp", "ollama",
                      "comfyui", "tts_server", "asr_server"];
const MODE_LABEL: Record<string, string> = { exclusive: "独占", shared: "共享", none: "空闲" };

function engineLabel(type: string): string {
  return ENGINE_LABEL[type] ?? (type ? type.charAt(0).toUpperCase() + type.slice(1) : "—");
}

function engineGroupKey(type: string): string {
  return type === "ollama_daemon" ? "ollama" : type;
}

function engineSort(a: string, b: string): number {
  const ia = ENGINE_ORDER.indexOf(a);
  const ib = ENGINE_ORDER.indexOf(b);
  if (ia !== -1 || ib !== -1) {
    if (ia === -1) return 1;
    if (ib === -1) return -1;
    return ia - ib;
  }
  if (a === "other") return 1;
  if (b === "other") return -1;
  return a < b ? -1 : a > b ? 1 : 0;
}

function stateRank(m: ModelRow, sleepStates: Record<string, string>): number {
  if (m.active && !(sleepStates && sleepStates[m.name ?? ""])) return 0;
  if (sleepStates && sleepStates[m.name ?? ""]) return 1;
  return 2;
}

/** legacy UI.fmtDur 同形（客户端会话时长）。 */
function fmtDur(sec: number): string {
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = Math.floor(sec % 60);
  let out = "";
  if (d) out += `${d}d `;
  if (h) out += `${h}h `;
  out += `${m}m ${s}s`;
  return out;
}

/** legacy fmtVal（场景 diff 值显示）。 */
function fmtVal(v: unknown): string {
  if (v === true) return "on";
  if (v === false) return "off";
  return v == null ? "—" : String(v);
}

/** legacy trimMsg（F11：上游诊断原文截断进提示）。 */
function trimMsg(m: unknown): string {
  const s = String(m ?? "").replace(/\s+/g, " ").trim();
  return s.length > 120 ? `${s.slice(0, 117)}…` : s;
}

function readSnapshot(): SnapshotData {
  const g = (k: string): unknown => window.store?.get?.(k);
  const models = Array.isArray(g("models")) ? (g("models") as ModelRow[]) : [];
  const sleepStates = (g("sleep_states") ?? {}) as Record<string, string>;
  const servicesInfo = (g("services_info") ?? {}) as Record<string, ServiceInfo>;
  const status = (g("status") ?? {}) as SnapshotData["status"];
  return {
    models,
    sleepStates: sleepStates && typeof sleepStates === "object" ? sleepStates : {},
    servicesInfo: servicesInfo && typeof servicesInfo === "object" ? servicesInfo : {},
    status: status && typeof status === "object" ? status : {},
  };
}

function readLS(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeLS(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch { /* 存储禁用不致命 */ }
}

/** 确认弹窗文案（legacy OPS 表 verbatim）。 */
const CONFIRM_TEXT: Record<ModelAction, { title: string; body: (n: string) => string; danger?: boolean }> = {
  switch: {
    title: "切换模型",
    body: (n) => `将切换到 ${n}。这是一项重型操作，可能需要数十秒加载权重。确定？`,
  },
  stop: { title: "停止模型", body: (n) => `将停止 ${n}，进程立即终止。确定？`, danger: true },
  sleep: {
    title: "休眠模型",
    body: (n) => `将休眠 ${n}（L2：丢弃 vLLM 权重释放显存，唤醒需 3-6s 重新加载）。确定？`,
  },
  wake: { title: "唤醒模型", body: (n) => `将唤醒 ${n}（需 3-6s 重新加载权重）。确定？` },
};

/** 场景应用结果文案（legacy msgs 表 verbatim；failed_* 服务端走 HTTP 500，
 * 200 路径不可达——保留全表为契约对齐）。 */
const TUNE_MSGS: Record<string, string> = {
  applied: "{n} 场景 {p} 已应用并重启",
  restarted: "{n} 已重启到 default（= 模型 YAML 当前值）",
  rolled_back: "{n} 已回滚到 default（= 模型 YAML 值）",
  already_default: "当前已在 default（= 模型 YAML 值），无需操作",
  applied_restart_pending: "场景 {p} 已写入应用层，重启后生效",
  rolled_back_pending: "已回滚到模型 YAML 值，重启后生效",
  failed_rolled_back: "重启失败，已回滚到上一状态{e}",
  failed_rollback_failed: "重启失败且回滚也失败，请人工检查{e}",
  failed_rollback_error: "回滚出错{e}",
};

function Icon({ name }: { name: string }) {
  return (
    <svg width={14} height={14} aria-hidden="true">
      <use href={`#s-${name}`} />
    </svg>
  );
}

function ModelCard(props: {
  card: CardData;
  startedAt: Record<string, number>;
  poolEntries: PoolEntry[] | undefined;
  onAction: (name: string, action: ModelAction) => void;
  onScenario: (name: string) => void;
  onGotoPool: () => void;
}) {
  const { card, startedAt, poolEntries, onAction, onScenario, onGotoPool } = props;
  const m = card.m;
  const name = m.name ?? "";
  const type = card.info?.type || m.type || "";
  const port = card.info?.port ? card.info.port : null;
  const sleeping = !!card.sleep;
  const active = !!m.active && !sleeping;
  const stopped = !active && !sleeping;
  const scn = card.scn;
  const scnCls = scn === "default" ? "" : " warn";

  // 客户端会话 uptime（legacy _startedAt：运行即锚定，离线即删；渲染时刻取样）
  const now = Date.now();
  let upVal = "—";
  if (active && !sleeping) {
    // 只读（legacy modelCard 同款：不在此落锚——锚定统一在派生层且仅页可见时
    // 发生；未锚定按 0 计 = legacy upSecs 缺省同款「0m 0s」）
    const started = startedAt[name];
    const upSecs = started != null ? Math.floor((now - started) / 1000) : 0;
    upVal = fmtDur(Math.max(0, upSecs));
  }

  const dotCls = active ? "ok" : sleeping ? "warn" : "";
  const stateTxt = active ? "running" : sleeping ? `sleeping ${String(card.sleep).toUpperCase()}` : "stopped";
  const quantVal = m.quantization || "—";
  const isVllm = type === "vllm";

  const poolChips = (poolEntries ?? []).map((p) => (
    <span key={p.pool} className="badge mp-chip" title={`在池 ${p.pool} · 优先级 P${p.priority}`}>
      池 {p.pool} · P{p.priority}
    </span>
  ));

  const body = stopped ? (
    <dl className="inf-stats">
      <div className="inf-stat"><dt>模式</dt><dd className="mono">{MODE_LABEL[m.mode ?? ""] ?? "独占"}</dd></div>
      <div className="inf-stat"><dt>精度</dt><dd className="mono">{quantVal}</dd></div>
    </dl>
  ) : (
    <dl className="inf-stats">
      <div className="inf-stat"><dt>端口</dt><dd className="mono">{port != null && active ? `:${port}` : "—"}</dd></div>
      <div className="inf-stat"><dt>uptime</dt><dd className="mono">{upVal}</dd></div>
      <div className="inf-stat"><dt>精度</dt><dd className="mono">{quantVal}</dd></div>
      <div className="inf-stat">
        <dt>场景</dt>
        <dd
          className={`mono inf-scenario${scnCls}`}
          title={scn === "default" ? "default（= 模型 YAML 当前值）" : `已应用场景 ${scn}`}
        >
          {scn}
        </dd>
      </div>
    </dl>
  );

  const dispName = m.served_name && m.served_name !== name ? m.served_name : name;
  const nameTitle = dispName !== name ? name : undefined;

  return (
    <div className="if-card inf-card">
      <div className="if-card-hdr">
        <span className={`status-dot ${dotCls}`.trim()} title={stateTxt} />
        <span className="if-card-title" title={nameTitle}>{dispName}</span>
        <span className="badge">{engineLabel(type)}</span>
        {stopped && card.rec && (
          <span className="badge warn" title="GPU 空闲，独占组首个停止模型">建议</span>
        )}
        {poolChips}
      </div>
      <div className="if-card-body">{body}</div>
      <div className="if-card-actions">
        {active && (
          <button type="button" className="btn btn-danger btn-sm" onClick={() => onAction(name, "stop")}>
            <Icon name="stop" />Stop
          </button>
        )}
        {active && isVllm && (
          <button type="button" className="btn btn-sec btn-sm" onClick={() => onAction(name, "sleep")}>
            <Icon name="sleep" />Sleep
          </button>
        )}
        {sleeping && (
          <button type="button" className="btn btn-sec btn-sm" onClick={() => onAction(name, "wake")}>
            <Icon name="wake" />Wake
          </button>
        )}
        {sleeping && (
          <button type="button" className="btn btn-danger btn-sm" onClick={() => onAction(name, "stop")}>
            <Icon name="stop" />Stop
          </button>
        )}
        {stopped && (
          <button
            type="button"
            className={`btn btn-sm ${card.rec ? "btn-pri" : "btn-sec"}`}
            title={card.rec ? "GPU 空闲，建议启动" : undefined}
            onClick={() => onAction(name, "switch")}
          >
            <Icon name="play" />启动
          </button>
        )}
        <button type="button" className="btn btn-sec btn-sm" onClick={() => onScenario(name)}>
          <Icon name="gear" />场景
        </button>
        {(poolEntries?.length ?? 0) > 0 && (
          <button type="button" className="btn btn-sec btn-sm" title="查看模型池与优先级" onClick={onGotoPool}>
            在池 {poolEntries!.length} →
          </button>
        )}
      </div>
    </div>
  );
}

/** 场景弹窗（legacy openScenarioModal 三阶段 React 化；样式复用全局 .scn-* / .if-modal*）。 */
function ScenarioModal(props: { name: string; onClose: () => void; onNote: (n: Note) => void }) {
  const { name, onClose, onNote } = props;
  const [scenarios, setScenarios] = useState<TuneScenariosResponse | null>(null);
  const [preset, setPreset] = useState<string>("");
  const [preview, setPreview] = useState<TunePreviewResponse | null>(null);
  const [previewState, setPreviewState] = useState<"idle" | "loading" | "ready">("idle");
  const [previewErr, setPreviewErr] = useState<string | null>(null);
  const [applying, setApplying] = useState(false);
  const aliveRef = useRef(true);
  useEffect(() => {
    aliveRef.current = true;
    return () => { aliveRef.current = false; };
  }, []);

  useEffect(() => {
    fetchScenarios(name)
      .then((r) => {
        if (!aliveRef.current) return;
        setScenarios(r);
        setPreset(r.active || r.choices?.[0] || "");
      })
      .catch((e: unknown) => {
        if (!aliveRef.current) return;
        onNote({ kind: "error", text: `获取场景列表失败: ${apiErrorMessage(e)}` });
        onClose();
      });
  }, [name, onClose, onNote]);

  const showPreview = useCallback(() => {
    if (!preset) return;
    setPreviewState("loading");
    setPreviewErr(null);
    setPreview(null);
    fetchTunePreview(name, preset)
      .then((p) => {
        if (!aliveRef.current) return;
        setPreview(p);
        setPreviewState("ready");
      })
      .catch((e: unknown) => {
        if (!aliveRef.current) return;
        setPreviewErr(apiErrorMessage(e));
        setPreviewState("ready");
      });
  }, [name, preset]);

  const applyScenario = useCallback(() => {
    if (!preset || applying) return;
    setApplying(true);
    applyTune(name, preset)
      .then((r: TuneApplyResponse) => {
        if (!aliveRef.current) return;
        // 本地徽标立即刷新（响应含最终 active_preset；服务端 15s 内同步且值一致）
        const st = { ...((window.store?.get?.("status") ?? {}) as Record<string, unknown>) };
        const sa = { ...((st.scenario_active ?? {}) as Record<string, string>) };
        sa[name] = r.active_preset || "default";
        st.scenario_active = sa;
        window.store?.set?.("status", st);
        const e = r.error ? `：${r.error}` : "";
        const text = (TUNE_MSGS[r.status] ?? `未知状态: ${r.status}`)
          .replace("{n}", name).replace("{p}", preset).replace("{e}", e);
        const bad = /^failed/.test(r.status ?? "");
        onNote({ kind: bad ? "error" : r.status === "already_default" ? "info" : "ok", text });
        onClose();
        window.store?.forceRefresh?.();
      })
      .catch((err: unknown) => {
        if (!aliveRef.current) return;
        onNote({ kind: "error", text: `应用失败: ${apiErrorMessage(err)}` });
        setApplying(false);
      });
  }, [applying, name, onClose, onNote, preset]);

  // Esc 关闭（legacy onKey 同款）
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => { if (ev.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const p = preview;
  return (
    <div className="if-modal-backdrop" onClick={(ev) => { if (ev.target === ev.currentTarget) onClose(); }}>
      <div className="if-modal scn-modal" role="dialog" aria-modal="true" aria-label={`场景预设 · ${name}`}>
        <div className="if-modal-title">场景预设 · {name}</div>
        <div className="scn-select-row">
          <select
            className="if-field-select scn-select"
            disabled={!scenarios}
            value={preset}
            onChange={(ev) => { setPreset(ev.target.value); setPreviewState("idle"); setPreview(null); }}
          >
            {(scenarios?.choices ?? []).map((c) => (
              <option key={c} value={c}>{c === "default" ? "default (= model.yaml)" : c}</option>
            ))}
          </select>
          <button type="button" className="btn btn-pri btn-sm scn-preview-btn" disabled={!scenarios} onClick={showPreview}>
            预览差异
          </button>
        </div>
        {previewState === "loading" && <div className="scn-preview">加载预览中…</div>}
        {previewState === "ready" && (
          <div className="scn-preview">
            {previewErr != null ? (
              <div className="scn-issue">预览失败: {previewErr}</div>
            ) : p && (
              <>
                {Object.keys(p.after ?? {}).map((k) => {
                  const b = (p.before ?? {})[k];
                  const a = (p.after ?? {})[k];
                  const changed = String(b) !== String(a);
                  return (
                    <div key={k} className={`scn-diff-row${changed ? "" : " unchanged"}`}>
                      <span className="scn-diff-k">{k}</span>
                      <span>{fmtVal(b)}{changed ? ` → ${fmtVal(a)}` : ""}</span>
                    </div>
                  );
                })}
                {(p.issues ?? []).map((i, idx) => <div key={`i${idx}`} className="scn-issue">{i}</div>)}
                {(p.clamp_notes ?? []).map((n, idx) => <div key={`c${idx}`} className="scn-issue">⚙ {n}</div>)}
                <div className="scn-warn">
                  应用将重启 {name}（NInfer 约 3-6s），在途请求短暂 503；启动失败自动回滚到上一状态。
                </div>
              </>
            )}
          </div>
        )}
        <div className="if-modal-actions">
          <button type="button" className="btn btn-sec btn-sm scn-cancel" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-pri btn-sm scn-apply"
            hidden={previewState !== "ready" || previewErr != null}
            disabled={applying}
            onClick={applyScenario}
          >
            应用并重启
          </button>
        </div>
      </div>
    </div>
  );
}

export function ModelsPanel(props: { active: boolean; activeSeq: number; refreshSeq: number }) {
  const { active, activeSeq, refreshSeq } = props;
  const [snap, setSnap] = useState<SnapshotData>(readSnapshot);
  const [poolIndex, setPoolIndex] = useState<Record<string, PoolEntry[]>>({});
  const [note, setNote] = useState<Note | null>(null);
  const [confirmOp, setConfirmOp] = useState<{ name: string; action: ModelAction } | null>(null);
  const [scnModel, setScnModel] = useState<string | null>(null);
  const startedAtRef = useRef<Record<string, number>>({});
  // goto-deploy 轮询句柄（孤儿桥连点守卫 + 卸载清理）
  const deployTimerRef = useRef<number | null>(null);
  // 会话选中态（legacy _activeTab 同源同权：优先于 iff_models_tab 存储）；
  // state 而非 ref——pickTab 必须触发重渲染（React 侧无命令式 UITabs.apply）
  const [sessionTab, setSessionTab] = useState<string | null>(null);
  const activeRef = useRef(active);
  activeRef.current = active;

  const fetchPools = useCallback(() => {
    fetchPoolIndex()
      .then((idx) => setPoolIndex(idx))
      .catch(() => setPoolIndex({}));
  }, []);

  // 挂载即取一次（active 与否不影响——岛挂载即取）；activeSeq 自增 = 进入
  // 视图重取（legacy tab_active → refreshPoolIndex 同款）；离页 seq 自增不重取
  // （legacy 仅进入时重取）
  useEffect(() => {
    if (activeSeq > 0 && !active) return;
    setSnap(readSnapshot());
    fetchPools();
  }, [active, activeSeq, fetchPools]);

  // 头部刷新 / forceRefresh 渲染器触发：强刷（不受 active 门限——头部刷新
  // 在任何视图都可发生）
  useEffect(() => {
    if (refreshSeq > 0) {
      setSnap(readSnapshot());
      fetchPools();
    }
  }, [refreshSeq, fetchPools]);

  // store 订阅（legacy sync_meta/tab_active 同款；事件时刻读 activeRef 防 props 滞后）
  useEffect(() => {
    const onSync = () => { if (activeRef.current) setSnap(readSnapshot()); };
    const onTabActive = (tabId: string) => {
      activeRef.current = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-inference")
        : tabId === "tab-models";
    };
    window.store?.on?.("sync_meta", onSync);
    window.store?.on?.("tab_active", onTabActive);
  }, []);

  // 引擎分组 + 会话 uptime 锚定 + 建议启动（派生随渲染，_startedAt 增删同
  // legacy；useMemo 仅为 lint 断链——快照是唯一数据源，snap 引用变化才重算）
  const groups = useMemo<EngineGroup[]>(() => {
    const now = Date.now();
    const liveNames = new Set<string>();
    const out: EngineGroup[] = [];
    const byEng: Record<string, ModelRow[]> = {};
    for (const m of snap.models) {
      if (!m || !m.name) continue;
      liveNames.add(m.name);
      const info = snap.servicesInfo[m.name];
      const t = (info?.type || m.type || "other") as string;
      const e = engineGroupKey(t || "other");
      (byEng[e] = byEng[e] ?? []).push(m);
    }
    // uptime 锚定/清理（pruneUptime + modelCard 内 _startedAt 增删合并）
    for (const k of Object.keys(startedAtRef.current)) {
      if (!liveNames.has(k)) delete startedAtRef.current[k];
    }
    for (const m of snap.models) {
      if (!m || !m.name) continue;
      const sleeping = !!snap.sleepStates[m.name];
      if (m.active && !sleeping) {
        // 锚定仅页可见时发生（legacy renderInference 只在模型页内跑）：
        // 离页挂载不起表，进入页首渲染才起算 uptime
        if (activeRef.current) startedAtRef.current[m.name] ??= now;
      } else {
        delete startedAtRef.current[m.name];
      }
    }
    // 建议启动：GPU 空闲 → 独占组（输入序）首个停止卡
    let recommendedName: string | null = null;
    if (snap.status.gpu_mode === "idle") {
      for (const m of snap.models) {
        if (!m || !m.name) continue;
        const mode = m.mode ?? "exclusive";
        if (mode === "shared" || mode === "none") continue;
        if (!m.active && !snap.sleepStates[m.name]) { recommendedName = m.name; break; }
      }
    }
    const engines = Object.keys(byEng).sort(engineSort);
    for (const e of engines) {
      const cards = byEng[e]
        .slice()
        .sort((a, b) => stateRank(a, snap.sleepStates) - stateRank(b, snap.sleepStates))
        .map((m) => ({
          m,
          info: snap.servicesInfo[m.name ?? ""] ?? null,
          sleep: snap.sleepStates[m.name ?? ""] ?? null,
          scn: snap.status.scenario_active?.[m.name ?? ""] ?? "default",
          rec: recommendedName != null && m.name === recommendedName,
        }));
      out.push({ id: e, label: engineLabel(e), cards });
    }
    return out;
  }, [snap]);

  const tabs = useMemo(() => [
    ...groups.map((g) => ({ id: g.id, label: g.label, badge: g.cards.length })),
    { id: "cloud", label: "云端", badge: null as number | null },
  ], [groups]);
  // 默认选中：固定序首个含运行/休眠的引擎 → 首个存在引擎 → cloud
  let defaultTab = "cloud";
  for (const g of groups) {
    if (g.cards.some((c) => stateRank(c.m, snap.sleepStates) < 2)) { defaultTab = g.id; break; }
  }
  if (groups.length && defaultTab === "cloud") defaultTab = groups[0].id;
  const stored = sessionTab ?? readLS("iff_models_tab") ?? "";
  const selTab = tabs.some((t) => t.id === stored) ? stored : defaultTab;

  const pickTab = useCallback((id: string) => {
    setSessionTab(id);
    writeLS("iff_models_tab", id);
  }, []);

  // 云端组在岛外（壳 DOM，cloud.js 继续渲染）——命令式 seam：翻可见性
  useEffect(() => {
    const cloud = document.getElementById("infCloudGroup");
    if (cloud) cloud.hidden = selTab !== "cloud";
  }, [selTab]);

  const onAction = useCallback((name: string, action: ModelAction) => {
    setConfirmOp({ name, action });
  }, []);

  const runAction = useCallback(async (name: string, action: ModelAction) => {
    try {
      const r = await modelAction(name, action);
      if (r.ok) {
        setNote({ kind: "ok", text: r.message });
        window.store?.forceRefresh?.();
      } else {
        // legacy 单一 catch 口径：所有失败 toast = '操作失败: ' + trimMsg(原文)
        setNote({ kind: "error", text: `操作失败: ${trimMsg(r.message)}` });
        if (r.refresh) window.store?.forceRefresh?.();
      }
    } catch (e) {
      setNote({ kind: "error", text: `操作失败: ${trimMsg((e as Error)?.message ?? e)}` });
    }
  }, []);

  const confirmOk = useCallback(() => {
    if (!confirmOp) return;
    const { name, action } = confirmOp;
    setConfirmOp(null);
    void runAction(name, action);
  }, [confirmOp, runAction]);

  const onGotoPool = useCallback(() => {
    window.ifRouter?.navigate?.("routing", null);
  }, []);

  const closeScn = useCallback(() => setScnModel(null), []);

  // 孤儿动作桥（见头注）：#tab-inference 壳根委托（缺省 document）
  useEffect(() => {
    const root = document.getElementById("tab-inference") ?? document;
    const onClick = (ev: Event) => {
      const me = ev as MouseEvent;
      const target = me.target as Element | null;
      const btn = target?.closest?.("[data-action]") as HTMLElement | null;
      // disabled 属性检查（data-action 宿主可能是 label——无 .disabled 属性）
      if (!btn || (root !== document && !root.contains(btn)) || btn.hasAttribute("disabled")) return;
      const act = btn.getAttribute("data-action");
      if (act === "goto-deploy") {
        // E2-B1：部署入口 → 配置区·能力包（先切页、展开折叠段再滚动——closed
        // details 内容不渲染，直接滚会落空，legacy 评审 F1 同款 60ms 延迟）。
        // 双形态：packs 岛（槽位4）= details.af-deploy__ext（React 异步挂载，
        // 轮询等待）；legacy packs 页 = .pack-ext-details > #deploySection。
        window.ifRouter?.navigate?.("config", "packs");
        // 连点守卫：先清上一轮询（快速重复点击不叠加多个 interval）
        if (deployTimerRef.current !== null) window.clearInterval(deployTimerRef.current);
        const t0 = Date.now();
        const timer = window.setInterval(() => {
          const det = (document.querySelector(".af-deploy__ext")
            ?? document.querySelector(".pack-ext-details")) as HTMLDetailsElement | null;
          if (det) {
            window.clearInterval(timer);
            deployTimerRef.current = null;
            det.open = true;
            setTimeout(() => det.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
          } else if (Date.now() - t0 > 4000) {
            window.clearInterval(timer);
            deployTimerRef.current = null;
          }
        }, 100);
        deployTimerRef.current = timer;
        return;
      }
      if (act === "goto-cloud-connect") {
        window.ifRouter?.navigate?.("config", "cloud");
        return;
      }
      if (act === "cpm-toggle") {
        // label 双触发守卫（E 终审 Important 同款）：只认 checkbox 自身的 click
        const provider = btn.getAttribute("data-provider");
        const ckc = btn.querySelector("input") as HTMLInputElement | null;
        if (provider && ckc && me.target === ckc) {
          window.doCpmToggle?.(provider, btn.getAttribute("data-model") ?? "", !!ckc.checked);
        }
      }
    };
    root.addEventListener("click", onClick);
    return () => {
      root.removeEventListener("click", onClick);
      // 卸载清残留轮询（点击后立刻切页的情形）
      if (deployTimerRef.current !== null) {
        window.clearInterval(deployTimerRef.current);
        deployTimerRef.current = null;
      }
    };
  }, []);

  // Esc 关闭确认弹窗（场景弹窗自管 Esc）
  useEffect(() => {
    if (!confirmOp) return;
    const onKey = (ev: KeyboardEvent) => { if (ev.key === "Escape") setConfirmOp(null); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [confirmOp]);

  // Tab 键盘导航（legacy UITabs.bind：Arrow/Home/End 移动 + 焦点）
  const tablistKeyDown = useCallback((ev: ReactKeyboardEvent) => {
    const key = ev.key;
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(key)) return;
    const ids = tabs.map((t) => t.id);
    const cur = ids.indexOf(selTab);
    if (cur < 0) return;
    let next = cur;
    if (key === "ArrowRight") next = Math.min(cur + 1, ids.length - 1);
    else if (key === "ArrowLeft") next = Math.max(cur - 1, 0);
    else if (key === "Home") next = 0;
    else next = ids.length - 1;
    ev.preventDefault();
    if (next !== cur) pickTab(ids[next]!);
  }, [pickTab, selTab, tabs]);

  const confirmText = confirmOp ? CONFIRM_TEXT[confirmOp.action] : null;

  return (
    <div className="af-models">
      {note && (
        <div className={`af-models-note af-models-note--${note.kind}`} role="status">
          {note.text}
        </div>
      )}
      {tabs.length > 1 && (
        <div className="pg-tabs" role="tablist" aria-label="模型分类" onKeyDown={tablistKeyDown}>
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              className={`pg-tab${t.id === selTab ? " on" : ""}`}
              role="tab"
              id={`modelstab-tab-${t.id}`}
              aria-controls={t.id === "cloud" ? "infCloudGroup" : `modelstab-panel-${t.id}`}
              aria-selected={t.id === selTab}
              tabIndex={t.id === selTab ? 0 : -1}
              onClick={() => pickTab(t.id)}
            >
              {t.label}
              {t.badge != null && <span className="pg-tab-badge"> {t.badge}</span>}
            </button>
          ))}
        </div>
      )}
      {groups.map((g) => (
        <section
          key={g.id}
          className="inf-group pg-panel"
          role="tabpanel"
          id={`modelstab-panel-${g.id}`}
          data-tab-id={g.id}
          aria-labelledby={`modelstab-tab-${g.id}`}
          hidden={g.id !== selTab}
        >
          <div className="inf-card-grid">
            {g.cards.map((c) => (
              <ModelCard
                key={c.m.name}
                card={c}
                startedAt={startedAtRef.current}
                poolEntries={poolIndex[c.m.name ?? ""]}
                onAction={onAction}
                onScenario={setScnModel}
                onGotoPool={onGotoPool}
              />
            ))}
          </div>
        </section>
      ))}
      {confirmOp && confirmText && (
        <div
          className="if-modal-backdrop"
          onClick={(ev) => { if (ev.target === ev.currentTarget) setConfirmOp(null); }}
        >
          <div className="if-modal" role="dialog" aria-modal="true" aria-label={confirmText.title}>
            <div className="if-modal-title">{confirmText.title}</div>
            <div className="if-modal-body">{confirmText.body(confirmOp.name)}</div>
            <div className="if-modal-actions">
              <button type="button" className="btn btn-sec btn-sm" onClick={() => setConfirmOp(null)}>
                取消
              </button>
              <button
                type="button"
                className={`btn btn-sm ${confirmText.danger ? "btn-danger" : "btn-pri"}`}
                onClick={confirmOk}
              >
                确定
              </button>
            </div>
          </div>
        </div>
      )}
      {scnModel && (
        <ScenarioModal
          name={scnModel}
          onClose={closeScn}
          onNote={setNote}
        />
      )}
    </div>
  );
}
