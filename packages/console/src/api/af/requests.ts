/** AF 网关请求日志客户端（③-1；契约源 = AF gateway /api/requests，元数据账
 * ——无 body、无密钥）。与 IF /api/request_log window 模式不同形：AF 为
 * 最近 N 行滚动窗（limit 1..500）。
 * S3e-2/S7-⑤：pool_summary 与身份字段在 detail 门内（凭据差异化响应，
 * 两态 no-store）——无凭据行为 S3e-2 白名单骨架行；钥匙面（S7-⑦）经
 * fetchRecentRequestsWithKey 携带 Bearer 后解锁 pool_summary 轨迹展开。 */
import { apiFetch } from "../client";

export interface PoolSummaryTarget {
  candidate_id?: string;
  provider?: string | null;
  requested_model_id?: string | null;
  actual_model_id?: string | null;
}

export interface PoolSummaryAttempt {
  ordinal?: number;
  candidate_id?: string;
  route?: string;
  status?: number | null;
  error?: string | null;
  committed?: boolean;
  ok?: boolean;
  admitted?: boolean;
  duration_ms?: number | null;
  stream?: boolean;
  ttft_ms?: number | null;
  tokens_in?: number | null;
  tokens_out?: number | null;
  usage_known?: boolean;
  /** R3（0.1.56）：同目标重试前实际等待 ms（旧行缺省=历史未记录）。 */
  wait_ms?: number | null;
  /** R3（0.1.56）：切换原因固定码（首记录 null；旧行缺省=历史未记录）。 */
  switch?: string | null;
}

/** R3（0.1.56）：选择代候选全序（跳过/受阻/尝试 + 固定码原因）。 */
export interface PoolSummaryOrderEntry {
  candidate_id?: string;
  disposition?: "attempted" | "blocked" | "skipped" | string;
  reason?: string | null;
}

/** pool_summary v1 形（S3f 类型化投影后：损坏/越形摘要读面为 null）。 */
export interface PoolSummary {
  v: number;
  pool?: string;
  protocol?: string;
  requested_model?: string | null;
  first_attempted?: PoolSummaryTarget | null;
  final_target?: PoolSummaryTarget | null;
  attempt_count?: number;
  retry_count?: number;
  fallback_count?: number;
  outcome?: string;
  attempts?: (PoolSummaryAttempt | null)[];
  /** 摘要落账时的池配置代次（S5b #2；旧行缺省=历史未记录）。 */
  config_revision?: number;
  /** R3（0.1.56）附加键——旧网关/旧行缺省（console 显「历史未记录」）。 */
  request_id?: number;
  candidate_order?: (PoolSummaryOrderEntry | null)[];
  retry_wait_ms?: number | null;
  total_elapsed_ms?: number | null;
  truncated?: boolean;
  attempts_total?: number;
}

export interface RequestRow {
  /** R3（0.1.56）：行 id（关联号）——受限面同样可见的跳转主键。 */
  id?: number;
  ts: string;
  route: string;
  model?: string | null;
  upstream?: string | null;
  provider?: string | null;
  key_name?: string | null;
  status: number;
  duration_ms: number;
  request_bytes: number;
  response_bytes: number;
  error: string | null;
  ttft_ms?: number | null;
  tokens_in?: number | null;
  tokens_in_cached?: number | null;
  tokens_out?: number | null;
  pool_summary?: PoolSummary | null;
  /** Q08（0.1.43）：记账 direction 枚举（chat/anthropic/responses_native/
   * responses_bridge）——v7 列，受限面白名单内（非身份字段）。 */
  direction?: string | null;
}

export async function fetchRecentRequests(limit = 50): Promise<RequestRow[]> {
  const { data } = await apiFetch<{ requests: RequestRow[] }>(`/api/requests?limit=${limit}`);
  return data.requests ?? [];
}

/** 钥匙面读取（S7-⑦）：key 在场 → Bearer 头（_telemetry_detail_allowed 判据）。 */
export async function fetchRecentRequestsWithKey(limit: number, key: string | null): Promise<{
  requests: RequestRow[];
  restricted_sections?: string[];
}> {
  const { data } = await apiFetch<{ requests: RequestRow[]; restricted_sections?: string[] }>(
    `/api/requests?limit=${limit}`,
    { headers: key ? { Authorization: `Bearer ${key}` } : {} },
  );
  return data;
}
