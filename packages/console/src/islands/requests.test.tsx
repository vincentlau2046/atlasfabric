import { act, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* requests-main 岛入口契约测试（P2 槽位7，嵌套 sub 岛）：legacy 双触发器接管——
 * 1) tabRenderers['tab-monitor.log']（router 进视图/头部刷新）→ 强制重取
 *    （fetchPage(true)，绕 loadedKey）；
 * 2) store.on('tab_active')：进入 → syncVisibility（异常环刷新 + Live 门 +
 *    request_log 去重 no-op——同键新鲜不重发，legacy 同款）；切离 → 停 Live 不取。
 * 面板自管 route_params / local_models / parseHash 深链。
 * 模块级自挂载：vi.resetModules() + 动态 import 驱动真实入口路径。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PAGE = {
  logs: [{
    timestamp: 1700000000, model: "m-a", status: 200, tokens_in: 10, tokens_in_cached: 0,
    tokens_out: 5, ttft_ms: 10, duration_ms: 100, route: "local", key_name: "k1",
    agent: "claude-code", error: null, req_id: "r1", pool: null,
  }],
  count: 1, total: 1, failed_total: 0, until: 1700003600,
};

type Listener = (tab: string) => void;

function stubStore(opts: { active?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const state = { active: opts.active ?? true };
  vi.stubGlobal("store", {
    get: () => undefined,
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: (id: string) => state.active && id === "tab-monitor.log",
    forceRefresh: vi.fn(),
  });
  return { listeners, state };
}

function stubFetch() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string | URL) => {
    const full = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(full);
    if (full.startsWith("/api/request_log")) return jsonResponse(PAGE);
    if (full.startsWith("/api/anomalies")) return jsonResponse({ events: [] });
    return new Response(null, { status: 404 });
  }));
  return calls;
}

const nLog = (calls: string[]) => calls.filter((u) => u.startsWith("/api/request_log")).length;
const nAnom = (calls: string[]) => calls.filter((u) => u.startsWith("/api/anomalies")).length;

async function mountIsland() {
  await import("./requests");
  await act(async () => {});
}

beforeEach(() => {
  document.body.innerHTML = '<div id="af-island-requests-main"></div>';
  window.location.hash = "#/requests";
});

afterEach(() => {
  document.body.innerHTML = "";
  window.location.hash = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
  delete (window as { ifRequests?: unknown }).ifRequests;
});

describe("requests-main 岛入口（legacy 触发器接管，嵌套 sub 岛）", () => {
  it("挂载即注册 tabRenderers['tab-monitor.log'] + 初始取数（request_log + anomalies）", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    expect(typeof window.tabRenderers?.["tab-monitor.log"]).toBe("function");
    await waitFor(() => expect(nLog(calls)).toBe(1));
    expect(nAnom(calls)).toBe(1);
    const api = (window as { ifRequests?: { refresh?: unknown } }).ifRequests;
    expect(api && typeof api.refresh).toBe("function");
  });

  it("tabRenderer 调用（router 进视图/头部刷新接管）→ 强制重取（绕 loadedKey）", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() => expect(nLog(calls)).toBe(1));
    await act(async () => { window.tabRenderers!["tab-monitor.log"]!({}); });
    await waitFor(() => expect(nLog(calls)).toBe(2));
  });

  it("tab_active：进入 → 重取（until 锚定后 key 变化，固定窗口快照刷新）+ 异常环刷新；切离 → 停 Live 不取", async () => {
    const { listeners, state } = stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() => expect(nLog(calls)).toBe(1));
    expect(nAnom(calls)).toBe(1);

    await act(async () => { listeners.tab_active![0]!("tab-monitor.log"); });
    // 页 1 响应锚定 until 后 key ≠ loadedKey（legacy key 含 _until，requests.js:108）
    // → 重取 = 固定窗口快照刷新（带 until）；异常环每次激活刷新
    await waitFor(() => {
      expect(nLog(calls)).toBe(2);
      expect(calls.some((u) => u.includes("until=1700003600"))).toBe(true);
    });
    await waitFor(() => expect(nAnom(calls)).toBe(2));

    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-other"); });
    expect(nLog(calls)).toBe(2);
    expect(nAnom(calls)).toBe(2);
  });

  it("无挂载点 fail-soft（不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    const calls = stubFetch();
    await mountIsland();
    expect(window.tabRenderers?.["tab-monitor.log"]).toBeUndefined();
    expect(calls).toHaveLength(0);
  });
});
