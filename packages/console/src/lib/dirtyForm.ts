// W3（§4 脏表单守卫）：路由→脏键集 注册表（Shell 离开守卫消费）。
// 模块级（跨挂载存活，与 useSaveGuard 同策）。A1 修订（实现评审）：
// 按**六区 route 名聚合上报**——同路由多实例（Cloud 多 ProviderDetail）
// 各持独立键，卸载 cleanup 只摘自己的键不互抹；isRouteDirty=键集非空。
const dirtyKeys = new Map<string, Set<string>>();
const listeners = new Set<() => void>();
let version = 0;
function emit(): void {
  version += 1;
  for (const l of listeners) l();
}

/** 上报：route（六区名）+ 实例键（如 provider 名）。dirty=true 加入、false 摘除。 */
export function setRouteDirty(route: string, key: string, dirty: boolean): void {
  let set = dirtyKeys.get(route);
  if (dirty) {
    if (!set) { set = new Set(); dirtyKeys.set(route, set); }
    if (set.has(key)) return;
    set.add(key);
  } else {
    if (!set || !set.has(key)) return;
    set.delete(key);
    if (set.size === 0) dirtyKeys.delete(route);
  }
  emit();
}

/** 离开确认：整路由清（用户已确认弃稿；实例卸载 cleanup 随后成无操作）。 */
export function clearRoute(route: string): void {
  if (!dirtyKeys.has(route)) return;
  dirtyKeys.delete(route);
  emit();
}

export function isRouteDirty(route: string): boolean {
  const set = dirtyKeys.get(route);
  return set != null && set.size > 0;
}

/** 任一脏路由（守卫提示文案用；注册表清理时机=工作台卸载 effect cleanup）。 */
export function anyDirtyRoute(): string | null {
  for (const [r, s] of dirtyKeys) if (s.size > 0) return r;
  return null;
}

export function subscribeDirty(l: () => void): () => void {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

export function dirtyVersion(): number {
  return version;
}

/** 测试隔离（先例 resetEntryCacheForTest）。 */
export function resetDirtyForTest(): void {
  dirtyKeys.clear();
  emit();
}
