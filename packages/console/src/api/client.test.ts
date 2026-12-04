import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, apiErrorMessage, apiFetch } from "./client";

afterEach(() => vi.unstubAllGlobals());

describe("F3 apiFetch", () => {
  it("GET 返回 data + ETag 透出", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response('{"ok":true}', {
      status: 200,
      headers: { ETag: 'W/"abc1"' },
    })));
    const r = await apiFetch<{ ok: boolean }>("/api/x");
    expect(r.data).toEqual({ ok: true });
    expect(r.etag).toBe('W/"abc1"');
  });

  it("json 字段 → Content-Type + 序列化 body", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    await apiFetch("/api/x", { method: "POST", json: { id: 7 } });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/x");
    expect(new Headers(init.headers).get("Content-Type")).toBe("application/json");
    expect(init.body).toBe('{"id":7}');
  });

  it("非 2xx → ApiError 携带状态与截断响应体", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("boom-boom", { status: 503 })));
    const err = await apiFetch("/api/x").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(503);
    expect((err as ApiError).message).toContain("boom-boom");
  });
});

describe("apiErrorMessage（P2 槽位8 模型工作台错误提取）", () => {
  it("ApiError + JSON body {error} → error 优先", () => {
    const err = new ApiError(500, '{"error":"重启失败，已回滚"}', '{"error":"重启失败，已回滚"}');
    expect(apiErrorMessage(err)).toBe("重启失败，已回滚");
  });

  it("ApiError + JSON body 无 error → message 兜底；非 JSON body → HTTP 状态短语", () => {
    expect(apiErrorMessage(new ApiError(404, '{"message":"unknown model: x"}',
      '{"message":"unknown model: x"}'))).toBe("unknown model: x");
    // 非 JSON body（网关错误页等）→ 状态短语（legacy 同款：raw body 通常是
    // 整页 HTML，剥前缀透出不可读也不可判读）
    expect(apiErrorMessage(new ApiError(503, "bad gateway", "bad gateway"))).toBe("HTTP 503");
  });

  it("ApiError + 空 body → 状态短语", () => {
    expect(apiErrorMessage(new ApiError(502, "", ""))).toBe("HTTP 502");
  });

  it("非 ApiError → 原样消息", () => {
    expect(apiErrorMessage(new Error("network down"))).toBe("network down");
    expect(apiErrorMessage("boom")).toBe("boom");
  });
});
