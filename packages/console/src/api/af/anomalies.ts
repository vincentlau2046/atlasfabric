/** AF 网关异常事件客户端（③-3；契约源 = AF gateway /api/anomalies，环形缓冲
 * 500、纯内存。事件只含元数据（model/status/code）——无请求体无密钥。） */
import { apiFetch } from "../client";

export type AnomalyCategory = "routing" | "model" | "auth" | "config" | "cloud";
export type AnomalySeverity = "info" | "warning" | "error" | "critical";

export interface AnomalyEventView {
  id: string;
  ts: string;
  category: string;
  severity: string;
  model: string | null;
  message: string;
  status_code: number | null;
  possible_cause: string | null;
  detail: string | null;
}

export async function fetchAnomalies(
  limit = 20,
  opts: { category?: AnomalyCategory; severity?: AnomalySeverity } = {},
): Promise<AnomalyEventView[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (opts.category) params.set("category", opts.category);
  if (opts.severity) params.set("severity", opts.severity);
  const { data } = await apiFetch<{ events: AnomalyEventView[]; count: number }>(
    `/api/anomalies?${params.toString()}`,
  );
  return data.events ?? [];
}
