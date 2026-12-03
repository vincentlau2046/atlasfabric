import { act, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

/* routing 岛入口契约测试（P2 槽位11 段3，view 级岛，usage 同款配方）：
 * - 挂载注册 tabRenderers['tab-model-pools']（store.forceRefresh 按
 *   VIEW_GROUPS['routing'] = ['tab-model-pools'] 派发）+ 初始取数（hash #/routing）；
 * - tab_active 双触发：进入（isGroupActive 主路径 / 壳 id 兜底）→ 重取，
 *   切离 → 不重取；
 * - A04：legacy store.on() 返回退订函数（store.js:117-123）——岛消费返回值，
 *   卸载时退订 + renderer 槽复原（首订 1 次、卸载后退订恰 1 次）；
 * - 无挂载点 fail-soft；初始非本视图不取数，renderer 触发后激活。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

type Listener = (tab: string) => void;

function stubStore(opts: { active?: boolean; noGroup?: boolean; noUnsub?: boolean; deadGroup?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const state = { active: opts.active ?? true };
  const offs: ReturnType<typeof vi.fn>[] = [];
  const on = (key: string, cb: Listener) => {
    (listeners[key] ??= []).push(cb);
    if (opts.noUnsub) return undefined;
    const off = vi.fn();   // 每次订阅独立退订句柄（store.js 同款：删的是自己）
    offs.push(off);
    return off;
  };
  const store: Record<string, unknown> = { get: () => undefined, on, forceRefresh: vi.fn() };
  if (!opts.noGroup) {
    // deadGroup = router 缺失场景：store.switchTab 存壳 id，组键比较恒假
    store.isGroupActive = opts.deadGroup
      ? () => false
      : (id: string) => state.active && id === "tab-model-pools";
  }
  vi.stubGlobal("store", store);
  return { listeners, state, offs };
}

function stubFetch() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string | URL) => {
    const full = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(full);
    if (full === "/admin/model-pools") {
      return jsonResponse({ revision: 7, configured: true, load_error: null,
        raw: { schema_version: 1, pools: {} }, pools: {} });
    }
    if (full === "/admin/model-pools/status") return jsonResponse({ revision: 7, pools: {} });
    if (full === "/admin/model-pools/runtime") return jsonResponse({ pools: {} });
    if (full === "/admin/model-pools/latency") return jsonResponse({ pools: {} });
    if (full === "/admin/model-pools/events") return jsonResponse({ pools: {} });
    return new Response(null, { status: 404 });
  }));
  return calls;
}

/** def/status 硬失败成对（runtime/latency/events 尽力而为）——以 status 计数。 */
const nSnap = (calls: string[]) =>
  calls.filter((u) => u === "/admin/model-pools/status").length;

async function mountEntry() {
  await import("./routing");
  await act(async () => {});
}

afterEach(() => {
  document.body.innerHTML = "";
  window.location.hash = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
});

describe("routing 岛入口（legacy 触发器接管，view 级）", () => {
  it("挂载即注册 tabRenderers['tab-model-pools'] + tab_active 订阅 + 初始取数", async () => {
    document.body.innerHTML = '<div id="af-island-routing"></div>';
    window.location.hash = "#/routing";
    stubStore();
    const calls = stubFetch();
    await mountEntry();
    expect(typeof window.tabRenderers?.["tab-model-pools"]).toBe("function");
    await waitFor(() => expect(nSnap(calls)).toBe(1));
  });

  it("tabRenderer 调用（router 进视图 / 头部刷新接管）→ 重取", async () => {
    document.body.innerHTML = '<div id="af-island-routing"></div>';
    window.location.hash = "#/routing";
    stubStore();
    const calls = stubFetch();
    await mountEntry();
    await waitFor(() => expect(nSnap(calls)).toBe(1));
    await act(async () => { window.tabRenderers!["tab-model-pools"]!({}); });
    await waitFor(() => expect(nSnap(calls)).toBe(2));
  });

  it("tab_active：进入本视图（组键主路径）→ 重取；切离 → 不重取", async () => {
    document.body.innerHTML = '<div id="af-island-routing"></div>';
    window.location.hash = "#/routing";
    const { listeners, state } = stubStore();
    const calls = stubFetch();
    await mountEntry();
    await waitFor(() => expect(nSnap(calls)).toBe(1));

    await act(async () => { listeners.tab_active![0]!("tab-routing"); });
    await waitFor(() => expect(nSnap(calls)).toBe(2));

    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-requests"); });
    expect(nSnap(calls)).toBe(2);
  });

  it("无 isGroupActive 时壳 id 兜底：tab-routing 激活、其余不激活", async () => {
    document.body.innerHTML = '<div id="af-island-routing"></div>';
    window.location.hash = "#/routing";
    const { listeners } = stubStore({ noGroup: true });
    const calls = stubFetch();
    await mountEntry();
    await waitFor(() => expect(nSnap(calls)).toBe(1));
    await act(async () => { listeners.tab_active![0]!("tab-routing"); });
    await waitFor(() => expect(nSnap(calls)).toBe(2));
    await act(async () => { listeners.tab_active![0]!("tab-model-pools"); });
    expect(nSnap(calls)).toBe(2);   // 兜底只认壳 id，legacy 组键不算激活
  });

  it("初始哈希非本视图：不取数；renderer 触发（进视图）→ 激活重取", async () => {
    document.body.innerHTML = '<div id="af-island-routing"></div>';
    window.location.hash = "#/models";
    stubStore();
    const calls = stubFetch();
    await mountEntry();
    await act(async () => {});
    expect(nSnap(calls)).toBe(0);
    await act(async () => { window.tabRenderers!["tab-model-pools"]!({}); });
    await waitFor(() => expect(nSnap(calls)).toBe(1));
  });

  it("无挂载点 fail-soft（不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    stubStore();
    const calls = stubFetch();
    await mountEntry();
    expect(window.tabRenderers?.["tab-model-pools"]).toBeUndefined();
    expect(calls).toHaveLength(0);
  });

  it("段3-F3 router 缺失时兜底可达：组键恒假 + 壳 id tab-routing 仍激活（OR 组合）", async () => {
    document.body.innerHTML = '<div id="af-island-routing"></div>';
    window.location.hash = "#/models";
    const { listeners } = stubStore({ deadGroup: true });
    const calls = stubFetch();
    await mountEntry();
    await act(async () => {});
    expect(nSnap(calls)).toBe(0);
    await act(async () => { listeners.tab_active![0]!("tab-routing"); });
    await waitFor(() => expect(nSnap(calls)).toBe(1));
    await act(async () => { listeners.tab_active![0]!("tab-status"); });
    expect(nSnap(calls)).toBe(1);
  });

  it("A04：消费 store.on 退订——卸载只退订自己，renderer 槽复原；重挂重新注册", async () => {
    document.body.innerHTML = '<div id="af-island-routing"></div>';
    window.location.hash = "#/routing";
    const legacyRenderer = vi.fn();
    window.tabRenderers = { "tab-model-pools": legacyRenderer };
    const { offs } = stubStore();
    const calls = stubFetch();
    const { RoutingIsland } = await import("./routing");
    await act(async () => {});
    expect(typeof window.tabRenderers?.["tab-model-pools"]).toBe("function");
    expect(window.tabRenderers!["tab-model-pools"]).not.toBe(legacyRenderer);
    await waitFor(() => expect(nSnap(calls)).toBe(1));
    expect(offs).toHaveLength(1);          // 入口首订 1 次
    const entryOff = offs[0]!;

    // 组件实例（额外挂载）：自己的订阅自己退订——入口实例不受影响
    const utils = render(<RoutingIsland />);
    await waitFor(() => expect(nSnap(calls)).toBeGreaterThanOrEqual(1));
    expect(offs).toHaveLength(2);          // 重挂 = 重新订阅
    utils.unmount();
    expect(offs[1]!).toHaveBeenCalledTimes(1);   // 卸载 → 恰退订一次
    expect(entryOff).not.toHaveBeenCalled();     // 入口实例仍在役

    // 再挂再卸：每次实例退订各自一次
    const u2 = render(<RoutingIsland />);
    await waitFor(() => expect(offs).toHaveLength(3));
    u2.unmount();
    expect(offs[2]!).toHaveBeenCalledTimes(1);
    expect(entryOff).not.toHaveBeenCalled();
    // 自挂载入口实例的 renderer 槽不受组件实例卸载影响（槽归入口模块管理）
    expect(typeof window.tabRenderers?.["tab-model-pools"]).toBe("function");
  });
});
