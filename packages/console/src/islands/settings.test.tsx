import { act, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* settings 岛入口契约测试（P2 槽位5）：legacy 双触发器接管——
 * 1) tabRenderers['tab-settings']（forceRefresh）→ status 重取（seq 自增
 *    顺带清一次性明文，legacy tabRenderers clearReveal 同款）；
 * 2) store.on('tab_active')：进入 → 重取；切离 → 不重取。
 * 网关控制卡重渲染走 sync_meta 订阅（面板内部），岛层不重复接管。
 * 模块级自挂载：vi.resetModules() + 动态 import 驱动真实入口路径。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const STATUS = {
  active: true, policy: "all", enforced: true, key_count: 2, keys: [], password_set: true,
};

type Listener = (tab: string) => void;

function stubStore(opts: { active?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const state = { active: opts.active ?? true };
  vi.stubGlobal("store", {
    get: (k: string) =>
      k === "local_models" ? {} : k === "sync_meta" ? {} : undefined,
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: (id: string) => state.active && id === "tab-settings",
    forceRefresh: vi.fn(),
  });
  return { listeners, state };
}

function stubFetch() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string | URL) => {
    const full = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(full.split("?")[0]);
    if (full === "/admin/security/status") return jsonResponse(STATUS);
    return new Response(null, { status: 404 });
  }));
  return calls;
}

async function mountIsland() {
  await import("./settings");
  await act(async () => {});
}

beforeEach(() => {
  document.body.innerHTML = '<div id="af-island-settings"></div>';
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
});

describe("settings 岛入口（legacy 触发器接管）", () => {
  it("挂载即注册 tabRenderers['tab-settings'] + tab_active 订阅 + 初始 status 拉取", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    expect(typeof window.tabRenderers?.["tab-settings"]).toBe("function");
    expect(calls.filter((u) => u === "/admin/security/status")).toHaveLength(1);
  });

  it("tabRenderer 调用（forceRefresh 接管）→ status 重取", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/security/status")).toHaveLength(1));
    await act(async () => { window.tabRenderers!["tab-settings"]!({}); });
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/security/status")).toHaveLength(2));
  });

  it("tab_active：进入本子页 → 重取；切离 → 不重取", async () => {
    const { listeners, state } = stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/security/status")).toHaveLength(1));

    await act(async () => { listeners.tab_active![0]!("tab-settings"); });
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/security/status")).toHaveLength(2));

    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-requests"); });
    expect(calls.filter((u) => u === "/admin/security/status")).toHaveLength(2);
  });

  it("无挂载点 fail-soft（不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    const calls = stubFetch();
    await mountIsland();
    expect(window.tabRenderers?.["tab-settings"]).toBeUndefined();
    expect(calls).toHaveLength(0);
  });
});
