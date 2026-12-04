/** /api/anomalies 类型化客户端（P2 槽位1；契约源 = InferFabric api-spec/openapi.yaml）。 */
import { apiFetch } from "./client";
import type { components } from "./schema";

export type AnomalyEvent = components["schemas"]["AnomalyEvent"];
export type AnomaliesResponse = components["schemas"]["AnomaliesResponse"];
export type AnomalyCategory = "routing" | "model" | "auth" | "config" | "cloud";
export type AnomalySeverity = "info" | "warning" | "error" | "critical";

/** legacy anomaly.js 同款载荷：since=0 & limit=100（服务端过滤 category/severity）。 */
export async function fetchAnomalies(
  filter: { category?: string; severity?: string } = {},
): Promise<AnomaliesResponse> {
  const params = new URLSearchParams({ since: "0", limit: "100" });
  if (filter.category) params.set("category", filter.category);
  if (filter.severity) params.set("severity", filter.severity);
  const { data } = await apiFetch<AnomaliesResponse>(`/api/anomalies?${params}`);
  return data;
}
