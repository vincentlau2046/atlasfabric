/** 卡片视图（P2 槽位11 段2；legacy cardsHtml/poolCard/candCard/unconfiguredCard
 * :256-870 + inlineDiffBar :470-504 React 化；行号注释为迁移基线）。
 * 三行候选卡结构、在役标记（mp-cand-active + 调用中 pill）、光带、协议灯、
 * 降级/fallback_disabled 引导条、高级参数面板、故障时间线、未配置卡预填、
 * 行内 diff 条（预览结果 + 应用/撤销）—— 布局类与 IF 侧一一对应。 */
import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import type {
  ModelPoolCandidateView,
  ModelPoolDef,
  PoolEvent,
  PoolLatencySample,
  PoolRuntimeCandidate,
  RawCandidate,
  RuntimePool,
  SelectionView,
  StatusPool,
} from "./poolLogic";
import {
  beamClass,
  candDotClass,
  candProtocols,
  candidateTarget,
  cardDefault,
  isDegraded,
  lampForProtocol,
  poolDefaultSel,
  poolOrder,
  roleDesc,
  runtimeBadgeText,
  sparkCoords,
  timelineLeft,
} from "./poolLogic";
import type { PoolCatalog } from "../../api/model-pools";
import type { InlineSession, ParamsInput } from "./routingTypes";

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

/* ── 候选卡（legacy candCard :595-684 三行结构）── */

function VisionBadge(props: { rt: PoolRuntimeCandidate | undefined }) {
  if (!props.rt || !props.rt.vision) return null;
  return (
    <span className="mp-feat mp-feat-vision" title="模型声明视觉能力（能看图）— 带图请求可路由到该候选">视觉</span>
  );
}

function Spark(props: { samples: PoolLatencySample[] }) {
  const coords = sparkCoords(props.samples.slice(-20));
  if (!coords.length) return null;
  const W = 60, H = 24;
  const last = coords[coords.length - 1]!;
  return (
    <svg className="mp-spark" width={W} height={H} viewBox={`0 0 ${W} ${H}`} aria-hidden="true">
      <polyline
        points={coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ")}
        fill="none" style={{ stroke: "var(--accent)" }} strokeWidth={1.5}
        strokeLinecap="round" strokeLinejoin="round"
      />
      <circle cx={last[0]} cy={last[1]} r={2} fill="var(--accent)" />
    </svg>
  );
}

/** 目标名两段式渲染（legacy candTargetHtml :587-593）：云目标 provider 段弱化。 */
function TargetName(props: { c: ModelPoolCandidateView }) {
  const t = String(props.c.target || "");
  const slash = t.indexOf("/");
  if (props.c.kind !== "cloud" || slash <= 0 || slash === t.length - 1) return <>{t}</>;
  return (
    <>
      <span className="mp-cand-prov">{t.slice(0, slash + 1)}</span>
      <span className="mp-cand-name">{t.slice(slash + 1)}</span>
    </>
  );
}

export function CandidateCard(props: {
  pool: string;
  c: ModelPoolCandidateView;
  rt: PoolRuntimeCandidate | undefined;
  idx: number;
  total: number;
  chosen: boolean;
  latency: PoolLatencySample[];
  catalog: PoolCatalog | null | false;
  ringPct?: number;
  onReplaceSelect: (pool: string, candId: string, spec: string) => void;
  onMove: (pool: string, candId: string, dir: "up" | "down") => void;
  onDelete: (pool: string, candId: string) => void;
}) {
  const { pool, c, rt, idx, total, chosen, latency, catalog, ringPct, onReplaceSelect, onMove, onDelete } = props;
  const dot = candDotClass(rt);
  const isFirst = idx <= 0;
  const isLast = idx >= total - 1;
  return (
    <div
      className={`mp-cand-card${chosen ? " mp-cand-active" : ""}${rt && rt.cooling ? " mp-cand-degraded" : ""}`}
      data-mp-cand-card={c.id}
      title={chosen ? "调用中（当前池路由选中的候选）" : undefined}
    >
      <div className="mp-cand-idline">
        <span className={`mp-dot ${dot}`} />
        <span className="mp-cand-main">
          <span className="mono mp-cand-target"><TargetName c={c} /></span>
          <span className="mp-cand-kind">{c.kind === "local" ? "本地" : "云"}</span>
          <span className="mono mp-cand-pri">P{c.priority}</span>
          {candProtocols(c).map((p) => (
            <span key={p} className="mp-proto-badge" title={c.evidence[p] || ""}>{p}</span>
          ))}
          <VisionBadge rt={rt} />
          {chosen && <span className="mp-cand-inuse mono">调用中</span>}
          {c.target && c.target.length > 24 && (
            <details className="mp-cand-full">
              <summary>完整目标</summary>
              <code className="mono">{c.target}</code>
            </details>
          )}
        </span>
      </div>
      <div className="mp-cand-status">
        <span className="mp-cand-rt mono">{runtimeBadgeText(rt)}</span>
        <span className="mp-spark-wrap"><Spark samples={latency} /></span>
        {rt && rt.cooling && (
          <span
            className="mp-ring" data-mp-ring={`${pool}|${c.id}`}
            style={ringPct != null
              ? ({ "--p": Math.max(0, Math.min(100, ringPct)) } as React.CSSProperties)
              : undefined}
          />
        )}
        <select
          className="mp-inline-sel"
          data-mp-inline-replace={`${pool}|${c.id}`}
          disabled={catalog === false}
          value=""
          onChange={(ev) => { if (ev.target.value) onReplaceSelect(pool, c.id, ev.target.value); }}
        >
          {catalog
            ? (<>
                <option value="">替换为…</option>
                {catalog.localValues.map((v) => (
                  <option key={v} value={v}>本地 · {v.slice("local:".length)}</option>
                ))}
                {catalog.cloudValues.map((v) => (
                  <option key={v} value={v}>云 · {v.slice("cloud:".length)}</option>
                ))}
              </>)
            : catalog === false
              ? <option value="">目录不可用</option>
              : <option value="">替换为…</option>}
        </select>
      </div>
      <div className="mp-cand-ops">
        <button
          type="button" className="mp-cand-op" data-mp-cand-op="up"
          disabled={isFirst} title={isFirst ? "已在链首" : "上移（提高优先级）"}
          onClick={() => onMove(pool, c.id, "up")}
        >↑</button>
        <button
          type="button" className="mp-cand-op" data-mp-cand-op="down"
          disabled={isLast} title={isLast ? "已在链尾" : "下移（降低优先级）"}
          onClick={() => onMove(pool, c.id, "down")}
        >↓</button>
        <button
          type="button" className="mp-cand-op mp-cand-op-del" data-mp-cand-op="del"
          title="删除候选" onClick={() => onDelete(pool, c.id)}
        >✕</button>
      </div>
    </div>
  );
}

/* ── 行内 diff 预览条（legacy inlineDiffBar :470-504）── */

export function InlineDiffBar(props: {
  session: InlineSession;
  oldCand: ModelPoolCandidateView | RawCandidate | null;
  onApply: () => void;
  onCancel: () => void;
}) {
  const { session: n, oldCand, onApply, onCancel } = props;
  const workCands = ((n.work as { pools?: Record<string, { candidates?: RawCandidate[] }> }).pools?.[n.pool]?.candidates) || [];
  const findCand = (id: string | null) =>
    id ? workCands.find((c) => c.id === id) : workCands[workCands.length - 1];
  let label: React.ReactNode;
  if (n.kind === "replace" || n.kind === "create") {
    const newC = findCand(n.anchor);
    const newTarget = candidateTarget(newC ?? null);
    const oldTarget = n.kind === "create" || !oldCand ? "（未配置）" : candidateTarget(oldCand);
    label = (
      <>
        <span className="mp-diff-old mono">{oldTarget}</span>
        <span className="mp-diff-arrow">→</span>
        <span className="mp-diff-new mono">{newTarget}</span>
      </>
    );
  } else {
    label = <span className="mp-inline-summary mono">{n.summary}</span>;
  }
  return (
    <div className="mp-inline-diff" data-mp-inline-bar={`${n.pool}|${n.anchor || ""}`}>
      {label}
      <span className="mp-inline-preview"><PreviewBody session={n} /></span>
      <button type="button" data-mp-inline-apply="1" disabled={!n.validated}
        title={n.validated ? undefined : "需先通过预览"} onClick={onApply}>应用</button>
      <button type="button" data-mp-inline-cancel="1" onClick={onCancel}>撤销</button>
    </div>
  );
}

/** 预览体（legacy previewHtml React 化）：三段门结果结构化渲染。 */
export function PreviewBody(props: { session: InlineSession }) {
  const p = props.session.preview;
  if (!p) return <>预览中…</>;
  if (p.code === "error") return <span className="mp-issue">预览请求异常：{p.detail}</span>;
  return (
    <>
      {p.lines.map((l) => (
        <p key={l.proto} className="mono">
          {l.proto} → {l.chosen
            ? <>选择 <b>{l.chosen}</b></>
            : <span className="mp-nochosen">{l.error || "无可用候选"}</span>}
        </p>
      ))}
      {p.code === "invalid" && (
        <div className="mp-issue">
          校验未通过（已阻止预览与应用）：
          <ul className="mp-decisions">
            {p.issues.map((i, idx) => <li key={idx} className="mono">{i}</li>)}
          </ul>
        </div>
      )}
      {p.code === "http_fail" && (
        <p className="mp-issue">预览请求失败 · {p.detail} — 已阻止应用</p>
      )}
      {p.code === "none_chosen" && (
        <p className="mp-issue">两个协议均无可用候选 — 已阻止应用</p>
      )}
    </>
  );
}

/* ── 池卡（legacy poolCard :727-870）── */

function CatalogSelect(props: {
  catalog: PoolCatalog | null | false;
  value: string;
  placeholder: string;
  onChange: (spec: string) => void;
}) {
  const { catalog, value, placeholder, onChange } = props;
  const empty = !!catalog && !catalog.localValues.length && !catalog.cloudValues.length;
  return (
    <select
      className="mp-inline-sel"
      disabled={catalog === false || empty}
      value={value}
      onChange={(ev) => { if (ev.target.value) onChange(ev.target.value); }}
    >
      {catalog
        ? (empty
            ? <option value="">目录为空 — 无可建池模型</option>
            : <option value="">{placeholder}</option>)
        : catalog === false
          ? <option value="">目录不可用 — 稍后重试</option>
          : <option value="">选择模型…（加载中）</option>}
      {catalog && !empty && (<>
        {catalog.localValues.map((v) => (
          <option key={v} value={v}>本地 · {v.slice("local:".length)}</option>
        ))}
        {catalog.cloudValues.map((v) => (
          <option key={v} value={v}>云 · {v.slice("cloud:".length)}</option>
        ))}
      </>)}
    </select>
  );
}

function UnconfiguredCard(props: {
  name: string;
  catalog: PoolCatalog | null | false;
  session: InlineSession | null;
  onSelect: (pool: string, spec: string) => void;
  onSessionApply: () => void;
  onSessionCancel: () => void;
}) {
  const { name, catalog, session, onSelect } = props;
  const desc = roleDesc(name);
  const defVal = cardDefault(name, catalog);
  const [val, setVal] = useState("");
  const shown = val || defVal || "";
  // 会话结束（撤销/冲突重选）→ 下拉回建议项；否则控制值滞留会让同一模型无法再选
  const hadSessionRef = useRef(false);
  useEffect(() => {
    const active = session?.pool === name;
    if (active) hadSessionRef.current = true;
    else if (hadSessionRef.current) { hadSessionRef.current = false; setVal(""); }
  }, [session, name]);
  const sessionHere = session?.pool === name;
  return (
    <div className="if-card mp-pool mp-unconfigured" data-mp-card={name}>
      <div className="mp-beam mp-beam-dark" />
      <div className="if-card-hdr">
        <span className="if-card-title mono">fabric-{name}</span>
        <span className="mp-unconfigured-badge">未配置</span>
      </div>
      {desc && <p className="mp-role-desc">{desc}</p>}
      <div className="mp-config-line">
        <span className="mp-diff-old mono">（未配置）</span>
        <span className="mp-diff-arrow">→</span>
        <CatalogSelect
          catalog={catalog}
          value={shown}
          placeholder="选择模型…"
          onChange={(spec) => { setVal(spec); onSelect(name, spec); }}
        />
        {/* 建议值已预选、change 不再触发 —— 显式按钮让默认建议也能起预览会话 */}
        {!sessionHere && shown && (
          <button type="button" className="mp-edit-btn" data-mp-config-preview={name}
            onClick={() => onSelect(name, shown)}>预览建池</button>
        )}
      </div>
      {sessionHere && (
        <InlineDiffBar session={session!} oldCand={null} onApply={props.onSessionApply} onCancel={props.onSessionCancel} />
      )}
    </div>
  );
}

export function PoolCards(props: {
  def: { revision: number; pools: Record<string, ModelPoolDef> };
  status: Record<string, StatusPool>;
  runtime: Record<string, RuntimePool> | null;
  latency: Record<string, Record<string, PoolLatencySample[]>> | null;
  events: Record<string, PoolEvent[]> | null;
  catalog: PoolCatalog | null | false;
  session: InlineSession | null;
  paramsOpen: Record<string, boolean>;
  timelineOpen: Record<string, boolean>;
  degradeDismissed: Record<string, boolean>;
  busyPool: string | null;
  optLamp: { pool: string; enable: boolean } | null;
  highlightPool: string | null;
  ringPct: Record<string, number>;
  onToggle: (pool: string, enabled: boolean) => void;
  onStrategy: (pool: string, fallbackOn: boolean) => void;
  onParamsToggle: (pool: string) => void;
  onParamsPreview: (pool: string, inputs: ParamsInput) => void;
  onSnippet: (pool: string) => void;
  onTimelineToggle: (pool: string) => void;
  onDegradeView: (pool: string) => void;
  onDegradeDismiss: (pool: string) => void;
  onReplaceSelect: (pool: string, candId: string, spec: string) => void;
  onMove: (pool: string, candId: string, dir: "up" | "down") => void;
  onDelete: (pool: string, candId: string) => void;
  onAdd: (pool: string, spec: string) => void;
  onUnconfiguredSelect: (pool: string, spec: string) => void;
  onSessionApply: () => void;
  onSessionCancel: () => void;
}) {
  const {
    def, status, runtime, latency, events, catalog, session,
    paramsOpen, timelineOpen, degradeDismissed,
  } = props;
  const pools = def.pools || {};
  const order = poolOrder(pools);
  const stPools = status || {};
  const rtPools = runtime || {};

  // 选中解析（legacy cardsHtml :317-355）：显式选择（本会话）→ 存储命中 →
  // 默认决胜；行内会话锚点卡在未选中池 → 自动切到该池（恢复操作上下文）。
  // 段3评审 F4：pickTab 只写存储不触发重渲染——点击后要等无关更新（≤1s 节拍）
  // 才生效、存储禁用时永不生效；React 态持有显式选择，点击即时切换。
  const [picked, setPicked] = useState<string | null>(null);
  const stored = readLS("iff_routing_pool") || "";
  let sel = picked && order.includes(picked)
    ? picked
    : order.includes(stored)
      ? stored
      : poolDefaultSel(pools, order) ?? order[0];
  if (session && order.includes(session.pool) && sel !== session.pool) sel = session.pool;

  const tabs = order.map((n) => ({
    id: n, label: `fabric-${n}`, unconfigured: !pools[n],
  }));

  const pickTab = (id: string) => {
    writeLS("iff_routing_pool", id);
    setPicked(id);
  };
  const tablistKeyDown = (ev: ReactKeyboardEvent) => {
    const key = ev.key;
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(key)) return;
    const cur = order.indexOf(sel);
    if (cur < 0) return;
    let next = cur;
    if (key === "ArrowRight") next = Math.min(cur + 1, order.length - 1);
    else if (key === "ArrowLeft") next = Math.max(cur - 1, 0);
    else if (key === "Home") next = 0;
    else next = order.length - 1;
    ev.preventDefault();
    if (next !== cur) {
      pickTab(order[next]!);
      // roving tabindex：新选中 tab 编程聚焦（tabindex=-1 也可程序聚焦，
      // 重渲染后归位 tabIndex=0）
      document.getElementById(`rpool-tab-${order[next]}`)?.focus();
    }
  };

  return (
    <>
      {order.length > 1 && (
        <div className="pg-tabs" role="tablist" aria-label="路由池" onKeyDown={tablistKeyDown}>
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              className={`pg-tab${t.id === sel ? " on" : ""}`}
              role="tab"
              id={`rpool-tab-${t.id}`}
              aria-controls={`mppanel-${t.id}`}
              aria-selected={t.id === sel}
              tabIndex={t.id === sel ? 0 : -1}
              onClick={() => pickTab(t.id)}
            >
              {t.label}
              {t.unconfigured && <span className="pg-tab-badge"> 未配置</span>}
            </button>
          ))}
        </div>
      )}
      <div className="mp-cards" data-mp-cards="1">
        {order.map((name) => {
          const poolDef = pools[name];
          return (
            <div
              key={name}
              className="pg-panel"
              role="tabpanel"
              id={`mppanel-${name}`}
              aria-labelledby={`rpool-tab-${name}`}
              data-tab-id={name}
              hidden={name !== sel}
            >
              {poolDef ? (
                <PoolCard
                  name={name}
                  poolDef={poolDef}
                  st={stPools[name]}
                  rt={rtPools[name]}
                  latency={latency?.[name] ?? {}}
                  events={events?.[name] ?? []}
                  catalog={catalog}
                  session={session}
                  paramsOpen={paramsOpen[name]}
                  timelineOpen={timelineOpen[name]}
                  degradeDismissed={degradeDismissed[name]}
                  busyPool={props.busyPool}
                  optLamp={props.optLamp}
                  highlightPool={props.highlightPool}
                  ringPct={props.ringPct}
                  onToggle={props.onToggle}
                  onStrategy={props.onStrategy}
                  onParamsToggle={props.onParamsToggle}
                  onParamsPreview={props.onParamsPreview}
                  onSnippet={props.onSnippet}
                  onTimelineToggle={props.onTimelineToggle}
                  onDegradeView={props.onDegradeView}
                  onDegradeDismiss={props.onDegradeDismiss}
                  onReplaceSelect={props.onReplaceSelect}
                  onMove={props.onMove}
                  onDelete={props.onDelete}
                  onAdd={props.onAdd}
                  onSessionApply={props.onSessionApply}
                  onSessionCancel={props.onSessionCancel}
                />
              ) : (
                <UnconfiguredCard
                  name={name}
                  catalog={catalog}
                  session={session}
                  onSelect={props.onUnconfiguredSelect}
                  onSessionApply={props.onSessionApply}
                  onSessionCancel={props.onSessionCancel}
                />
              )}
            </div>
          );
        })}
      </div>
    </>
  );
}

/* 高级参数表单（legacy paramsHtml 内联段 React 化）。每次打开（paramsOpen
 * 翻真）才挂载 → useState 初值读当前快照；挂载期间快照轮询不回写表单
 * （草稿保留），关闭即销毁。修复段3评审 F2：面板级常驻 state 在轮询更新
 * 后携带陈旧字段，apply 以新 revision 提交陈旧值覆写他人修改且无 CAS 冲突。 */
function ParamsForm(props: {
  name: string;
  defPool: ModelPoolDef;
  onPreview: (inputs: ParamsInput) => void;
}) {
  const { name, defPool: d, onPreview } = props;
  const [ma, setMa] = useState(d.max_attempts != null ? String(d.max_attempts) : "");
  const [dm, setDm] = useState(d.deadline_ms != null ? String(d.deadline_ms) : "");
  const [ad, setAd] = useState(d.accept_declared);
  return (
    <div className="mp-params" data-mp-params={name}>
      <label className="mp-param-item">max_attempts
        <input type="number" className="mp-param-in" data-mp-param="max_attempts"
          value={ma} onChange={(ev) => setMa(ev.target.value)} />
      </label>
      <label className="mp-param-item">deadline_ms
        <input type="number" className="mp-param-in" data-mp-param="deadline_ms"
          value={dm} onChange={(ev) => setDm(ev.target.value)} />
      </label>
      <label className="mp-param-item mp-param-check">
        <input type="checkbox" data-mp-param="accept_declared"
          checked={ad} onChange={(ev) => setAd(ev.target.checked)} /> accept_declared
      </label>
      <button type="button" className="mp-edit-btn"
        onClick={() => onPreview({ max_attempts: ma, deadline_ms: dm, accept_declared: ad })}>
        预览
      </button>
    </div>
  );
}

function PoolCard(props: {
  name: string;
  poolDef: ModelPoolDef;
  st: StatusPool | undefined;
  rt: RuntimePool | undefined;
  latency: Record<string, PoolLatencySample[]>;
  events: PoolEvent[];
  catalog: PoolCatalog | null | false;
  session: InlineSession | null;
  paramsOpen: boolean | undefined;
  timelineOpen: boolean | undefined;
  degradeDismissed: boolean | undefined;
  busyPool: string | null;
  optLamp: { pool: string; enable: boolean } | null;
  highlightPool: string | null;
  ringPct: Record<string, number>;
  onToggle: (pool: string, enabled: boolean) => void;
  onStrategy: (pool: string, fallbackOn: boolean) => void;
  onParamsToggle: (pool: string) => void;
  onParamsPreview: (pool: string, inputs: ParamsInput) => void;
  onSnippet: (pool: string) => void;
  onTimelineToggle: (pool: string) => void;
  onDegradeView: (pool: string) => void;
  onDegradeDismiss: (pool: string) => void;
  onReplaceSelect: (pool: string, candId: string, spec: string) => void;
  onMove: (pool: string, candId: string, dir: "up" | "down") => void;
  onDelete: (pool: string, candId: string) => void;
  onAdd: (pool: string, spec: string) => void;
  onSessionApply: () => void;
  onSessionCancel: () => void;
}) {
  const {
    name, poolDef: defPool, st, rt, latency, events, catalog, session,
    paramsOpen, timelineOpen, degradeDismissed, busyPool, optLamp, highlightPool, ringPct,
  } = props;
  const checked = defPool.enabled;
  const fallbackOn = defPool.strategy !== "first_only";
  const protocols: Record<string, SelectionView> = (st && st.protocols) || {};
  const rtById: Record<string, PoolRuntimeCandidate> = {};
  for (const rc of (rt || { candidates: [] }).candidates) rtById[rc.id] = rc;
  const chosenIds: Record<string, boolean> = {};
  for (const proto of ["openai", "anthropic"] as const) {
    const pv = protocols[proto];
    if (pv && pv.chosen) chosenIds[pv.chosen] = true;
  }
  const degraded = isDegraded(defPool, st, rt) && !degradeDismissed;
  const fbClosed = (["openai", "anthropic"] as const).some(
    (p) => protocols[p] && protocols[p].error === "fallback_disabled") && !degradeDismissed;
  const cands = defPool.candidates || [];
  // B2 乐观灯：本池开关请求在途时灯直接呈现目标态（响应到达即回服务端真值）
  const lampCls = (proto: string): string => {
    if (optLamp && optLamp.pool === name) return optLamp.enable ? "mp-lamp-ok" : "mp-lamp-warn";
    return lampForProtocol(defPool, protocols[proto]);
  };

  return (
    <div className={`if-card mp-pool${busyPool === name ? " mp-busy" : ""}${highlightPool === name ? " mp-highlight" : ""}`} data-mp-card={name}>
      <div className={`mp-beam ${beamClass(st, rt)}`} />
      <div className="if-card-hdr">
        <span className="if-card-title mono">fabric-{name}</span>
        {roleDesc(name) && <span className="mp-role-desc">{roleDesc(name)}</span>}
        <span className="mp-lamps">
          {(["openai", "anthropic"] as const).map((proto) => (
            <span
              key={proto}
              className={`mp-lamp ${lampCls(proto)}`}
              data-mp-lamp={proto}
              title={proto}
            />
          ))}
        </span>
        <span className="mp-toggle-wrap">
          <button type="button" className="mp-edit-btn" data-mp-params-toggle={name} onClick={() => props.onParamsToggle(name)}>高级</button>
          <button type="button" className="mp-edit-btn" data-mp-snippet={name} onClick={() => props.onSnippet(name)}>接入片段</button>
          <label className="mp-toggle">
            <input type="checkbox" data-mp-pool={name} checked={checked} onChange={(ev) => props.onToggle(name, ev.target.checked)} />
            <span>启用</span>
          </label>
          <label className="mp-toggle" title="回退路由：关闭后仅使用第一优先级候选，其故障时该组不可用">
            <input type="checkbox" data-mp-strategy={name} checked={fallbackOn} onChange={(ev) => props.onStrategy(name, ev.target.checked)} />
            <span>回退</span>
          </label>
        </span>
      </div>
      {degraded && (
        <div className="mp-degrade">
          <span>首选已降级 — 当前服务经回退候选提供</span>
          <button type="button" className="mp-edit-btn" onClick={() => props.onDegradeView(name)}>查看回退链</button>
          <button type="button" className="mp-degrade-x" title="关闭" onClick={() => props.onDegradeDismiss(name)}>×</button>
        </div>
      )}
      {fbClosed && (
        <div className="mp-degrade">
          <span>回退路由已关闭 — 首选候选不可用，该组当前不可服务</span>
          <button type="button" className="mp-degrade-x" title="关闭" onClick={() => props.onDegradeDismiss(name)}>×</button>
        </div>
      )}
      {cands.length ? (
        <div className="mp-cands">
          {cands.map((c, idx) => (
            <div key={c.id} className="mp-cand-wrap" data-mp-cand-wrap={c.id}>
              <CandidateCard
                pool={name}
                c={c}
                rt={rtById[c.id]}
                idx={idx}
                total={cands.length}
                chosen={!!chosenIds[c.id]}
                latency={latency[c.id] ?? []}
                catalog={catalog}
                ringPct={rtById[c.id]?.cooling ? ringPct[`${name}|${c.id}`] : undefined}
                onReplaceSelect={props.onReplaceSelect}
                onMove={props.onMove}
                onDelete={props.onDelete}
              />
              {session && session.pool === name && session.anchor === c.id && (
                <InlineDiffBar
                  session={session}
                  oldCand={c}
                  onApply={props.onSessionApply}
                  onCancel={props.onSessionCancel}
                />
              )}
            </div>
          ))}
        </div>
      ) : (
        <p className="mp-empty">无可解析候选（目标悬空或未配置）</p>
      )}
      <div className="mp-add-row">
        <CatalogSelect
          catalog={catalog}
          value=""
          placeholder="+ 新增候选…"
          onChange={(spec) => props.onAdd(name, spec)}
        />
      </div>
      {session && session.pool === name && !session.anchor && (
        <InlineDiffBar session={session} oldCand={null} onApply={props.onSessionApply} onCancel={props.onSessionCancel} />
      )}
      {paramsOpen && (
        <ParamsForm
          name={name}
          defPool={defPool}
          onPreview={(inputs) => props.onParamsPreview(name, inputs)}
        />
      )}
      {(defPool.issues || []).map((i, idx) => (
        <p key={idx} className="mp-issue">注意：{i}</p>
      ))}
      {events.length > 0 && (
        <div className="mp-tl-row">
          <button type="button" className="mp-edit-btn" data-mp-tl-toggle={name} onClick={() => props.onTimelineToggle(name)}>
            故障时间线 · {events.length}
          </button>
          {timelineOpen && (
            <div className="mp-tl" data-mp-tl={name}>
              <TimelineDotsInline events={events} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/* ── 时间轴点（与 PoolTree.TimelineDots 同形；避免跨文件循环依赖在此内联）── */
export function TimelineDotsInline(props: { events: PoolEvent[] }) {
  return (
    <>
      {props.events.map((e, i) => {
        const left = timelineLeft(e.age_s);
        const title = `${e.type || ""} · ${e.target || ""}${e.reason ? ` · ${e.reason}` : ""} · ${Math.round(
          typeof e.age_s === "number" && Number.isFinite(e.age_s) ? e.age_s : 1800,
        )}s 前`;
        return (
          <span key={`${e.wall_ts}-${e.candidate_id}-${i}`}
            className={`mp-tl-dot mp-tl-${e.type || "cooldown"}`}
            style={{ left: `${left.toFixed(1)}%` }} title={title} />
        );
      })}
    </>
  );
}

/* ── 接入片段弹窗（legacy doMpSnippet :2024-2044 React 化；可读 <pre> + 复制按钮）── */
export function SnippetModal(props: {
  pool: string;
  openaiText: string;
  anthropicText: string;
  onClose: () => void;
  onCopy: (pool: string, proto: "openai" | "anthropic") => void;
}) {
  const { pool, openaiText, anthropicText, onClose, onCopy } = props;
  return (
    <div className="if-modal-backdrop" onClick={(ev) => { if (ev.target === ev.currentTarget) onClose(); }}>
      <div className="if-modal mp-editor" role="dialog" aria-modal="true" aria-label={`接入片段 · ${pool}`}>
        <div className="mp-editor-hdr"><b className="mono">fabric-{pool}</b><span>接入片段 — 复制即用，之后换模型无需改客户端</span></div>
        <p className="mp-hint">注意：若 API key 配置了 models ACL，需包含<span className="mono">fabric-{pool}</span>，否则会 401。</p>
        <p className="mp-snippet-title">OpenAI 协议</p>
        <pre className="mp-snippet mono">{openaiText}</pre>
        <button type="button" data-mp-copy="openai" onClick={() => onCopy(pool, "openai")}>复制 OpenAI 片段</button>
        <p className="mp-snippet-title">Anthropic 协议</p>
        <pre className="mp-snippet mono">{anthropicText}</pre>
        <button type="button" data-mp-copy="anthropic" onClick={() => onCopy(pool, "anthropic")}>复制 Anthropic 片段</button>
        <p className="mp-hint">OpenAI SDK 的 base_url 要带 /v1；Anthropic SDK 用裸端口 — 再加会叠成 /v1/v1。</p>
        <div className="if-modal-actions">
          <button type="button" className="btn btn-sec btn-sm" onClick={onClose}>关闭</button>
        </div>
      </div>
    </div>
  );
}
