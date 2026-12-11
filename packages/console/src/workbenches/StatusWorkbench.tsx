import { Card } from "@atlaswork/ui-kit";

/** 网关总览工作台（O5 设计 §3.1）——S6 骨架占位，S7 填实：
 * 硬件遥测条（/api/gpu host_profile）+ 一键接入卡 + 近 1h 流量 + 近 7 天
 * 调用趋势 + 今日活跃模型分布。 */
export function StatusWorkbench() {
  return (
    <div className="af-product" data-testid="workbench-status">
      <Card title="网关总览">
        <p className="af-product__muted">工作台建设中（S7 填实）。</p>
      </Card>
    </div>
  );
}
