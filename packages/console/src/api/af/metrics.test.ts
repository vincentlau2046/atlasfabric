import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchMetrics, resolveWindowName } from "./metrics";

afterEach(() => {
  vi.unstubAllGlobals();
});

const SAMPLE = {
  window: "24h", from_ts: "2026-12-05T09:00:00Z", to_ts: "2026-12-05T11:00:00Z",
  totals: { requests: 12, errors: 2, error_rate: 0.166667, tokens_in: 30, tokens_in_cached: 4, tokens_out: 20 },
  by_model: [{ model: "m1", requests: 10, errors: 2, tokens_in: 30, tokens_in_cached: 4, tokens_out: 20,
               duration_sum_ms: 500, duration_p50_ms: 50, duration_p95_ms: 95, ttft_p50_ms: 20, ttft_p95_ms: 40 }],
  by_status: { "2xx": 10, "4xx": 0, "5xx": 2 },
};

describe("fetchMetrics", () => {
  it("GET /api/metrics?window=24h → 聚合形状透传", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      expect(url.pathname).toBe("/api/metrics");
      expect(url.searchParams.get("window")).toBe("24h");
      return new Response(JSON.stringify(SAMPLE), { status: 200 });
    }));
    expect(await fetchMetrics("24h")).toEqual(SAMPLE);
  });

  it("window=all → 查询参数透传", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      expect(url.searchParams.get("window")).toBe("all");
      return new Response(JSON.stringify({ ...SAMPLE, window: "all", from_ts: null }), { status: 200 });
    }));
    const out = await fetchMetrics("all");
    expect(out.from_ts).toBeNull();
  });

  it("HTTP 500 → ApiError 抛出（不吞错）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("boom", { status: 500 })));
    await expect(fetchMetrics("1h")).rejects.toThrow(/API 500/);
  });
});

describe("resolveWindowName", () => {
  it("合法窗口原样返回", () => {
    expect(resolveWindowName("1h")).toBe("1h");
    expect(resolveWindowName("all")).toBe("all");
  });
  it("非法值回退 24h", () => {
    expect(resolveWindowName("bogus")).toBe("24h");
  });
});
