import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchDevicePower, fetchMonitorReport } from "./usage";

/* /api/monitor-report + /api/device_power 类型化客户端（P2 槽位6；契约源 =
 * InferFabric api-spec/openapi.yaml 用量数据段，shape 源 monitor_report.py /
 * power_stats.py）。重点钉：查询串参数拼装与默认省略。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const REPORT = {
  window: "24h", scope: "all", collected_at: 1,
  coverage: { rows_scanned: 5, truncated: false },
  totals: { requests: 5, success_rate: 0.8, tokens_in: 100, tokens_out: 50,
    tokens_in_cached: 25, cost_estimate: 0.5, cost_coverage: "priced", cache_share: 0.25 },
  models: [], agents: [], series: [],
};

const POWER = {
  gran: "day", price_yuan_per_kwh: 1, buckets: [],
  totals: { kwh: 1, yuan: 1, avg_w: 90, count: 60 }, available: true, stream: "aggregate",
};

afterEach(() => vi.unstubAllGlobals());

describe("/api/* 用量数据类型化客户端", () => {
  it("monitor-report：window+scope 查询串，解析报告", async () => {
    const mock = vi.fn(async (url: string) => {
      expect(url).toBe("/api/monitor-report?window=24h&scope=all");
      return jsonResponse(REPORT);
    });
    vi.stubGlobal("fetch", mock);
    const r = await fetchMonitorReport("24h", "all");
    expect(r.totals.requests).toBe(5);
    expect(r.coverage.truncated).toBe(false);
  });

  it("monitor-report：7d 同形查询串（window+scope 全量拼装，无省略分支）", async () => {
    const mock = vi.fn(async (url: string) => {
      expect(url).toBe("/api/monitor-report?window=7d&scope=all");
      return jsonResponse(REPORT);
    });
    vi.stubGlobal("fetch", mock);
    await fetchMonitorReport("7d", "all");
  });

  it("device_power：gran 查询串，解析 totals/available", async () => {
    const mock = vi.fn(async (url: string) => {
      expect(url).toBe("/api/device_power?gran=week");
      return jsonResponse(POWER);
    });
    vi.stubGlobal("fetch", mock);
    const r = await fetchDevicePower("week");
    expect(r.available).toBe(true);
    expect(r.totals.avg_w).toBe(90);
    expect(r.stream).toBe("aggregate");
  });
});
