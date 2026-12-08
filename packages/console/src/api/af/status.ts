/** AF 网关状态客户端（③-1；契约源 = AF gateway /api/status）。0.1.9 Task 5
 * 起增列 capabilities（engine_domain/gpu 门控）与 upstreams_health（逐上游
 * 探测态）。 */
import { apiFetch } from "../client";
import type { UpstreamHealthState } from "./upstreams";

export interface GatewayCapabilities {
  /** 本机引擎域已启用（engines.json 有实例） */
  engine_domain: boolean;
  /** GPU 能力在位（/api/gpu source 非 unavailable 同源） */
  gpu: boolean;
}

export interface UpstreamHealth {
  id: string;
  state: UpstreamHealthState;
  last_checked: string | null;
}

export interface GatewayStatus {
  name: string;
  version: string;
  started_at: string;
  root?: string;
  upstreams: number;
  requests_total: number;
  capabilities?: GatewayCapabilities;
  upstreams_health?: UpstreamHealth[];
}

export async function fetchGatewayStatus(): Promise<GatewayStatus> {
  const { data } = await apiFetch<GatewayStatus>("/api/status");
  return data;
}
