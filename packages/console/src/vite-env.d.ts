/// <reference types="vite/client" />

// 构建时由 vite define 注入（vite.config.ts define.__APP_VERSION__ = package.json version）。
declare const __APP_VERSION__: string;

// legacy 控制台全局（岛兼容接缝）：头部刷新按钮经 doAnomRefresh 刷新异常页；
// anomaly 岛挂载时桥接、卸载时摘除（islands/anomaly.tsx）。
interface Window {
  doAnomRefresh?: () => void;
  /** legacy 岛触发器槽（store.js forceRefresh 按 activeGroups 派发；缺席静默跳过） */
  tabRenderers?: Record<string, ((snap?: unknown) => void) | undefined>;
  /** legacy store（store.js）；仅 on 无 off——岛与页面同生命周期 */
  store?: {
    on?(key: string, cb: (tab: string) => void): void;
    isGroupActive?(tabId: string): boolean;
    /** store 状态快照读（如 local_models——requests 岛模型下拉目录） */
    get?(key: string): unknown;
  };
  /** legacy router（router.js）：参数单源——岛控件变更 navigate 回流 route_params；
   * parseHash 深链解析（requests 岛 initFromHash 奇偶）。 */
  ifRouter?: {
    navigate?(view: string, sub: string | null, params?: Record<string, string>): void;
    parseHash?(hash: string): { view?: string; sub?: string | null; params?: Record<string, string> } | null;
  };
}
