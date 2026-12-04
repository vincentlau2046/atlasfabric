import { act, waitFor, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* 岛入口契约测试（P2 槽位2）：legacy 双触发器接管 + active 派发清一次性输入。
 * 模块级自挂载：每例 vi.resetModules() + 动态 import 驱动真实入口路径。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const STATUS = {
  clients: [
    { client: "claude", state: "managed", target: "this_gateway", revision: "r1" },
    { client: "codex", state: "unmanaged", target: "unset", revision: "r2" },
  ],
};
const KEYS = {
  active: true, policy: "all", enforced: true, key_count: 1, password_set: false,
  keys: [{ id: "k1", name: "inferfabric-app", created_at: "2026-12-02" }],
};

type Listener = (tab: string) => void;

function stubStore(opts: { active?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const state = { active: opts.active ?? true };
  vi.stubGlobal("store", {
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: (id: string) => state.active && id === "tab-connect",
  });
  return { listeners, state };
}

function stubFetch() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string | URL) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(path);
    if (path === "/admin/connect/status") return jsonResponse(STATUS);
    if (path === "/admin/security/status") return jsonResponse(KEYS);
    return new Response(null, { status: 404 });
  }));
  return calls;
}

async function mountIsland() {
  await import("./connect");
  await act(async () => {});
}

beforeEach(() => {
  document.body.innerHTML = '<div id="af-island-connect"></div>';
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
});

describe("connect 岛入口（legacy 触发器接管）", () => {
  it("挂载即注册 tabRenderers['tab-connect'] + tab_active 订阅", async () => {
    const { listeners } = stubStore();
    stubFetch();
    await mountIsland();
    expect(typeof window.tabRenderers?.["tab-connect"]).toBe("function");
    expect(listeners.tab_active).toHaveLength(1);
  });

  it("头部刷新路径：forceRefresh 槽被调 → 重取 connect-status", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/connect/status")).toHaveLength(1));
    await act(async () => { window.tabRenderers!["tab-connect"]!({}); });
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/connect/status")).toHaveLength(2));
  });

  it("进页/刷新双取：connect-status 与 security 元数据都重取（legacy connect.js 双取同款，key 下拉保持最新）", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/connect/status")).toHaveLength(1));
    expect(calls.filter((u) => u === "/admin/security/status")).toHaveLength(1);
    await act(async () => { window.tabRenderers!["tab-connect"]!({}); });
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/connect/status")).toHaveLength(2));
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/security/status")).toHaveLength(2));
  });

  it("tab_active：进入本子页 → 重取；切离 → 不重取", async () => {
    const { listeners, state } = stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/connect/status")).toHaveLength(1));

    state.active = true;
    await act(async () => { listeners.tab_active![0]!("tab-connect"); });
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/connect/status")).toHaveLength(2));

    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-requests"); });
    expect(calls.filter((u) => u === "/admin/connect/status")).toHaveLength(2);
  });

  it("切离本页 → 打开中的托管弹窗关闭（一次性输入不残留）", async () => {
    const { listeners, state } = stubStore();
    stubFetch();
    await mountIsland();
    await screen.findByText("Claude Code");
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    await screen.findByText(/托管 Codex 到本网关/);
    // 切离：真实 store 切页后 isGroupActive('tab-connect') 变 false
    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-requests"); });
    expect(screen.queryByText(/托管 Codex 到本网关/)).not.toBeInTheDocument();
    // 再开弹窗：明文输入为空（切页已清）
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    expect(screen.getByLabelText(/粘贴该密钥的明文/)).toHaveValue("");
  });

  it("无挂载点 fail-soft（dist 模式等无岛接缝页面：不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    const calls = stubFetch();
    await mountIsland();
    expect(window.tabRenderers?.["tab-connect"]).toBeUndefined();
    expect(calls).toHaveLength(0);
  });
});
