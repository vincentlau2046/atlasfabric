/** AF 网关指标聚合客户端（③-3；契约源 = AF gateway /api/metrics?window=1h|24h|7d|all，
 * 聚合自 AF 自有请求日志。观测数据域 ④ 导入预留：导入历史并入同形聚合。） */
import { apiFetch } from "../client";

export type MetricsWindowName = "1h" | "24h" | "7d" | "all";

export interface MetricsTotals {
  requests: number;
  errors: number;
  error_rate: number;
  tokens_in: number;
  tokens_in_cached: number;
  tokens_out: number;
}

export interface ModelUsageRow {
  model: string;
  requests: number;
  errors: number;
  tokens_in: number;
  tokens_in_cached: number;
  tokens_out: number;
  duration_sum_ms: number;
  duration_p50_ms: number | null;
  duration_p95_ms: number | null;
  ttft_p50_ms: number | null;
  ttft_p95_ms: number | null;
}

export interface MetricsWindow {
  window: MetricsWindowName;
  from_ts: string | null;
  to_ts: string;
  totals: MetricsTotals;
  by_model: ModelUsageRow[];
  by_status: Record<string, number>;
}

export async function fetchMetrics(window: MetricsWindowName = "24h"): Promise<MetricsWindow> {
  const { data } = await apiFetch<MetricsWindow>(`/api/metrics?window=${window}`);
  return data;
}

/** 窗口名白名单（UI 输入防御；非法回退 24h 与网关 resolve_window 同语义）。 */
export function resolveWindowName(input: string): MetricsWindowName {
  return (["1h", "24h", "7d", "all"] as const).includes(input as MetricsWindowName)
    ? (input as MetricsWindowName)
    : "24h";
}
