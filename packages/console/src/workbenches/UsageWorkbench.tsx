import { Card } from "@atlaswork/ui-kit";

/** 用量观测工作台（O5 设计 §3.5）——S6 骨架占位，S7 填实：
 * 三窗联动 + 余量卡片矩阵 + by_pool/by_model 双独立表 + 异常与轨迹。 */
export function UsageWorkbench() {
  return (
    <div className="af-product" data-testid="workbench-usage">
      <Card title="用量观测">
        <p className="af-product__muted">工作台建设中（S7 填实）。</p>
      </Card>
    </div>
  );
}
