// 块4 T7（R8）：池编辑页——AF 原生池域（/admin/pools*）。
//   池卡（候选序、开关、策略、预算）+ 候选编辑（catalog 选择源）+
//   dry-run 双协议预览 + 409 冲突横幅。全部走块2 同步层（af- 前缀查询键，
//   App 级 useConfigSync 代变更失效；无自建定时器——N9）。
//   写语义（T2 全量替换）：开关/策略/调序/增删候选 = 读当前视图 → 改 →
//   整域 PUT（expected_revision 绑定渲染取的 revision）；409 → 横幅 +
//   重取（不自动重放用户改动——改动静默覆盖违背 CAS 本意）。
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Card } from "@atlaswork/ui-kit";
import {
  candidateComplete,
  candidateFromCatalogKey,
  candidateLabel,
  catalogKeysOf,
  dryRunPool,
  fetchPoolsCatalog,
  fetchPoolsView,
  updatePools,
  type PoolsMutationVerdict,
  type PoolDef,
  type DryRunResult,
} from "../../api/pools";
import { PoolEditorPanel, type PoolEditorDraft } from "../../workbenches/pools/PoolEditorPanel";
import { useConfigSync } from "../../lib/configSync";

export function poolsPageQueryOptions() {
  return {
    pools: { queryKey: ["af-pools"] as const, queryFn: fetchPoolsView },
    catalog: { queryKey: ["af-pools-catalog"] as const, queryFn: fetchPoolsCatalog },
  };
}

export function PoolsPage() {
  const sync = useConfigSync();
  const qc = useQueryClient();
  const opts = poolsPageQueryOptions();
  const poolsQ = useQuery(opts.pools);
  const catalogQ = useQuery(opts.catalog);
  const [verdict, setVerdict] = useState<PoolsMutationVerdict | null>(null);
  const [dryruns, setDryruns] = useState<Record<string, (DryRunResult | null)[]>>({});
  const [addSel, setAddSel] = useState<Record<string, string>>({});
  // 0.1.30 MP05：创建/编辑同一宽面板——草稿在面板外保留（取消/冲突零丢失）
  const [editor, setEditor] = useState<PoolEditorDraft | null>(null);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["af-pools"] });
  };

  /** 全量 CAS 应用：next = 视图池表的结构化副本经 mutate 后的下一态。 */
  const apply = async (mutate: (pools: Record<string, PoolDef>) => void) => {
    if (!poolsQ.data) return;
    const next: Record<string, PoolDef> = JSON.parse(JSON.stringify(poolsQ.data.pools));
    mutate(next);
    const v = await updatePools(next as unknown as Record<string, unknown>,
                                poolsQ.data.revision);
    setVerdict(v);
    if (v.kind === "ok") refresh();
    if (v.kind === "conflict") refresh();
  };

  const toggle = (name: string) =>
    apply((pools) => { pools[name].enabled = !pools[name].enabled; });

  const setStrategy = (name: string, strategy: PoolDef["strategy"]) =>
    apply((pools) => { pools[name].strategy = strategy; });

  /** 调序：按当前展示序重排后重编 priority 1..n（池内唯一、升序契约）。 */
  const reorder = (name: string, cid: string, dir: -1 | 1) =>
    apply((pools) => {
      const cands = pools[name].candidates;
      const i = cands.findIndex((c) => c.id === cid);
      const j = i + dir;
      if (i < 0 || j < 0 || j >= cands.length) return;
      [cands[i], cands[j]] = [cands[j], cands[i]];
      cands.forEach((c, k) => { c.priority = k + 1; });
    });

  const removeCandidate = (name: string, cid: string) =>
    apply((pools) => {
      const cands = pools[name].candidates.filter((c) => c.id !== cid);
      cands.forEach((c, k) => { c.priority = k + 1; });
      pools[name].candidates = cands;
    });

  const addCandidate = (name: string) => {
    const key = addSel[name];
    if (!key) return;
    void apply((pools) => {
      const cands = pools[name].candidates;
      const existing = new Set(cands.map((c) => c.id));
      let n = cands.length + 1;
      let id = `cand-${n}`;
      while (existing.has(id)) { n += 1; id = `cand-${n}`; }
      const c = candidateFromCatalogKey(key, id, cands.length + 1);
      if (c) cands.push(c);
    });
  };

  const dryrun = async (name: string) => {
    const results = await Promise.all([
      dryRunPool(name, "openai").then((r) => r.data).catch(() => null),
      dryRunPool(name, "anthropic").then((r) => r.data).catch(() => null),
    ]);
    setDryruns((prev) => ({ ...prev, [name]: results }));
  };

  const pools = poolsQ.data?.pools;
  const names = pools ? Object.keys(pools).sort() : [];

  /** MP05（D8）：保存=一次 CAS PUT（创建加键/编辑换 def）；冲突保草稿。 */
  const saveEditor = async (draft: PoolEditorDraft) => {
    if (!poolsQ.data) return;
    const nextPools: Record<string, PoolDef> = JSON.parse(JSON.stringify(poolsQ.data.pools));
    const key = draft.isNew
      ? (draft.name.startsWith("fabric-") ? draft.name : `fabric-${draft.name}`)
      : draft.name;
    if (draft.isNew) nextPools[key] = draft.def;
    else nextPools[draft.name] = draft.def;
    const v = await updatePools(nextPools as unknown as Record<string, unknown>, poolsQ.data.revision);
    setVerdict(v);
    if (v.kind === "ok") {
      setEditor(null);
      refresh();
    }
    // conflict/invalid：草稿保留在 editor（D8——失败保留草稿，冲突提示对比）
  };

  return (
    <Card title="模型池">
      {editor && (
        <div data-testid="pools-editor" style={{ marginBottom: 16 }}>
          <PoolEditorPanel
            draft={editor}
            catalog={catalogQ.data}
            saving={false}
            onSave={(name, def) => void saveEditor({ ...editor, name, def })}
            onCancel={() => setEditor(null)}
          />
        </div>
      )}
      {sync.stale && (
        <p className="af-product__muted" role="alert">
          连接网关失败——池配置可能已过期；恢复后自动追平。
        </p>
      )}
      {verdict?.kind === "conflict" && (
        <p className="af-product__muted" data-testid="pools-conflict-banner" role="alert">
          配置冲突：他端已更新（当前 revision {verdict.currentRevision ?? "未知"}）——已刷新视图，请重做改动。
        </p>
      )}
      {verdict?.kind === "invalid" && (
        <p className="af-product__muted" role="alert">
          校验拒绝：{verdict.issues.join("；") || verdict.error}
        </p>
      )}
      {verdict?.kind === "failed" && (
        <p className="af-product__muted" role="alert">写入失败：{verdict.error}</p>
      )}
      {verdict?.kind === "network" && (
        <p className="af-product__muted" role="alert">网络错误：{verdict.message}</p>
      )}
      {poolsQ.isError ? (
        <p className="af-product__muted" role="alert">读取池配置失败（/admin/pools）</p>
      ) : poolsQ.isPending ? (
        <p className="af-product__muted">加载中…</p>
      ) : names.length === 0 ? (
        <div>
          <p className="af-product__muted">
            尚无模型池——可直接新建，或经导入建立。
          </p>
          <button type="button" className="af-btn af-btn--primary" data-testid="pools-create"
            onClick={() => setEditor({
              name: "fabric-", isNew: true,
              def: {
                enabled: true, strategy: "priority_failover",
                allowed_locations: ["cloud"], allow_cross_location: false,
                max_attempts: 3, deadline_ms: 60000, candidates: [],
              },
            })}>新建模型池</button>
          <p className="af-product__muted">无候选来源时先完成接入（云端/本地引擎）再回此补充。</p>
        </div>
      ) : (
        names.map((name) => {
          const pool = pools?.[name];
          if (!pool) return null;
          const sorted = [...pool.candidates].sort((a, b) => a.priority - b.priority);
          const dr = dryruns[name];
          const catKeys = catalogKeysOf(catalogQ.data);
          return (
            <div key={name} data-testid={`pool-card-${name}`}>
              <h3 data-testid={`pool-name-${name}`}>
                {name}
                <button type="button" className="af-btn" data-testid={`pool-edit-${name}`}
                  onClick={() => setEditor({
                    name, isNew: false,
                    def: JSON.parse(JSON.stringify(pool)) as PoolDef,
                  })}>编辑</button>
              </h3>
              <label>
                <input
                  type="checkbox"
                  checked={pool.enabled}
                  onChange={() => void toggle(name)}
                  data-testid={`pool-toggle-${name}`}
                />
                启用
              </label>
              <span data-testid={`pool-strategy-${name}`}>策略 {pool.strategy}</span>
              <select
                value={pool.strategy}
                onChange={(e) => void setStrategy(name, e.target.value as PoolDef["strategy"])}
                aria-label={`策略选择 ${name}`}
              >
                <option value="priority_failover">priority_failover</option>
                <option value="first_only">first_only</option>
              </select>
              <span data-testid={`pool-budget-${name}`}>
                预算 max_attempts={pool.max_attempts} deadline_ms={pool.deadline_ms ?? 60000}
              </span>
              <ol data-testid={`pool-candidates-${name}`}>
                {sorted.map((c, idx) => (
                  <li key={c.id}>
                    {candidateLabel(c)} (p{c.priority})
                    {!candidateComplete(c) && (
                      <span data-testid={`cand-missing-${name}-${c.id}`}>【候选缺失】</span>
                    )}
                    <button
                      type="button"
                      disabled={idx === 0}
                      onClick={() => void reorder(name, c.id, -1)}
                      data-testid={`cand-up-${name}-${c.id}`}
                    >▲</button>
                    <button
                      type="button"
                      disabled={idx === sorted.length - 1}
                      onClick={() => void reorder(name, c.id, 1)}
                      data-testid={`cand-down-${name}-${c.id}`}
                    >▼</button>
                    <button
                      type="button"
                      onClick={() => void removeCandidate(name, c.id)}
                      data-testid={`cand-remove-${name}-${c.id}`}
                    >移除</button>
                  </li>
                ))}
              </ol>
              <select
                value={addSel[name] ?? ""}
                onChange={(e) => setAddSel((prev) => ({ ...prev, [name]: e.target.value }))}
                aria-label={`候选来源 ${name}`}
                data-testid={`cand-add-source-${name}`}
              >
                <option value="" disabled>从 catalog 选择候选…</option>
                {catKeys.map((k) => <option key={k} value={k}>{k}</option>)}
              </select>
              <button
                type="button"
                onClick={() => addCandidate(name)}
                data-testid={`cand-add-${name}`}
              >添加候选</button>
              <button
                type="button"
                onClick={() => void dryrun(name)}
                data-testid={`pool-dryrun-${name}`}
              >dry-run 预览</button>
              {dr && (
                <div data-testid={`pool-dryrun-result-${name}`}>
                  {dr.map((r, i) => r && (
                    <p key={i}>
                      {i === 0 ? "openai" : "anthropic"}:
                      {r.error ? ` ${r.error}` : ` chosen=${r.chosen?.id ?? "无"}`}
                      {r.decisions.map((d) =>
                        ` | ${d.candidate_id}:${d.reason}`).join("")}
                    </p>
                  ))}
                </div>
              )}
            </div>
          );
        })
      )}
    </Card>
  );
}
