import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchAnomalies } from "./anomalies";

afterEach(() => {
  vi.unstubAllGlobals();
});

const EVENT = {
  id: "1990f0a1-0001", ts: "2026-12-05T10:00:00Z", category: "auth", severity: "warning",
  model: "demo", message: "invalid_api_key 拒绝", status_code: 401,
  possible_cause: "密钥缺失或不在授权清单", detail: null,
};

describe("fetchAnomalies", () => {
  it("GET /api/anomalies?limit=20 → 事件数组透传", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      expect(url.pathname).toBe("/api/anomalies");
      expect(url.searchParams.get("limit")).toBe("20");
      return new Response(JSON.stringify({ events: [EVENT], count: 1 }), { status: 200 });
    }));
    const out = await fetchAnomalies(20);
    expect(out).toEqual([EVENT]);
  });

  it("category/severity 过滤参数透传", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      expect(url.searchParams.get("category")).toBe("auth");
      expect(url.searchParams.get("severity")).toBe("warning");
      return new Response(JSON.stringify({ events: [], count: 0 }), { status: 200 });
    }));
    expect(await fetchAnomalies(20, { category: "auth", severity: "warning" })).toEqual([]);
  });

  it("HTTP 失败 → ApiError 抛出", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("x", { status: 503 })));
    await expect(fetchAnomalies(5)).rejects.toThrow(/API 503/);
  });
});
