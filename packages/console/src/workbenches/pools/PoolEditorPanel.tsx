// 0.1.30 MP05（#127 D5/D8/D12）：池创建/编辑同一宽面板——基本配置+模型与
// 优先级（MP03 排序口+MP04 选择器）+路由策略（字段级；六预设 MP06 契约后接）
// +接入与测试宿主。写契约（D8）：面板内变更只进草稿，保存一次 CAS PUT；
// 取消零写入且草稿保留；409 冲突保留草稿交父面横幅。空池新建=无来源引导接入。
import { useEffect, useId, useMemo, useState } from "react";
import {
  candidateFromCatalogKey,
  candidateLabel,
  type PoolCandidate,
  type PoolDef,
  type PoolsCatalog,
} from "../../api/pools";
import { setRouteDirty } from "../../lib/dirtyForm";
import { displayOrder, moveIfChanged, type MoveOp } from "./reorder";
import { CandidatePicker, type PickerInsert } from "./CandidatePicker";

export type PoolEditorDraft = {
  name: string;          // 创建时可改；编辑态恒定（池名稳定，D12）
  isNew: boolean;
  def: PoolDef;
};

export function PoolEditorPanel(props: {
  draft: PoolEditorDraft;
  catalog: PoolsCatalog | undefined;
  onSave: (name: string, def: PoolDef) => void;   // 父面执行 CAS（单次 PUT）
  /** Q10 T1（0.1.45 工单 39cc）：空池删除——仅编辑态由父面传入；父面执行
   * CAS 全量替换（pools 集去该池）。409 冲突保留抽屉（父面裁决）。 */
  onDelete?: () => void;
  onCancel: () => void;                            // 取消零写入（草稿由父面保留）
  saving?: boolean;
  error?: string;
  testPrefix?: string;
}) {
  const prefix = props.testPrefix ?? "poledit";
  const [def, setDef] = useState<PoolDef>(() => structuredClone(props.draft.def));
  const [name, setName] = useState(props.draft.name);
  const [pickerOpen, setPickerOpen] = useState(false);
  const dirtyKey = useId();
  const dirty = props.saving || name !== props.draft.name
    || JSON.stringify(def) !== JSON.stringify(props.draft.def);
  useEffect(() => {
    setRouteDirty("pools", dirtyKey, Boolean(dirty));
    return () => setRouteDirty("pools", dirtyKey, false);
  }, [dirty, dirtyKey]);

  const existingKeys = useMemo(() => new Set(displayOrder(def.candidates).map(candidateLabel)), [def.candidates]);

  const patch = (over: Partial<PoolDef>) => setDef((d) => ({ ...d, ...over }));

  const reorderCand = (op: MoveOp) => {
    setDef((d) => {
      const moved = moveIfChanged(d.candidates, op);
      return moved ? { ...d, candidates: moved } : d;
    });
  };

  const removeCand = (id: string) => {
    setDef((d) => {
      const cands = displayOrder(d.candidates).filter((c) => c.id !== id);
      cands.forEach((c, k) => { c.priority = k + 1; });
      return { ...d, candidates: cands };
    });
  };

  const addPicked = (keys: string[], insert: PickerInsert) => {
    setDef((d) => {
      const built = keys
        .map((k, i) => candidateFromCatalogKey(k, `cand-new-${Date.now()}-${i}`, 0))
        .filter((x): x is PoolCandidate => x !== null);
      const ordered = displayOrder(d.candidates);
      const at = insert.mode === "append" ? ordered.length
        : insert.mode === "first" ? 0
        : Math.min(Math.max(insert.position, 1), ordered.length + 1) - 1;
      const next = [...ordered.slice(0, at), ...built, ...ordered.slice(at)];
      next.forEach((c, k) => { c.priority = k + 1; });
      return { ...d, candidates: next };
    });
    setPickerOpen(false);
  };

  const nameValid = props.draft.isNew
    ? /^fabric-[a-z0-9][a-z0-9-]*$/.test(name.trim()) || /^[a-z0-9][a-z0-9-]*$/.test(name.trim())
    : true;

  return (
    <div data-testid={prefix} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <h3 className="af-md__title">{props.draft.isNew ? "新建模型池" : `编辑 ${props.draft.name}`}</h3>
      {props.draft.isNew && (
        <label className="af-sb__hint">
          池名（调用名；建议 fabric- 前缀）
          <input
            className="af-input" value={name}
            onChange={(e) => setName(e.target.value)}
            data-testid={`${prefix}-name`}
          />
          {!nameValid && (
            <span role="alert" data-testid={`${prefix}-name-invalid`}>命名不合法（小写字母/数字/连字符）</span>
          )}
        </label>
      )}
      <div className="af-conn__row">
        <label className="af-conn__check">
          <input type="checkbox" checked={def.enabled}
            onChange={(e) => patch({ enabled: e.target.checked })}
            data-testid={`${prefix}-enabled`} />
          启用
        </label>
        <label className="af-sb__hint">
          策略
          <select className="af-select" value={def.strategy}
            onChange={(e) => patch({ strategy: e.target.value as PoolDef["strategy"] })}
            data-testid={`${prefix}-strategy`}>
            <option value="priority_failover">按顺序回退</option>
            <option value="first_only">固定首选</option>
          </select>
        </label>
        <label className="af-sb__hint">
          快速预设
          <select className="af-select" value="" onChange={(e) => {
            const preset = e.target.value;
            if (!preset) return;
            setDef((d) => {
              const ordered = displayOrder(d.candidates);
              const locals = ordered.filter((c) => c.kind === "local");
              const remotes = ordered.filter((c) => c.kind !== "local");
              const group = (head: PoolCandidate[], tail: PoolCandidate[]) =>
                [...head, ...tail].map((c, k) => ({ ...c, priority: k + 1 }));
              switch (preset) {
                case "fallback_order":
                  return { ...d, strategy: "priority_failover" as const };
                case "local_first":
                  return { ...d, strategy: "priority_failover" as const,
                           allowed_locations: ["local", "cloud"], allow_cross_location: true,
                           candidates: group(locals, remotes) };
                case "cloud_first":
                  return { ...d, strategy: "priority_failover" as const,
                           allowed_locations: ["local", "cloud"], allow_cross_location: true,
                           candidates: group(remotes, locals) };
                case "local_only":
                  return { ...d, allowed_locations: ["local"], allow_cross_location: false };
                case "cloud_only":
                  return { ...d, allowed_locations: ["cloud"], allow_cross_location: false };
                case "fixed_first":
                  return { ...d, strategy: "first_only" as const };
                default:
                  return d;
              }
            });
          }} data-testid={`${prefix}-preset`}>
            <option value="">选择预设…</option>
            <option value="fallback_order">按当前顺序回退</option>
            <option value="local_first">本地优先</option>
            <option value="cloud_first">云端优先</option>
            <option value="local_only">仅本地</option>
            <option value="cloud_only">仅云端</option>
            <option value="fixed_first">固定首选</option>
          </select>
        </label>
        <label className="af-sb__hint">
          允许来源
          <select className="af-select" value={def.allowed_locations.length === 2 ? "both" : def.allowed_locations[0]}
            onChange={(e) => patch(e.target.value === "both" ? { allowed_locations: ["local","cloud"] }
              : { allowed_locations: [e.target.value], allow_cross_location: false })}
            data-testid={`${prefix}-locations`}>
            <option value="both">本地和云端</option>
            <option value="local">仅本地</option>
            <option value="cloud">仅云端</option>
          </select>
        </label>
        <label className="af-conn__check">
          <input type="checkbox" disabled={def.allowed_locations.length < 2} checked={def.allow_cross_location}
            onChange={(e) => patch({ allow_cross_location: e.target.checked })}
            data-testid={`${prefix}-cross`} />
          跨来源回退
        </label>
      </div>
      <div className="af-conn__row">
        <label className="af-sb__hint">
          尝试次数（1–10）
          <input className="af-input" style={{ width: 90 }} type="number" min={1} max={10}
            value={def.max_attempts}
            onChange={(e) => patch({ max_attempts: Math.min(Math.max(Number(e.target.value) || 1, 1), 10) })}
            data-testid={`${prefix}-attempts`} />
        </label>
        <label className="af-sb__hint">
          总超时 ms（1000–300000）
          <input className="af-input" style={{ width: 130 }} type="number" min={1000} max={300000} step={1000}
            value={def.deadline_ms ?? 60000}
            onChange={(e) => patch({ deadline_ms: Math.min(Math.max(Number(e.target.value) || 60000, 1000), 300000) })}
            data-testid={`${prefix}-deadline`} />
        </label>
      </div>
      <h4 className="af-md__title">模型与优先级（{displayOrder(def.candidates).length}）</h4>
      <ol data-testid={`${prefix}-candidates`}>
        {displayOrder(def.candidates).map((c, index) => (
          <li key={c.id} className="edit-model"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              reorderCand({ kind: "to", id: e.dataTransfer.getData("application/x-pool-candidate"), position: index + 1 });
            }}>
            <span draggable onDragStart={(e) => e.dataTransfer.setData("application/x-pool-candidate", c.id)}
              title="拖动排序" className="pool-grip">⠿</span>
            <select className="af-select" aria-label={`位置 ${candidateLabel(c)}`} value={index + 1}
              onChange={(e) => reorderCand({ kind: "to", id: c.id, position: Number(e.target.value) })}>
              {def.candidates.map((_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}
            </select>
            <label className="af-conn__check" aria-label={`启停 ${candidateLabel(c)}`}>
              <input type="checkbox" checked={c.enabled !== false}
                onChange={(e) => setDef((d) => ({
                  ...d,
                  candidates: d.candidates.map((x) =>
                    x.id === c.id ? { ...x, enabled: e.target.checked } : x),
                }))}
                data-testid={`${prefix}-cand-toggle-${c.id}`} />
            </label>
            <span className="edit-label">{candidateLabel(c)}
            {c.enabled === false && (
              <span data-testid={`${prefix}-cand-off-${c.id}`}> · 已停用</span>
            )}
            </span>
            <div className="pool-moves">
            <button type="button" className="af-btn" aria-label={`上移 ${candidateLabel(c)}`}
              data-testid={`${prefix}-cand-up-${c.id}`}
              onClick={() => reorderCand({ kind: "up", id: c.id })}>↑</button>
            <button type="button" className="af-btn" aria-label={`下移 ${candidateLabel(c)}`}
              data-testid={`${prefix}-cand-down-${c.id}`}
              onClick={() => reorderCand({ kind: "down", id: c.id })}>↓</button>
            <button type="button" className="af-btn" aria-label={`置首 ${candidateLabel(c)}`}
              data-testid={`${prefix}-cand-top-${c.id}`}
              onClick={() => reorderCand({ kind: "top", id: c.id })}>置首</button>
            <button type="button" className="af-btn af-btn--danger" data-testid={`${prefix}-cand-remove-${c.id}`}
              onClick={() => removeCand(c.id)}>移除</button></div>
          </li>
        ))}
        {def.candidates.length === 0 && (
          <li className="af-product__muted" data-testid={`${prefix}-empty`}>
            点击「添加模型」从目录选择。目录为空时，请先在云端接入或本地推理中添加来源。
          </li>
        )}
      </ol>
      <div className="af-conn__row">
        <button type="button" className="af-btn" data-testid={`${prefix}-pick`}
          onClick={() => setPickerOpen((v) => !v)}>
          {pickerOpen ? "收起选择器" : "添加模型"}
        </button>
      </div>
      {!def.allow_cross_location
        && def.candidates.some((c) => c.enabled !== false && c.kind === "local")
        && def.candidates.some((c) => c.enabled !== false && c.kind !== "local") && (
        <p className="af-sb__hint af-product__muted" data-testid={`${prefix}-cross-hint`}>
          提示：当前池同时包含本地与远端候选但未开启「跨来源回退」；本地模型停机时不会自动回退到云端，如需停机自动兜底请勾选上方「跨来源回退」或改用「本地优先」预设。
        </p>
      )}
      {pickerOpen && (
        <CandidatePicker
          catalog={props.catalog}
          existingKeys={existingKeys}
          currentOrder={displayOrder(def.candidates).map(candidateLabel)}
          onConfirm={addPicked}
          onCancel={() => setPickerOpen(false)}
          testPrefix={`${prefix}-pick`}
        />
      )}
      <h4 className="af-md__title">接入与测试</h4>
      <p className="af-sb__hint af-product__muted" data-testid={`${prefix}-testnote`}>
        保存后可从「接入与测试」模拟路由。真实调用可能产生费用。
      </p>
      <div className="af-conn__row edit-footer">
        {props.error && <span role="alert">{props.error}</span>}
        <button
          type="button" className="af-btn af-btn--primary" data-testid={`${prefix}-save`}
          disabled={props.saving || !nameValid || pickerOpen}
          onClick={() => props.onSave(name.trim(), def)}
        >保存更改</button>
        <button type="button" className="af-btn" data-testid={`${prefix}-cancel`} disabled={props.saving} onClick={props.onCancel}>
          取消
        </button>
        {props.onDelete && !props.draft.isNew && (
          <button
            type="button"
            className="af-btn af-btn--danger"
            data-testid={`${prefix}-delete`}
            disabled={props.saving || def.candidates.length > 0}
            title={def.candidates.length > 0 ? "请先清空候选模型后再删除" : undefined}
            onClick={() => {
              if (def.candidates.length > 0) return;
              if (!window.confirm(`确认删除路由池 ${props.draft.name}？删除后经该池的请求将不再可路由。`)) return;
              props.onDelete?.();
            }}
          >删除路由池</button>
        )}
        <span className="af-sb__hint af-product__muted">保存前不会影响正在使用的配置。</span>
      </div>
    </div>
  );
}
