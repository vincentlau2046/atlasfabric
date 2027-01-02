// 0.1.30 MP04（#127 D4）：候选选择器共享组件——分来源搜索、多选、已在池中
// 标识、首位/指定位置/默认追加插入；取消零写入（D8），父面草稿天然保留。
// 结果队列的实时预览由父面（持有完整队列）结合 pickKeys+insert 呈现。
import { useMemo, useState } from "react";
import { candidateFromCatalogKey, candidateLabel, catalogKeysOf, type PoolsCatalog } from "../../api/pools";

export interface PickerInsert {
  mode: "append" | "first" | "position";
  position: number; // mode=position 时 1 起展示位
}

export function CandidatePicker(props: {
  catalog: PoolsCatalog | undefined;
  /** 已在池中的目录键集合——标注「已在池」，不可重复加入（D4）。 */
  existingKeys: Set<string>;
  currentOrder?: string[];
  onConfirm: (keys: string[], insert: PickerInsert) => void;
  onCancel: () => void;
  testPrefix?: string;
}) {
  const prefix = props.testPrefix ?? "candpick";
  const keys = useMemo(() => catalogKeysOf(props.catalog), [props.catalog]);
  const [source, setSource] = useState<"local" | "cloud" | "profile">("cloud");
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [insert, setInsert] = useState<PickerInsert>({ mode: "append", position: 1 });
  const [posText, setPosText] = useState("1"); // 输入草稿（空串不回弹——避免 ||1 与键入打架）

  const sourceKeys = keys.filter((k) => k.startsWith(`${source}:`));
  const visible = query.trim()
    ? sourceKeys.filter((k) => k.toLowerCase().includes(query.trim().toLowerCase()))
    : sourceKeys;

  const order = props.currentOrder ?? Array.from(props.existingKeys);
  const at = insert.mode === "append" ? order.length : insert.mode === "first" ? 0 : insert.position - 1;
  const preview = [...order.slice(0, at), ...picked, ...order.slice(at)];
  const valid = insert.mode !== "position" || (Number.isInteger(Number(posText)) && Number(posText) >= 1
    && Number(posText) <= order.length + 1);
  const alreadyAdded = (key: string) => {
    const candidate = candidateFromCatalogKey(key, "preview", 1);
    return props.existingKeys.has(key) || (!!candidate && props.existingKeys.has(candidateLabel(candidate)));
  };
  const toggle = (k: string) => {
    if (alreadyAdded(k)) return; // 已在池中不可重复加入（D4）
    setPicked((prev) => (prev.includes(k) ? prev.filter((x) => x !== k) : [...prev, k]));
  };

  return (
    <div data-testid={prefix} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="af-conn__row">
        {(["local", "cloud", "profile"] as const).map((s) => (
          <label key={s} className="af-conn__check">
            <input
              type="radio"
              name={`${prefix}-source`}
              checked={source === s}
              onChange={() => setSource(s)}
              data-testid={`${prefix}-src-${s}`}
            />
            {s === "local" ? "本地" : s === "cloud" ? "云端" : "远程上游"}
          </label>
        ))}
        <input
          className="af-input"
          style={{ width: 180 }}
          placeholder="搜索模型…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          data-testid={`${prefix}-search`}
        />
      </div>
      <ul data-testid={`${prefix}-list`} style={{ maxHeight: 220, overflowY: "auto", margin: 0, paddingLeft: 16 }}>
        {visible.map((k) => {
          const inPool = alreadyAdded(k);
          return (
            <li key={k}>
              <label className="af-conn__check">
                <input
                  type="checkbox"
                  checked={picked.includes(k)}
                  disabled={inPool}
                  onChange={() => toggle(k)}
                  data-testid={`${prefix}-item-${k}`}
                />
                {k}
                {inPool && <span data-testid={`${prefix}-inpool-${k}`}>（已在池中）</span>}
              </label>
            </li>
          );
        })}
        {visible.length === 0 && (
          <li className="af-product__muted" data-testid={`${prefix}-empty-hint`}>
            {source === "local" && sourceKeys.length === 0
              ? "暂无可编排的本地模型——请先在「本地推理」中为适合 Coding Agent 的 LLM 引擎勾选「纳入模型池管理」（无需启动上线）。"
              : "无匹配候选"}
          </li>
        )}
      </ul>
      <div className="af-conn__row">
        <span className="af-sb__hint af-product__muted">插入位置</span>
        <select
          className="af-select"
          value={insert.mode}
          onChange={(e) => setInsert((prev) => ({
            ...prev, mode: e.target.value as PickerInsert["mode"],
          }))}
          data-testid={`${prefix}-insert-mode`}
        >
          <option value="append">默认追加</option>
          <option value="first">首位</option>
          <option value="position">指定位置</option>
        </select>
        {insert.mode === "position" && (
          <input
            className="af-input" style={{ width: 80 }} type="number" min={1}
            aria-label="插入位置（1 起）"
            value={posText}
            onChange={(e) => {
              setPosText(e.target.value);
              const n = Number(e.target.value);
              if (Number.isFinite(n) && n >= 1) {
                setInsert((prev) => ({ ...prev, position: n }));
              }
            }}
            data-testid={`${prefix}-insert-pos`}
          />
        )}
      </div>
      {picked.length > 0 && (
        <div className="af-sb__hint" data-testid={`${prefix}-preview`} aria-live="polite">
          {valid ? <>
            调整后顺序 · 新增 {picked.length} 项
            <ol>{preview.map((key, index) => (
              <li key={index}>{index >= at && index < at + picked.length ? <strong>{key} · 新增</strong> : key}</li>
            ))}</ol>
          </> : <span role="alert">请输入 1 到 {order.length + 1} 之间的整数</span>}
        </div>
      )}
      <div className="af-conn__row">
        <button
          type="button" className="af-btn af-btn--primary" disabled={picked.length === 0 || !valid}
          data-testid={`${prefix}-confirm`}
          onClick={() => props.onConfirm(picked, insert)}
        >加入候选（{picked.length}）</button>
        <button type="button" className="af-btn" data-testid={`${prefix}-cancel`} onClick={props.onCancel}>
          取消
        </button>
        <span className="af-sb__hint af-product__muted">取消选择不会修改队列。</span>
      </div>
    </div>
  );
}
