/** 路由页纯逻辑（P2 槽位11 段2；逐函数对照 legacy model-pools.js 移植，
 * 行号注释为迁移基线）。React 化 delta：legacy 的 structSig/applyDynamic
 * 零闪烁机制不移植 —— innerHTML 重建路径在 React diff 下天然不存在，
 * 「轮询零闪烁」契约由 React reconcile 满足（同 ModelsPanel 既定配方）。 */
import type { components } from "../../api/schema";
import type { PoolCatalog, PoolProtocol } from "../../api/model-pools";

export type ModelPoolDef = components["schemas"]["ModelPoolView"];
export type ModelPoolCandidateView = components["schemas"]["ModelPoolCandidateView"];
export type PoolRuntimeCandidate = components["schemas"]["PoolRuntimeCandidate"];
export type RuntimePool = { candidates: PoolRuntimeCandidate[] };
export type StatusPool = components["schemas"]["ModelPoolsStatusView"]["pools"][string];
export type SelectionView = components["schemas"]["PoolSelectionView"];
export type PoolEvent = components["schemas"]["PoolEvent"];
export type PoolLatencySample = components["schemas"]["PoolLatencySample"];

/** 四角色固定序与描述表（legacy _ROLE_ORDER/_ROLE_DEFS :82-88）。 */
export const ROLE_ORDER = ["flash", "max", "lite", "classifier"] as const;
export const ROLE_DEFS: ReadonlyArray<{ name: string; desc: string }> = [
  { name: "flash", desc: "快速响应 — 日常对话与轻任务" },
  { name: "max", desc: "旗舰质量 — 复杂推理与长文" },
  { name: "lite", desc: "轻量任务 — 分类/抽取/批量任务" },
  { name: "classifier", desc: "分类判别 — 路由/打标/判别" },
];
/** 树链路流动窗（legacy FLOW_WINDOW_S :91）。 */
export const FLOW_WINDOW_S = 60;
/** 活体光带新鲜窗（legacy BEAM_FRESH_S :75）。 */
export const BEAM_FRESH_S = 30;
/** 时间轴窗口 30min（legacy timelineDots :557）。 */
export const TIMELINE_WINDOW_S = 1800;

export function roleDesc(name: string): string | null {
  for (const r of ROLE_DEFS) if (r.name === name) return r.desc;
  return null;
}

/** 池序（legacy cardsHtml/treeHtml 同款）：四角色固定序 + 额外池按出现序追加。 */
export function poolOrder(pools: Record<string, unknown>): string[] {
  const order: string[] = [...ROLE_ORDER];
  for (const n of Object.keys(pools)) {
    if (!order.includes(n)) order.push(n);
  }
  return order;
}

/** 链路五态纯函数（legacy linkState :100-117）：unconfigured/fail/flowing/
 * cooldown/idle；flowing 优先于 cooling（降级服务中数据仍在流动）。 */
export function linkState(
  defPool: ModelPoolDef | undefined,
  rtPool: RuntimePool | undefined,
): { cls: string; label: string } {
  if (!defPool) return { cls: "unconfigured", label: "未配置" };
  if ((defPool.issues || []).length) return { cls: "fail", label: "故障" };
  let flowing = false, recentFail = false, cooling = false;
  for (const rc of (rtPool || { candidates: [] }).candidates) {
    const la = rc.last_attempt;
    if (la && typeof la.age_s === "number" && la.age_s < FLOW_WINDOW_S) {
      if (la.ok) flowing = true; else recentFail = true;
    }
    if (rc.cooling) cooling = true;
  }
  if (flowing) return { cls: "flowing", label: "调用中" };
  if (cooling) return { cls: "cooldown", label: "冷却中" };
  if (recentFail) return { cls: "fail", label: "故障" };
  return { cls: "idle", label: "空闲" };
}

/** 状态灯五态（legacy candDotClass :425-435）：probe > cool > flow > ok > off。 */
export function candDotClass(rt: PoolRuntimeCandidate | undefined): string {
  if (!rt) return "mp-dot-off";
  if (rt.cooling) return rt.cooling.probing ? "mp-dot-probe" : "mp-dot-cool";
  const la = rt.last_attempt;
  if (la && la.ok && typeof la.age_s === "number" && la.age_s < BEAM_FRESH_S) return "mp-dot-flow";
  return rt.active ? "mp-dot-ok" : "mp-dot-off";
}

/** 每协议健康灯（legacy lampForProtocol :388-394）。 */
export function lampForProtocol(defPool: ModelPoolDef, pv: SelectionView | undefined): string {
  const cands = (defPool.candidates || [])
    .slice()
    .sort((a, b) => (a.priority || 0) - (b.priority || 0));
  const first = cands.length ? cands[0]!.id : null;
  if (!pv || !pv.chosen) return "mp-lamp-err";
  return first && pv.chosen === first ? "mp-lamp-ok" : "mp-lamp-warn";
}

/** 秒 → m:ss（legacy fmtRemaining :397-401）。 */
export function fmtRemaining(s: number | null | undefined): string {
  if (s == null || Number.isNaN(s)) return "";
  const sec = Math.max(0, Math.round(s));
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
}

/** 候选行运行态文本（legacy runtimeBadgeText :404-420）。 */
export function runtimeBadgeText(rt: PoolRuntimeCandidate | null | undefined): string {
  if (!rt) return "—";
  const parts: string[] = [];
  if (rt.cooling) {
    const label = rt.cooling.reason === "quarantine_404" ? "隔离"
      : rt.cooling.probing ? "探测中" : "冷却";
    parts.push(`${label} ${fmtRemaining(rt.cooling.remaining_s)}${rt.cooling.reason ? ` (${rt.cooling.reason})` : ""}`);
  }
  parts.push(rt.active
    ? (rt.kind === "local" ? "服务中" : "已发现")
    : (rt.kind === "local" ? "未启动" : "未发现"));
  if (rt.last_attempt && !rt.last_attempt.ok) parts.push(`HTTP ${rt.last_attempt.status}`);
  return parts.join(" · ");
}

/** 光带三态（legacy beamClass :689-703）：dark > flow > idle。 */
export function beamClass(
  stP: { protocols?: Record<string, SelectionView> } | undefined,
  rtP: RuntimePool | undefined,
): string {
  const protocols = (stP || {}).protocols || {};
  const anyChosen = ["openai", "anthropic"].some((p) => protocols[p] && protocols[p].chosen);
  if (!anyChosen) return "mp-beam-dark";
  let fresh = false;
  for (const rc of (rtP || { candidates: [] }).candidates) {
    const la = rc.last_attempt;
    if (la && la.ok && typeof la.age_s === "number" && la.age_s < BEAM_FRESH_S) fresh = true;
  }
  return fresh ? "mp-beam-flow" : "mp-beam-idle";
}

/** 降级判定（legacy isDegraded :707-724）：首候选冷却 && 任一协议有 chosen；
 * first_only 恒 false（#45 评审 R3 —— fallback_disabled 横幅承载该面）。 */
export function isDegraded(
  poolDef: ModelPoolDef,
  stP: { protocols?: Record<string, SelectionView> } | undefined,
  rtP: RuntimePool | undefined,
): boolean {
  if (poolDef && poolDef.strategy === "first_only") return false;
  const cands = (poolDef && poolDef.candidates) || [];
  if (!cands.length) return false;
  const rtById: Record<string, PoolRuntimeCandidate> = {};
  for (const rc of (rtP || { candidates: [] }).candidates) rtById[rc.id] = rc;
  const rtC = rtById[cands[0]!.id];
  if (!rtC || !rtC.cooling) return false;
  const protocols = (stP || {}).protocols || {};
  return ["openai", "anthropic"].some((p) => protocols[p] && protocols[p].chosen);
}

/** 池页 Tab 默认决胜（legacy poolDefaultSel :302-311）。 */
export function poolDefaultSel(
  pools: Record<string, ModelPoolDef | undefined>,
  order: string[],
): string | null {
  for (const n of order) {
    const d = pools[n];
    if (d && d.enabled !== false && (d.candidates || []).length > 0) return n;
  }
  for (const n of order) if (pools[n]) return n;
  return order.length ? order[0]! : null;
}

/** 未配置卡预填启发式（legacy cardDefault :203-235；active 优先 —— L2a 后
 * 全量按上下文会选中独占 VL；额外池无启发式返回 null）。 */
export function cardDefault(roleName: string, catalog: PoolCatalog | null | false): string | null {
  const cat = catalog || null;
  if (!cat) return null;
  const llms = cat.local || [];
  const act = llms.filter((m) => !!m.active);
  const cloudValues = cat.cloudValues || [];
  function pick(list: typeof llms, wantMax: boolean): string | null {
    if (!list.length) return cloudValues.length ? cloudValues[0]! : null;
    const sorted = list.slice();
    const allSized = sorted.every((m) => typeof m.context_window === "number");
    if (allSized) {
      sorted.sort((a, b) =>
        wantMax ? (b.context_window ?? 0) - (a.context_window ?? 0)
                : (a.context_window ?? 0) - (b.context_window ?? 0));
    } else if (!wantMax) {
      sorted.reverse();   // 无尺寸信息：表尾视作小模型（models.d 惯例）
    }
    return `local:${sorted[0]!.name}`;
  }
  if (roleName === "flash") return pick(act.length ? act : llms, false);
  if (roleName === "max") return pick(act.length ? act : llms, true);
  if (roleName === "lite") return pick(act.length ? act : llms, false);
  if (roleName === "classifier") return act.length ? `local:${act[0]!.name}` : pick(llms, false);
  return null;
}

/** 编辑器工作副本候选（raw 形态 —— GET 视图有损：target 不回传、协议为
 * declared_protocols；编辑基底/新建候选走此形态）。 */
export type RawCandidate = {
  id?: string;
  kind?: "local" | "cloud";
  target?: string;
  model_name?: string;
  provider?: string;
  model_id?: string;
  priority?: number;
  declared_protocols?: string[];
};

/** 候选显示目标（legacy candTarget :460-465）：视图 target 优先；raw 按 kind 展开。 */
export function candidateTarget(
  c: ModelPoolCandidateView | RawCandidate | null | undefined,
): string {
  if (!c) return "";
  if (c.target) return c.target;
  const r = c as RawCandidate;
  return r.kind === "local" ? (r.model_name || "")
    : `${r.provider || ""}/${r.model_id || ""}`;
}

/** 协议徽章来源（legacy candProtocols :438-443）：声明优先，回退 evidence 键。 */
export function candProtocols(
  c: ModelPoolCandidateView | RawCandidate,
): string[] {
  const decl = (c as { declared_protocols?: string[] }).declared_protocols;
  if (Array.isArray(decl) && decl.length) return decl;
  return Object.keys((c as { evidence?: Record<string, string> }).evidence || {});
}

/** 候选 id 生成（legacy mpMintCandidateId :1918-1921）：时间戳 + 随机后缀
 * （跨池全局唯一命名空间；服务端全局唯一校验兜底）。 */
export function mintCandidateId(): string {
  return `cand-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

/** 目录项 → 候选对象（legacy candFromCatalogValue :1926-1942）：协议来自目录，
 * 目录缺失保守只声明 openai（declared 态，证据系统可探实）。 */
export function candFromCatalogValue(
  spec: string,
  id: string,
  catalog: PoolCatalog | null | false,
): { id: string; kind: "local" | "cloud"; model_name?: string; provider?: string; model_id?: string; declared_protocols: PoolProtocol[] } {
  const entry = (catalog && typeof catalog === "object" ? catalog.index[spec] : null) || null;
  const protocols = (entry && "protocols" in entry && entry.protocols) || ["openai"];
  const i = spec.indexOf(":");
  const kind = spec.slice(0, i) as "local" | "cloud";
  const target = spec.slice(i + 1);
  if (kind === "cloud") {
    const j = target.indexOf("/");
    return { id, kind: "cloud", provider: target.slice(0, j), model_id: target.slice(j + 1), declared_protocols: protocols as PoolProtocol[] };
  }
  return { id, kind: "local", model_name: target, declared_protocols: protocols as PoolProtocol[] };
}

/** 默认池骨架（legacy newPoolSkeleton :1869-1876）。 */
export function newPoolSkeleton() {
  return {
    enabled: true, strategy: "priority_failover" as const,
    allowed_locations: ["local", "cloud"],
    accept_declared: true, allow_cross_location: false,
    max_attempts: 2, deadline_ms: 60000, candidates: [] as unknown[],
  };
}

/** 深拷贝（legacy deepCopy :1866 同款 JSON 序列化）。 */
export function deepCopy<T>(o: T): T {
  return JSON.parse(JSON.stringify(o)) as T;
}

/** 时间轴事件点 left%（legacy timelineDots :557-569 纯几何部分）：
 * left% = (1 - age/1800)·100 夹紧 [0,100]；age 非数按窗尾。 */
export function timelineLeft(ageS: number): number {
  const age = (typeof ageS === "number" && Number.isFinite(ageS)) ? ageS : TIMELINE_WINDOW_S;
  return Math.max(0, Math.min(100, (1 - age / TIMELINE_WINDOW_S) * 100));
}

/** 延迟心跳 SVG 折线坐标（legacy sparkSvg :510-538 几何部分）：
 * x 按序铺满、y 按 TTFT 归一反演（越低越高位）；全平 → 置顶直线不除零。 */
export function sparkCoords(
  points: PoolLatencySample[] | null | undefined,
  W = 60, H = 24, PAD = 2,
): Array<[number, number]> {
  const pts = (points || []).filter((p) => p && typeof p.ttft_ms === "number" && Number.isFinite(p.ttft_ms));
  if (!pts.length) return [];
  let lo = Infinity, hi = -Infinity;
  for (const p of pts) {
    if (p.ttft_ms < lo) lo = p.ttft_ms;
    if (p.ttft_ms > hi) hi = p.ttft_ms;
  }
  if (hi === lo) hi = lo + 1;
  const n = pts.length;
  return pts.map((p, i) => {
    const x = n === 1 ? W / 2 : PAD + ((W - 2 * PAD) * i) / (n - 1);
    const y = PAD + (H - 2 * PAD) * (1 - (p.ttft_ms - lo) / (hi - lo));
    return [x, y] as [number, number];
  });
}
