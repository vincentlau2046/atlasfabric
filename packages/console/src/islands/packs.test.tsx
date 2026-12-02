import { act, waitFor, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* 岛入口契约测试（P2 槽位3）：legacy 双触发器接管 + 激活重取范围
 * （status+policy 重取，目录懒加载一次不随刷新重拉）。模块级自挂载：
 * 每例 vi.resetModules() + 动态 import 驱动真实入口路径。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const CATALOG = {
  packs: [
    { pack_id: "p1", display_name: "Pack One", summary: "", tags: [], capability: "llm", builtin: true, risk_level: "low", manifest: {} },
  ],
};
const STATUS = {
  packs: [
    { pack_id: "p1", pack_version: "1.0.0", status: "installed", stage: "installed", error: null, sandbox_degraded: false, install_path: null, installed_at: 1, affected_pools: [] },
  ],
};
const POLICY = { max_model_parameters_b: 32, system_reserved_memory_mb: 4096 };

type Listener = (tab: string) => void;

function stubStore(opts: { active?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const state = { active: opts.active ?? true };
  vi.stubGlobal("store", {
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: (id: string) => state.active && id === "tab-packs",
  });
  return { listeners, state };
}

function stubFetch() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string | URL) => {
    const full = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(full);
    const path = full.split("?")[0];
    if (path === "/admin/packs/status") return jsonResponse(STATUS);
    if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
    if (path === "/admin/packs/policy") return jsonResponse(POLICY);
    if (path === "/admin/packs/uninstall-preview") return jsonResponse({ affected_pools: [] });
    return new Response(null, { status: 404 });
  }));
  return calls;
}

async function mountIsland() {
  await import("./packs");
  await act(async () => {});
}

beforeEach(() => {
  document.body.innerHTML = '<div id="af-island-packs"></div>';
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
});

describe("packs 岛入口（legacy 触发器接管）", () => {
  it("挂载即注册 tabRenderers['tab-packs'] + tab_active 订阅", async () => {
    const { listeners } = stubStore();
    stubFetch();
    await mountIsland();
    expect(typeof window.tabRenderers?.["tab-packs"]).toBe("function");
    expect(listeners.tab_active).toHaveLength(1);
  });

  it("激活刷新：status+policy 重取；目录懒加载一次不重拉（legacy 守卫同款）", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/packs/status")).toHaveLength(1));
    await act(async () => { window.tabRenderers!["tab-packs"]!({}); });
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/packs/status")).toHaveLength(2));
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/packs/policy")).toHaveLength(2));
    expect(calls.filter((u) => u === "/admin/packs/catalog")).toHaveLength(1);
  });

  it("tab_active：进入本子页 → 重取；切离 → 不重取", async () => {
    const { listeners, state } = stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/packs/status")).toHaveLength(1));

    state.active = true;
    await act(async () => { listeners.tab_active![0]!("tab-packs"); });
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/packs/status")).toHaveLength(2));

    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-requests"); });
    expect(calls.filter((u) => u === "/admin/packs/status")).toHaveLength(2);
  });

  it("切离本页 → 卸载确认弹窗关闭（回页重新预览）", async () => {
    const { listeners, state } = stubStore();
    stubFetch();
    await mountIsland();
    await screen.findByText("Pack One");
    await userEvent.click(screen.getByRole("button", { name: "卸载" }));
    await screen.findByText("卸载能力包 p1");
    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-requests"); });
    expect(screen.queryByText("卸载能力包 p1")).not.toBeInTheDocument();
  });

  it("无挂载点 fail-soft（不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    const calls = stubFetch();
    await mountIsland();
    expect(window.tabRenderers?.["tab-packs"]).toBeUndefined();
    expect(calls).toHaveLength(0);
  });
});
