// W2 · T-22（AC-22/:42，0.1.61）：按历史项键控的内存态（选中行/展开项）。
// 机制（整体层 W2-2 裁决）：entry 身份存 history.state（浏览器前进后退存续，
// navigate 时打标）；载荷存**模块内存 Map**（reload 清空 → 重载只恢复白名单
// 筛选不恢复选中行，:42；goBack 命中原历史项 → 载荷读回，AC-22）。
// 写路径 replaceState（同页输入纪律 :42）。两词纪律：refetch=数据刷新保 DOM；
// reload=浏览器重载只恢复筛选——本 hook 只服务后者边界（reload 不恢复）。
import { useCallback, useEffect, useState } from "react";

const ENTRY_NS = "afEntry";
const entryPayloads = new Map<string, Record<string, unknown>>();
let entrySeq = 0;
// W3（A3 修订）：导航序号（每 push 项递增，存 history.state.navIdx）——
// Shell 离开守卫「留在此页」按 navIdx 差 history.go 撤销 Back/Forward。
// 初值取自当前项（reload 后模块计数复位但历史项 state 存续——续接不重用）。
let navIdxSeq: number = (() => {
  try {
    const st = window.history.state as Record<string, unknown> | null;
    return typeof st?.navIdx === "number" ? (st.navIdx as number) : 0;
  } catch { return 0; }
})();

function currentEntryId(): string | null {
  const st = window.history.state as Record<string, unknown> | null;
  return typeof st?.[ENTRY_NS] === "string" ? (st[ENTRY_NS] as string) : null;
}

/** navigate 打标用（新历史项登记 entry id）——供 useHashRoute 调用。 */
export function tagNewHistoryEntry(): void {
  const st = window.history.state as Record<string, unknown> | null;
  if (typeof st?.[ENTRY_NS] === "string") return;   // 已有标不覆盖（goBack 回访）
  entrySeq += 1;
  navIdxSeq += 1;
  window.history.replaceState(
    { ...(st ?? {}), [ENTRY_NS]: `e${entrySeq}`, navIdx: navIdxSeq }, "");
}

/** 当前历史项 navIdx（未打标=-1）——Shell 守卫 delta 计算（A3）。 */
export function currentNavIdx(): number {
  const st = window.history.state as Record<string, unknown> | null;
  return typeof st?.navIdx === "number" ? (st.navIdx as number) : -1;
}

/** 测试专用：清空载荷缓存（模拟 reload 后的内存态丢失）。 */
export function resetEntryCacheForTest(): void {
  entryPayloads.clear();
}

export function useEntryState<T>(key: string, initial: T): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(initial);

  useEffect(() => {
    const restore = () => {
      const entryId = currentEntryId();
      const payload = entryId ? entryPayloads.get(entryId) : undefined;
      setValue((payload && key in payload ? payload[key] : initial) as T);
    };
    window.addEventListener("popstate", restore);
    restore();   // mount/back-into：当前历史项有载荷则读回（AC-22 goBack）
    return () => window.removeEventListener("popstate", restore);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const set = useCallback((v: T) => {
    let entryId = currentEntryId();
    if (!entryId) {
      tagNewHistoryEntry();
      entryId = currentEntryId();
    }
    const prev = (entryId && entryPayloads.get(entryId)) ?? {};
    entryPayloads.set(entryId as string, { ...prev, [key]: v });
    setValue(v);
  }, [key]);

  return [value, set];
}
