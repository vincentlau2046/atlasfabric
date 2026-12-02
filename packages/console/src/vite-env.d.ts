/// <reference types="vite/client" />

// 构建时由 vite define 注入（vite.config.ts define.__APP_VERSION__ = package.json version）。
declare const __APP_VERSION__: string;

// legacy 控制台全局（岛兼容接缝）：头部刷新按钮经 doAnomRefresh 刷新异常页；
// anomaly 岛挂载时桥接、卸载时摘除（islands/anomaly.tsx）。
interface Window {
  doAnomRefresh?: () => void;
}
