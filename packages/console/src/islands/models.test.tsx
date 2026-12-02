import { act, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* models-main 裸岛入口契约测试（P2 槽位8）：legacy 双触发器接管——
 * 1) tabRenderers['tab-inference']（router 进视图/头部刷新）→ refreshSeq 自增
 *    （面板快照重读 + 池索引重取）；
 * 2) store.on('tab_active')：isGroupActive('tab-inference') 进/离 → active 翻转
 *    + activeSeq 自增（进入重取；离页不重取）。
 * 模块级自挂载：vi.resetModules() + 动态 import 驱动真实入口路径。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const SNAP = {
  models: [{ name: "m1", type: "vllm", active: true, mode: "exclusive" }],
  sleep_states: {},
  services_info: { m1: { mode: "exclusive", type: "vllm", port: 8001 } },
  status: { gpu_mode: "exclusive", scenario_active: {} },
};

type Listener = (p?: unknown) => void;

function stubStore(opts: { active?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const state = { active: opts.active ?? true };
  vi.stubGlobal("store", {
    get: (k: string) =>
      k === "models" ? SNAP.models
      : k === "sleep_states" ? SNAP.sleep_states
      : k === "services_info" ? SNAP.services_info
      : k === "status" ? SNAP.status
      : undefined,
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: (id: string) => state.active && id === "tab-inference",
    forceRefresh: vi.fn(),
  });
  return { listeners, state };
}

function stubFetch() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string | URL) => {
    const full = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(full);
    if (full.startsWith("/admin/model-pools")) {
      return jsonResponse({ revision: 1, configured: true, pools: {} });
    }
    return new Response(null, { status: 404 });
  }));
  return calls;
}

const nPools = (calls: string[]) =>
  calls.filter((u) => u.startsWith("/admin/model-pools")).length;

async function mountIsland() {
  await import("./models");
  await act(async () => {});
}

beforeEach(() => {
  document.body.innerHTML = '<div id="af-island-models-main"></div>';
  window.location.hash = "#/models";
});

afterEach(() => {
  document.body.innerHTML = "";
  window.location.hash = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
});

describe("models-main 裸岛入口（legacy 触发器接管）", () => {
  it("挂载即注册 tabRenderers['tab-inference'] + 初始池索引取数", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    expect(typeof window.tabRenderers?.["tab-inference"]).toBe("function");
    await waitFor(() => expect(nPools(calls)).toBe(1));
  });

  it("tabRenderer 调用（router 进视图/头部刷新接管）→ 池索引重取", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() => expect(nPools(calls)).toBe(1));
    await act(async () => { window.tabRenderers!["tab-inference"]!({}); });
    await waitFor(() => expect(nPools(calls)).toBe(2));
  });

  it("tab_active：进入 → 重取；切离 → 不重取（快照重渲染 gate）", async () => {
    const { listeners, state } = stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() => expect(nPools(calls)).toBe(1));

    // 面板与岛入口各自注册 tab_active（面板更新 activeRef，岛驱动 seq）——
    // store 真实派发是广播：全部监听器都收到
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-inference")); });
    await waitFor(() => expect(nPools(calls)).toBe(2));

    state.active = false;
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-other")); });
    expect(nPools(calls)).toBe(2);
  });

  it("无挂载点 fail-soft（不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    const calls = stubFetch();
    await mountIsland();
    expect(window.tabRenderers?.["tab-inference"]).toBeUndefined();
    expect(calls).toHaveLength(0);
  });
});
