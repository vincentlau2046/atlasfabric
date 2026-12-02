import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchAnomalies } from "./anomalies";

afterEach(() => vi.unstubAllGlobals());

describe("/api/anomalies 类型化客户端", () => {
  it("默认载荷 since=0&limit=100；过滤参数进 query（legacy 同款）", async () => {
    const fetchMock = vi.fn(async (_url: string) =>
      new Response(JSON.stringify({ events: [], count: 0 }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);

    await fetchAnomalies();
    const [url1] = fetchMock.mock.calls[0]!;
    expect(url1).toBe("/api/anomalies?since=0&limit=100");

    await fetchAnomalies({ category: "routing", severity: "critical" });
    const [url2] = fetchMock.mock.calls[1]!;
    expect(url2).toBe("/api/anomalies?since=0&limit=100&category=routing&severity=critical");
  });

  it("空过滤不产生空值参数", async () => {
    const fetchMock = vi.fn(async (_url: string) =>
      new Response(JSON.stringify({ events: [], count: 0 }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await fetchAnomalies({ category: "", severity: "" });
    const [url] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/anomalies?since=0&limit=100");
  });

  it("500 → ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify({ error: "anomalies unavailable" }), { status: 500 })));
    await expect(fetchAnomalies()).rejects.toMatchObject({ status: 500 });
  });
});
