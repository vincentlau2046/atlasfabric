/** AF 网关异常事件客户端（③-3；契约源 = AF gateway /api/anomalies，环形缓冲
 * 500、纯内存。事件只含元数据（model/status/code）——无请求体无密钥。） */
import { apiFetch } from "../client";

export type AnomalyCategory = "routing" | "model" | "auth" | "config" | "cloud";
export type AnomalySeverity = "info" | "warning" | "error" | "critical";

/** S7 钥匙面同批（共享观测授权策略）：受限态事件只留骨架（id/ts/category/
 * severity/status_code），message/possible_cause/detail/model 在 detail 门内
 * ——字段全部可选（骨架形状安全渲染）。 */
export interface AnomalyEventView {
  id: string;
  ts: string;
  category: string;
  severity: string;
  model?: string | null;
  message?: string;
  status_code?: number | null;
  possible_cause?: string | null;
  detail?: string | null;
}

export async function fetchAnomalies(
  limit = 20,
  opts: { category?: AnomalyCategory; severity?: AnomalySeverity; key?: string | null } = {},
): Promise<AnomalyEventView[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (opts.category) params.set("category", opts.category);
  if (opts.severity) params.set("severity", opts.severity);
  const { data } = await apiFetch<{ events: AnomalyEventView[]; count: number }>(
    `/api/anomalies?${params.toString()}`,
    { headers: opts.key ? { Authorization: `Bearer ${opts.key}` } : {} },
  );
  return data.events ?? [];
}
