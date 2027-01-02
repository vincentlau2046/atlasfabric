import { PoolEditorPanel, type PoolEditorDraft } from "./pools/PoolEditorPanel";
// 首页快捷操作即时应用。编辑从打开时的版本保存，接入与测试不修改配置。
import { useEffect, useMemo, useRef, useState } from "react";
import { SourceBadge } from "../shell/SourceBadge";
import { useFaceQuery } from "../shell/HashRouter";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card, Drawer } from "@atlaswork/ui-kit";
import {
  candidateLabel,
  candidateFromCatalogKey,
  realTestPool,
  catalogKeysOf,
  dryRunPool,
  fetchPoolServableModels,
  fetchPoolsCatalog,
  fetchPoolsStatus,
  fetchPoolsView,
  updatePools,
  HINT_CLICKABLE_ACTIONS,
  parseDryRunHint,
  type DryRunResult,
  type PoolCandidate,
  type PoolDef,
  type PoolsMutationVerdict,
} from "../api/pools";
import type { PoolHealthView } from "../api/pools";
import { moveIfChanged, displayOrder, type MoveOp } from "./pools/reorder";
import { apiErrorMessage } from "../api/client";
import { buildConnectSnippet } from "./connectSnippets";
import "./workbenches.css";
import "./workbenchLayout.css";

function primarySorted(pool: PoolDef): PoolCandidate[] {
  return [...pool.candidates].sort((a, b) => a.priority - b.priority);
}

/** 0.1.29 F04（#128 评审）：池健康五态——按**配置首选**对照（而非过滤后
 * ordered[0]，首选冷却次选命中不得显示主力直达）。 */
export type PoolHealth =
  | { state: "loading" } | { state: "unknown" }
  | { state: "disabled" } | { state: "unavailable"; reason: string }
  | { state: "degraded"; reason: string } | { state: "direct" };

export function poolHealth(
  pool: PoolDef | undefined,
  sel: { error: string | null; chosen: { id: string } | null;
         decisions: { candidate_id: string; included: boolean; reason: string }[] } | undefined,
): PoolHealth {
  if (!pool) return { state: "unknown" };
  if (!pool.enabled) return { state: "disabled" };
  if (!sel) return { state: "loading" };
  if (sel.error) return { state: "unavailable", reason: sel.error };
  if (!sel.chosen) return { state: "unknown" };
  const configuredFirst = primarySorted(pool)[0]?.id;
  const excluded = sel.decisions.filter((d) => !d.included).map((d) => d.reason);
  if (configuredFirst != null && sel.chosen.id !== configuredFirst) {
    return {
      state: "degraded",
      reason: [
        `首选未命中，预计使用 ${sel.chosen.id}`,
        ...excluded,
      ].filter(Boolean).join("；"),
    };
  }
  return { state: "direct" };
}

/* R1 · T-11（FR-11）：池行健康条——/admin/pools/status 可选 health 投影的
 * 只读呈现。状态文字+色彩双通道（禁色依赖）；冷却剩余按数据到达时刻推算，
 * 归零后由 5s 轮询取新快照；旧服务缺字段=「暂无健康数据」，请求失败=「读取
 * 失败」；旧快照标出观察时间。零写操作（投影面）。 */
const healthStateLabels: Record<string, string> = {
  disabled: "已停用", cooling: "冷却", probe_eligible: "可试探",
  unhealthy: "异常", healthy: "健康", unknown: "未知",
};

export function PoolHealthStrip({ name, health, statusError, dataUpdatedAt }: {
  name: string;
  health?: PoolHealthView;
  statusError: boolean;
  dataUpdatedAt: number;
}) {
  if (statusError) {
    return <p className="af-sb__hint af-product__muted" role="status"
      data-testid={`pools-health-readfail-${name}`}>健康数据读取失败。</p>;
  }
  if (!health) {
    return <p className="af-sb__hint af-product__muted" role="status"
      data-testid={`pools-health-missing-${name}`}>
      暂无健康数据（运行网关未提供投影）。
      <SourceBadge source="live" missing />
    </p>;
  }
  const elapsed = Math.max(0, Date.now() - dataUpdatedAt);
  const entries = Object.entries(health.candidates);
  const observedAt = new Date(health.observed_at * 1000);
  return (
    <div className="af-sb__hint" data-testid={`pool-health-strip-${name}`}
      aria-label={`池 ${name} 候选健康状态`}>
      {/* W2 续件③：live 徽章——at 取**响应体 observed_at**（非本地时钟） */}
      <SourceBadge source="live" at={Number.isFinite(observedAt.getTime()) ? observedAt.toLocaleString() : null} />
      {" "}<span className="af-product__muted">
        健康（可选 {health.summary?.openai?.available ?? "?"}/{health.summary?.openai?.total ?? "?"}）
      </span>
      <ul style={{ listStyle: "none", margin: "2px 0 0", padding: 0, display: "flex", flexWrap: "wrap", gap: 6 }}>
        {entries.map(([cid, c]) => {
          const remainS = Math.max(0, Math.round((c.remaining_ms - elapsed) / 1000));
          const label = healthStateLabels[c.state] ?? c.state;
          const scopeNote = c.scope === "endpoint" ? "（端点级）" : c.scope === "target" ? "（仅该模型）" : "";
          const remain = c.state === "cooling" ? ` 剩余 ${remainS}s` : "";
          const probe = c.probe_in_flight ? " · 试探中" : "";
          return (
            <li key={cid} data-testid={`ph-${name}-${cid}`}
              aria-label={`${cid} ${label}${scopeNote}${remain}${probe}`}
              style={{
                border: "1px solid rgba(128,128,128,.35)", borderRadius: 4,
                padding: "0 6px", fontSize: 12,
                color: c.state === "healthy" ? "var(--ok, #2e7d32)"
                  : c.state === "cooling" || c.state === "unhealthy" ? "var(--warn, #b26a00)"
                  : "inherit",
              }}>
              {cid} {label}{scopeNote}{remain}{probe}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

const collapsedKey = "atlasfabric.pools.collapsed.v1";
// A status link should reveal the queue. A history entry where the user has
// already selected a pool or changed its queue should honor the saved view.
function rememberPoolView(name: string) {
  history.replaceState({ ...history.state, afPoolView: name }, "");
}

function readCollapsed(): Set<string> {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(collapsedKey) ?? "[]");
    if (Array.isArray(saved) && saved.every(item => typeof item === "string")) return new Set(saved);
  } catch { /* Storage may be unavailable. */ }
  return new Set();
}

export function PoolsWorkbench() {
  const qc = useQueryClient();
  const poolsQ = useQuery({ queryKey: ["af-pools"], queryFn: fetchPoolsView });
  const catalogQ = useQuery({ queryKey: ["af-pools-catalog"], queryFn: fetchPoolsCatalog });
  const statusQ = useQuery({
    queryKey: ["af-pools-status"],
    queryFn: fetchPoolsStatus,
    refetchInterval: 5000,
  });

  const [editing, setEditing] = useState<{ draft: PoolEditorDraft; revision: number } | null>(null);
  const [saving, setSaving] = useState(false);
  const [editError, setEditError] = useState("");
  const beginEdit = (name = "") => {
    if (!poolsQ.data) return;
    setEditError("");
    setEditing({ revision: poolsQ.data.revision, draft: {
      name, isNew: !name,
      def: name ? structuredClone(poolsQ.data.pools[name]) : {
        enabled: true, strategy: "priority_failover", allowed_locations: ["local", "cloud"],
        allow_cross_location: false, max_attempts: 3, deadline_ms: 60000, candidates: [],
      },
    } });
  };

  // Q05/F08（0.1.42 T1b）：空池+有已配置模型 → 预填目录候选打开编辑器
  //（确认保存走既有 CAS 写口；候选构建复用目录键单写口 helper）
  const quickCreate = () => {
    if (!poolsQ.data) return;
    const cands = catalogKeys
      .map((k, i) => candidateFromCatalogKey(k, `c${i + 1}`, i + 1))
      .filter((c): c is PoolCandidate => c !== null);
    setEditError("");
    setEditing({ revision: poolsQ.data.revision, draft: {
      name: "first-pool", isNew: true,
      def: {
        enabled: true, strategy: "priority_failover", allowed_locations: ["local", "cloud"],
        allow_cross_location: false, max_attempts: 3, deadline_ms: 60000, candidates: cands,
      },
    } });
  };

  const [search, setSearch] = useState("");
  const pools = poolsQ.data?.pools;
  const names = useMemo(() => Object.keys(pools ?? {}).sort(), [pools]);
  const [hashPath, hashQuery] = window.location.hash.split("?");
  const requestedPool = new URLSearchParams(hashQuery).get("pool");
  // Keep a direct link intact while the pool directory is loading. Only known pools can be opened.
  const [face, patchFace] = useFaceQuery({
    health: ["all", "available", "cooling", "candidate_issue", "disabled"],
    pool: pools ? names : requestedPool ? [requestedPool] : [],
  }, "pools");
  const healthFilter = face.health ?? "all";
  // A pending navigation can change the hash while the current editor is still mounted.
  const focusedPool = names.includes(face.pool) && (hashPath !== "#/pools" || requestedPool === face.pool)
    ? face.pool : null;
  const detailRef = useRef<HTMLDivElement>(null);
  const directoryPick = useRef<string | null>(null);
  const openedLink = useRef<string | null>(null);

  const [drawerPool, setDrawerPool] = useState<string | null>(null);
  const listTitleRef = useRef<HTMLHeadingElement | null>(null);
  const drawerOpen = drawerPool !== null || editing !== null;
  const wasDrawerOpen = useRef(false);
  // If the original trigger disappears while the drawer is open, return focus to the directory.
  useEffect(() => {
    if (wasDrawerOpen.current && !drawerOpen && document.activeElement === document.body) {
      listTitleRef.current?.focus();
    }
    wasDrawerOpen.current = drawerOpen;
  }, [drawerOpen]);
  const [verdict, setVerdict] = useState<PoolsMutationVerdict | null>(null);
  const [dryruns, setDryruns] = useState<Record<string, (DryRunResult | null)[]> | null>(null);
  // 0.1.29 F03：默认展开完整配置队列 + 一键可服务清单（发现接口不替代队列）
  const [queueClosed, setQueueClosed] = useState(readCollapsed);
  // 0.1.30 MP07（D9）：批量管理——初始零选中；只对明确勾选的池生效
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [batchPending, setBatchPending] = useState<null | { location: "local" | "cloud" }>(null);
  const [servable, setServable] = useState<Record<string, string>>({});

  const queueOpen = (name: string) => !queueClosed.has(name);
  /** MP03（D3/D12）：首页队列行内排序——共享单写口，无实际变化不发 PUT。 */
  const reorderCand = (name: string, op: MoveOp) => {
    const cur = pools?.[name];
    if (!cur) return;
    const moved = moveIfChanged(cur.candidates, op);
    if (!moved) return; // no-op → 不进 CAS（免空写）
    void apply((next) => {
      const p = next[name];
      if (p) p.candidates = moved;
    });
  };

  const setExpanded = (name: string, open: boolean) => {
    const next = new Set(queueClosed);
    if (open) next.delete(name); else next.add(name);
    setQueueClosed(next);
    if (focusedPool === name && hashPath === "#/pools") rememberPoolView(name);
    try { localStorage.setItem(collapsedKey, JSON.stringify([...next])); }
    catch { /* Keep in-memory state when storage is blocked. */ }
  };
  const loadServable = async (name: string) => {
    try {
      const { data } = await fetchPoolServableModels(name);
      setServable((prev) => ({ ...prev, [name]:
        data.data.length ? data.data.map((m) => m.id).join("、") : "（空——无就绪候选）" }));
    } catch (e) {
      setServable((prev) => ({ ...prev, [name]: `读取失败：${apiErrorMessage(e)}` }));
    }
  };

  const isDegraded = (name: string): boolean =>
    !statusQ.isError && poolHealth(pools?.[name], statusQ.data?.pools[name]?.openai).state === "degraded";

  const visibleNames = names.filter((name) => {
    const pool = pools?.[name];
    if (!pool) return false;
    const hState = poolHealth(pool, statusQ.isError ? undefined : statusQ.data?.pools[name]?.openai).state;
    if (healthFilter === "available" && hState !== "direct") return false;
    if (healthFilter === "cooling" && hState !== "degraded") return false;
    if (healthFilter === "disabled" && hState !== "disabled") return false;
    if (healthFilter === "candidate_issue" && !statusQ.isError) {
      const health = statusQ.isError ? undefined : statusQ.data?.pools[name]?.health;
      if (!Object.values(health?.candidates ?? {}).some(({ state }) => state === "cooling" || state === "unhealthy")) {
        return false;
      }
    }
    if (!search.trim()) return true;
    const q = search.trim().toLowerCase();
    if (name.toLowerCase().includes(q)) return true;
    return pool.candidates.some((c) => candidateLabel(c).toLowerCase().includes(q));
  });

  const focusVisible = focusedPool !== null && visibleNames.includes(focusedPool);
  const activePool = focusVisible ? focusedPool : visibleNames[0];
  const activeDefinition = activePool ? pools?.[activePool] : undefined;
  useEffect(() => {
    if (!focusedPool || !focusVisible) {
      openedLink.current = null;
      return;
    }
    if (openedLink.current === focusedPool) return;
    const element = detailRef.current;
    if (!element) return;
    openedLink.current = focusedPool;
    const fromDirectory = directoryPick.current === focusedPool;
    directoryPick.current = null;
    if (!fromDirectory && history.state?.afPoolView !== focusedPool) {
      setQueueClosed((previous) => {
        if (!previous.has(focusedPool)) return previous;
        const next = new Set(previous);
        next.delete(focusedPool);
        return next;
      });
    }
    if (!drawerOpen && (!fromDirectory || window.innerWidth <= 900)) element.focus();
  }, [drawerOpen, focusedPool, focusVisible]);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["af-pools"] });
    void qc.invalidateQueries({ queryKey: ["af-pools-status"] });
  };

  const saveDraft = async (name: string, def: PoolDef) => {
    if (!editing || !poolsQ.data || saving) return;
    if (editing.draft.isNew && Object.hasOwn(poolsQ.data.pools, name)) {
      setEditError("池名已存在，请换一个名称。");
      return;
    }
    if (editing.revision !== poolsQ.data.revision) {
      setEditError("配置已更新。请记录当前修改，关闭后重新编辑。");
      return;
    }
    setSaving(true);
    try {
      const result = await updatePools({ ...poolsQ.data.pools, [name]: def }, editing.revision);
      if (result.kind === "ok") {
        setEditing(null);
        setVerdict(null);
        setSearch("");
        // Saving may clear filters that hide the edited pool. Keep its detail and let the
        // drawer restore focus to the original edit button.
        const editedPool = editing.draft.isNew ? undefined : name;
        if (editedPool) openedLink.current = editedPool;
        patchFace({ health: undefined, pool: editedPool });
        if (editedPool && window.location.hash.split("?")[0] === "#/pools") rememberPoolView(editedPool);
        refresh();
      } else if (result.kind === "conflict") {
        setEditError("其他设备更新了配置。请记录当前修改，关闭后重新编辑。");
        refresh();
      } else {
        setEditError(result.kind === "invalid" ? result.issues.join("；") : "保存失败，请检查配置后重试。");
      }
    } catch (e) {
      setEditError(apiErrorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  // Q10 T1（0.1.45 工单 39cc）：空池删除——编辑面板删除钮（candidates 清空才
  // 启用）→ 二次确认在面板内；此处执行 CAS 全量替换（pools 集去该池）。
  // 409 冲突**保留抽屉**并如实提示；成功关抽屉+刷新（行消失）。
  const deleteDraft = async () => {
    if (!editing || editing.draft.isNew || !poolsQ.data || saving) return;
    if (editing.revision !== poolsQ.data.revision) {
      setEditError("配置已更新，删除被拒。请关闭后重新编辑。");
      refresh();
      return;
    }
    setSaving(true);
    try {
      const next = { ...poolsQ.data.pools };
      delete next[editing.draft.name];
      const result = await updatePools(next, editing.revision);
      if (result.kind === "ok") {
        setEditing(null);
        setVerdict(null);
        refresh();
      } else if (result.kind === "conflict") {
        setEditError("其他设备更新了配置，删除被拒（CAS 冲突）。请核对后重试。");
        refresh();
      } else {
        setEditError(result.kind === "invalid" ? result.issues.join("；") : "删除失败，请重试。");
      }
    } catch (e) {
      setEditError(apiErrorMessage(e));
    } finally {
      setSaving(false);
    }
  };

  /** CAS 全域应用：next = 视图池表结构化副本经 mutate 后的下一态。 */
  const apply = async (mutate: (pools: Record<string, PoolDef>) => void) => {
    if (!poolsQ.data) return;
    const next: Record<string, PoolDef> = JSON.parse(JSON.stringify(poolsQ.data.pools));
    mutate(next);
    const v = await updatePools(next as unknown as Record<string, unknown>, poolsQ.data.revision);
    setVerdict(v);
    if (v.kind === "ok" || v.kind === "conflict") refresh();
  };

  const renumber = (cands: PoolCandidate[]) => {
    cands.forEach((c, i) => { c.priority = i + 1; });
  };

  /** 行内切主力：候选置 #1（已有候选 → 调序；目录键 → 新建候选入 #1）。 */
  const promotePrimary = (name: string, value: string) => {
    if (!value) return;
    void apply((next) => {
      const pool = next[name];
      if (!pool) return;
      if (value.startsWith("cand:")) {
        const cid = value.slice(5);
        pool.candidates = displayOrder(pool.candidates);
        const i = pool.candidates.findIndex((c) => c.id === cid);
        if (i > 0) {
          const [c] = pool.candidates.splice(i, 1);
          pool.candidates.unshift(c);
          renumber(pool.candidates);
        }
        return;
      }
      const key = value.slice(4); // cat:<key>
      const existing = new Set(pool.candidates.map((c) => c.id));
      let n = pool.candidates.length + 1;
      let id = `cand-${n}`;
      while (existing.has(id)) { n += 1; id = `cand-${n}`; }
      const c = candidateFromCatalogKey(key, id, 1);
      if (c) {
        pool.candidates.unshift(c);
        renumber(pool.candidates);
      }
    });
  };

  /** MP07（D9）：确认后仅对勾选池生效（一次 CAS）；未选池零改动。 */
  const confirmBatch = (location: "local" | "cloud") => {
    if (!batchPending) return;
    void apply((next) => {
      for (const name of checked) {
        const pool = next[name];
        if (pool) pool.allowed_locations = [location];
      }
    });
    setBatchPending(null);
    setChecked(new Set()); // 提交后清零选中
  };

  const openDryrun = async (name: string) => {
    const results = await Promise.all([
      dryRunPool(name, "openai").then((r) => r.data).catch(() => null),
      dryRunPool(name, "anthropic").then((r) => r.data).catch(() => null),
    ]);
    setDryruns((prev) => ({ ...(prev ?? {}), [name]: results }));
  };

  const origin = window.location.origin;
  const catalogKeys = useMemo(() => catalogKeysOf(catalogQ.data), [catalogQ.data]);

  function renderDetail(name: string, pool: PoolDef) {
    const sel = statusQ.isError ? undefined : statusQ.data?.pools[name]?.openai;
    const ordered = primarySorted(pool);
    const first = ordered[0];
    const expanded = queueOpen(name);
    const hit = ordered.findIndex((item) => item.id === sel?.chosen?.id);
    const existingKeys = new Set(pool.candidates.map(candidateLabel));

    return (
      <div key={name} className="wb-master-detail wb-pool-detail" id="pools-detail" role="region"
        aria-labelledby="pools-detail-title" tabIndex={-1} ref={detailRef}
        data-focused={focusedPool === name} data-testid={`sb-row-${name}`}>
        <header className="wb-detail-heading wb-pool-heading">
          <div>
            <h4 id="pools-detail-title">{name}</h4>
            <span className="wb-note">候选队列与路由设置</span>
          </div>
          <label className="af-switch">
            <input type="checkbox" aria-label={`启停 ${name}`} data-testid={`sb-toggle-${name}`} checked={pool.enabled}
              onChange={() => void apply((next) => { next[name].enabled = !next[name].enabled; })} />
            <span className="af-switch__track"><span className="af-switch__thumb" /></span>
          </label>
        </header>
        <div className="wb-route-preview">
          <strong>OpenAI 路由预估</strong>
          <span>{!pool.enabled ? "暂停路由" : statusQ.isError ? "读取失败"
            : sel?.error ? "不可用 · 无可用候选"
            : hit >= 0 ? `预计命中第 ${hit + 1} 位 · ${candidateLabel(ordered[hit])}` : "暂无结果"}</span>
        </div>
        <PoolHealthStrip name={name} health={statusQ.data?.pools[name]?.health}
          statusError={statusQ.isError} dataUpdatedAt={statusQ.dataUpdatedAt} />
        {isDegraded(name) && sel && (
          <p className="af-product__warn af-sb__hint" data-testid={`sb-fallback-hint-${name}`}>
            {hit >= 0 ? `OpenAI 预计命中第 ${hit + 1} 位` : "预计命中其他候选"}
            {sel.decisions.filter((d) => !d.included).map((d) => " · " + routeReasonLabel(d.reason)).join("")}
          </p>
        )}
        <p className="wb-note">
          {pool.strategy === "first_only" ? "固定首选" : "按顺序回退"} · 最多 {pool.max_attempts} 次
          {" · "}{(pool.deadline_ms ?? 60000) / 1000} 秒
          {" · "}{pool.allowed_locations.map((location) => location === "local" ? "本地" : location === "cloud" ? "云端" : location).join(" / ")}
          {pool.allow_cross_location && " · 允许跨来源"}
        </p>
        <button type="button" className="pool-disclosure" aria-expanded={expanded}
          aria-controls="pools-candidates" aria-label={(expanded ? "收起 " : "展开 ") + name}
          data-testid={`sb-queue-${name}`} onClick={() => setExpanded(name, !expanded)}>
          <svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18" fill="none">
            <path d="M6.5 4l5 5-5 5" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span>
            <strong>候选队列</strong> · {ordered.length} 个候选
            {!expanded && first && <> · 首选：{first.model_name || first.model_id || first.model || candidateLabel(first)}</>}
          </span>
        </button>
        <div id="pools-candidates" hidden={!expanded}>
          {expanded && (
            <>
              <p className="wb-note">调整候选顺序后立即生效。</p>
              <ol className="pool-list" data-testid={`sb-queue-out-${name}`}>
                {ordered.map((c, index) => {
                  const d = sel?.decisions.find((x) => x.candidate_id === c.id);
                  return (
                    <li key={c.id}>
                      <span className="pool-rank">{String(index + 1).padStart(2, "0")}</span>
                      <div className="pool-model" title={candidateLabel(c)}>
                        <strong>{c.model_name || c.model_id || c.model || candidateLabel(c)}</strong>
                        <small>{c.kind === "local" ? "本地" : c.kind === "cloud" ? "云端" : "配置源"}
                          {c.provider || c.profile ? ` · ${c.provider || c.profile}` : ""}
                          {index === 0 && " · 首选"}</small>
                      </div>
                      <span className="pool-state" data-hit={pool.enabled && c.enabled !== false && hit === index}>
                        {c.enabled === false ? "候选已关闭" : !pool.enabled ? "暂停路由" : hit === index ? "预计命中" : d?.included ? "就绪" : d?.reason ? routeReasonLabel(d.reason) : "待确认"}
                      </span>
                      <div className="pool-moves" hidden={ordered.length < 2}>
                        <button type="button" className="af-btn" aria-label={`上移 ${candidateLabel(c)}`}
                          disabled={index === 0} data-testid={`sb-cand-up-${name}-${c.id}`}
                          onClick={() => reorderCand(name, { kind: "up", id: c.id })}>↑</button>
                        <button type="button" className="af-btn" aria-label={`下移 ${candidateLabel(c)}`}
                          disabled={index === ordered.length - 1} data-testid={`sb-cand-down-${name}-${c.id}`}
                          onClick={() => reorderCand(name, { kind: "down", id: c.id })}>↓</button>
                        <button type="button" className="af-btn" aria-label={`置首 ${candidateLabel(c)}`}
                          disabled={index === 0} data-testid={`sb-cand-top-${name}-${c.id}`}
                          onClick={() => reorderCand(name, { kind: "top", id: c.id })}>置首</button>
                      </div>
                    </li>
                  );
                })}
              </ol>
            </>
          )}
        </div>
        {servable[name] && (
          <p className="af-sb__hint" data-testid={`sb-servable-out-${name}`}>
            可服务模型：{servable[name]}
          </p>
        )}
        <footer className="pool-tools">
          <label className="af-sb__hint">
            <select
              className="af-select"
              aria-label={`切换首选 ${name}`} data-testid={`sb-primary-${name}`}
              value=""
              onChange={(e) => promotePrimary(name, e.target.value)}
            >
              <option value="">切换首选…</option>
              {ordered.map((c) => (
                <option key={c.id} value={`cand:${c.id}`}>
                  {candidateLabel(c)}（现 p{c.priority}）
                </option>
              ))}
              {catalogKeys.filter((k) => !existingKeys.has(k)).map((k) => (
                <option key={k} value={`cat:${k}`}>{k}（目录新增）</option>
              ))}
            </select>
          </label>

          <button
            type="button"
            className="af-btn"
            data-testid={`sb-servable-${name}`}
            onClick={() => void loadServable(name)}
          >
            可服务模型
          </button>
          <button
            type="button"
            className="af-btn"
            data-testid={`sb-orchestrate-${name}`}
            onClick={() => { setDrawerPool(name); setDryruns(null); }}
          >
            接入与测试
          </button>
          <button type="button" className="af-btn" onClick={() => beginEdit(name)}>编辑模型池</button>
        </footer>
      </div>
    );
  }

  return (
    <div className="af-product wb-wide" data-testid="workbench-pools">
      <Card
        title="模型池与候选队列"
        actions={<><span className="af-product__muted">{visibleNames.length} / {names.length} 个池</span>
          <button type="button" className="af-btn af-btn--primary" disabled={!poolsQ.data}
            onClick={() => beginEdit()}><span aria-hidden="true">+ </span>新建模型池</button></>}
      >
        {!activePool && (
          <h4 className="wb-pool-list-anchor" ref={listTitleRef} tabIndex={-1} data-testid="pools-list-title">模型池</h4>
        )}
        <p className="wb-note">选择模型池查看候选队列和路由预估。勾选多个池可批量切换来源。</p>
        <div className="af-sb__toolbar wb-pool-toolbar">
          <input aria-label="搜索池名或模型"
            className="af-input"
            style={{ width: 220 }}
            placeholder="搜索池名 / 模型…"
            data-testid="sb-search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <label className="wb-field">
            <span>筛选</span>
            <select className="af-input" data-testid="sb-health-filter" value={healthFilter}
              onChange={(event) => patchFace({ health: event.target.value === "all" ? undefined : event.target.value, pool: undefined })}>
              <option value="all">全部池</option>
              <option value="available">首选直达</option>
              <option value="cooling">自动兜底</option>
              <option value="candidate_issue">候选冷却或异常</option>
              <option value="disabled">已停用</option>
            </select>
          </label>
          <span className="af-sb__toolbar" hidden={checked.size === 0} style={{ marginLeft: "auto" }}>
            <button type="button" className="af-btn" data-testid="sb-batch-local" disabled={checked.size === 0}
              onClick={() => setBatchPending({ location: "local" })}>批量切本地</button>
            <button type="button" className="af-btn" data-testid="sb-batch-cloud" disabled={checked.size === 0}
              onClick={() => setBatchPending({ location: "cloud" })}>批量切云端</button>
            <span className="af-sb__hint af-product__muted" data-testid="sb-batch-count">已选 {checked.size} 池</span>
          </span>
        </div>
        {healthFilter === "candidate_issue" && statusQ.isError && (
          <p className="wb-note" role="status">候选健康读取失败，暂按池名称和模型搜索显示。</p>
        )}
        {batchPending && (
          <div role="dialog" aria-label="批量影响预览" data-testid="sb-batch-preview"
            style={{ border: "1px solid currentColor", padding: 8, margin: "8px 0" }}>
            <p className="af-sb__hint">
              批量预览：将把 <strong>{checked.size}</strong> 个已勾选池的允许位置改为
              「{batchPending.location === "local" ? "本地" : "云端"}」（一次提交）；未勾选池零改动。
            </p>
            <ul className="af-sb__hint">
              {[...checked].sort().map((name) => {
                const h = poolHealth(pools?.[name], statusQ.data?.pools[name]?.openai);
                return (
                  <li key={name}>
                    {name} → {batchPending.location}
                    {h.state === "unavailable" ? " · ⚠ 当前无就绪目标（切后按新位置重判）" : ""}
                  </li>
                );
              })}
            </ul>
            <button type="button" className="af-btn af-btn--primary" data-testid="sb-batch-confirm"
              onClick={() => confirmBatch(batchPending.location)}>确认提交</button>
            <button type="button" className="af-btn" data-testid="sb-batch-cancel"
              onClick={() => setBatchPending(null)}>取消</button>
          </div>
        )}
        {verdict?.kind === "conflict" && (
          <p className="af-product__muted" role="alert" data-testid="sb-conflict">
            配置冲突：他端已更新（revision {verdict.currentRevision ?? "未知"}）——已刷新视图，请重做改动。
          </p>
        )}
        {verdict?.kind === "invalid" && (
          <p className="af-product__muted" role="alert">校验拒绝：{verdict.issues.join("；")}</p>
        )}
        {(verdict?.kind === "failed" || verdict?.kind === "network") && (
          <p className="af-product__muted" role="alert">
            写入失败：{verdict.kind === "failed" ? verdict.error : verdict.message}
          </p>
        )}
        {poolsQ.isError ? (
          <p className="af-product__muted" role="alert">读取池配置失败（/admin/pools）：{apiErrorMessage(poolsQ.error)}</p>
        ) : poolsQ.isPending ? (
          <p className="af-product__muted">加载中…</p>
        ) : visibleNames.length === 0 ? (
          names.length === 0 ? (
            // Q05/F08（0.1.42）：空池态按目录有无模型分两分支
            <div className="af-product__form" data-testid="pools-empty-state">
              {catalogKeys.length > 0 ? (
                <>
                  <p className="af-product__muted">已配置 {catalogKeys.length} 个模型——一键预填创建首池。</p>
                  <button type="button" className="af-btn af-btn--primary" data-testid="pools-quick-create"
                    onClick={quickCreate}>从已配置模型快速创建首池</button>
                </>
              ) : (
                <>
                  <p className="af-product__muted">尚无可路由模型——先接入模型来源：</p>
                  <span className="af-conn__row">
                    <a className="af-btn" href="#/cloud" data-testid="pools-empty-go-cloud">云端接入</a>
                    <a className="af-btn" href="#/local" data-testid="pools-empty-go-local">本地推理</a>
                    <a className="af-btn" href="#/settings?import=1" data-testid="pools-empty-go-import">导入配置</a>
                  </span>
                </>
              )}
            </div>
          ) : (
            <p className="af-product__muted">无匹配行（调整搜索/筛选）。</p>
          )
        ) : (
          <div className="af-md wb-master">
            <nav className="af-md__list" aria-label="可见路由池">
              <h4 className="wb-detail-heading" ref={listTitleRef} tabIndex={-1} data-testid="pools-list-title">
                模型池
              </h4>
              {visibleNames.map((name) => {
                const pool = pools?.[name];
                if (!pool) return null;
                return (
                  <div key={name} className="wb-pool-item">
                    <button type="button" className={`af-md__item${name === activePool ? " is-active" : ""}`}
                      aria-pressed={name === activePool} aria-controls="pools-detail"
                      data-testid={`pools-item-${name}`}
                      onClick={() => {
                        if (focusedPool === name) {
                          if (window.innerWidth <= 900) detailRef.current?.focus();
                          return;
                        }
                        directoryPick.current = name;
                        patchFace({ pool: name });
                        rememberPoolView(name);
                      }}>
                      <span className="af-md__title">{name}</span>
                      <span className="wb-badges">
                        <FallbackCell pool={pool} sel={statusQ.isError ? undefined : statusQ.data?.pools[name]?.openai} />
                      </span>
                      <span className="af-md__meta">{pool.candidates.length} 个候选</span>
                    </button>
                    <label className="wb-pool-check">
                      <input type="checkbox" aria-label={`勾选 ${name}`} data-testid={`sb-check-${name}`}
                        checked={checked.has(name)}
                        onChange={() => setChecked((previous) => {
                          const next = new Set(previous);
                          if (next.has(name)) next.delete(name); else next.add(name);
                          return next;
                        })} />
                    </label>
                  </div>
                );
              })}
            </nav>
            {activePool && activeDefinition && renderDetail(activePool, activeDefinition)}
          </div>
        )}
      </Card>

      {editing && (
        <Drawer open onClose={() => { if (!saving) setEditing(null); }}
          title={editing.draft.isNew ? "新建模型池" : `编辑 ${editing.draft.name}`} ariaLabel="模型池配置">
          <PoolEditorPanel draft={editing.draft} catalog={catalogQ.data} saving={saving}
            onCancel={() => setEditing(null)} onSave={saveDraft} onDelete={deleteDraft} error={editError} />
        </Drawer>
      )}
      {drawerPool && pools?.[drawerPool] && (
        <OrchestrateDrawer
          pool={drawerPool}
          onClose={() => setDrawerPool(null)}
          onDryrun={() => void openDryrun(drawerPool)}
          dryrun={dryruns?.[drawerPool] ?? null}
          origin={origin}
        />
      )}
    </div>
  );
}

/** 行内健康状态格（0.1.29 F04 五态：主力直达/自动兜底/不可用/已停用/加载·未知）。 */
function FallbackCell({ pool, sel }: {
  pool: PoolDef | undefined;
  sel: { error: string | null; chosen: { id: string } | null;
         decisions: { candidate_id: string; included: boolean; reason: string }[] } | undefined;
}) {
  const h = poolHealth(pool, sel);
  if (h.state === "loading") return <span className="af-sb__hint af-product__muted">决策表加载中…</span>;
  if (h.state === "unknown") return <span className="af-sb__hint"><Badge tone="neutral">状态未知</Badge></span>;
  if (h.state === "disabled") return <span className="af-sb__hint"><Badge tone="neutral">已停用</Badge></span>;
  if (h.state === "unavailable") return <span className="af-sb__hint" title={h.reason}><Badge tone="crit">不可用</Badge></span>;
  if (h.state === "degraded") return <span className="af-sb__hint" title={h.reason}><Badge tone="warn">自动兜底</Badge></span>;
  return <span className="af-sb__hint"><Badge tone="ok">主力直达</Badge></span>;
}

function OrchestrateDrawer(props: {
  pool: string;
  onClose: () => void;
  onDryrun: () => void;
  dryrun: (DryRunResult | null)[] | null;
  origin: string;
}) {
  const { pool } = props;
  const unified = buildConnectSnippet({ target: "openai", origin: props.origin, pool: null });
  const perPool = buildConnectSnippet({ target: "openai", origin: props.origin, pool });
  const [realTest, setRealTest] = useState<string | null>(null);
  const [openaiRun, anthropicRun] = props.dryrun ?? [null, null];

  /** MP08（D10）：实发测试——显式触发（费用提示）；1-token；结果对照账行。 */
  const runRealTest = async () => {
    setRealTest("实发中…（将产生 1 次真实推理调用，可能计费）");
    try {
      const { data } = await realTestPool(pool);
      setRealTest(data.status === "ok"
        ? `实发 OK（${data.duration_ms ?? "?"}ms）：${data.content || "(空响应)"}——账行见 /api/requests`
        : `实发失败（HTTP ${data.http_status ?? "?"}）：${data.detail || ""}`);
    } catch (e) {
      setRealTest(`实发失败：${apiErrorMessage(e)}`);
    }
  };

  return (
    <Drawer open onClose={props.onClose} title={`接入与测试 · ${pool}`} ariaLabel={`接入与测试 · ${pool}`}>
      <div data-testid="orch-drawer">
        <h4 className="af-md__title">接入地址</h4>
        <p className="af-sb__hint af-product__muted">统一入口（全池路由）</p>
        <pre className="af-try-output" data-testid="orch-copy-unified">{unified.endpoint_base}</pre>
        <p className="af-sb__hint af-product__muted">池独立入口（池锁定路由）</p>
        <pre className="af-try-output" data-testid="orch-copy-pool">{perPool.endpoint_base}</pre>

        <h4 className="af-md__title">路由测试</h4>
        <p className="af-sb__hint af-product__muted">
          模拟不会调用模型。真实测试会发送一次请求，可能产生费用。
        </p>
        <button type="button" className="af-btn" data-testid={`orch-realtest-${pool}`}
          onClick={() => void runRealTest()}>
          实发测试（1-token，真实调用）
        </button>
        {realTest && (
          <p className="af-sb__hint" data-testid={`orch-realtest-out-${pool}`}>{realTest}</p>
        )}
        <h4 className="af-md__title">模拟三种协议的路由</h4>
        <button type="button" className="af-btn af-btn--primary" data-testid={`orch-dryrun-${pool}`} onClick={props.onDryrun}>
          模拟路由
        </button>
        {props.dryrun && (
          <div data-testid={`orch-dryrun-out-${pool}`} className="af-sb__hint">
            <p>openai: {describeRun(openaiRun)}</p>
            <p>anthropic: {describeRun(anthropicRun)}</p>
            <p>responses: {openaiRun ? `同 openai 形选择（openai 形桥语义）——${describeRun(openaiRun)}` : "待运行"}</p>
            {/* R3（0.1.56，FR-15 预览面）：当下候选排序/排除理由 + 预览时间 +
                当时代次（零副作用标注）。 */}
            <DryRunPreview r={openaiRun} />
          </div>
        )}
      </div>
    </Drawer>
  );
}

function describeRun(r: DryRunResult | null): string {
  if (!r) return "运行失败（dry-run 不可达）";
  if (r.error) return `error=${r.error}`;
  return `chosen=${r.chosen?.id ?? "无"}${r.decisions.length ? `（${r.decisions.map((d) => `${d.candidate_id}:${d.reason}`).join("；")}）` : ""}`;
}

/** R3（0.1.56）dry-run 预览面：候选排序/排除理由人话 + 预览时间/当时代次。
 * 旧网关缺 previewed_at/config_revision（可选字段兼容，显示 —）。 */
const ROUTE_REASON_LABELS: Record<string, string> = {
  ok: "就绪",
  cooldown: "冷却中",
  local_not_ready: "本地未就绪",
  local_not_pool_managed: "未纳入模型池管理",
  task_mismatch: "任务类型不匹配",
  cloud_model_missing: "云模型缺失",
  profile_model_missing: "档案模型缺失",
  location_not_allowed: "位置不允许",
  cross_location_disabled: "跨位置回退关闭",
  candidate_disabled: "候选停用",
  vision_unsupported: "不支持视觉请求",
  no_evidence: "协议不可服务",
};

function routeReasonLabel(reason: string) {
  return ROUTE_REASON_LABELS[reason] ?? reason;
}

function DryRunPreview({ r }: { r: DryRunResult | null }) {
  if (!r) return null;
  return (
    <div data-testid="dryrun-preview">
      <p data-testid="dryrun-preview-meta" className="af-sb__hint af-product__muted">
        预览于 {r.previewed_at ?? "—"} · 代次 {r.config_revision ?? "—"}
        （零副作用：不消费试探、不发上游请求）
      </p>
      {(r.decisions.length > 0 || r.error) && (
        <ol data-testid="dryrun-preview-order" className="pool-list">
          {r.decisions.map((d) => {
            // 0.1.69 Hint 首期（方案 §3 消费者语义）：有界运行时校验——
            // 无效/错绑/越界/超限整条降级（回落原理由码展示）；未知但有界
            // 动作保留纯文本指引、隐藏跳转；可点性以 HINT_CLICKABLE_ACTIONS
            // 登记（A03 控制台半边事实源）。
            const hint = parseDryRunHint(d.hint, d.candidate_id, r.pool);
            const target = hint
              ? HINT_CLICKABLE_ACTIONS[hint.next_step.action]
              : undefined;
            return (
              <li key={d.candidate_id} data-testid={`dryrun-cand-${d.candidate_id}`}>
                {d.candidate_id}：{d.included ? "入选" : "排除"}
                （{routeReasonLabel(d.reason)}）
                {hint && (
                  <div data-testid={`dryrun-hint-${d.candidate_id}`}>
                    <span>{hint.impact}</span>{" "}
                    <details data-testid={`dryrun-hint-evidence-${d.candidate_id}`}>
                      <summary>依据</summary>
                      <p className="af-sb__hint af-product__muted">
                        理由 {routeReasonLabel(hint.evidence.reason_code)}
                        {" · "}级别 {hint.severity}
                        {" · "}预览于 {hint.evidence.previewed_at}
                        {" · "}代次 {hint.evidence.pool_revision ?? "—"}
                      </p>
                    </details>{" "}
                    {target ? (
                      <a className="af-btn"
                         data-testid={`dryrun-hint-action-${d.candidate_id}`}
                         href={target}>{hint.next_step.label}</a>
                    ) : (
                      <span data-testid={`dryrun-hint-action-${d.candidate_id}`}>
                        {hint.next_step.label}
                      </span>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
