// 0.1.30 MP04（#127 D4）：候选选择器共享组件——分来源搜索、多选、已在池中
// 标识、首位/指定位置/默认追加插入；取消零写入（D8），父面草稿天然保留。
// 结果队列的实时预览由父面（持有完整队列）结合 pickKeys+insert 呈现。
import { useMemo, useState } from "react";
import { catalogKeysOf, type PoolsCatalog } from "../../api/pools";

export interface PickerInsert {
  mode: "append" | "first" | "position";
  position: number; // mode=position 时 1 起展示位
}

export function CandidatePicker(props: {
  catalog: PoolsCatalog | undefined;
  /** 已在池中的目录键集合——标注「已在池」，不可重复加入（D4）。 */
  existingKeys: Set<string>;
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

  const toggle = (k: string) => {
    if (props.existingKeys.has(k)) return; // 已在池中不可重复加入（D4）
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
          const inPool = props.existingKeys.has(k);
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
        {visible.length === 0 && <li className="af-product__muted">无匹配候选</li>}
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
        <p className="af-sb__hint af-product__muted" data-testid={`${prefix}-preview`}>
          预览：新增 {picked.length} 项——{insert.mode === "append"
            ? "追加到队尾"
            : insert.mode === "first" ? "插入队列首位" : `插入第 ${insert.position} 位`}（确认前完整队列在父面预览）
        </p>
      )}
      <div className="af-conn__row">
        <button
          type="button" className="af-btn af-btn--primary" disabled={picked.length === 0}
          data-testid={`${prefix}-confirm`}
          onClick={() => props.onConfirm(picked, insert)}
        >加入候选（{picked.length}）</button>
        <button type="button" className="af-btn" data-testid={`${prefix}-cancel`} onClick={props.onCancel}>
          取消
        </button>
        <span className="af-sb__hint af-product__muted">取消零写入；进入选择器前的草稿保留。</span>
      </div>
    </div>
  );
}
