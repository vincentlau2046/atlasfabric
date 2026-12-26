/* R1 · T-11——池行健康条与状态页异常入口：
 * 健康投影呈现（文字+色彩双通道）、旧服务降级语、StatusWorkbench 异常入口。 */
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PoolsWorkbench } from "./PoolsWorkbench";
import { StatusWorkbench } from "./StatusWorkbench";
import type { PoolHealthView } from "../api/pools";

afterEach(() => vi.unstubAllGlobals());

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const POOL = {
  "fabric-h": {
    enabled: true, strategy: "priority_failover",
    allowed_locations: ["cloud"], allow_cross_location: false,
    max_attempts: 3, deadline_ms: 60000,
    candidates: [{ id: "c1", priority: 1, kind: "cloud", provider: "prov", model_id: "m1" },
                 { id: "c2", priority: 2, kind: "cloud", provider: "prov", model_id: "m2" }],
  },
};

const OBSERVED_AT = 1_798_300_000;

function healthView() {
  return {
    observed_at: OBSERVED_AT,
    candidates: {
      c1: { state: "cooling", scope: "endpoint", reason_code: "cooldown_active",
            evidence: null, observed_at: Date.now(), last_success_at: null,
            remaining_ms: 42_000, probe_in_flight: false },
      c2: { state: "healthy", scope: null, reason_code: "recent_success",
            evidence: null, observed_at: Date.now(), last_success_at: Date.now(),
            remaining_ms: 0, probe_in_flight: false },
    },
    summary: { openai: { available: 1, total: 2, exclusions: { cooldown: 1 } },
               anthropic: { available: 1, total: 2, exclusions: {} } },
  };
}

function stubPoolsStatus(opts: { health?: PoolHealthView | "missing";
                                 fail?: boolean } = {}) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    if (url.pathname === "/admin/pools/status") {
      if (opts.fail) return jsonResponse({ error: "boom" }, 500);
      const base = { pools: { "fabric-h": {
        openai: { pool: "fabric-h", chosen: { id: "c2" }, error: null,
          ordered: [{ id: "c2" }], decisions: [], compatible_count: 1 },
        anthropic: { pool: "fabric-h", chosen: null, error: "no_ready_target",
          ordered: [], decisions: [], compatible_count: 0 },
      } } };
      if (opts.health !== "missing") {
        (base.pools["fabric-h"] as Record<string, unknown>).health =
          opts.health ?? healthView();
      }
      return jsonResponse(base);
    }
    if (url.pathname === "/admin/pools") return jsonResponse({ revision: 1, pools: POOL });
    if (url.pathname === "/admin/pools/catalog") return jsonResponse({ cloud: [], local: [] });
    if (url.pathname === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    if (url.pathname === "/api/gpu") return jsonResponse({ source: "none" });
    if (url.pathname === "/api/metrics/daily") return jsonResponse({ days: [] });
    if (url.pathname === "/api/metrics/providers") return jsonResponse({ providers: [] });
    return jsonResponse({}, 404);
  }));
}

function renderWith(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("R1 池行健康条", () => {
  it("健康投影呈现：状态文字+scope+冷却剩余（文字与色彩双通道）", async () => {
    stubPoolsStatus();
    renderWith(<PoolsWorkbench />);
    const strip = await screen.findByTestId("pool-health-strip-fabric-h");
    await waitFor(() => expect(strip.textContent).toContain("健康（可选 1/2"));
    const c1 = screen.getByTestId("ph-fabric-h-c1");
    expect(c1.textContent).toContain("冷却");
    expect(c1.textContent).toContain("（端点级）");
    expect(c1.textContent).toMatch(/剩余 \d+s/);
    expect(c1.getAttribute("aria-label")).toContain("冷却");
    const c2 = screen.getByTestId("ph-fabric-h-c2");
    expect(c2.textContent).toContain("健康");
    expect(screen.getByTestId("source-badge-live")).toHaveTextContent(
      new Date(OBSERVED_AT * 1000).toLocaleString(),
    );
  });

  it("旧服务缺 health 字段：显示「暂无健康数据」", async () => {
    stubPoolsStatus({ health: "missing" });
    renderWith(<PoolsWorkbench />);
    const missing = await screen.findByTestId("pools-health-missing-fabric-h");
    expect(missing.textContent).toContain("暂无健康数据");
  });

  it("status 请求失败：显示「读取失败」", async () => {
    stubPoolsStatus({ fail: true });
    renderWith(<PoolsWorkbench />);
    const fail = await screen.findByTestId("pools-health-readfail-fabric-h");
    expect(fail.textContent).toContain("读取失败");
  });
});

describe("R1 StatusWorkbench 异常入口", () => {
  it("存在冷却/异常候选：异常卡显示池链接与 scope 说明", async () => {
    stubPoolsStatus();
    renderWith(<StatusWorkbench />);
    const entry = await screen.findByTestId("status-health-entry");
    expect(entry.textContent).toContain("fabric-h");
    const go = screen.getByTestId("status-health-go-fabric-h");
    expect(go.getAttribute("href")).toBe("#/pools?pool=fabric-h");
    expect(entry.textContent).toContain("端点级");
  });

  it("全部健康：不渲染异常卡", async () => {
    stubPoolsStatus({ health: {
      observed_at: Date.now(),
      candidates: { c1: { state: "healthy" as const, scope: null,
        reason_code: "recent_success", evidence: null, observed_at: Date.now(),
        last_success_at: Date.now(), remaining_ms: 0, probe_in_flight: false } },
      summary: { openai: { available: 1, total: 1, exclusions: { cooldown: 0 } },
                 anthropic: { available: 0, total: 1, exclusions: {} } },
    } });
    renderWith(<StatusWorkbench />);
    await waitFor(() => expect(screen.queryByTestId("status-health-entry")).toBeNull());
  });
});
