import {
  Fragment,
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import {
  fetchAnomalies,
  fetchRequestLog,
  REQUEST_PAGE_SIZE,
  type AnomalyEvent,
  type RequestLogParams,
  type RequestLogResponse,
  type RequestLogRow,
  type RequestLogWindow,
} from "../../api/requests";
import "./requests.css";

/* P2 槽位7 — 请求工作台岛（legacy requests.js B2 契约逐一延续）：
 * - 过滤参数单源 ifRouter：控件变更 → navigate('requests', null, params) →
 *   route_params 发布 → 取数；深链初始参数挂载时自 parseHash 注入；
 * - 过滤先于分页：total/failed_total 同快照；分页固定首次响应的 until
 *   （page 1 响应锚定，翻页/深页沿用同快照）；Live 5s 仅第一页、不带
 *   until（滚动窗）、在途单飞；同键在途去重（保留有效性）+ seq 迟到
 *   丢弃 + 离页守卫 + loadedKey 命中不重发；
 * - 列选择 iff_req_cols 持久化（至少一列、损坏偏好过滤）；Live iff_req_live；
 * - 行展开：池安全投影（name/route_kind/target_port/retry/fallback）+
 *   异常关联（模型+状态码+±300s 最近推断，标注「按模型/时间推断」）；
 * - 窄屏 ≤720px 恒渲染优先级三列（时间/状态/模型）；键盘 Enter/Space
 *   翻转展开。
 * 有意 delta：计数行/详情字段以纯文本节点渲染（legacy <b>/<mono> 内联标记
 * → af-req__* 类样式）；字段间 " · " 分隔符与可读文案保留；搜索提交语义走
 * 原生 change（Enter/失焦，legacy 同款），状态徽章复用 legacy 全局 .badge 类。 */

const POLL_MS = 5000;
const CORRELATION_WINDOW_S = 300;
const DEFAULT_COLS = ["time", "status", "model", "agent", "tokens", "dur", "cache"];
const COL_LABELS: Record<string, string> = {
  time: "时间", status: "状态", model: "模型", agent: "客户端",
  tokens: "Tokens", dur: "耗时", cache: "缓存",
};
/* 窄屏恒渲染优先级三列——用户宽屏只留次要列时，CSS 隐藏不得造成全隐藏空表 */
const NARROW_COLS = ["time", "status", "model"];
const WINDOWS: RequestLogWindow[] = ["1h", "24h", "7d"];

function fmtNum(n: number | null | undefined): string {
  if (n == null || Number.isNaN(Number(n))) return "0";
  return Number(n).toLocaleString("en-US");
}
function fmtTs(ts: number | null | undefined): string {
  if (ts == null || Number.isNaN(Number(ts))) return "—";
  try {
    return new Date(Number(ts) * 1000).toLocaleTimeString("zh-CN",
      { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } catch {
    return "—";
  }
}
function statusCls(s: number | null | undefined): string {
  // 状态未知中性徽章，不冒认 2xx
  if (s == null || s === ("" as unknown as number)) return "";
  const n = Number(s) || 0;
  return n < 400 ? "ok" : n < 500 ? "warn" : "crit";
}
function fmtDur(ms: number | null | undefined): string {
  return ms != null ? Math.round(Number(ms)) + "ms" : "—";
}
function cacheRate(l: RequestLogRow): string {
  if (Number(l.tokens_in) > 0) {
    const c = Math.min(l.tokens_in_cached || 0, Number(l.tokens_in));
    return (c / Number(l.tokens_in) * 100).toFixed(1) + "%";
  }
  return "—";
}
function paramsKey(p: RequestLogParams): string {
  // 与 router.paramsKey 同编码——q 含字面 '&'/'=' 不与他参数同键
  return Object.keys(p).sort().map((k) =>
    `${encodeURIComponent(k)}=${encodeURIComponent((p as Record<string, unknown>)[k] as string)}`,
  ).join("&");
}
function normalizeParams(p: Record<string, string>): RequestLogParams {
  return {
    window: (p.window as RequestLogParams["window"]) || "24h",
    status: p.status || "",
    model: p.model || "",
    agent: p.agent || "",
    q: p.q || "",
  };
}

function loadCols(): string[] {
  try {
    const raw = localStorage.getItem("iff_req_cols");
    if (raw) {
      const arr = JSON.parse(raw);
      if (Array.isArray(arr)) {
        const ok = arr.filter((k: string, i: number) => COL_LABELS[k] && arr.indexOf(k) === i);
        if (ok.length) return ok;
      }
    }
  } catch { /* 存储不可用用默认列 */ }
  return DEFAULT_COLS.slice();
}

function isNarrow(): boolean {
  try {
    return !!(window.matchMedia && window.matchMedia("(max-width: 720px)").matches);
  } catch {
    return false;
  }
}

/* 异常关联：模型 + 状态码 + ±300s 最近推断（anomaly ring 不含 req_id 直连） */
function correlateAnomaly(l: RequestLogRow, anomalies: AnomalyEvent[]): AnomalyEvent | null {
  if (!anomalies.length || (Number(l.status) || 0) < 400) return null;
  let best: AnomalyEvent | null = null;
  let bestGap = Infinity;
  for (const a of anomalies) {
    if (!a || a.model !== l.model) continue;
    if (Number(a.status_code) !== Number(l.status)) continue;
    const gap = Math.abs(Number(a.ts) - Number(l.timestamp));
    if (Number.isNaN(gap) || gap > CORRELATION_WINDOW_S) continue;
    if (gap < bestGap) { bestGap = gap; best = a; }
  }
  return best;
}

function DetailRow({ l, colsLen, anomalies }: {
  l: RequestLogRow; colsLen: number; anomalies: AnomalyEvent[];
}) {
  // 纯文本节点片段（RTL getNodeText 单元素匹配；样式走 part 类）；
  // 字段间 " · " 分隔符保留（legacy requests.js:382 join 同款）
  const parts: string[] = [
    `req ${l.req_id || "—"}`,
    `模型 ${l.model || "—"}`,
    `耗时 ${fmtDur(l.duration_ms)}`,
    `Tokens ${fmtNum(l.tokens_in)} / ${fmtNum(l.tokens_out)}`,
    `缓存 ${cacheRate(l)}`,
    `客户端 ${l.agent || "—"}`,
  ];
  if (l.pool && typeof l.pool === "object") {
    const p = l.pool;
    parts.push(`池 ${p.name || "—"}`);
    parts.push(`${p.route_kind || "—"}`);
    parts.push(`重试 ${p.retry_count != null ? p.retry_count : "—"}`);
    parts.push(`回退 ${p.fallback_count != null ? p.fallback_count : "—"}`);
    parts.push(`目标 ${p.target_port != null ? p.target_port : "—"}`);
  } else {
    parts.push("池 —");
  }
  const a = correlateAnomaly(l, anomalies);
  parts.push(a
    ? `异常关联（按模型/时间推断）：${a.message || a.category || "—"}`
    : "异常关联 —");
  const items = parts.map((text) => ({ text, bad: false }));
  if (l.error) items.push({ text: l.error, bad: true });
  return (
    <tr className="af-req__detail">
      <td colSpan={colsLen}>
        {items.map((it, i) => (
          <Fragment key={i}>
            {i > 0 && " · "}
            <span className={it.bad ? "af-req__detail-part af-req__bad" : "af-req__detail-part"}>
              {it.text}
            </span>
          </Fragment>
        ))}
      </td>
    </tr>
  );
}

function RowCells({ l, cols }: { l: RequestLogRow; cols: string[] }) {
  return (
    <>
      {cols.map((c) => {
        switch (c) {
          case "time":
            return <td key={c} data-col="time" className="af-req__mono">{fmtTs(l.timestamp)}</td>;
          case "status": {
            const cls = statusCls(l.status);
            return (
              <td key={c} data-col="status">
                <span className={`badge${cls ? ` ${cls}` : ""}`}>
                  {l.status == null ? "—" : l.status}
                </span>
              </td>
            );
          }
          case "model":
            return <td key={c} data-col="model"><span className="af-req__clip">{l.model || "—"}</span></td>;
          case "agent":
            return <td key={c} data-col="agent" className="af-req__mono"><span className="af-req__clip">{l.agent || "—"}</span></td>;
          case "tokens":
            return <td key={c} data-col="tokens" className="af-req__mono af-req__num">{fmtNum(l.tokens_in)} / {fmtNum(l.tokens_out)}</td>;
          case "dur":
            return <td key={c} data-col="dur" className="af-req__mono af-req__num">{fmtDur(l.duration_ms)}</td>;
          case "cache":
            return <td key={c} data-col="cache" className="af-req__mono af-req__num">{cacheRate(l)}</td>;
          default:
            return <td key={c}>—</td>;
        }
      })}
    </>
  );
}

export function RequestsPanel({ active = true, activeSeq = 0, refreshSeq = 0 }: {
  active?: boolean;
  /** 岛侧 tab_active 事件序号——激活即 syncVisibility（取数去重 + 异常环刷新 +
   * Live 定时器门）。面板自身亦订阅 tab_active（legacy 奇偶，去重守卫保证与
   * 岛侧双触发无害；事件时刻读 store 组现值，不吃 props 滞后）。 */
  activeSeq?: number;
  /** 岛侧 tabRenderers['tab-monitor.log'] 序号——router 进视图/头部刷新的
   * forceRefresh 接管：绕 loadedKey 命中，强制重取当前键（legacy fetchPage(true)）。 */
  refreshSeq?: number;
}) {
  const [params, setParams] = useState<RequestLogParams>({ window: "24h", status: "", model: "", agent: "", q: "" });
  const [page, setPage] = useState(1);
  const [state, setState] = useState<RequestLogResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [live, setLive] = useState<boolean>(() => {
    try { return localStorage.getItem("iff_req_live") !== "0"; } catch { return true; }
  });
  const [cols, setCols] = useState<string[]>(loadCols);
  const [colsOpen, setColsOpen] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [anomalies, setAnomalies] = useState<AnomalyEvent[]>([]);
  const [narrow, setNarrow] = useState(isNarrow);
  const [modelTick, setModelTick] = useState(0);   // local_models 事件 → 选项重渲

  // 取数簿记（legacy 同款：in/loaded 键 + 所有权标记，迟到路径只清自己的账）。
  // 全走 ref → 回调稳定 → store 订阅 effect 不随数据重挂。
  const seqRef = useRef(0);
  const inflightKeyRef = useRef<string | null>(null);
  const inflightTokenRef = useRef<object | null>(null);
  const loadedKeyRef = useRef<string | null>(null);
  const untilRef = useRef<number | null>(null);
  const stateRef = useRef<RequestLogResponse | null>(null);
  const paramsRef = useRef(params);
  paramsRef.current = params;
  const pageRef = useRef(page);
  pageRef.current = page;
  const liveRef = useRef(live);
  liveRef.current = live;
  const activeRef = useRef(active);
  activeRef.current = active;
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const anomaliesInflightRef = useRef(false);
  const searchRef = useRef<HTMLInputElement | null>(null);

  const isActive = useCallback(() => activeRef.current, []);
  // 事件时刻的组现值（legacy isActive 同款：store.isGroupActive 优先，
  // store 未就绪回退 props——避免双监听触发序导致的 props 滞后误判）
  const isActiveLive = useCallback(() => {
    try {
      const g = window.store?.isGroupActive;
      if (typeof g === "function") return !!g.call(window.store, "tab-monitor.log");
    } catch { /* store 未就绪 */ }
    return activeRef.current;
  }, []);

  const fetchPage = useCallback((force = false, opts?: { live?: boolean }) => {
    if (!isActive()) return;
    const isLive = !!(opts && opts.live);
    const p = paramsRef.current;
    const pg = pageRef.current;
    const key = `${paramsKey(p)}#${pg}#${untilRef.current == null ? "" : untilRef.current}`;
    // 同键在途请求即当前数据的请求——去重时保留其有效性（7.12.17 回归修订）
    if (!force && key === inflightKeyRef.current) return;
    // 其余取数入口使非本请求的迟到响应失效
    seqRef.current += 1;
    if (!force && key === loadedKeyRef.current && stateRef.current !== null) {
      // 命中已加载数据且不重发：在途请求已无后续所有者，清标记
      inflightTokenRef.current = null;
      inflightKeyRef.current = null;
      return;
    }
    const seq = seqRef.current;
    const token = {};
    inflightKeyRef.current = key;
    inflightTokenRef.current = token;
    fetchRequestLog(p, pg, isLive ? null : untilRef.current).then(
      (data) => {
        if (seq !== seqRef.current || !isActive()) {
          if (inflightTokenRef.current === token) { inflightTokenRef.current = null; inflightKeyRef.current = null; }
          return;
        }
        inflightTokenRef.current = null;
        inflightKeyRef.current = null;
        loadedKeyRef.current = key;
        stateRef.current = data;
        setState(data);
        setError(null);
        // until 锚定：页 1 响应（含 Live tick）刷新锚点——翻页同快照；Live 重锚即滚动
        if (pg === 1 && data && data.until != null) untilRef.current = data.until;
      },
      (e: unknown) => {
        if (seq !== seqRef.current || !isActive()) {
          if (inflightTokenRef.current === token) { inflightTokenRef.current = null; inflightKeyRef.current = null; }
          return;
        }
        inflightTokenRef.current = null;
        inflightKeyRef.current = null;
        setError(e instanceof Error ? e.message : String(e));
      },
    );
  }, [isActive]);

  const loadAnomalies = useCallback(() => {
    if (anomaliesInflightRef.current) return;
    anomaliesInflightRef.current = true;
    fetchAnomalies().then(
      (d) => { anomaliesInflightRef.current = false; setAnomalies((d && d.events) || []); },
      () => { anomaliesInflightRef.current = false; /* 缺数据 → 「异常关联 —」 */ },
    );
  }, []);

  const startTimer = useCallback(() => {
    if (timerRef.current) return;
    timerRef.current = setInterval(() => {
      // Live 只服务第一页；在途单飞——前一轮取数未回跳过本轮；关 Live 空转
      if (!liveRef.current || pageRef.current !== 1 || !isActive()) return;
      if (inflightKeyRef.current) return;
      fetchPage(true, { live: true });
    }, POLL_MS);
  }, [fetchPage, isActive]);
  const stopTimer = useCallback(() => {
    if (timerRef.current) { clearInterval(timerRef.current); timerRef.current = null; }
  }, []);

  const syncVisibility = useCallback(() => {
    if (isActive()) {
      startTimer();
      loadAnomalies();
      fetchPage();       // 去重守卫：数据已新鲜时 no-op（seq 仍失效在途）
    } else {
      stopTimer();
    }
  }, [fetchPage, isActive, loadAnomalies, startTimer, stopTimer]);

  function applyParams(p: Record<string, string>) {
    const next = normalizeParams(p);
    paramsRef.current = next;
    setParams(next);
    pageRef.current = 1;
    setPage(1);
    untilRef.current = null;
  }

  const navWith = useCallback((patch: Partial<RequestLogParams>) => {
    // 单源 ifRouter：从当前参数构造全量非空集，空 patch 值删参
    const cur = paramsRef.current;
    const p: Record<string, string> = {};
    if (cur.window) p.window = cur.window;
    if (cur.status) p.status = cur.status;
    if (cur.model) p.model = cur.model;
    if (cur.agent) p.agent = cur.agent;
    if (cur.q) p.q = cur.q;
    for (const [k, v] of Object.entries(patch)) {
      if (v) p[k] = v; else delete p[k];
    }
    window.ifRouter?.navigate?.("requests", null, p);
  }, []);

  // 挂载：深链初始参数（initFromHash）先于取数；激活才取
  // （legacy store.on('tab_active') 回放 + isActive 门）。
  useEffect(() => {
    try {
      const parsed = window.ifRouter?.parseHash?.(window.location.hash) as
        { view?: string; params?: Record<string, string> } | null | undefined;
      if (parsed && parsed.view === "requests" && parsed.params) applyParams(parsed.params);
    } catch { /* router 未就绪走默认参数 */ }
    if (activeRef.current) syncVisibility();
    return stopTimer;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // 激活/回页即 syncVisibility；离页停 Live
  useEffect(() => {
    if (!active) { stopTimer(); return; }
    if (activeSeq > 0) syncVisibility();
  }, [activeSeq, active, syncVisibility, stopTimer]);
  // tabRenderer 强刷接管（legacy fetchPage(true) if active）
  useEffect(() => {
    if (refreshSeq > 0 && isActive()) fetchPage(true);
  }, [refreshSeq, isActive, fetchPage]);
  // store 订阅（legacy 奇偶）：route_params / tab_active / local_models。
  // legacy store 有 on 无 off——监听与组件同生命周期，一次性挂载。
  useEffect(() => {
    window.store?.on?.("route_params", (p?: unknown) => {
      applyParams((p ?? {}) as Record<string, string>);
      if (isActive()) fetchPage();
    });
    window.store?.on?.("tab_active", () => {
      if (isActiveLive()) syncVisibility();
      else stopTimer();
    });
    window.store?.on?.("local_models", () => setModelTick((t) => t + 1));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // 窄屏断点跨越 → 有效列集变化 → 重渲（零取数）
  useEffect(() => {
    try {
      const mq = window.matchMedia && window.matchMedia("(max-width: 720px)");
      if (mq && typeof mq.addEventListener === "function") {
        const on = () => setNarrow(isNarrow());
        mq.addEventListener("change", on);
        return () => mq.removeEventListener("change", on);
      }
    } catch { /* matchMedia 不可用不阻断 */ }
  }, []);
  // 公共 API（legacy window.ifRequests 契约面：展开/收起/刷新）
  useEffect(() => {
    (window as { ifRequests?: unknown }).ifRequests = {
      expand: (reqId: string) => setExpanded((e) => ({ ...e, [reqId]: !e[reqId] })),
      collapseAll: () => setExpanded({}),
      refresh: () => fetchPage(true),
    };
  }, [fetchPage]);
  // 搜索提交语义 = legacy 原生 change（Enter/失焦提交）——React onChange 会
  // 逐键触发 navigate（哈希历史 + 逐键重取），legacy 一个查询一次。
  useEffect(() => {
    const el = searchRef.current;
    if (!el) return;
    const onCommit = () => navWith({ q: el.value });
    el.addEventListener("change", onCommit);
    return () => el.removeEventListener("change", onCommit);
  }, [navWith]);
  // 深链/回流同步搜索框（未聚焦时）——legacy renderControls 同款；聚焦不抢光标
  useEffect(() => {
    const el = searchRef.current;
    if (el && document.activeElement !== el) el.value = params.q ?? "";
  }, [params.q]);

  function toggleCol(k: string) {
    const next = cols.includes(k) ? cols.filter((c) => c !== k) : [...cols, k];
    const guarded = next.length ? next : [k];       // 至少保留一列
    try { localStorage.setItem("iff_req_cols", JSON.stringify(guarded)); } catch { /* 忽略 */ }
    setCols(guarded);
  }

  function toggleLive() {
    const next = !live;
    setLive(next);
    liveRef.current = next;
    try { localStorage.setItem("iff_req_live", next ? "1" : "0"); } catch { /* 忽略 */ }
    // 深页开 Live 即回第一页滚动取数（契约「Live 回到第一页」）；
    // 关 Live 不停表——tick 自查 liveRef 空转（legacy 同款）
    if (next && pageRef.current !== 1) {
      pageRef.current = 1;
      setPage(1);
      untilRef.current = null;
      fetchPage();
    }
  }

  function toggleExpand(reqId: string) {
    setExpanded((e) => ({ ...e, [reqId]: !e[reqId] }));
  }

  // ── 渲染派生 ──
  const totalPages = Math.max(1, Math.ceil((state?.total ?? 0) / REQUEST_PAGE_SIZE));
  const effectiveCols = narrow ? NARROW_COLS.slice() : cols;
  const logs = state?.logs ?? [];
  // 模型选项（快照 local_models；数组或 {discovered, configured} 两形兼容）
  const modelNames = (() => {
    void modelTick;   // local_models 事件触发重算
    const raw = window.store?.get?.("local_models");
    let names: string[] = [];
    if (Array.isArray(raw)) names = raw as string[];
    else if (raw && typeof raw === "object") {
      const o = raw as { discovered?: unknown[]; configured?: unknown[] };
      names = ([] as unknown[]).concat(o.discovered || [], o.configured || []).map((m) =>
        typeof m === "string" ? m : ((m as { name?: string })?.name
          || (m as { served_name?: string })?.served_name
          || (m as { model?: string })?.model) || "",
      );
    }
    names = names.filter(Boolean);
    const uniq = [...new Set(names)];
    if (params.model && !uniq.includes(params.model)) uniq.unshift(params.model);
    return uniq;
  })();
  // 客户端选项：当前页去重 facet + 选中项兜底注入
  const agentNames = (() => {
    const seen = new Set(logs.map((l) => l.agent).filter(Boolean) as string[]);
    const names = [...seen];
    if (params.agent && !seen.has(params.agent)) names.unshift(params.agent);
    return names;
  })();

  const rowKeydown = (rid: string) => (ev: ReactKeyboardEvent) => {
    // 键盘可达：Enter/Space 翻转聚焦行展开；Space 阻止滚动
    if (ev.key !== "Enter" && ev.key !== " ") return;
    if (ev.key === " ") ev.preventDefault();
    toggleExpand(rid);
  };

  return (
    <>
      <div className="af-req__toolbar">
        <div className="af-req__seg" role="group" aria-label="统计窗口">
          {WINDOWS.map((w) => (
            <button key={w} type="button"
              className={`af-req__segbtn${params.window === w ? " af-req__segbtn--on" : ""}`}
              onClick={() => navWith({ window: w })}>
              {w}
            </button>
          ))}
        </div>
        <select className="af-req__sel" aria-label="状态过滤" value={params.status}
          onChange={(e) => navWith({ status: e.target.value })}>
          <option value="">全部状态</option>
          <option value="2xx">2xx</option>
          <option value="4xx">4xx</option>
          <option value="5xx">5xx</option>
        </select>
        <select className="af-req__sel" aria-label="模型过滤" value={params.model}
          onChange={(e) => navWith({ model: e.target.value })}>
          <option value="">全部模型</option>
          {modelNames.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select className="af-req__sel" aria-label="客户端过滤" value={params.agent}
          onChange={(e) => navWith({ agent: e.target.value })}>
          <option value="">全部客户端</option>
          {agentNames.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <input ref={searchRef} className="af-req__search" type="search" aria-label="搜索"
          maxLength={64} placeholder="搜索 req_id / 模型 / 客户端" defaultValue={params.q} />
        <span className="af-req__colswrap">
          <button type="button" className={`af-req__ghost${colsOpen ? " af-req__ghost--on" : ""}`}
            aria-haspopup="true" onClick={() => setColsOpen((o) => !o)}>列 ▾</button>
          {colsOpen && (
            <span className="af-req__colsmenu" role="menu">
              {Object.keys(COL_LABELS).map((k) => (
                <label key={k} className="af-req__colitem">
                  <input type="checkbox" checked={cols.includes(k)} onChange={() => toggleCol(k)} />
                  {" "}{COL_LABELS[k]}
                </label>
              ))}
            </span>
          )}
        </span>
        <button type="button" className={`af-req__ghost${live ? " af-req__ghost--on" : ""}`}
          aria-pressed={live} title="Live：仅第一页自动刷新" onClick={toggleLive}>Live</button>
      </div>

      <div className="af-req__countrow">
        <span className="af-req__count" title={
          state ? `共 ${fmtNum(state.total)} 条 · ${fmtNum(state.failed_total)} 失败${page >= 2 ? " · 固定窗口" : ""}` : ""
        }>
          {state && <>
            {`共 ${fmtNum(state.total)} 条 · ${fmtNum(state.failed_total)} 失败`}
            {page >= 2 && <span title="翻页固定窗口上界，改筛选或回 Live 恢复滚动"> · 固定窗口</span>}
          </>}
        </span>
        <span className="af-req__pager">
          <button type="button" className="af-req__ghost" disabled={page <= 1}
            onClick={() => { if (page > 1) { pageRef.current = page - 1; setPage(page - 1); fetchPage(); } }}>
            ‹ 上一页
          </button>
          <span>第 {page} / {totalPages} 页</span>
          <button type="button" className="af-req__ghost" disabled={page >= totalPages}
            onClick={() => { if (page < totalPages) { pageRef.current = page + 1; setPage(page + 1); fetchPage(); } }}>
            下一页 ›
          </button>
        </span>
      </div>

      {error ? (
        <div className="af-req__empty">
          读取失败 — 请求日志暂不可取{" "}
          <button type="button" className="af-req__ghost" onClick={() => fetchPage(true)}>重试</button>
        </div>
      ) : !state ? (
        <div className="af-req__skeleton"><div /><div /><div /></div>
      ) : logs.length === 0 ? (
        <div className="af-req__empty">暂无请求记录 — 经代理发起请求后在此出现</div>
      ) : (
        <div className="af-req__tblwrap">
          <table className="af-req__tbl">
            <thead><tr>
              {effectiveCols.map((c) => (
                <th key={c} data-col={c}>{COL_LABELS[c]}</th>
              ))}
            </tr></thead>
            <tbody>
              {logs.map((l, i) => {
                const rid = l.req_id || `row-${i}`;
                const isOpen = !!expanded[rid];
                return (
                  <Fragment key={rid}>
                    <tr data-req-id={rid} className={isOpen ? "af-req__row af-req__row--open" : "af-req__row"}
                      tabIndex={0} aria-expanded={isOpen}
                      onClick={() => toggleExpand(rid)} onKeyDown={rowKeydown(rid)}>
                      <RowCells l={l} cols={effectiveCols} />
                    </tr>
                    {isOpen && <DetailRow l={l} colsLen={effectiveCols.length} anomalies={anomalies} />}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
