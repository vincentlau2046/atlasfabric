// 0.1.30 MP03（#127 D3/D12）：共享排序单写口——首页调整/创建/编辑/新增预览
// 四入口共用；拖拽、触摸、上下移、指定位置、首选与末位全部归一到 moveCandidate。
// D12 语义：只读与未实际改变顺序的操作不重编优先级（保留历史稀疏 priority）；
// 仅在顺序实际变化时按展示序重编 1..n。
import type { PoolCandidate } from "../../api/pools";

export type MoveOp =
  | { kind: "up"; id: string }
  | { kind: "down"; id: string }
  | { kind: "top"; id: string }
  | { kind: "bottom"; id: string }
  | { kind: "to"; id: string; position: number }; // position=1 起的展示位

/** 展示序（priority 升序，稳定）。 */
export function displayOrder(cands: PoolCandidate[]): PoolCandidate[] {
  return [...cands].sort((a, b) => a.priority - b.priority);
}

/** 按 op 移动后的**新数组**（不动原数组）；顺序未变时返回同序浅拷贝且不重编。 */
export function moveCandidate(cands: PoolCandidate[], op: MoveOp): PoolCandidate[] {
  const ordered = displayOrder(cands);
  const i = ordered.findIndex((c) => c.id === op.id);
  if (i < 0) return ordered;
  let j: number;
  switch (op.kind) {
    case "up": j = i - 1; break;
    case "down": j = i + 1; break;
    case "top": j = 0; break;
    case "bottom": j = ordered.length - 1; break;
    case "to": {
      j = Math.min(Math.max(op.position, 1), ordered.length) - 1; // 1 起展示位 → 0 起下标
      break;
    }
  }
  if (j === i || j < 0 || j >= ordered.length) return ordered; // 无实际变化 → 不重编（D12）
  const next = [...ordered];
  const [moved] = next.splice(i, 1);
  next.splice(j, 0, moved);
  return renumber(next);
}

/** 顺序实际变化后的重编（1..n，池内唯一）。 */
export function renumber(ordered: PoolCandidate[]): PoolCandidate[] {
  return ordered.map((c, k) => (c.priority === k + 1 ? c : { ...c, priority: k + 1 }));
}

/** 稀疏优先级校验（D12）：供保存前核对——展示序连续即可保存，原始稀疏值保留。 */
export function prioritiesContiguous(ordered: PoolCandidate[]): boolean {
  return ordered.every((c, k) => c.priority === k + 1);
}

/** 无实际变化 → null（调用方免 PUT——D8 未操作不写/D12 不重编）。 */
export function moveIfChanged(cands: PoolCandidate[], op: MoveOp): PoolCandidate[] | null {
  const before = displayOrder(cands).map((c) => c.id).join("|");
  const after = moveCandidate(cands, op);
  return displayOrder(after).map((c) => c.id).join("|") === before ? null : after;
}
