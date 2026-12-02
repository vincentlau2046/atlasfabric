import { act, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* status-main 裸岛入口契约测试（P2 槽位9）：legacy 双触发器接管——
 * 1) tabRenderers['tab-overview']（router 进视图/头部刷新）→ refreshSeq 自增
 *    （快照重读；异常/警告 TTL 内不重复请求）；
 * 2) store.on('tab_active')：isGroupActive('tab-overview') 进/离 → active 翻转
 *    + activeSeq 自增；无 isGroupActive 时壳 id 兜底 tabId === 'tab-status'
 *    （legacy overview.js:735 的 `tab === 'tab-overview'` 在 store A2 后为死判据，
 *    岛侧不同沿用——本测试钉死兜底方向）。
 * 模块级自挂载：vi.resetModules() + 动态 import 驱动真实入口路径。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const SNAP: Record<string, unknown> = {
  models: [{ name: "m1", type: "vllm", active: true, served_name: "s1" }],
  active_services: ["m1"],
  services_info: { m1: { type: "vllm", port: 8001 } },
  sleep_states: {},
  token_stats: {},
  cpu: { pct: 10 },
  device: null,
  gpu_util: {},
  gpu: {},
  memory_kind: "unknown",
  history: [],
  request_log: [],
  switch_target: null,
};

type Listener = (p?: unknown) => void;

function stubStore(opts: { active?: boolean; withGroup?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const state = { active: opts.active ?? true };
  let getCalls = 0;
  const store: Record<string, unknown> = {
    get: (k: string) => { getCalls += 1; return SNAP[k]; },
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    forceRefresh: vi.fn(),
  };
  if (opts.withGroup !== false) {
    store.isGroupActive = (id: string) => state.active && id === "tab-overview";
  }
  vi.stubGlobal("store", store);
  return {
    listeners, state,
    getCalls: () => getCalls,
    dispatchSyncMeta: () => listeners.sync_meta?.forEach((cb) => cb()),
  };
}

function stubFetch() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string | URL) => {
    const full = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(full);
    if (full.startsWith("/api/anomalies")) {
      return jsonResponse({ events: [], count: 0 });
    }
    return new Response(null, { status: 404 });
  }));
  return calls;
}

async function mountIsland() {
  await import("./status");
  await act(async () => {});
}

beforeEach(() => {
  document.body.innerHTML = '<div id="af-island-status-main"></div>';
  window.location.hash = "#/status";
});

afterEach(() => {
  document.body.innerHTML = "";
  window.location.hash = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
});

describe("status-main 裸岛入口（legacy 触发器接管）", () => {
  it("挂载即注册 tabRenderers['tab-overview'] + 初始异常/警告取数", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    expect(typeof window.tabRenderers?.["tab-overview"]).toBe("function");
    await waitFor(() => expect(calls.filter((u) => u.startsWith("/api/anomalies")).length).toBe(2));
  });

  it("tabRenderer 调用（router 进视图/头部刷新接管）→ 快照重读（异常 TTL 内不重复请求）", async () => {
    const ctx = stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() => expect(calls.length).toBe(2));
    const nAnom = calls.filter((u) => u.startsWith("/api/anomalies")).length;
    const before = ctx.getCalls();
    await act(async () => { window.tabRenderers!["tab-overview"]!({}); });
    expect(ctx.getCalls()).toBeGreaterThan(before); // 快照重读
    expect(calls.filter((u) => u.startsWith("/api/anomalies")).length).toBe(nAnom); // 15s TTL 命中
  });

  it("tab_active：isGroupActive 主路径——进入重读；离页 sync_meta 不再重读", async () => {
    const { listeners, state, dispatchSyncMeta } = stubStore();
    stubFetch();
    SNAP.active_services = [];
    await mountIsland();
    await waitFor(() => expect(screen.getByText("无活跃模型")).toBeInTheDocument());

    // 进入：seq 自增 → loadAll 重读快照（此刻 store 已有新数据 → UI 翻新）
    SNAP.active_services = ["m1"];
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-status")); });
    await waitFor(() => expect(screen.getByText("s1")).toBeInTheDocument());

    // 离页：sync_meta 只刷遥测带（renderRail 直读 store），不触发 loadAll
    state.active = false;
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-requests")); });
    SNAP.active_services = [];
    dispatchSyncMeta();
    expect(screen.getByText("s1")).toBeInTheDocument(); // UI 未翻新 = 未重读
  });

  it("兜底：无 isGroupActive 时 tabId === 'tab-status' 才算进入（legacy 死判据不复用）", async () => {
    const { listeners, dispatchSyncMeta } = stubStore({ withGroup: false });
    stubFetch();
    SNAP.active_services = [];
    await mountIsland();
    await waitFor(() => expect(screen.getByText("无活跃模型")).toBeInTheDocument());

    // A2 载荷 'tab-overview'（legacy 死判据）→ 兜底判离页
    SNAP.active_services = ["m1"];
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-overview")); });
    dispatchSyncMeta();
    expect(screen.getByText("无活跃模型")).toBeInTheDocument();

    // 壳 id 'tab-status' → 兜底判进入 → 重读
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-status")); });
    await waitFor(() => expect(screen.getByText("s1")).toBeInTheDocument());
  });

  it("非 status hash（#/models）→ 挂载但初始离页：不取数、sync_meta 不触发重读", async () => {
    const { dispatchSyncMeta } = stubStore();
    const calls = stubFetch();
    window.location.hash = "#/models";
    await mountIsland();
    await waitFor(() => expect(screen.getByText("s1")).toBeInTheDocument()); // 快照本地读（零 /api）
    expect(calls.filter((u) => u.startsWith("/api/anomalies")).length).toBe(0); // 离页不发请求
    SNAP.active_services = [];
    dispatchSyncMeta();
    expect(screen.getByText("s1")).toBeInTheDocument(); // 初始 inactive：sync_meta 不 loadAll
  });

  it("无挂载点 fail-soft（不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    const calls = stubFetch();
    await mountIsland();
    expect(window.tabRenderers?.["tab-overview"]).toBeUndefined();
    expect(calls).toHaveLength(0);
  });
});
