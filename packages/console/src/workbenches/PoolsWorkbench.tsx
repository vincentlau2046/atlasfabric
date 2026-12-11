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
  dryRunPool,
  fetchPoolsCatalog,
  fetchPoolsStatus,
  fetchPoolsView,
  updatePools,
  type DryRunResult,
  type PoolCandidate,
  type PoolDef,
  type PoolsMutationVerdict,
} from "../api/pools";
import { apiErrorMessage } from "../api/client";
import { buildConnectSnippet } from "./connectSnippets";
import "./workbenches.css";

/** 池内候选 → 目录键投影（local:<model> ｜ cloud:<provider>/<model>）。 */
function candidateKey(c: PoolCandidate): string {
  return c.kind === "local" ? `local:${c.model_name ?? ""}` : `cloud:${c.provider}/${c.model_id ?? ""}`;
}

/** 目录键 → 新候选（与既有池编辑页同构造）。 */
function candidateFromCatalogKey(key: string, id: string, priority: number): PoolCandidate | null {
  const colon = key.indexOf(":");
  const kind = key.slice(0, colon);
  const rest = key.slice(colon + 1);
  if (kind === "local") {
    const model = rest;
    if (!model) return null;
    return { id, priority, kind: "local", model_name: model };
  }
  if (kind === "cloud") {
    const [provider, model] = rest.split("/");
    if (!provider || !model) return null;
    return { id, priority, kind: "cloud", provider, model_id: model };
  }
  return null;
}

function primarySorted(pool: PoolDef): PoolCandidate[] {
  return [...pool.candidates].sort((a, b) => a.priority - b.priority);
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
  const [addSel, setAddSel] = useState<Record<string, string>>({});
  const [dryruns, setDryruns] = useState<Record<string, (DryRunResult | null)[]> | null>(null);

  const pools = poolsQ.data?.pools;
  const names = useMemo(() => (pools ? Object.keys(pools).sort() : []), [pools]);

  const isDegraded = (name: string): boolean => {
    const sel = statusQ.data?.pools[name]?.openai;
    if (!sel) return false;
    const first = sel.ordered[0]?.id;
    return !!sel.error || !sel.chosen || (first != null && sel.chosen.id !== first);
  };

  const visibleNames = names.filter((name) => {
    const pool = pools?.[name];
    if (!pool) return false;
    if (degradedOnly && !isDegraded(name)) return false;
    if (!search.trim()) return true;
    const q = search.trim().toLowerCase();
    if (name.toLowerCase().includes(q)) return true;
    return pool.candidates.some((c) => candidateKey(c).toLowerCase().includes(q));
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

  const batchLocation = (location: "local" | "cloud") => {
    void apply((next) => {
      for (const name of visibleNames) {
        const pool = next[name];
        if (pool) pool.allowed_locations = [location];
      }
    });
  };

  const openDryrun = async (name: string) => {
    const results = await Promise.all([
      dryRunPool(name, "openai").then((r) => r.data).catch(() => null),
      dryRunPool(name, "anthropic").then((r) => r.data).catch(() => null),
    ]);
    setDryruns((prev) => ({ ...(prev ?? {}), [name]: results }));
  };

  const origin = window.location.origin;
  const catalogKeys = useMemo(() => {
    const cat = catalogQ.data;
    return [
      ...(cat?.local ?? []).flatMap((e) => e.models.map((m) => `local:${e.id}/${m}`)),
      ...(cat?.cloud ?? []).flatMap((e) => e.models.map((m) => `cloud:${e.name}/${m}`)),
    ];
  }, [catalogQ.data]);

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
            <button type="button" className="af-btn" data-testid="sb-batch-local" onClick={() => void batchLocation("local")}>批量切本地</button>
            <button type="button" className="af-btn" data-testid="sb-batch-cloud" onClick={() => void batchLocation("cloud")}>批量切云端</button>
          </span>
        </div>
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
              const existingKeys = new Set(pool.candidates.map(candidateKey));
              return (
                <div key={name} className="af-sb__row" data-testid={`sb-row-${name}`}>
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
                          {candidateKey(c)}（现 p{c.priority}）
                        </option>
                      ))}
                      {catalogKeys.filter((k) => !existingKeys.has(k)).map((k) => (
                        <option key={k} value={`cat:${k}`}>{k}（目录新增）</option>
                      ))}
                    </select>
                  </label>
                  <FallbackCell sel={sel} />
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
          catalogKeys={catalogKeys}
          addSel={addSel[drawerPool] ?? ""}
          onAddSel={(v) => setAddSel((prev) => ({ ...prev, [drawerPool]: v }))}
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

/** 行内选择/兜底状态格（主力直达 vs 自动兜底计数）。 */
function FallbackCell({ sel }: { sel: { chosen: { id: string } | null; ordered: { id: string }[]; compatible_count: number } | undefined }) {
  if (!sel) return <span className="af-sb__hint af-product__muted">决策表加载中…</span>;
  if (sel.chosen) {
    const direct = !sel.ordered[0] || sel.chosen.id === sel.ordered[0].id;
    return (
      <span className="af-sb__hint">
        <Badge tone={direct ? "ok" : "warn"}>{direct ? "主力直达" : "自动兜底"}</Badge>
      </span>
    );
  }
  return <span className="af-sb__hint"><Badge tone="crit">无就绪目标</Badge></span>;
}

/** 右侧编排抽屉（双接入复制 / 预设 / 候选编辑 / 三协议 dry-run）。 */
function OrchestrateDrawer(props: {
  pool: string;
  def: PoolDef;
  catalogKeys: string[];
  addSel: string;
  onAddSel: (v: string) => void;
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
  const existing = new Set(def.candidates.map((c) => c.id));

  const reorder = (cid: string, dir: -1 | 1) => {
    void props.onApply((next) => {
      const p = next[pool];
      if (!p) return;
      const cands = [...p.candidates].sort((a, b) => a.priority - b.priority);
      const i = cands.findIndex((c) => c.id === cid);
      const j = i + dir;
      if (i < 0 || j < 0 || j >= cands.length) return;
      [cands[i], cands[j]] = [cands[j], cands[i]];
      p.candidates = cands;
      cands.forEach((c, k) => { c.priority = k + 1; });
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
  const addCand = () => {
    if (!props.addSel) return;
    void props.onApply((next) => {
      const p = next[pool];
      if (!p) return;
      let n = p.candidates.length + 1;
      let id = `cand-${n}`;
      while (existing.has(id)) { n += 1; id = `cand-${n}`; }
      const c = candidateFromCatalogKey(props.addSel, id, p.candidates.length + 1);
      if (c) {
        p.candidates.push(c);
        p.candidates.sort((a, b) => a.priority - b.priority);
        p.candidates.forEach((c2, k) => { c2.priority = k + 1; });
      }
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

  const [openaiRun, anthropicRun] = props.dryrun ?? [null, null];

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
              {candidateKey(c)}（p{c.priority}）{" "}
              <button type="button" className="af-btn" aria-label={`上移 ${candidateKey(c)}`}
                data-testid={`orch-cand-up-${pool}-${c.id}`}
                disabled={idx === 0} onClick={() => reorder(c.id, -1)}>↑</button>
              {" "}
              <button type="button" className="af-btn" aria-label={`下移 ${candidateKey(c)}`}
                data-testid={`orch-cand-down-${pool}-${c.id}`}
                disabled={idx === sorted.length - 1} onClick={() => reorder(c.id, 1)}>↓</button>
              {" "}
              <button type="button" className="af-btn af-btn--danger"
                data-testid={`orch-cand-remove-${pool}-${c.id}`}
                onClick={() => removeCand(c.id)}>移除</button>
            </li>
          ))}
        </ol>
        <div className="af-conn__row">
          <select
            className="af-select"
            data-testid="orch-cand-add-source"
            aria-label="候选来源"
            value={props.addSel}
            onChange={(e) => props.onAddSel(e.target.value)}
          >
            <option value="">从全量目录选择…</option>
            {props.catalogKeys.filter((k) => !def.candidates.some((c) => candidateKey(c) === k))
              .map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
          <button type="button" className="af-btn" data-testid="orch-cand-add" disabled={!props.addSel} onClick={addCand}>
            添加
          </button>
        </div>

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
