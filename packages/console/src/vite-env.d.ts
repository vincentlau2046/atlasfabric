/// <reference types="vite/client" />

// 构建时由 vite define 注入（vite.config.ts define.__APP_VERSION__ = package.json version）。
declare const __APP_VERSION__: string;

// legacy 控制台全局（岛兼容接缝）：头部刷新按钮经 doAnomRefresh 刷新异常页；
// anomaly 岛挂载时桥接、卸载时摘除（islands/anomaly.tsx）。
interface Window {
  doAnomRefresh?: () => void;
  /** cloud.js cpm-toggle 处理器（models 岛孤儿动作桥的转发目标；cloud.js 在役） */
  doCpmToggle?: (provider: string, model: string, checked: boolean) => void;
  /** legacy 岛触发器槽（store.js forceRefresh 按 activeGroups 派发；缺席静默跳过） */
  tabRenderers?: Record<string, ((snap?: unknown) => void) | undefined>;
  /** legacy store（store.js）；on() 返回该订阅的退订函数（store.js:117-123
   * ——A04 修正：此前误标 void，routing 岛起消费返回值卸载退订） */
  store?: {
    on?(key: string, cb: (tab: string) => void): (() => void) | undefined;
    isGroupActive?(tabId: string): boolean;
    /** store 状态快照读（如 local_models——requests 岛模型下拉目录） */
    get?(key: string): unknown;
    /** store 局部写（models 岛：场景应用后本地刷新 scenario_active 徽标） */
    set?(key: string, value: unknown): void;
    /** 强制快照重取（models 岛：生命周期操作/场景应用成功后刷新全量状态） */
    forceRefresh?(): void;
    /** 设备采样年龄（秒，单调下限锚定 store.js F3；null = 无采样——状态岛新鲜度徽章） */
    deviceSampleAge?(): number | null;
  }
  /** head 烘焙的 token 统计原始状态（overview.js 回退源：store token_stats
   * 缺失时用；双 scope {local:{date:{model:bucket}}, cloud:{…}}） */
  __TOKEN_STATS__?: Record<string, Record<string, Record<string, { requests?: unknown }>>>;
  /** legacy router（router.js）：参数单源——岛控件变更 navigate 回流 route_params；
   * parseHash 深链解析（requests 岛 initFromHash 奇偶）。 */
  ifRouter?: {
    navigate?(view: string, sub: string | null, params?: Record<string, string>): void;
    parseHash?(hash: string): { view?: string; sub?: string | null; params?: Record<string, string> } | null;
  };
}
