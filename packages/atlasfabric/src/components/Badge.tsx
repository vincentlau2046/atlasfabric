import type { ReactNode } from "react";

export type BadgeTone = "ok" | "warn" | "crit" | "info" | "neutral";

export interface BadgeProps {
  tone?: BadgeTone;
  children: ReactNode;
  /** 状态徽章不靠颜色单传语义（配文案/图标由调用方保证）；title 补充语义 */
  title?: string;
}

/** F2 基础组件：状态徽章（--ok/--warn/--crit/--info 着色底 + 对应 -ink 前景，AA 由 token 实算保证）。 */
export function Badge({ tone = "neutral", title, children }: BadgeProps) {
  return (
    <span className={`af-badge af-badge--${tone}`} title={title} role="status">
      {children}
    </span>
  );
}
