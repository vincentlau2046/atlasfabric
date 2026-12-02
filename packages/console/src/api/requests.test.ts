import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchAnomalies, fetchRequestLog } from "./requests";

/* /api/request_log window 模式 + /api/anomalies 类型化客户端（P2 槽位7）。
 * 重点钉：查询串拼装与 legacy requests.js buildQuery 同形——空筛选省略、
 * limit=50 固定、offset=(page-1)*50、until 仅深页携带。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PAGE = {
  logs: [{
    timestamp: 1700000000, model: "m-a", status: 200, tokens_in: 100, tokens_in_cached: 25,
    tokens_out: 50, ttft_ms: 120, duration_ms: 800.6, route: "local", key_name: "k1",
    agent: "claude-code", error: null, req_id: "r1", pool: null,
  }],
  count: 1, total: 120, failed_total: 3, until: 1700003600,
};

afterEach(() => vi.unstubAllGlobals());

describe("/api/request_log + /api/anomalies 类型化客户端", () => {
  it("page 1 无 until：window+筛选+limit+offset（空筛选省略）", async () => {
    const mock = vi.fn(async (url: string) => {
      expect(url).toBe("/api/request_log?window=24h&limit=50&offset=0");
      return jsonResponse(PAGE);
    });
    vi.stubGlobal("fetch", mock);
    const r = await fetchRequestLog({ window: "24h" }, 1, null);
    expect(r.total).toBe(120);
    expect(r.failed_total).toBe(3);
    expect(r.until).toBe(1700003600);
    expect(r.logs![0]!.req_id).toBe("r1");
  });

  it("深页翻页携带 until + 全筛选（q 字面量经 encodeURIComponent）", async () => {
    const mock = vi.fn(async (url: string) => {
      expect(url).toBe("/api/request_log?window=7d&status=5xx&model=m%20a&agent=c%26d&q=a%3Db%26c&limit=50&offset=50&until=1700003600");
      return jsonResponse(PAGE);
    });
    vi.stubGlobal("fetch", mock);
    await fetchRequestLog(
      { window: "7d", status: "5xx", model: "m a", agent: "c&d", q: "a=b&c" },
      2, 1700003600,
    );
  });

  it("anomalies：有界环查询串 + events 解析", async () => {
    const mock = vi.fn(async (url: string) => {
      expect(url).toBe("/api/anomalies?since=0&limit=200");
      return jsonResponse({ events: [{ ts: 1700000001, model: "m-a", status_code: 500, category: "upstream", message: "boom" }] });
    });
    vi.stubGlobal("fetch", mock);
    const r = await fetchAnomalies();
    expect(r.events).toHaveLength(1);
    expect(r.events[0]!.status_code).toBe(500);
  });
});
