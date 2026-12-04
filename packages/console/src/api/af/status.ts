/** AF 网关状态客户端（③-1；契约源 = AF gateway /api/status）。 */
import { apiFetch } from "../client";

export interface GatewayStatus {
  name: string;
  version: string;
  started_at: string;
  root?: string;
  upstreams: number;
  requests_total: number;
}

export async function fetchGatewayStatus(): Promise<GatewayStatus> {
  const { data } = await apiFetch<GatewayStatus>("/api/status");
  return data;
}
