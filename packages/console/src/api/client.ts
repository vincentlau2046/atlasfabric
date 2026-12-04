/** F3 数据层：HTTP 客户端薄壳（fetch 封装，JSON/错误封套/ETag 透出）。 */

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public body?: string,
  ) {
    super(`API ${status}: ${message}`);
    this.name = "ApiError";
  }
}

export interface ApiResult<T> {
  data: T;
  /** 响应 ETag（透出给快照轮询做 If-None-Match；store.js:48 语义的类型化继承） */
  etag: string | null;
}

export type ApiInit = RequestInit & { json?: unknown };

export async function apiFetch<T>(path: string, init: ApiInit = {}): Promise<ApiResult<T>> {
  const { json, ...rest } = init;
  const headers = new Headers(rest.headers);
  if (json !== undefined) headers.set("Content-Type", "application/json");
  const res = await fetch(path, {
    ...rest,
    headers,
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  });
  const etag = res.headers.get("ETag");
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new ApiError(res.status, text.slice(0, 200) || res.statusText, text);
  }
  const data = res.status === 204 ? (undefined as T) : ((await res.json()) as T);
  return { data, etag };
}

/** 错误 → 人话消息（模型工作台控制操作共用；legacy `j.error || j.message ||
 * 'HTTP ' + status` 同序）：ApiError.body 可解析 JSON 时取 error/message 字段，
 * 否则回退 HTTP 状态短语（legacy 非 JSON 同款——raw body 通常是整页 HTML，
 * 原文透出不可读也不可判读）；非 ApiError 原样字符串化。 */
export function apiErrorMessage(err: unknown): string {
  if (!(err instanceof ApiError)) {
    const e = err as Error;
    return e?.message ? String(e.message) : String(err);
  }
  let parsed: Record<string, unknown> | null = null;
  try {
    const raw = JSON.parse(err.body ?? "") as unknown;
    if (raw !== null && typeof raw === "object") parsed = raw as Record<string, unknown>;
  } catch { /* 非 JSON body：走 HTTP 状态短语 */ }
  if (parsed) {
    if (typeof parsed.error === "string" && parsed.error) return parsed.error;
    if (typeof parsed.message === "string" && parsed.message) return parsed.message;
  }
  return `HTTP ${err.status}`;
}
