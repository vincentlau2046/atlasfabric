import { useQuery } from "@tanstack/react-query";
import { Card } from "@atlaswork/ui-kit";
import { UnderConstruction } from "../../shell/UnderConstruction";
import type { GatewayStatus } from "../../api/af/status";
import { fetchGatewayStatus } from "../../api/af/status";

/** 状态页（③-1 首批）：网关自有状态块可用；引擎生命周期/GPU/运维操作块
 * 显式「建设中（阶段③-2）」、异常/指标块「建设中（阶段③-3）」——块级不可用
 * 语义对齐能力块迁移节奏，绝不代理旧网关或 mock 数据（v1.1.4 裁决）。 */
export function StatusPage() {
  const { data: status, isError } = useQuery({
    queryKey: ["af-status"],
    queryFn: fetchGatewayStatus,
    refetchInterval: 5000,
  });

  return (
    <div className="af-product">
      <Card title="网关状态">
        {isError ? (
          <p className="af-product__muted" data-testid="status-error">无法连接网关（/api/status）</p>
        ) : !status ? (
          <p className="af-product__muted">加载中…</p>
        ) : (
          <dl className="af-product__kv">
            <div>
              <dt>版本</dt>
              <dd data-testid="status-version">{status.version}</dd>
            </div>
            <div>
              <dt>数据根</dt>
              <dd data-testid="status-root">{status.root || "—"}</dd>
            </div>
            <div>
              <dt>上游数</dt>
              <dd data-testid="status-upstreams">{status.upstreams}</dd>
            </div>
            <div>
              <dt>累计请求</dt>
              <dd data-testid="status-requests">{status.requests_total}</dd>
            </div>
          </dl>
        )}
      </Card>
      <div data-testid="uc-engine">
        <UnderConstruction title="引擎生命周期" stage="阶段③-2 引擎能力块" note="启动/停止/切换/健康检查/睡眠唤醒迁移后在此呈现。" />
      </div>
      <div data-testid="uc-gpu">
        <UnderConstruction title="GPU 状态" stage="阶段③-2 引擎能力块" note="设备探测与状态机迁移后在此呈现；不伪造 GPU 数值。" />
      </div>
      <div data-testid="uc-ops">
        <UnderConstruction title="运维操作" stage="阶段③-2 引擎能力块" note="释放/校准/重载/重置随引擎生命周期块一并迁移。" />
      </div>
      <div data-testid="uc-anomaly">
        <UnderConstruction title="异常事件" stage="阶段③-3 可观测能力块" />
      </div>
      <div data-testid="uc-metrics">
        <UnderConstruction title="指标" stage="阶段③-3 可观测能力块" />
      </div>
    </div>
  );
}
