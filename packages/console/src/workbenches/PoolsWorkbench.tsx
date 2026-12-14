// S7-② 模型池控工作台（O5 设计 §3.2）：
// - 高密度 Switchboard 表：按池名/模型搜索、「全部/降级中」筛选、批量切
//   本地/切云端（单次 CAS 全域 PUT）、行内启停（af-switch）。
// - 行内 1 次点击切主力：候选集 = 池内已有候选 ∪ 全量可用目录；选定即把
//   目标置 #1（CAS PUT /admin/pools 原子提交，priority 重编）。
// - 降级琥珀提示：消费 /admin/pools/status（同一选择函数零副作用面）——
//   首选未就绪 → 当前由 #2 接流 / 无就绪目标，具体原因入提示。
// - 右侧编排抽屉（ui-kit Drawer，Esc/遮罩关闭）：统一 /v1 与 /pool/<name>/v1
//   双接入复制、「本地优先·云端兜底」预设（自动置 allow_cross_location），
//   候选 ↑/↓/移除/添加、三协议 dry-run（responses 经 openai 形桥——同一选择）。
import { useMemo, useState } from "react";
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
  type DryRunResult,
  type PoolCandidate,
  type PoolDef,
  type PoolsMutationVerdict,
  type PoolsCatalog,
} from "../api/pools";
import { moveIfChanged, displayOrder, type MoveOp } from "../features/pools/reorder";
import { CandidatePicker, type PickerInsert } from "../features/pools/CandidatePicker";
import { apiErrorMessage } from "../api/client";
import { buildConnectSnippet } from "./connectSnippets";
import "./workbenches.css";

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
        `首选未就绪 → 当前由（${sel.chosen.id}）接流`,
        ...excluded,
      ].filter(Boolean).join("；"),
    };
  }
  return { state: "direct" };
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

  const [search, setSearch] = useState("");
  const [degradedOnly, setDegradedOnly] = useState(false);
  const [drawerPool, setDrawerPool] = useState<string | null>(null);
  const [verdict, setVerdict] = useState<PoolsMutationVerdict | null>(null);
  const [dryruns, setDryruns] = useState<Record<string, (DryRunResult | null)[]> | null>(null);
  // 0.1.29 F03：默认展开完整配置队列 + 一键可服务清单（发现接口不替代队列）
  const [queueClosed, setQueueClosed] = useState<Set<string>>(new Set());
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

  const toggleQueue = (name: string) => {
    setQueueClosed((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name); else next.add(name);
      return next;
    });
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

  const pools = poolsQ.data?.pools;
  const names = useMemo(() => (pools ? Object.keys(pools).sort() : []), [pools]);

  const isDegraded = (name: string): boolean =>
    poolHealth(pools?.[name], statusQ.data?.pools[name]?.openai).state === "degraded";

  const visibleNames = names.filter((name) => {
    const pool = pools?.[name];
    if (!pool) return false;
    if (degradedOnly && !isDegraded(name)) return false;
    if (!search.trim()) return true;
    const q = search.trim().toLowerCase();
    if (name.toLowerCase().includes(q)) return true;
    return pool.candidates.some((c) => candidateLabel(c).toLowerCase().includes(q));
  });

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["af-pools"] });
    void qc.invalidateQueries({ queryKey: ["af-pools-status"] });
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

  return (
    <div className="af-product" style={{ maxWidth: "none" }} data-testid="workbench-pools">
      <Card
        title="模型池控"
        actions={<Badge tone="neutral">{visibleNames.length}/{names.length} 池</Badge>}
      >
        <div className="af-sb__toolbar">
          <input
            className="af-input"
            style={{ width: 220 }}
            placeholder="搜索池名 / 模型…"
            data-testid="sb-search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <label className="af-conn__check af-conn__row">
            <input
              type="checkbox"
              data-testid="sb-filter-degraded"
              checked={degradedOnly}
              onChange={(e) => setDegradedOnly(e.target.checked)}
            />
            仅看降级中
          </label>
          <span className="af-sb__toolbar" style={{ marginLeft: "auto" }}>
            <button type="button" className="af-btn" data-testid="sb-batch-local" disabled={checked.size === 0}
              onClick={() => setBatchPending({ location: "local" })}>批量切本地</button>
            <button type="button" className="af-btn" data-testid="sb-batch-cloud" disabled={checked.size === 0}
              onClick={() => setBatchPending({ location: "cloud" })}>批量切云端</button>
            <span className="af-sb__hint af-product__muted" data-testid="sb-batch-count">已选 {checked.size} 池</span>
          </span>
        </div>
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
          <p className="af-product__muted">
            {names.length === 0 ? "尚无模型池——PUT /admin/pools 或经导入建立。" : "无匹配行（调整搜索/筛选）。"}
          </p>
        ) : (
          <div className="af-sb">
            {visibleNames.map((name) => {
              const pool = pools?.[name];
              if (!pool) return null;
              const sel = statusQ.data?.pools[name]?.openai;
              const first = sel?.ordered[0]?.id;
              const degraded = isDegraded(name);
              const existingKeys = new Set(pool.candidates.map(candidateLabel));
              return (
                <div key={name} className="af-sb__row" data-testid={`sb-row-${name}`}>
                  <input
                    type="checkbox"
                    aria-label={`勾选 ${name}`}
                    data-testid={`sb-check-${name}`}
                    checked={checked.has(name)}
                    onChange={() => setChecked((prev) => {
                      const next = new Set(prev);
                      if (next.has(name)) next.delete(name); else next.add(name);
                      return next;
                    })}
                  />
                  <div>
                    <div className="af-sb__name">
                      {name}
                      {degraded && <Badge tone="warn">降级中</Badge>}
                    </div>
                    <div className="af-sb__hint af-product__muted">
                      策略 {pool.strategy} · 预算 {pool.max_attempts} 次 / {pool.deadline_ms ?? 60000}ms ·
                      {" "}{pool.allowed_locations.join("+")}{pool.allow_cross_location ? "（跨域兜底）" : ""}
                    </div>
                    {degraded && sel && (
                      <p className="af-product__warn af-sb__hint" data-testid={`sb-fallback-hint-${name}`}>
                        {[
                          sel.chosen && first && sel.chosen.id !== first
                            ? `首选未就绪 → 当前由 #2（${sel.chosen.id}）接流`
                            : null,
                          sel.error,
                          ...sel.decisions.filter((d) => !d.included).map((d) => d.reason),
                        ].filter(Boolean).join("；") || "当前实际接流与声明首选不一致"}
                      </p>
                    )}
                  </div>
                  {queueOpen(name) && (
                    <ol className="af-sb__hint" data-testid={`sb-queue-out-${name}`}>
                      {primarySorted(pool).map((c) => {
                        const d = sel?.decisions.find((x) => x.candidate_id === c.id);
                        return (
                          <li key={c.id}>
                            {candidateLabel(c)} · 来源 {c.kind} · p{c.priority}
                            {d && !d.included ? ` · ${d.reason}` : d ? " · 就绪" : ""}
                            {" "}
                            <button type="button" className="af-btn" aria-label={`上移 ${candidateLabel(c)}`}
                              data-testid={`sb-cand-up-${name}-${c.id}`}
                              onClick={() => reorderCand(name, { kind: "up", id: c.id })}>↑</button>
                            <button type="button" className="af-btn" aria-label={`下移 ${candidateLabel(c)}`}
                              data-testid={`sb-cand-down-${name}-${c.id}`}
                              onClick={() => reorderCand(name, { kind: "down", id: c.id })}>↓</button>
                            <button type="button" className="af-btn" aria-label={`置首 ${candidateLabel(c)}`}
                              data-testid={`sb-cand-top-${name}-${c.id}`}
                              onClick={() => reorderCand(name, { kind: "top", id: c.id })}>置首</button>
                          </li>
                        );
                      })}
                    </ol>
                  )}
                  {servable[name] && (
                    <p className="af-sb__hint" data-testid={`sb-servable-out-${name}`}>
                      可服务模型：{servable[name]}
                    </p>
                  )}
                  <label className="af-switch" aria-label={`启停 ${name}`}>
                    <input
                      type="checkbox"
                      data-testid={`sb-toggle-${name}`}
                      checked={pool.enabled}
                      onChange={() => void apply((next) => { next[name].enabled = !next[name].enabled; })}
                    />
                    <span className="af-switch__track"><span className="af-switch__thumb" /></span>
                  </label>
                  <label className="af-sb__hint">
                    主力
                    <select
                      className="af-select"
                      data-testid={`sb-primary-${name}`}
                      value=""
                      onChange={(e) => promotePrimary(name, e.target.value)}
                    >
                      <option value="">1 次点击切主力…</option>
                      {primarySorted(pool).map((c) => (
                        <option key={c.id} value={`cand:${c.id}`}>
                          {candidateLabel(c)}（现 p{c.priority}）
                        </option>
                      ))}
                      {catalogKeys.filter((k) => !existingKeys.has(k)).map((k) => (
                        <option key={k} value={`cat:${k}`}>{k}（目录新增）</option>
                      ))}
                    </select>
                  </label>
                  <FallbackCell pool={pool} sel={sel} />
                  <button
                    type="button"
                    className="af-btn"
                    data-testid={`sb-queue-${name}`}
                    onClick={() => toggleQueue(name)}
                  >
                    {queueOpen(name) ? "收起队列" : "展开队列"}
                  </button>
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
                    编排
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {drawerPool && pools?.[drawerPool] && (
        <OrchestrateDrawer
          pool={drawerPool}
          def={pools[drawerPool]}
          catalog={catalogQ.data}
          catalogKeys={catalogKeys}
          onClose={() => setDrawerPool(null)}
          onApply={apply}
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

/** 右侧编排抽屉（双接入复制 / 预设 / 候选编辑 / 三协议 dry-run）。 */
function OrchestrateDrawer(props: {
  pool: string;
  def: PoolDef;
  catalog: PoolsCatalog | undefined;
  catalogKeys: string[];
  onClose: () => void;
  onApply: (mutate: (pools: Record<string, PoolDef>) => void) => Promise<void>;
  onDryrun: () => void;
  dryrun: (DryRunResult | null)[] | null;
  origin: string;
}) {
  const { pool, def } = props;
  const unified = buildConnectSnippet({ target: "openai", origin: props.origin, pool: null });
  const perPool = buildConnectSnippet({ target: "openai", origin: props.origin, pool });
  const sorted = primarySorted(def);

  const reorder = (cid: string, dir: -1 | 1) => {
    // MP03：共享单写口（原内联 splice 收敛；no-op 不发 PUT）
    void props.onApply((next) => {
      const p = next[pool];
      if (!p) return;
      const moved = moveIfChanged(p.candidates, { kind: dir === -1 ? "up" : "down", id: cid });
      if (moved) p.candidates = moved;
    });
  };
  const moveToTop = (cid: string) => {
    void props.onApply((next) => {
      const p = next[pool];
      if (!p) return;
      const moved = moveIfChanged(p.candidates, { kind: "top", id: cid });
      if (moved) p.candidates = moved;
    });
  };
  const removeCand = (cid: string) => {
    void props.onApply((next) => {
      const p = next[pool];
      if (!p) return;
      p.candidates = p.candidates.filter((c) => c.id !== cid);
      p.candidates.sort((a, b) => a.priority - b.priority);
      p.candidates.forEach((c, k) => { c.priority = k + 1; });
    });
  };
  const presetLocalFirst = () => {
    void props.onApply((next) => {
      const p = next[pool];
      if (!p) return;
      p.allowed_locations = ["local", "cloud"];
      p.allow_cross_location = true;   // 本地优先·云端兜底预设
    });
  };

  const [pickerOpen, setPickerOpen] = useState(false);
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

  /** MP04（D4）：确认插入——append/first/position 三态经共享排序口落草稿。 */
  const addPicked = (keys: string[], insert: PickerInsert) => {
    void props.onApply((next) => {
      const p = next[pool];
      if (!p) return;
      const built = keys
        .map((k, i) => candidateFromCatalogKey(k, `cand-new-${Date.now()}-${i}`, 0))
        .filter((x): x is NonNullable<typeof x> => x !== null);
      const ordered = displayOrder(p.candidates);
      const at = insert.mode === "append" ? ordered.length
        : insert.mode === "first" ? 0
        : Math.min(Math.max(insert.position, 1), ordered.length + 1) - 1;
      p.candidates = [...ordered.slice(0, at), ...built, ...ordered.slice(at)];
      p.candidates.forEach((c, k) => { c.priority = k + 1; });
    });
    setPickerOpen(false);
  };

  return (
    <Drawer open onClose={props.onClose} title={`编排 ${pool}`} ariaLabel={`编排 ${pool}`}>
      <div data-testid="orch-drawer">
        <h4 className="af-md__title">接入复制</h4>
        <p className="af-sb__hint af-product__muted">统一入口（全池路由）</p>
        <pre className="af-try-output" data-testid="orch-copy-unified">{unified.endpoint_base}</pre>
        <p className="af-sb__hint af-product__muted">池独立入口（池锁定路由）</p>
        <pre className="af-try-output" data-testid="orch-copy-pool">{perPool.endpoint_base}</pre>

        <h4 className="af-md__title">策略预设</h4>
        <button type="button" className="af-btn" data-testid="orch-preset-local-first" onClick={presetLocalFirst}>
          本地优先·云端兜底（allow_cross_location）
        </button>

        <h4 className="af-md__title">候选链（{sorted.length}）</h4>
        <ol className="af-product__list">
          {sorted.map((c, idx) => (
            <li key={c.id}>
              {candidateLabel(c)}（p{c.priority}）{" "}
              <button type="button" className="af-btn" aria-label={`上移 ${candidateLabel(c)}`}
                data-testid={`orch-cand-up-${pool}-${c.id}`}
                disabled={idx === 0} onClick={() => reorder(c.id, -1)}>↑</button>
              {" "}
              <button type="button" className="af-btn" aria-label={`下移 ${candidateLabel(c)}`}
                data-testid={`orch-cand-down-${pool}-${c.id}`}
                disabled={idx === sorted.length - 1} onClick={() => reorder(c.id, 1)}>↓</button>
              {" "}
              <button type="button" className="af-btn" aria-label={`置首 ${candidateLabel(c)}`}
                data-testid={`orch-cand-top-${pool}-${c.id}`}
                disabled={idx === 0} onClick={() => moveToTop(c.id)}>置首</button>
              {" "}
              <button type="button" className="af-btn af-btn--danger"
                data-testid={`orch-cand-remove-${pool}-${c.id}`}
                onClick={() => removeCand(c.id)}>移除</button>
            </li>
          ))}
        </ol>
        <div className="af-conn__row">
          <button type="button" className="af-btn" data-testid="orch-cand-pick"
            onClick={() => setPickerOpen((v) => !v)}>
            {pickerOpen ? "收起选择器" : "从全量目录选择（多选）"}
          </button>
        </div>
        {pickerOpen && (
          <CandidatePicker
            catalog={props.catalog}
            existingKeys={new Set(def.candidates.map((c) => candidateLabel(c)))}
            onConfirm={addPicked}
            onCancel={() => setPickerOpen(false)}
            testPrefix="orch-candpick"
          />
        )}

        <h4 className="af-md__title">路由测试</h4>
        <p className="af-sb__hint af-product__muted">
          模拟（dry-run）零推理；实发测试将产生真实调用（可能计费）——单独触发。
        </p>
        <button type="button" className="af-btn" data-testid={`orch-realtest-${pool}`}
          onClick={() => void runRealTest()}>
          实发测试（1-token，真实调用）
        </button>
        {realTest && (
          <p className="af-sb__hint" data-testid={`orch-realtest-out-${pool}`}>{realTest}</p>
        )}
        <h4 className="af-md__title">dry-run 模拟（三协议）</h4>
        <button type="button" className="af-btn af-btn--primary" data-testid={`orch-dryrun-${pool}`} onClick={props.onDryrun}>
          运行 dry-run
        </button>
        {props.dryrun && (
          <div data-testid={`orch-dryrun-out-${pool}`} className="af-sb__hint">
            <p>openai: {describeRun(openaiRun)}</p>
            <p>anthropic: {describeRun(anthropicRun)}</p>
            <p>responses: {openaiRun ? `同 openai 形选择（openai 形桥语义）——${describeRun(openaiRun)}` : "待运行"}</p>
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
