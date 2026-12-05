import { Badge, Card } from "@atlaswork/ui-kit";

/** 建设中面板（③-1 块级/整页共用）：显式标注未迁移能力与目标阶段，
 * 绝不以旧网关或 mock 冒充（v1.1.4 控制台形态裁决）。卡标题即能力名，
 * 正文不再重复（双标题视觉项已修）。 */
export function UnderConstruction({ title, stage, note }: { title: string; stage: string; note?: string }) {
  return (
    <Card title={title}>
      <p data-testid="uc-title">
        <Badge tone="warn">建设中</Badge>
      </p>
      <p className="af-product__muted">
        该能力尚未迁移到 AtlasFabric{stage ? `（目标：${stage}）` : ""}。
      </p>
      {note ? <p className="af-product__muted">{note}</p> : null}
    </Card>
  );
}
