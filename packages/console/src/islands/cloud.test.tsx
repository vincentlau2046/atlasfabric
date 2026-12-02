import { act, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* cloud 双挂载入口契约测试（P2 槽位10）：两区共用一个 QueryClient——
 * region A 的 tabRenderer 重取会刷掉 region B 正在显示的数据（同一缓存）；
 * region A tabRenderers['tab-cloud'] + tab_active（isGroupActive 主路径 /
 * tabId 内容 id 兜底）；region B 无 tabRenderer 槽，tab_active
 * isGroupActive('tab-inference') 主路径 / tab-models 壳 id 兜底。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

type Listener = (p?: unknown) => void;

let providerPayload: Record<string, unknown>;

function makeRouter(calls: string[]) {
  return vi.fn(async (url: string | URL) => {
    const full = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(full);
    if (full.startsWith("/admin/cloud/presets")) {
      return jsonResponse({ presets: [{ id: "prov-a", display_name: "ProvA", openai_base: "https://a.example/v1" }] });
    }
    if (full.startsWith("/admin/cloud/providers")) {
      return jsonResponse(providerPayload);
    }
    if (full.startsWith("/admin/model-pools")) return jsonResponse({ pools: {} });
    return new Response(null, { status: 404 });
  });
}

function stubStore(opts: { noIsGroupActive?: boolean } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const activeGroups = new Set<string>(["tab-cloud"]);
  const store: Record<string, unknown> = {
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
  };
  if (!opts.noIsGroupActive) store.isGroupActive = (id: string) => activeGroups.has(id);
  vi.stubGlobal("store", store);
  return { listeners, activeGroups };
}

function stubFetch() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", makeRouter(calls));
  return calls;
}

const nGet = (calls: string[], prefix: string) =>
  calls.filter((u) => u.startsWith(prefix)).length;

async function mountIsland() {
  await import("./cloud");
  await act(async () => {});
}

beforeEach(() => {
  providerPayload = {
    providers: [
      {
        name: "prov-a", enabled: true, openai_base: "https://a.example/v1",
        discovery_enabled: true, enabled_models: ["m-a1"], model_specs: [],
        candidates: ["m-a1"], routable_count: 1, key_env_set: true,
      },
    ],
    models: [{ provider: "prov-a", model_id: "m-a1", openai_available: true }],
  };
  document.body.innerHTML =
    '<div id="af-island-cloud-main"></div><div id="af-island-cloud-models"></div>';
  window.location.hash = "#/config/cloud";
});

afterEach(() => {
  document.body.innerHTML = "";
  window.location.hash = "";
  vi.resetModules();
  vi.unstubAllGlobals();
  delete (window as { tabRenderers?: unknown }).tabRenderers;
  delete (window as { store?: unknown }).store;
});

/** createRoot 直挂载：查询落定的状态更新需显式 act 包裹（RTL render 之外） */
async function waitAct(fn: () => void) {
  await act(async () => {
    await waitFor(fn);
  });
}

const modelsRoot = () => document.getElementById("af-island-cloud-models")!;

describe("cloud 双挂载入口", () => {
  it("双挂载：region A 注册 tabRenderers['tab-cloud'] + 初始取数；region B 未激活不取 pools", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    expect(typeof window.tabRenderers?.["tab-cloud"]).toBe("function");
    await waitAct(() => expect(nGet(calls, "/admin/cloud/providers")).toBe(1));
    expect(nGet(calls, "/admin/cloud/presets")).toBe(1);
    expect(nGet(calls, "/admin/model-pools")).toBe(0);
  });

  it("共享缓存：region B 激活 → pools 取数 + providers 进入重取；region A tabRenderer 一次重取同时更新 region B", async () => {
    const { listeners, activeGroups } = stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitAct(() => expect(nGet(calls, "/admin/cloud/providers")).toBe(1));

    // 切到 models 视图：region A 离、region B 进（isGroupActive 主路径）
    activeGroups.clear();
    activeGroups.add("tab-inference");
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-models")); });
    await waitAct(() => expect(nGet(calls, "/admin/model-pools")).toBe(1));
    const providersAfterEnter = nGet(calls, "/admin/cloud/providers");
    expect(providersAfterEnter).toBeGreaterThanOrEqual(2); // region B 进入重取（legacy cloudLoadProviders）

    // region B 已显示行；改服务端数据 → region A 的 tabRenderer 重取（一次请求）→ region B 同步
    await waitAct(() => expect(modelsRoot().querySelector(".cp-model-line")).not.toBeNull());
    providerPayload = { providers: [], models: [] };
    await act(async () => { window.tabRenderers!["tab-cloud"]!({}); });
    await waitAct(() =>
      expect(modelsRoot().querySelector(".cp-model-line")).toBeNull(),
    );
    // 一次重取同时服务两区（共享 QueryClient 的直接证据）
    expect(nGet(calls, "/admin/cloud/providers")).toBe(providersAfterEnter + 1);
  });

  it("tab_active 兜底：store 无 isGroupActive 时按 tabId 判定（region A 内容 id / region B 壳 id）", async () => {
    const { listeners } = stubStore({ noIsGroupActive: true });
    const calls = stubFetch();
    await mountIsland();
    // 初始 hash #/config/cloud 已让 region A 取数
    await waitAct(() => expect(nGet(calls, "/admin/cloud/providers")).toBe(1));
    // 离开（不匹配任何兜底）→ 不重取
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-other")); });
    const afterLeave = nGet(calls, "/admin/cloud/providers");
    // region A 兜底：tabId 'tab-cloud'（内容 id）
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-cloud")); });
    await waitAct(() => expect(nGet(calls, "/admin/cloud/providers")).toBeGreaterThan(afterLeave));
    // region B 兜底：tabId 'tab-models'（壳 id）
    await act(async () => { listeners.tab_active!.forEach((cb) => cb("tab-models")); });
    await waitAct(() => expect(nGet(calls, "/admin/model-pools")).toBe(1));
  });

  it("无挂载点 fail-soft（不炸、不注册、不请求）", async () => {
    document.body.innerHTML = "";
    const calls = stubFetch();
    await mountIsland();
    expect(window.tabRenderers?.["tab-cloud"]).toBeUndefined();
    expect(calls).toHaveLength(0);
  });
});
