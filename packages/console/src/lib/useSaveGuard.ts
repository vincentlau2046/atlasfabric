// W3（FR-23/T-23）保存守卫共享件——只做三事，不含冲突裁决：
// ① 同步模块级注册表锁（对象×操作互斥键表见 w3-actions-design.md §1.1）。
//    React 18 事件批处理下 state 闭包同 tick 读旧值——锁必须同步置位/释放
//    （评审 W3-P3）；且**跨挂载存活**：锁计数与待核验态存模块级 Map 注册表
//    （评审补充口径③——组件内 ref 会在非脏切页卸载后丢锁，切回可重提）。
// ② 网络结果待核验状态机：fetch reject/显式超时/HTTP 5xx → 按基线
//    revision+预期字段值（或 fingerprint+dirty 字段值）只读读回四分类：
//    applied/unchanged/other_changes/unconfirmed；读回失败=unconfirmed
//    不冒充任何已确认态；核验未完成锁不放（评审 W3-P4）。
// ③ 红线：断线恢复后禁止自动重放任何写请求——重提必须用户手动再点保存
//    （hook 不提供任何重发原语；读回只读）。
// 冲突面：Settings 冲突状态机权威在 lib/configSync.ts（compare/rebase/
// discard，本件不触碰）；Local/Cloud 消费本件锁+待核验，冲突呈现与动作
// （重锚/弃稿/展差异，均不自动重发）在各工作台落地（评审 W3-P2）。
import { useCallback, useSyncExternalStore } from "react";

export type VerifyOutcome = "applied" | "unchanged" | "other_changes" | "unconfirmed";

export interface VerifyState {
  outcome: VerifyOutcome;
  /** 人类可读上下文（哪个写、何时核验）——呈现层直用。 */
  detail: string;
}

/** 模块级注册表：锁计数 + 按锁键的待核验态（跨挂载存活）。 */
const lockCounts = new Map<string, number>();
const verifyByKey = new Map<string, VerifyState>();
const listeners = new Set<() => void>();
let version = 0;
function emit(): void {
  version += 1;
  for (const l of listeners) l();
}
function subscribeGuards(l: () => void): () => void {
  listeners.add(l);
  return () => { listeners.delete(l); };
}
function snapshotVersion(): number {
  return version;
}

/** 测试隔离：清空注册表（锁与待核验均为模块级，跨用例存活——先例
 *  resetEntryCacheForTest）。生产代码禁用。 */
export function resetGuardsForTest(): void {
  lockCounts.clear();
  verifyByKey.clear();
  emit();
}

export interface UseSaveGuard {
  /** 同步锁：同 tick 重复 acquire 同键返回 false（双击守门的根）。 */
  acquire(key: string): boolean;
  release(key: string): void;
  /** 实时读注册表（含其他挂载/已卸载实例持的锁）。 */
  isLocked(key: string): boolean;
  /** 按锁键读待核验态（跨挂载恢复禁用/横幅的依据）。 */
  verifyOf(key: string): VerifyState | null;
  /** 进入待核验并执行只读读回；readback 抛错→unconfirmed。返回 outcome。 */
  verifyWrite(key: string, label: string, readback: () => Promise<VerifyOutcome>): Promise<VerifyOutcome>;
  /** 清待核验态（用户「重新核对」得到确定结果后/放弃待核验面时）。 */
  clearVerify(key: string): void;
}

export function useSaveGuard(): UseSaveGuard {
  // 注册表任意变更触发本实例重渲（含他实例/跨挂载的变更）
  useSyncExternalStore(subscribeGuards, snapshotVersion, snapshotVersion);
  const acquire = useCallback((key: string): boolean => {
    if ((lockCounts.get(key) ?? 0) > 0) return false;
    lockCounts.set(key, 1);
    emit();
    return true;
  }, []);

  const release = useCallback((key: string): void => {
    const n = lockCounts.get(key) ?? 0;
    if (n <= 1) lockCounts.delete(key);
    else lockCounts.set(key, n - 1);
    emit();
  }, []);

  const isLocked = useCallback((key: string): boolean => (lockCounts.get(key) ?? 0) > 0, []);

  const verifyOf = useCallback((key: string): VerifyState | null => verifyByKey.get(key) ?? null, []);

  const verifyWrite = useCallback(async (
    key: string,
    label: string,
    readback: () => Promise<VerifyOutcome>,
  ): Promise<VerifyOutcome> => {
    let outcome: VerifyOutcome;
    try {
      outcome = await readback();
    } catch {
      outcome = "unconfirmed";   // 读回失败=无法确认（保持待核验，只许重新核对只读动作）
    }
    verifyByKey.set(key, { outcome, detail: label });
    emit();
    return outcome;
  }, []);

  const clearVerify = useCallback((key: string): void => {
    verifyByKey.delete(key);
    emit();
  }, []);

  return { acquire, release, isLocked, verifyOf, verifyWrite, clearVerify };
}

// W3（A4 实现评审）：显式写超时——判据「超时进入结果待核验」。超时不 abort
// 连接（请求可能已落地→正应核验）；原 promise 落地值静默丢弃（防未处理拒绝）。
export class WriteTimeoutError extends Error {}
/** 可注入超时（测试用短值；默认 15s）。 */
export const WRITE_CONFIG = { timeoutMs: 15000 };
export function withWriteTimeout<T>(p: Promise<T>, ms: number = WRITE_CONFIG.timeoutMs): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, rej) => {
    timer = setTimeout(() => rej(new WriteTimeoutError(`写请求超时（${ms}ms）——结果待核验`)), ms);
  });
  void p.catch(() => {});
  return Promise.race([p, timeout]).finally(() => { if (timer) clearTimeout(timer); });
}
