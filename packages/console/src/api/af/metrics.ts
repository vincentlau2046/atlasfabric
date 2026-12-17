/** AF 网关指标聚合客户端（③-3；契约源 = AF gateway /api/metrics）。
 * 块11 O5 S3/S7：窗口白名单补 day|month（自然边界窗——本地时区锚 R-O5-7，
 * 后端 resolve_window/_boundary_epoch 同源）；by_pool/by_model 双独立表
 * （R-O5-6 严禁合并）+ 凭据门降级形（restricted_sections，S3b-4/S3c-3）。
 * 钥匙面（S7-⑦）：调用方经 withTelemetryKey 注入内存会话凭据——
 * Authorization: Bearer <key>（对齐网关 _telemetry_detail_allowed 判据）。 */
import { apiFetch } from "../client";

export type MetricsWindowName = "1h" | "24h" | "7d" | "day" | "month" | "all";

export interface MetricsTotals {
  requests: number;
  errors: number;
  error_rate: number;
  tokens_in: number;
  tokens_in_cached: number;
  tokens_out: number;
  /** Q08 T1a（0.1.43，F05-a）：全局真实分位——窗口全部原始样本直算
   * （无身份标签，凭据门不影响）；TTFT 缺失 null+样本数如实。 */
  p50_ms: number;
  p95_ms: number;
  ttft_p50_ms: number | null;
  ttft_samples: number;
}

/** Q08 T1b（0.1.43，#1 收口）：逐日趋势序列行（本地自然日桶，空日补 0）。 */
export interface DailySeriesRow {
  date: string;
  requests: number;
  errors: number;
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

/** by_pool 行（池聚合用户视角；S3 aggregate_by_pool 形）。 */
export interface PoolUsageRow {
  pool: string;
  requests: number;
  successes: number;
  success_rate: number;
  primary_direct: number;
  fallbacks: number;
  duration_p50_ms: number | null;
  duration_p95_ms: number | null;
  ttft_p50_ms: number | null;
  tokens_in: number;
  tokens_out: number;
}

/** 凭据门降级形（无有效凭据时双表段不返回，键位标注）。 */
export type MetricsRestrictedSections = ("by_pool" | "by_model")[];

export interface MetricsWindow {
  window: MetricsWindowName;
  from_ts: string | null;
  to_ts: string;
  totals: MetricsTotals;
  /** 物理模型视角（model 列 = 物理落点）——凭据门内段 */
  by_model?: ModelUsageRow[];
  by_status: Record<string, number>;
  /** 池聚合视角（pool_summary 独立聚合）——凭据门内段（R-O5-6 双表独立） */
  by_pool?: PoolUsageRow[];
  by_pool_note?: string;
  by_pool_truncated?: boolean;
  restricted_sections?: MetricsRestrictedSections;
}

export async function fetchMetrics(window: MetricsWindowName = "24h"): Promise<MetricsWindow> {
  const { data } = await apiFetch<MetricsWindow>(`/api/metrics?window=${window}`);
  return data;
}

/** 带内存会话凭据的 metrics 读取（S7-⑦ 钥匙面：key 在场 → Bearer 头）。 */
/** Q08 T1b：逐日趋势序列（本地自然日；days 1..30 服务端钳制非法回退 7）。 */
export async function fetchMetricsDaily(days = 7): Promise<{ days: DailySeriesRow[] }> {
  const { data } = await apiFetch<{ days: DailySeriesRow[] }>(
    `/api/metrics/daily?days=${days}`);
  return data;
}

export async function fetchMetricsWithKey(
  window: MetricsWindowName,
  key: string | null,
): Promise<MetricsWindow> {
  const { data } = await apiFetch<MetricsWindow>(`/api/metrics?window=${window}`, {
    headers: key ? { Authorization: `Bearer ${key}` } : {},
  });
  return data;
}

/** 窗口名白名单（UI 输入防御；非法回退 24h 与网关 resolve_window 同则）。
 * S7-⑦(a)：补 day|month 自然边界窗。 */
export function resolveWindowName(input: string): MetricsWindowName {
  return (["1h", "24h", "7d", "day", "month", "all"] as const).includes(
    input as MetricsWindowName)
    ? (input as MetricsWindowName)
    : "24h";
}
