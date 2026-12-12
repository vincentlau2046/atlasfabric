// @atlaswork/atlasfabric — 可复用层（token/基础组件/图表封装）。
// P1a（F1–F5）：token 单一源 + BEM-lite 基础组件 + EChart 生命周期封装。
// P0 契约保留：包身份与 package.json 版本一致（§5.2 依赖纪律的锚点）。
export { Button } from "./components/Button";
export type { ButtonProps, ButtonVariant } from "./components/Button";
export { Badge } from "./components/Badge";
export type { BadgeProps, BadgeTone } from "./components/Badge";
export { Card } from "./components/Card";
export type { CardProps } from "./components/Card";
export { Drawer } from "./components/Drawer";
export type { DrawerProps } from "./components/Drawer";
export { EChart } from "./charts/EChart";
export type { EChartProps, EChartTheme } from "./charts/EChart";

export const atlasfabricVersion = "0.1.9";
