import { Card } from "@atlaswork/ui-kit";

/** 系统设置工作台（O5 设计 §3.6）——S6 骨架占位，S7 填实：
 * 鉴权 all|off + sk-af-* 签发/吊销 + 三协议试验台 + 默认折叠高级诊断。 */
export function SettingsWorkbench() {
  return (
    <div className="af-product" data-testid="workbench-settings">
      <Card title="系统设置">
        <p className="af-product__muted">工作台建设中（S7 填实）。</p>
      </Card>
    </div>
  );
}
