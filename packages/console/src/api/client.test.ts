import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, apiFetch } from "./client";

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
