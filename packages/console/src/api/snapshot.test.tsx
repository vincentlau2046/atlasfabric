import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SnapshotClient, useSnapshot } from "./snapshot";

function jsonResponse(body: unknown, status = 200, etag: string | null = null) {
  const headers = new Headers();
  if (etag) headers.set("ETag", etag);
  return new Response(JSON.stringify(body), { status, headers });
}

afterEach(() => vi.unstubAllGlobals());

describe("F3 SnapshotClient（ETag + 乱序守卫必实现项）", () => {
  it("首拉 200 落缓存 + ETag；次拉带 If-None-Match；304 保持现显示数据", async () => {
    const client = new SnapshotClient();
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ v: 1 }, 200, 'W/"e1"'))
      .mockResolvedValueOnce(new Response(null, { status: 304 }));
    vi.stubGlobal("fetch", fetchMock);

    const first = await client.fetch();
    expect(first).toEqual({ v: 1 });

    const second = await client.fetch();
    expect(second).toEqual({ v: 1 }); // 304 → 保持现显示
    const [url, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(url).toBe("/api/snapshot");
    expect((init.headers as Record<string, string>)["If-None-Match"]).toBe('W/"e1"');
  });

  it("force 跳过 If-None-Match", async () => {
    const client = new SnapshotClient();
    client.__test_reset({ v: 0 }, 'W/"e0"');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ v: 2 }, 200, 'W/"e2"'));
    vi.stubGlobal("fetch", fetchMock);
    await client.fetch(true);
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.headers).toEqual({});
  });

  it("乱序守卫：旧序 200 迟到 → 不回写 last、不改写 ETag（v7.12.19 F2 语义延续）", async () => {
    const client = new SnapshotClient();
    // seq1 = 慢请求（旧数据 A）；seq2 = 快请求（新数据 B）
    let resolveSlow: (r: Response) => void = () => {};
    const slowPromise = new Promise<Response>((r) => { resolveSlow = r; });
    // 基础实现每次新建 Response（body 只可读一次；同实例复用会炸第三次 fetch）。
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse({ v: "B" }, 200, 'W/"eB"'));
    fetchMock.mockReturnValueOnce(slowPromise);
    vi.stubGlobal("fetch", fetchMock);

    const slow = client.fetch();
    const fast = await client.fetch(); // seq2 先完成 → last = B, etag = eB
    expect(fast).toEqual({ v: "B" });

    resolveSlow(jsonResponse({ v: "A" }, 200, 'W/"eA"'));
    const staleResult = await slow; // seq1 迟到 → 丢弃，返回当前 last
    expect(staleResult).toEqual({ v: "B" });

    // 下一次请求仍用 eB（未被迟到响应的 eA 改写）
    await client.fetch();
    const [, init] = fetchMock.mock.calls[2] as [string, RequestInit];
    expect((init.headers as Record<string, string>)["If-None-Match"]).toBe('W/"eB"');
  });

  it("非 2xx → ApiError", async () => {
    const client = new SnapshotClient();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("down", { status: 503 })));
    await expect(client.fetch()).rejects.toMatchObject({ status: 503 });
  });
});

describe("useSnapshot hook", () => {
  it("经 QueryClient 流转出数据", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ gpu: "idle" }, 200, 'W/"s1"')));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useSnapshot(), { wrapper });
    await waitFor(() => expect(result.current.data).toEqual({ gpu: "idle" }));
  });
});
