/** 请求日志工作台类型化客户端（P2 槽位7；契约源 = InferFabric api-spec
 * /api/request_log window 模式（B1）+ /api/anomalies 有界环）。
 * 查询串拼装与 legacy requests.js buildQuery 逐一同形（含 limit=50 固定、
 * offset 分页、until 仅深页/翻页携带——Live 滚动窗不带）。 */
import { apiFetch } from "./client";
import type { components } from "./schema";

export type RequestLogRow = NonNullable<components["schemas"]["RequestLogResponse"]["logs"]>[number];
export type RequestLogResponse = components["schemas"]["RequestLogResponse"];
export type AnomalyEvent = components["schemas"]["AnomalyEvent"];

export type RequestLogWindow = "1h" | "24h" | "7d";
export type RequestLogParams = {
  window: RequestLogWindow;
  status?: string;
  model?: string;
  agent?: string;
  q?: string;
};

export const REQUEST_PAGE_SIZE = 50;

/** window 模式取数。翻页/深页传 until（固定窗口快照）；page 1 与 Live 传
 * null（滚动窗）。契约：count/total/failed_total 同快照；未知 model/agent
 * 匹配空页（200），非法 window/limit/offset/until → 400。 */
export function fetchRequestLog(params: RequestLogParams, page: number, until: number | null) {
  const qs: string[] = [];
  if (params.window) qs.push(`window=${encodeURIComponent(params.window)}`);
  if (params.status) qs.push(`status=${encodeURIComponent(params.status)}`);
  if (params.model) qs.push(`model=${encodeURIComponent(params.model)}`);
  if (params.agent) qs.push(`agent=${encodeURIComponent(params.agent)}`);
  if (params.q) qs.push(`q=${encodeURIComponent(params.q)}`);
  qs.push(`limit=${REQUEST_PAGE_SIZE}`);
  qs.push(`offset=${(page - 1) * REQUEST_PAGE_SIZE}`);
  if (until != null) qs.push(`until=${until}`);
  return apiFetch<RequestLogResponse>(`/api/request_log?${qs.join("&")}`)
    .then(({ data }) => data);
}

/** 异常关联数据源：/api/anomalies 有界环（修复轮：关联按 模型+状态码+300s 推断）。 */
export function fetchAnomalies() {
  return apiFetch<{ events: AnomalyEvent[] }>("/api/anomalies?since=0&limit=200")
    .then(({ data }) => data);
}
