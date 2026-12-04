/** 路由页面板（P2 槽位11 段2；legacy model-pools.js 2227 行整段接管）。
 *
 * 数据源 = 类型化客户端 api/model-pools.ts（IF PR #166 契约）：五端点合并
 * 快照自持 5s 轮询（store 周期快照不覆盖路由域）。
 *
 * legacy 契约逐一锚定（model-pools.js 行号为迁移基线）：
 * - 轮询门（:2183-2197）：document.hidden / 非本 TAB 跳过；在途去重（_loading）。
 * - 开关 CAS（:1327-1422）：只发 {pool, enabled|strategy, expected_revision}
 *   —— 绝不做客户端读改写（GET 视图有损）；409 → 常驻横幅 + 重新拉取 +
 *   重试闭包；403 等业务失败 → toast 原文 + 横幅；B2 乐观灯 + busy 骨架，
 *   响应到达即回滚（成败由重渲染回服务端真值）。
 * - 行内编辑会话（:1460-1921）：raw 深拷贝为读-改-写基底（未知字段保留，
 *   服务端整份权威）；CAS 基点在选中时捕获（后台刷新推进 revision 不得让
 *   陈旧 work 借新基点覆盖他人修改）；会话令牌在首个 await 前同步捕获 ——
 *   迟到预览不得启用新草稿（#1499 纪律）；三段门 validate → dry-run×2，
 *   validate 非 2xx 绝不冒充空校验（:1514-1526）。
 * - 应用 CAS（:1794-1856）：409 → 横幅「重新选择」+ diff 条保留供对照；
 *   成功 → 会话清空 + 目录缓存失效（配置已变）。
 * - 目录四态懒预热（:1430-1458）：并发共享在途 promise；失败 → false +
 *   5s 冷却（=轮询周期，至多重试一次）；手势 = mouseover/focusin 且排除
 *   [role=tab]（切 Tab 零网络请求）；普通渲染/轮询不产生目录请求。
 * - 键盘流 B4（:2144-2171）：E 展开/收起焦点池卡高级面板（无修饰键、焦点
 *   不在表单控件）；Esc 分级 —— 一级撤行内会话，二级收起高级面板。
 * - 视图切换 E1（:1284-1299）：卡片/链路树只翻可见性，不取数不重建。
 * - 冷却倒计时（:913-1055）：以 runtime 拉取时刻为锚按流逝秒数递减，
 *   1s 节拍（隐藏/切 tab 跳过，真实流逝时间非执行次数）。
 * - 有意 delta（既定配方，同 ModelsPanel）：UI.toast → 页内 note 条
 *   （role=status aria-live）；innerHTML/structSig/applyDynamic 零闪烁
 *   机制不移植 —— React diff 天然满足；legacy 错误横幅双状态「x/y」→
 *   首个失败状态。 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  dryRunModelPool,
  fetchPoolCatalog,
  fetchRoutingSnapshot,
  setModelPoolStrategy,
  toggleModelPool,
  updateModelPools,
  validateModelPools,
  type MutationVerdict,
  type PoolCatalog,
  type PoolStrategy,
} from "../../api/model-pools";
import { apiErrorMessage } from "../../api/client";
import { PoolCards, SnippetModal } from "./PoolCards";
import { PoolTree } from "./PoolTree";
import { deepCopy, mintCandidateId, candFromCatalogValue, candidateTarget, isDegraded, newPoolSkeleton } from "./poolLogic";
import { runPreviewGate, type PreviewDeps } from "./previewGate";
import type { InlineSession, ParamsInput } from "./routingTypes";
import "./routing.css";

type Snapshot = NonNullable<Awaited<ReturnType<typeof fetchRoutingSnapshot>>>;
type RuntimeView = NonNullable<Snapshot["runtime"]>;

type Note = { kind: "ok" | "error" | "info"; text: string };
type ActionError = {
  message: string;
  hint: string | null;
  action: { label: string; run: () => Promise<void> | void } | null;
};
type ViewMode = "cards" | "tree";
type OptLamp = { pool: string; enable: boolean } | null;

const PRIME_RETRY_MS = 5000;   // 目录失败冷却（终审 I3：= 轮询周期）
const BEAM_SNIPPET_HOST_DEFAULT = "127.0.0.1";

/** 接入片段文本（legacy snippetText :1984-2022 verbatim；model 字面量用
 * JSON.stringify 生成防注入）。 */
function snippetText(pool: string, proto: "openai" | "anthropic"): string {
  let host = BEAM_SNIPPET_HOST_DEFAULT;
  let scheme = "http:";
  try {
    if (typeof location !== "undefined" && location) {
      if (location.hostname) host = location.hostname;
      if (location.protocol) scheme = location.protocol;
    }
  } catch { /* 非浏览器环境 → 缺省本机 http */ }
  const base = `${scheme}//${host}:8999`;
  const modelLit = JSON.stringify(`fabric-${pool}`);
  if (proto === "anthropic") {
    return `from anthropic import Anthropic\n\nclient = Anthropic(\n    base_url=${JSON.stringify(base)},   # 裸端口，不要加 /v1\n    api_key="<你的 IFF API key>",\n)\nresp = client.messages.create(\n    model=${modelLit},\n    max_tokens=1024,\n    messages=[{"role": "user", "content": "你好"}],\n)\nprint(resp.content[0].text)`;
  }
  return `from openai import OpenAI\n\nclient = OpenAI(\n    base_url=${JSON.stringify(base + "/v1")},\n    api_key="<你的 IFF API key>",\n)\nresp = client.chat.completions.create(\n    model=${modelLit},\n    messages=[{"role": "user", "content": "你好"}],\n)\nprint(resp.choices[0].message.content)`;
}

/** 冷却倒计时（legacy cdSnapshot/applyCountdown :913-1055 派生层 React 化）：
 * 以 runtime 拉取时刻为锚按流逝秒数递减 remaining_s；首见锚定 total（环形
 * 百分比），更长剩余 = 新一轮冷却重锚（评审 I8a）；elapsed<=0 原样返回。 */
function applyCountdown(
  runtime: RuntimeView | null,
  rtAt: number,
  totals: Record<string, number>,
): { runtime: RuntimeView | null; ringPct: Record<string, number> } {
  if (!runtime) return { runtime, ringPct: {} };
  const elapsed = Math.floor((Date.now() - rtAt) / 1000);
  const ringPct: Record<string, number> = {};
  if (elapsed <= 0) {
    for (const k of Object.keys(totals)) ringPct[k] = 100;
    return { runtime, ringPct };
  }
  const pools: RuntimeView["pools"] = {};
  for (const [name, pool] of Object.entries(runtime.pools)) {
    pools[name] = {
      candidates: pool.candidates.map((rc) => {
        if (!rc.cooling || typeof rc.cooling.remaining_s !== "number") return rc;
        const key = `${name}|${rc.id}`;
        const base = rc.cooling.remaining_s;
        if (!(key in totals) || base > totals[key]!) totals[key] = base;
        const remaining = Math.max(0, base - elapsed);
        if (totals[key]! > 0) ringPct[key] = Math.round((remaining / (totals[key] || 1)) * 100);
        return { ...rc, cooling: { ...rc.cooling, remaining_s: remaining } };
      }),
    };
  }
  return { runtime: { ...runtime, pools }, ringPct };
}

export function RoutingPanel(props: { active: boolean; activeSeq: number; refreshSeq: number }) {
  const { active, activeSeq, refreshSeq } = props;
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [note, setNote] = useState<Note | null>(null);
  const [actionError, setActionError] = useState<ActionError | null>(null);
  const [catalog, setCatalog] = useState<PoolCatalog | null | false>(null);
  const [session, setSession] = useState<InlineSession | null>(null);
  const [viewMode, setViewMode] = useState<ViewMode>("cards");
  const [paramsOpen, setParamsOpen] = useState<Record<string, boolean>>({});
  const [timelineOpen, setTimelineOpen] = useState<Record<string, boolean>>({});
  const [degradeDismissed, setDegradeDismissed] = useState<Record<string, boolean>>({});
  const [busyPool, setBusyPool] = useState<string | null>(null);
  const [optLamp, setOptLamp] = useState<OptLamp>(null);
  const [highlightPool, setHighlightPool] = useState<string | null>(null);
  const [snippetPool, setSnippetPool] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  const activeRef = useRef(active);
  activeRef.current = active;
  const loadingRef = useRef(false);
  const revisionRef = useRef<number | null>(null);
  const rtAtRef = useRef(0);
  const cdTotalsRef = useRef<Record<string, number>>({});
  const snapshotRef = useRef<Snapshot | null>(null);
  const sessionRef = useRef<InlineSession | null>(null);
  const sessionSeqRef = useRef(0);
  const paramsOpenRef = useRef(paramsOpen);
  paramsOpenRef.current = paramsOpen;
  const catalogRef = useRef<PoolCatalog | null | false>(null);
  catalogRef.current = catalog;
  const catPromiseRef = useRef<Promise<PoolCatalog | null | false> | null>(null);
  const catFailTsRef = useRef<number | null>(null);
  const revisionOf = () => revisionRef.current;

  /* ── 快照拉取 + 5s 轮询门（legacy renderModelPools/pollTick）── */
  const refresh = useCallback(async () => {
    if (loadingRef.current) return;
    loadingRef.current = true;
    try {
      // 段3评审 F1：每段 await 后检查活跃态——首快照在途时离页，剩余端点
      // 中止（null 丢弃），不为隐藏页写快照/错误状态（重进视图会重取）。
      const s = await fetchRoutingSnapshot(() => !activeRef.current);
      if (s) {
        snapshotRef.current = s;
        setSnap(s);
        setFetchError(null);
        revisionRef.current = s.def.revision;
        rtAtRef.current = Date.now();
      }
    } catch (e) {
      if (!activeRef.current) return;   // 离页后的硬失败同样不写隐藏页
      // def/status 硬失败（legacy :1106-1111,1227-1229）：整页换「拉取失败」，
      // 不保留旧快照继续接受开关/编辑 —— 陈旧 revision 上的写操作只会制造冲突
      snapshotRef.current = null;
      setSnap(null);
      setFetchError(`拉取失败 · ${apiErrorMessage(e)}`);
    } finally {
      loadingRef.current = false;
    }
  }, []);

  // active 才取（段3 岛隐藏挂载零请求——legacy tabRenderers 仅在视图激活时
  // 派发，隐藏页不打五端点）；activeSeq 自增 = 进入视图重取；离页不重取
  useEffect(() => {
    if (!active) return;
    void refresh();
  }, [active, activeSeq, refresh]);

  // 头部刷新渲染器触发：强刷（不受 active 门限）
  useEffect(() => {
    if (refreshSeq > 0) void refresh();
  }, [refreshSeq, refresh]);

  // 5s 轮询：页面隐藏 / 非本 TAB 跳过（legacy pollTick :2183-2189）
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.hidden || !activeRef.current) return;
      void refresh();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  // 冷却倒计时 1s 节拍（legacy cdTick :1039-1049）：隐藏/非本 TAB 跳过
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.hidden || !activeRef.current) return;
      setTick((x) => x + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  const adjusted = useMemo(
    () => applyCountdown(snap ? snap.runtime : null, rtAtRef.current, cdTotalsRef.current),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- rtAt/totals 为 ref 锚点；tick = 1s 倒计时重算节拍
    [snap, tick],
  );

  // 段3评审 F6：dismiss 只压制当前这次异常态；异常态真实结束（恢复/回退
  // 关闭解除）即清除 dismiss——legacy :1143-1149 降级结束清 flag 同款，
  // 否则恢复后再复发横幅永久失明。池消失同样解除。
  useEffect(() => {
    setDegradeDismissed((prev) => {
      const names = Object.keys(prev);
      if (!names.length || !snap) return prev;
      let changed = false;
      const next = { ...prev };
      for (const name of names) {
        const pd = snap.def.pools?.[name];
        const st = snap.status.pools?.[name];
        const rt = adjusted.runtime?.pools?.[name];
        const fbDisabled = (["openai", "anthropic"] as const).some(
          (p) => st?.protocols?.[p]?.error === "fallback_disabled",
        );
        if (!pd || (!isDegraded(pd, st, rt) && !fbDisabled)) {
          delete next[name];
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [snap, adjusted]);

  /* ── 三段门 deps（api 客户端装配；ApiError → ok:false 透真实原因）── */
  const previewDeps = useMemo<PreviewDeps>(() => ({
    validate: async (config) => {
      try {
        const { data } = await validateModelPools(config);
        return { ok: true, valid: data.valid, issues: data.issues };
      } catch (e) {
        return { ok: false, status: (e as { status?: number }).status ?? 0, error: apiErrorMessage(e) };
      }
    },
    dryRun: async (pool, protocol, config) => {
      try {
        const { data } = await dryRunModelPool(pool, protocol, config);
        return { ok: true, proto: protocol, chosen: data.chosen, error: data.error };
      } catch (e) {
        return { ok: false, proto: protocol, error: apiErrorMessage(e) };
      }
    },
  }), []);

  /* ── 目录懒预热（legacy ensureCatalog/primeInline :1430-1458）── */
  const ensureCatalog = useCallback(async (): Promise<PoolCatalog | null | false> => {
    if (catalogRef.current) return catalogRef.current;
    if (!catPromiseRef.current) {
      catPromiseRef.current = fetchPoolCatalog()
        .then((c): PoolCatalog | false => {
          const resolved: PoolCatalog | false = c || false;
          catalogRef.current = resolved;
          setCatalog(resolved);
          catPromiseRef.current = null;
          return resolved;
        })
        .catch((): PoolCatalog | false => {
          catalogRef.current = false;
          setCatalog(false);
          catPromiseRef.current = null;
          return false;
        });
    }
    return catPromiseRef.current;
  }, []);

  const primeInline = useCallback(async () => {
    if (catalogRef.current) return;
    if (catPromiseRef.current) return;   // 在途不叠加
    if (catFailTsRef.current !== null && Date.now() - catFailTsRef.current < PRIME_RETRY_MS) return;
    const ok = await ensureCatalog();
    if (!ok) catFailTsRef.current = Date.now();
    // React diff 下 setCatalog 即重渲染；无需额外快照刷新（legacy 的
    // renderModelPools() 调用在此无对应物）
  }, [ensureCatalog]);

  // 手势入口：box mouseover/focusin（React onFocus 自 17 起即 focusin 委托语义）；
  // 排除 [role=tab]（切 Tab 零网络请求）
  const primeGesture = useCallback((ev: { target: unknown }) => {
    const t = ev.target as Element | null;
    if (t && typeof t.closest === "function" && t.closest('[role="tab"]')) return;
    void primeInline();
  }, [primeInline]);

  /* ── 会话机（legacy beginInline :1580-1596）── */
  const beginInline = useCallback(async (
    pool: string,
    act: { kind: InlineSession["kind"]; anchor: string | null; summary: string },
    base: Record<string, unknown>,
    work: Record<string, unknown>,
  ) => {
    const def = snapshotRef.current?.def;
    if (!def) {
      setNote({ kind: "error", text: "配置尚未加载完成，请稍后重试" });
      return;
    }
    const token = ++sessionSeqRef.current;   // 令牌在首个 await 前同步捕获
    const s: InlineSession = {
      pool, anchor: act.anchor || null, kind: act.kind, summary: act.summary || "",
      base, work, baseRevision: def.revision, validated: false, preview: null, rev: 0,
    };
    sessionRef.current = s;
    setSession(s);
    const out = await runPreviewGate(work as Record<string, unknown>, pool, previewDeps);
    if (sessionSeqRef.current !== token || sessionRef.current !== s) return;   // 迟到预览不启用新草稿
    const done: InlineSession = {
      ...s,
      preview: out,
      validated: out.validated,
      rev: s.rev + 1,
    };
    sessionRef.current = done;
    setSession(done);
  }, [previewDeps]);

  const doSessionCancel = useCallback(() => {
    if (!sessionRef.current) return;
    sessionSeqRef.current += 1;   // 在途预览作废
    sessionRef.current = null;
    setSession(null);
  }, []);

  /* ── 应用（legacy doMpInlineApply :1794-1856）── */
  const doSessionApply = useCallback(async () => {
    const s = sessionRef.current;
    if (!s) return;
    if (!s.validated) {
      setNote({ kind: "error", text: "请先通过预览，再应用" });
      return;
    }
    const token = ++sessionSeqRef.current;
    sessionRef.current = s;
    setBusyPool(s.pool);
    let verdict: MutationVerdict;
    try {
      try {
        verdict = await updateModelPools(deepCopy(s.work), s.baseRevision);
      } finally {
        setBusyPool(null);
      }
    } catch (e) {
      verdict = { kind: "network", message: (e as Error)?.message ?? String(e) };
    }
    if (sessionSeqRef.current !== token) {
      // 陈旧完成：请求已发出并生效，但会话已换 — 只提示 + 刷新
      if (verdict.kind === "ok") {
        setNote({ kind: "ok", text: `已更新 fabric-${s.pool}` });
        void refresh();
      }
      return;
    }
    if (verdict.kind === "ok") {
      sessionSeqRef.current += 1;
      sessionRef.current = null;
      setSession(null);
      catalogRef.current = null;   // 配置已变 → 目录缓存失效，下次手势重取
      setCatalog(null);
      setActionError(null);
      setNote({ kind: "ok", text: `已更新 fabric-${s.pool}` });
      void refresh();
      return;
    }
    if (verdict.kind === "conflict") {
      // 基点过期：本 work 不可再应用 — 横幅引导基于最新配置重新选择；diff 条保留供对照
      setActionError({
        message: "配置已被其他修改更新（冲突）",
        hint: "已刷新，请重新选择替换目标",
        action: { label: "重新选择", run: () => { doSessionCancel(); } },
      });
      setNote({ kind: "error", text: "配置已被其他修改更新（冲突），请重新选择" });
      void refresh();
      return;
    }
    if (verdict.kind === "invalid") {
      const msg = verdict.issues.length ? verdict.issues.join("；") : verdict.error;
      setNote({ kind: "error", text: msg });
      setActionError({ message: msg, hint: null, action: { label: "重试", run: () => doSessionApply() } });
      return;
    }
    const msg = verdict.kind === "failed" ? verdict.error : `更新请求异常：${verdict.message}`;
    setNote({ kind: "error", text: msg });
    setActionError({ message: msg, hint: null, action: { label: "重试", run: () => doSessionApply() } });
  }, [doSessionCancel, refresh]);

  /* ── raw 基底（legacy inlineWorkBase/inlinePoolBase :1634-1746）── */
  const rawBase = useCallback((): Record<string, unknown> | null => {
    const def = snapshotRef.current?.def;
    if (!def) {
      setNote({ kind: "error", text: "配置尚未加载完成，请稍后重试" });
      return null;
    }
    const base = def.raw ? deepCopy(def.raw as Record<string, unknown>)
      : ({ schema_version: 1, pools: {} } as Record<string, unknown>);
    if (!base.pools || typeof base.pools !== "object") base.pools = {};
    return base;
  }, []);

  const getCands = (base: Record<string, unknown>, pool: string): Array<Record<string, unknown>> | null => {
    const p = (base.pools as Record<string, { candidates?: unknown }>)[pool];
    return Array.isArray(p?.candidates) ? (p.candidates as Array<Record<string, unknown>>) : null;
  };

  /* ── 单动作内联动作（legacy :1460-1792）── */
  const doInlineSelect = useCallback(async (pool: string, candId: string, spec: string) => {
    const base = rawBase();
    if (!base) return;
    const cat = await ensureCatalog();
    if (!cat) {
      setNote({ kind: "error", text: "目录不可用 — 无法替换候选，稍后重试" });
      return;
    }
    const cands = getCands(base, pool);
    const i = cands ? cands.findIndex((c) => c.id === candId) : -1;
    if (!cands || i < 0) {
      setNote({ kind: "error", text: `候选不存在：${candId}` });
      return;
    }
    const nc = candFromCatalogValue(spec, candId, cat) as Record<string, unknown>;
    nc.priority = (cands[i] as { priority?: number }).priority;   // D4 一键换模：继承原优先级
    const work = deepCopy(base);
    (work.pools as Record<string, { candidates: Array<Record<string, unknown>> }>)[pool].candidates[i] = deepCopy(nc);
    const summary = `${candidateTarget(cands[i] as never)} → ${candidateTarget(nc as never)}`;
    await beginInline(pool, { kind: "replace", anchor: candId, summary }, base, work);
  }, [beginInline, ensureCatalog, rawBase]);

  const doInlineMove = useCallback(async (pool: string, candId: string, dir: "up" | "down") => {
    const base = rawBase();
    if (!base) return;
    const cands = getCands(base, pool);
    const i = cands ? cands.findIndex((c) => c.id === candId) : -1;
    if (!cands || i < 0) {
      setNote({ kind: "error", text: `候选不存在：${candId}` });
      return;
    }
    const j = dir === "up" ? i - 1 : i + 1;
    if (j < 0 || j >= cands.length) return;   // 越界静默（按钮 affordance 双保险）
    const work = deepCopy(base);
    const cs = (work.pools as Record<string, { candidates: Array<Record<string, unknown>> }>)[pool].candidates;
    const a = cs[i]!, b = cs[j]!;
    cs[i] = b; cs[j] = a;
    const p = a.priority; a.priority = b.priority; b.priority = p;
    const verb = dir === "up" ? "上移" : "下移";
    await beginInline(pool, { kind: "move", anchor: candId,
      summary: `${verb} ${candidateTarget(a as never)} → P${(a as { priority?: number }).priority ?? "?"}` }, base, work);
  }, [beginInline, rawBase]);

  const doInlineDelete = useCallback(async (pool: string, candId: string) => {
    const base = rawBase();
    if (!base) return;
    const cands = getCands(base, pool);
    const i = cands ? cands.findIndex((c) => c.id === candId) : -1;
    if (!cands || i < 0) {
      setNote({ kind: "error", text: `候选不存在：${candId}` });
      return;
    }
    const work = deepCopy(base);
    const cs = (work.pools as Record<string, { candidates: Array<Record<string, unknown>> }>)[pool].candidates;
    const removed = cs.splice(i, 1)[0]!;
    await beginInline(pool, { kind: "delete", anchor: candId,
      summary: `删除候选 ${candidateTarget(removed as never)}` }, base, work);
  }, [beginInline, rawBase]);

  const doInlineAdd = useCallback(async (pool: string, spec: string) => {
    if (!spec) return;
    const base = rawBase();
    if (!base) return;
    const cat = await ensureCatalog();
    if (!cat) {
      setNote({ kind: "error", text: "目录不可用 — 无法新增候选" });
      return;
    }
    if (!getCands(base, pool)) {
      setNote({ kind: "error", text: `候选不存在：${pool}` });
      return;
    }
    const work = deepCopy(base);
    const cs = (work.pools as Record<string, { candidates: Array<Record<string, unknown>> }>)[pool].candidates;
    const maxP = cs.reduce((m, c) => Math.max(m, (c.priority as number) || 0), 0);
    const id = mintCandidateId();
    const c = candFromCatalogValue(spec, id, cat) as Record<string, unknown>;
    c.priority = maxP + 1;   // 链尾 = 最低优先级
    cs.push(c);
    await beginInline(pool, { kind: "add", anchor: null,
      summary: `新增候选 ${candidateTarget(c as never)} (P${c.priority})` }, base, work);
  }, [beginInline, ensureCatalog, rawBase]);

  const doConfigSelect = useCallback(async (pool: string, spec: string) => {
    if (!spec) return;
    const base = rawBase();
    if (!base) return;
    const cat = await ensureCatalog();
    if (!cat) {
      setNote({ kind: "error", text: "目录不可用 — 无法创建池，稍后重试" });
      return;
    }
    const pools = base.pools as Record<string, unknown>;
    if (pools[pool]) return;   // 已配置池不走未配置卡（竞态防御）
    const work = deepCopy(base);
    const c = candFromCatalogValue(spec, `${pool}-1`, cat) as Record<string, unknown>;
    c.priority = 1;
    const sk = newPoolSkeleton() as unknown as Record<string, unknown>;
    sk.candidates = [deepCopy(c)];
    work.pools = { ...(work.pools as Record<string, unknown>), [pool]: sk };
    await beginInline(pool, { kind: "create", anchor: `${pool}-1`, summary: "" }, base, work);
  }, [beginInline, ensureCatalog, rawBase]);

  const doInlineParams = useCallback(async (pool: string, inputs: ParamsInput) => {
    const base = rawBase();
    if (!base) return;
    const pools = base.pools as Record<string, Record<string, unknown>>;
    const wp = pools[pool];
    if (!wp) {
      setNote({ kind: "error", text: `池不存在：${pool}` });
      return;
    }
    const toNum = (v: string): number | undefined => {
      const n = parseInt(v, 10);
      return Number.isNaN(n) ? undefined : n;
    };
    const changes: string[] = [];
    const ma = toNum(inputs.max_attempts);
    if (ma !== undefined && wp.max_attempts !== ma) {
      changes.push(`max_attempts ${wp.max_attempts ?? "—"} → ${ma}`);
      wp.max_attempts = ma;
    }
    const dm = toNum(inputs.deadline_ms);
    if (dm !== undefined && wp.deadline_ms !== dm) {
      changes.push(`deadline_ms ${wp.deadline_ms ?? "—"} → ${dm}`);
      wp.deadline_ms = dm;
    }
    if (typeof inputs.accept_declared === "boolean" && !!wp.accept_declared !== inputs.accept_declared) {
      changes.push(`accept_declared ${wp.accept_declared ? "true" : "false"} → ${inputs.accept_declared ? "true" : "false"}`);
      wp.accept_declared = inputs.accept_declared;
    }
    await beginInline(pool, { kind: "param", anchor: null,
      summary: changes.length ? `池参数：${changes.join("；")}` : "池参数：无变更" }, base, base);
  }, [beginInline, rawBase]);

  /* ── 开关 CAS（legacy doMpToggle/doMpStrategyToggle :1327-1422）── */
  const doToggle = useCallback(async (pool: string, enable: boolean) => {
    const rev = revisionOf();
    if (rev == null) {
      setNote({ kind: "error", text: "配置尚未加载完成，请稍后重试" });
      return;
    }
    setBusyPool(pool);
    setOptLamp({ pool, enable });
    let verdict: MutationVerdict;
    try {
      try {
        verdict = await toggleModelPool(pool, enable, rev);
      } finally {
        setBusyPool(null);   // B2：响应到达即清骨架 + 回滚乐观灯
        setOptLamp(null);
      }
    } catch (e) {
      verdict = { kind: "network", message: (e as Error)?.message ?? String(e) };
    }
    if (verdict.kind === "ok") {
      if (verdict.revision != null) revisionRef.current = verdict.revision;
      setActionError(null);
      setNote({ kind: "ok", text: `已${enable ? "启用" : "停用"} fabric-${pool}` });
      void refresh();
      return;
    }
    if (verdict.kind === "conflict") {
      setActionError({
        message: "配置已被其他修改更新（冲突）",
        hint: "已刷新，基于最新配置重试",
        action: { label: "重试", run: () => doToggle(pool, enable) },
      });
      setNote({ kind: "error", text: "配置已被其他修改更新（冲突），已刷新，请重试" });
      void refresh();
      return;
    }
    const msg = verdict.kind === "failed" ? verdict.error
      : verdict.kind === "invalid" ? (verdict.issues.join("；") || verdict.error)
      : `开关请求异常：${verdict.message}`;
    setNote({ kind: "error", text: msg });
    setActionError({ message: msg, hint: null, action: { label: "重试", run: () => doToggle(pool, enable) } });
    void refresh();
  }, [refresh]);

  const doStrategy = useCallback(async (pool: string, fallbackOn: boolean) => {
    const rev = revisionOf();
    if (rev == null) {
      setNote({ kind: "error", text: "配置尚未加载完成，请稍后重试" });
      return;
    }
    const strategy: PoolStrategy = fallbackOn ? "priority_failover" : "first_only";
    let verdict: MutationVerdict;
    try {
      verdict = await setModelPoolStrategy(pool, strategy, rev);
    } catch (e) {
      verdict = { kind: "network", message: (e as Error)?.message ?? String(e) };
    }
    if (verdict.kind === "ok") {
      if (verdict.revision != null) revisionRef.current = verdict.revision;
      setActionError(null);
      setNote({ kind: "ok", text: `fabric-${pool} 回退路由已${fallbackOn ? "开启" : "关闭"}` });
      void refresh();
      return;
    }
    if (verdict.kind === "conflict") {
      setActionError({
        message: "配置已被其他修改更新（冲突）",
        hint: "已刷新，基于最新配置重试",
        action: { label: "重试", run: () => doStrategy(pool, fallbackOn) },
      });
      setNote({ kind: "error", text: "配置已被其他修改更新（冲突），已刷新，请重试" });
      void refresh();
      return;
    }
    const msg = verdict.kind === "failed" ? verdict.error
      : verdict.kind === "invalid" ? (verdict.issues.join("；") || verdict.error)
      : `回退开关请求异常：${verdict.message}`;
    setNote({ kind: "error", text: msg });
    setActionError({ message: msg, hint: null, action: { label: "重试", run: () => doStrategy(pool, fallbackOn) } });
    void refresh();
  }, [refresh]);

  /* ── 面板开合/诊断/横幅（legacy :1280-1325 :1057-1091）── */
  const doParamsToggle = useCallback((pool: string) => {
    if (!pool) return;
    setParamsOpen((prev) => {
      const next = { ...prev };
      if (next[pool]) delete next[pool]; else next[pool] = true;
      return next;
    });
  }, []);

  const doTimelineToggle = useCallback((pool: string) => {
    setTimelineOpen((prev) => {
      const next = { ...prev };
      if (next[pool]) delete next[pool]; else next[pool] = true;
      return next;
    });
  }, []);

  const doDegradeView = useCallback((pool: string) => setHighlightPool(pool), []);
  const doDegradeDismiss = useCallback((pool: string) => {
    setDegradeDismissed((prev) => ({ ...prev, [pool]: true }));
  }, []);

  const doBannerAction = useCallback(async () => {
    if (!actionError || !actionError.action) return;
    const run = actionError.action.run;
    setActionError(null);   // 先清（重试成功保持清；失败会重新置）
    await run();
  }, [actionError]);

  const doBannerDismiss = useCallback(() => setActionError(null), []);

  /* ── 接入片段（legacy doMpSnippet/doMpSnippetCopy :2024-2062）── */
  const doSnippet = useCallback((pool: string) => setSnippetPool(pool), []);
  const doSnippetCopy = useCallback(async (pool: string, proto: "openai" | "anthropic") => {
    const text = snippetText(pool, proto);
    try {
      if (typeof navigator !== "undefined" && navigator?.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        setNote({ kind: "ok", text: "片段已复制到剪贴板" });
      } else {
        setNote({ kind: "error", text: "当前环境不支持剪贴板 — 请手动选择文本复制" });
      }
    } catch (e) {
      setNote({ kind: "error", text: `复制失败：${(e as Error)?.message ?? e}` });
    }
  }, []);

  /* ── 视图切换 E1（legacy doMpSetView :1284-1299）：只翻可见性 ── */
  const doSetView = useCallback((mode: ViewMode) => {
    if (mode !== "cards" && mode !== "tree") return;
    setViewMode(mode);
  }, []);

  /* ── 键盘流 B4（legacy onKeyDown :2144-2171）── */
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (!ev || !ev.key) return;
      if (!activeRef.current) return;
      const t = ev.target as HTMLElement | null;
      const tag = t?.tagName?.toUpperCase?.() ?? "";
      if (["INPUT", "SELECT", "TEXTAREA"].includes(tag)) return;
      if (ev.key === "Escape") {
        if (sessionRef.current) { doSessionCancel(); return; }   // 一级：行内 diff 条
        if (Object.keys(paramsOpenRef.current).length) setParamsOpen({});   // 二级：收起高级面板
        return;
      }
      if ((ev.key === "e" || ev.key === "E") && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
        if (!snapshotRef.current) return;
        const card = t && typeof t.closest === "function" ? t.closest("[data-mp-card]") : null;
        const pool = card?.getAttribute("data-mp-card") ?? null;
        if (pool) doParamsToggle(pool);   // E = 展开/收起高级面板
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [doParamsToggle, doSessionCancel]);

  const def = snap?.def ?? null;
  const adjustedRuntime = adjusted.runtime;
  const ringPct = adjusted.ringPct;

  return (
    <div
      className="af-routing"
      data-mp-pools="1"
      onMouseOver={primeGesture}
      onFocus={primeGesture}
    >
      {note && <div className={`af-models-note af-models-note--${note.kind}`} role="status">{note.text}</div>}
      {fetchError && !def && <p className="mp-empty" role="alert">{fetchError}</p>}
      {def && (
        <>
          {def.load_error && (
            <div className="mp-error-banner">
              <p><b>model_pools.yaml 加载失败</b>（registry 保留最后有效快照）：</p>
              <p className="mono">{def.load_error}</p>
              <p>修复文件后点击「重载配置」，或直接编辑 YAML。</p>
            </div>
          )}
          {actionError && (
            <div className="mp-error-banner mp-action-banner" data-mp-action-banner="1">
              <p>
                <span className="mp-action-msg">{actionError.message}</span>
                {actionError.hint && <span className="mp-action-hint"> {actionError.hint}</span>}
              </p>
              {actionError.action && (
                <button type="button" data-mp-banner-action="1" onClick={() => void doBannerAction()}>
                  {actionError.action.label || "重试"}
                </button>
              )}
              <button type="button" data-mp-banner-dismiss="1" onClick={doBannerDismiss}>关闭</button>
            </div>
          )}
          <div className="mp-view-seg" role="group" aria-label="视图切换">
            <button type="button" className={`mp-view-btn${viewMode === "cards" ? " on" : ""}`}
              data-mp-view="cards" aria-pressed={viewMode === "cards"}
              onClick={() => doSetView("cards")}>卡片</button>
            <button type="button" className={`mp-view-btn${viewMode === "tree" ? " on" : ""}`}
              data-mp-view="tree" aria-pressed={viewMode === "tree"}
              onClick={() => doSetView("tree")}>链路树</button>
          </div>
          <div className={viewMode === "tree" ? "" : "mp-view-hidden"} data-mp-tree-view="1">
            <PoolTree
              def={def}
              runtime={adjustedRuntime?.pools ?? null}
              events={snap?.events?.pools ?? null}
              timelineOpen={timelineOpen}
              onToggleTimeline={doTimelineToggle}
            />
          </div>
          <div className={viewMode === "cards" ? "" : "mp-view-hidden"} data-mp-cards-view="1">
            <PoolCards
              def={def}
              status={snap?.status.pools ?? {}}
              runtime={adjustedRuntime?.pools ?? null}
              latency={snap?.latency?.pools ?? null}
              events={snap?.events?.pools ?? null}
              catalog={catalog}
              session={session}
              busyPool={busyPool}
              optLamp={optLamp}
              highlightPool={highlightPool}
              ringPct={ringPct}
              paramsOpen={paramsOpen}
              timelineOpen={timelineOpen}
              degradeDismissed={degradeDismissed}
              onToggle={(pool, enable) => void doToggle(pool, enable)}
              onStrategy={(pool, on) => void doStrategy(pool, on)}
              onParamsToggle={doParamsToggle}
              onParamsPreview={(pool, inputs) => void doInlineParams(pool, inputs)}
              onSnippet={doSnippet}
              onTimelineToggle={doTimelineToggle}
              onDegradeView={doDegradeView}
              onDegradeDismiss={doDegradeDismiss}
              onReplaceSelect={(pool, candId, spec) => void doInlineSelect(pool, candId, spec)}
              onMove={(pool, candId, dir) => void doInlineMove(pool, candId, dir)}
              onDelete={(pool, candId) => void doInlineDelete(pool, candId)}
              onAdd={(pool, spec) => void doInlineAdd(pool, spec)}
              onUnconfiguredSelect={(pool, spec) => void doConfigSelect(pool, spec)}
              onSessionApply={() => void doSessionApply()}
              onSessionCancel={doSessionCancel}
            />
          </div>
        </>
      )}
      {snippetPool && (
        <SnippetModal
          pool={snippetPool}
          openaiText={snippetText(snippetPool, "openai")}
          anthropicText={snippetText(snippetPool, "anthropic")}
          onClose={() => setSnippetPool(null)}
          onCopy={(p, proto) => void doSnippetCopy(p, proto)}
        />
      )}
    </div>
  );
}
