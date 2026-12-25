// W3（§4 脏表单守卫）：路由→脏 注册表（Shell 离开守卫消费）。
// 模块级（跨挂载存活，与 useSaveGuard 同策）；工作台经 setRouteDirty
// 上报，Shell 经 useSyncExternalStore 读当前 displayedRoute 的脏态。
const dirtyRoutes = new Map<string, boolean>();
const listeners = new Set<() => void>();
let version = 0;
function emit(): void {
  version += 1;
  for (const l of listeners) l();
}

export function setRouteDirty(route: string, dirty: boolean): void {
  if (dirtyRoutes.get(route) === dirty) return;
  dirtyRoutes.set(route, dirty);
  emit();
}

export function isRouteDirty(route: string): boolean {
  return dirtyRoutes.get(route) ?? false;
}

/** 任一脏路由（守卫提示文案用；注册表清理时机=工作台卸载 effect cleanup）。 */
export function anyDirtyRoute(): string | null {
  for (const [r, d] of dirtyRoutes) if (d) return r;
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
  dirtyRoutes.clear();
  emit();
}
