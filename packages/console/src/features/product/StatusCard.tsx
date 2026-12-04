import { Card } from "@atlaswork/ui-kit";

export interface GatewayStatus {
  name: string;
  version: string;
  started_at: string;
  root?: string;
  upstreams: number;
  requests_total: number;
}

/** 网关状态卡（Task 5）：version/root/upstreams 数/请求数，由 ProductPage 5s 轮询。 */
export function StatusCard({ status, hasError }: { status: GatewayStatus | null; hasError: boolean }) {
  return (
    <Card title="网关状态">
      {hasError ? (
        <p className="af-product__muted">无法连接网关（/api/status）</p>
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
  );
}
