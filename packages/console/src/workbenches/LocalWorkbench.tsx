import { Card } from "@atlaswork/ui-kit";

/** 本地推理工作台（O5 设计 §3.3）——S6 骨架占位，S7 填实：
 * Master-Detail 实例生命周期 + 参数表单 + 平台过滤能力包目录。 */
export function LocalWorkbench() {
  return (
    <div className="af-product" data-testid="workbench-local">
      <Card title="本地推理">
        <p className="af-product__muted">工作台建设中（S7 填实）。</p>
      </Card>
    </div>
  );
}
