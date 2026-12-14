// 0.1.30 MP05（#127 D5/D8/D12）：池创建/编辑同一宽面板——基本配置+模型与
// 优先级（MP03 排序口+MP04 选择器）+路由策略（字段级；六预设 MP06 契约后接）
// +接入与测试宿主。写契约（D8）：面板内变更只进草稿，保存一次 CAS PUT；
// 取消零写入且草稿保留；409 冲突保留草稿交父面横幅。空池新建=无来源引导接入。
import { useMemo, useState } from "react";
import {
  candidateFromCatalogKey,
  candidateLabel,
  type PoolCandidate,
  type PoolDef,
  type PoolsCatalog,
} from "../../api/pools";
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
  onCancel: () => void;                            // 取消零写入（草稿由父面保留）
  saving?: boolean;
  testPrefix?: string;
}) {
  const prefix = props.testPrefix ?? "poledit";
  const [def, setDef] = useState<PoolDef>(props.draft.def);
  const [name, setName] = useState(props.draft.name);
  const [pickerOpen, setPickerOpen] = useState(false);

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
            <option value="priority_failover">priority_failover（按当前顺序回退）</option>
            <option value="first_only">first_only（固定首选）</option>
          </select>
        </label>
        <label className="af-sb__hint">
          预设（MP06②：映射到策略/位置/排序，不改网关枚举）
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
            <option value="local_first">本地优先（稳定分组）</option>
            <option value="cloud_first">云端优先（稳定分组）</option>
            <option value="local_only">仅本地</option>
            <option value="cloud_only">仅云端</option>
            <option value="fixed_first">固定首选</option>
          </select>
        </label>
        <label className="af-sb__hint">
          允许位置
          <input className="af-input" style={{ width: 200 }}
            value={def.allowed_locations.join(",")}
            onChange={(e) => patch({ allowed_locations: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })}
            data-testid={`${prefix}-locations`} />
        </label>
        <label className="af-conn__check">
          <input type="checkbox" checked={def.allow_cross_location}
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
        {displayOrder(def.candidates).map((c) => (
          <li key={c.id}>
            <label className="af-conn__check" aria-label={`启停 ${candidateLabel(c)}`}>
              <input type="checkbox" checked={c.enabled !== false}
                onChange={(e) => setDef((d) => ({
                  ...d,
                  candidates: d.candidates.map((x) =>
                    x.id === c.id ? { ...x, enabled: e.target.checked } : x),
                }))}
                data-testid={`${prefix}-cand-toggle-${c.id}`} />
            </label>
            {candidateLabel(c)} · 来源 {c.kind} · p{c.priority}
            {c.enabled === false && (
              <span data-testid={`${prefix}-cand-off-${c.id}`}>【已停用——不参与路由（网关侧排除）】</span>
            )}
            {" "}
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
              onClick={() => removeCand(c.id)}>移除</button>
          </li>
        ))}
        {def.candidates.length === 0 && (
          <li className="af-product__muted" data-testid={`${prefix}-empty`}>
            尚无候选——从目录选择，或先完成接入（云端/本地引擎）再回此补充。
          </li>
        )}
      </ol>
      <div className="af-conn__row">
        <button type="button" className="af-btn" data-testid={`${prefix}-pick`}
          onClick={() => setPickerOpen((v) => !v)}>
          {pickerOpen ? "收起选择器" : "从全量目录选择（多选）"}
        </button>
      </div>
      {pickerOpen && (
        <CandidatePicker
          catalog={props.catalog}
          existingKeys={existingKeys}
          onConfirm={addPicked}
          onCancel={() => setPickerOpen(false)}
          testPrefix={`${prefix}-pick`}
        />
      )}
      <h4 className="af-md__title">接入与测试</h4>
      <p className="af-sb__hint af-product__muted" data-testid={`${prefix}-testnote`}>
        dry-run 模拟与真实测试在保存后于池行/编排抽屉使用（D10：模拟零推理；真实请求单独触发）。
      </p>
      <div className="af-conn__row">
        <button
          type="button" className="af-btn af-btn--primary" data-testid={`${prefix}-save`}
          disabled={props.saving || !nameValid}
          onClick={() => props.onSave(name.trim(), def)}
        >保存（一次提交）</button>
        <button type="button" className="af-btn" data-testid={`${prefix}-cancel`} onClick={props.onCancel}>
          取消（零写入）
        </button>
        <span className="af-sb__hint af-product__muted">草稿保留；保存冲突时草稿不丢（父面横幅对比）。</span>
      </div>
    </div>
  );
}
