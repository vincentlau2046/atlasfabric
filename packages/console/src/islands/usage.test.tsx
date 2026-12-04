import { act, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* usage 岛入口契约测试（P2 槽位6，view 级岛）：legacy 双触发器接管——
 * 1) tabRenderers['tab-monitor.usage']（router 进视图 / 头部刷新）→ 重取；
 * 2) store.on('tab_active')：进入（isGroupActive 组键）→ 重取；切离 → 不重取。
 * 面板自取数（无 QueryClient）：初始挂载即 monitor-report + device_power 各一。
 * 模块级自挂载：vi.resetModules() + 动态 import 驱动真实入口路径。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const REPORT = {
  window: "24h", scope: "all", collected_at: 1,
  coverage: { rows_scanned: 1, truncated: false },
  totals: { requests: 1, success_rate: 1, tokens_in: 10, tokens_out: 5,
    tokens_in_cached: 0, cost_estimate: null, cost_coverage: "unpriced", cache_share: null },
  models: [], agents: [], series: [],
};

const POWER = {
  gran: "day", price_yuan_per_kwh: 1, buckets: [],
  totals: { kwh: 1, yuan: 1, avg_w: 90, count: 60 }, available: true, stream: "aggregate",
};

type Listener = (tab: string) => void;

function stubStore(opts: { active?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const state = { active: opts.active ?? true };
  vi.stubGlobal("store", {
    get: () => undefined,
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: (id: string) => state.active && id === "tab-monitor.usage",
    forceRefresh: vi.fn(),
  });
  return { listeners, state };
}

function stubFetch() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string | URL) => {
    const full = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(full);
    if (full.startsWith("/api/monitor-report")) return jsonResponse(REPORT);
    if (full.startsWith("/api/device_power")) return jsonResponse(POWER);
    return new Response(null, { status: 404 });
  }));
  return calls;
}

const nReport = (calls: string[]) =>
  calls.filter((u) => u.startsWith("/api/monitor-report")).length;

async function mountIsland() {
  await import("./usage");
  await act(async () => {});
}

beforeEach(() => {
  document.body.innerHTML = '<div id="af-island-usage"></div>';
  // view 级岛初始 active 取自哈希（#/usage）——模拟 router 已进本视图
  window.location.hash = "#/usage";
});

afterEach(() => {
  document.body.innerHTML = "";
  window.location.hash = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
});

describe("usage 岛入口（legacy 触发器接管，view 级）", () => {
  it("挂载即注册 tabRenderers['tab-monitor.usage'] + tab_active 订阅 + 初始取数", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    expect(typeof window.tabRenderers?.["tab-monitor.usage"]).toBe("function");
    await waitFor(() => expect(nReport(calls)).toBe(1));
    expect(calls.some((u) => u === "/api/device_power?gran=day")).toBe(true);
  });

  it("tabRenderer 调用（router 进视图 / 头部刷新接管）→ 重取", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() => expect(nReport(calls)).toBe(1));
    await act(async () => { window.tabRenderers!["tab-monitor.usage"]!({}); });
    await waitFor(() => expect(nReport(calls)).toBe(2));
  });

  it("tab_active：进入本视图 → 重取；切离 → 不重取", async () => {
    const { listeners, state } = stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() => expect(nReport(calls)).toBe(1));

    await act(async () => { listeners.tab_active![0]!("tab-usage"); });
    await waitFor(() => expect(nReport(calls)).toBe(2));

    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-requests"); });
    expect(nReport(calls)).toBe(2);
  });

  it("无挂载点 fail-soft（不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    const calls = stubFetch();
    await mountIsland();
    expect(window.tabRenderers?.["tab-monitor.usage"]).toBeUndefined();
    expect(calls).toHaveLength(0);
  });
});
