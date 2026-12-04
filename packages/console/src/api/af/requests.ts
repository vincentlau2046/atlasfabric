/** AF 网关请求日志客户端（③-1；契约源 = AF gateway /api/requests，元数据账
 * ——无 body、无密钥）。与 IF /api/request_log window 模式不同形：AF 为
 * 最近 N 行滚动窗（limit 1..500），窗口/深页分页随 ③-3 观测块再迁。 */
import { apiFetch } from "../client";

export interface RequestRow {
  ts: string;
  route: string;
  model: string | null;
  upstream: string | null;
  status: number;
  duration_ms: number;
  request_bytes: number;
  response_bytes: number;
  error: string | null;
}

export async function fetchRecentRequests(limit = 50): Promise<RequestRow[]> {
  const { data } = await apiFetch<{ requests: RequestRow[] }>(`/api/requests?limit=${limit}`);
  return data.requests ?? [];
}
