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
