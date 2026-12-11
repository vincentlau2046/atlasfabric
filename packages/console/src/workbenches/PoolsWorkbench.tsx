import { Card } from "@atlaswork/ui-kit";

/** 模型池控工作台（O5 设计 §3.2）——S6 骨架占位，S7 填实：
 * 高密度 Switchboard + 行内切主（CAS PUT）+ 右侧编排抽屉。 */
export function PoolsWorkbench() {
  return (
    <div className="af-product" data-testid="workbench-pools">
      <Card title="模型池控">
        <p className="af-product__muted">工作台建设中（S7 填实）。</p>
      </Card>
    </div>
  );
}
