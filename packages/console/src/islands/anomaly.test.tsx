import { act, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AnomaliesResponse } from "../api/anomalies";

/* 岛入口契约测试：legacy 双触发器接管（评审发现1）——
 * 1) 顶栏「立即刷新」→ store.forceRefresh() → window.tabRenderers['tab-anomaly'](snap)
 *    （store.js:306 对缺席渲染器静默跳过——岛必须注册这个槽）；
 * 2) 切到本子页 → store.emit('tab_active', tab)（anomaly.js:217-221 契约，
 *    isGroupActive 守卫）。
 * 模块级自挂载：每例 vi.resetModules() + 动态 import 驱动真实入口路径。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const ev = (o: Partial<AnomaliesResponse["events"][number]>): AnomaliesResponse["events"][number] => ({
  id: "e1", ts: 1700000000, category: "model", severity: "warning",
  model: null, message: "m", status_code: null, possible_cause: null, detail: null,
  ...o,
});

type Listener = (tab: string) => void;

function stubStore(opts: { active?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const state = { active: opts.active ?? true };
  const store = {
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: (id: string) => state.active && id === "tab-anomaly",
  };
  vi.stubGlobal("store", store);
  return { listeners, state };
}

function stubFetch() {
  const calls: string[] = [];
  const fn = vi.fn(async (url: string | URL) => {
    calls.push(typeof url === "string" ? url : url.pathname + url.search);
    return jsonResponse({ events: [ev({ message: "live" })], count: 1 });
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}

async function mountIsland() {
  await import("./anomaly");
  await act(async () => {}); // flush 自挂载渲染 + effect
}

beforeEach(() => {
  document.body.innerHTML = '<div id="af-island-anomaly"></div>';
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
  delete (window as { doAnomRefresh?: unknown }).doAnomRefresh;
});

describe("anomaly 岛入口（legacy 触发器接管）", () => {
  it("挂载即注册 tabRenderers['tab-anomaly'] + tab_active 订阅 + doAnomRefresh", async () => {
    const { listeners } = stubStore();
    stubFetch();
    await mountIsland();
    expect(typeof window.tabRenderers?.["tab-anomaly"]).toBe("function");
    expect(listeners.tab_active).toHaveLength(1);
    expect(typeof window.doAnomRefresh).toBe("function");
  });

  it("头部刷新路径：forceRefresh 槽被调 → 岛内重取（refetch 计数 1→2）", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u.includes("/api/anomalies"))).toHaveLength(1));
    await act(async () => { window.tabRenderers!["tab-anomaly"]!({}); });
    await waitFor(() =>
      expect(calls.filter((u) => u.includes("/api/anomalies"))).toHaveLength(2));
  });

  it("tab 激活即重取（isGroupActive 守卫真值）；非本页激活不重取", async () => {
    const { listeners, state } = stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u.includes("/api/anomalies"))).toHaveLength(1));

    // 非本页激活（如切到 请求 默认页）→ 不重取
    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-requests"); });
    expect(calls.filter((u) => u.includes("/api/anomalies"))).toHaveLength(1);

    // 切到本子页 → 重取
    state.active = true;
    await act(async () => { listeners.tab_active![0]!("tab-anomaly"); });
    await waitFor(() =>
      expect(calls.filter((u) => u.includes("/api/anomalies"))).toHaveLength(2));
  });

  it("doAnomRefresh 桥保留且触发重取（外部调用者兼容面）", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u.includes("/api/anomalies"))).toHaveLength(1));
    await act(async () => { window.doAnomRefresh!(); });
    await waitFor(() =>
      expect(calls.filter((u) => u.includes("/api/anomalies"))).toHaveLength(2));
  });

  it("无挂载点 fail-soft（dist 模式等无岛接缝页面：不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    const calls = stubFetch();
    await mountIsland();
    expect(window.tabRenderers?.["tab-anomaly"]).toBeUndefined();
    expect(window.doAnomRefresh).toBeUndefined();
    expect(calls).toHaveLength(0);
  });
});
