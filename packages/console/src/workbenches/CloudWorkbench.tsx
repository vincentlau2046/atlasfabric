import { Card } from "@atlaswork/ui-kit";

/** 云端接入工作台（O5 设计 §3.4）——S6 骨架占位，S7 填实：
 * Master-Detail（厂商/OAuth 账号池/profiles 兼容项）+ 预设快添抽屉。 */
export function CloudWorkbench() {
  return (
    <div className="af-product" data-testid="workbench-cloud">
      <Card title="云端接入">
        <p className="af-product__muted">工作台建设中（S7 填实）。</p>
      </Card>
    </div>
  );
}
