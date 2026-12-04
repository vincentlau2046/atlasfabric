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

/* 槽位4：岛内 WizardPanel/DeployPanel 组合——options 收窄到 llama.cpp 可用 */
const WIZ_OPTIONS = {
  capabilities: ["llm"],
  engines: [{ id: "llama_cpp", label: "llama.cpp", available: true }],
  platform: { os: "darwin", arch: "arm64", nvidia: false },
  deployment_modes: { llama_cpp: ["local-gguf", "packs-catalog", "local-dir"] },
};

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
    // 槽位4：向导链路（开向导/搜索/判重已配置直装）
    if (path === "/admin/deploy/options") return jsonResponse(WIZ_OPTIONS);
    if (path.startsWith("/admin/deploy/search")) {
      return jsonResponse({ models: [{ id: "org/qwen", name: "Qwen", downloads: 1, capability_guess: "llm", pipeline: null }], total: 1 });
    }
    if (path === "/local-models") return jsonResponse({ discovered: [], configured: ["org__qwen"] });
    if (path === "/admin/packs/install") return jsonResponse({ pack_id: "org__qwen", status: "installed" });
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

  it("槽位4：部署向导入口 → WizardPanel 条件渲染；关闭即卸载（重置语义）", async () => {
    stubStore();
    stubFetch();
    await mountIsland();
    // DeployPanel（旧版表单折叠区）静态在岛内
    expect(screen.getByText("扩展 · 部署（旧版表单）")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "对话 / 文本" })).toBeNull();
    await userEvent.click(await screen.findByRole("button", { name: "部署向导" }));
    expect(await screen.findByRole("button", { name: "对话 / 文本" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "关闭" }));
    expect(screen.queryByRole("button", { name: "对话 / 文本" })).toBeNull();
    expect(screen.getByText("扩展 · 部署（旧版表单）")).toBeInTheDocument();
  });

  it("槽位4：向导 packs-catalog → 关闭并滚动到 #pkCatalog 锚点", async () => {
    stubStore();
    stubFetch();
    const scrollSpy = vi.fn();
    const proto = Element.prototype as unknown as { scrollIntoView?: () => void };
    const prevScroll = proto.scrollIntoView;
    proto.scrollIntoView = scrollSpy;
    try {
      await mountIsland();
      const user = userEvent.setup();
      await user.click(await screen.findByRole("button", { name: "部署向导" }));
      await user.click(await screen.findByRole("button", { name: "对话 / 文本" }));
      await user.click(screen.getByRole("button", { name: "llama.cpp" }));
      await user.click(screen.getByRole("button", { name: "能力包目录（packs 一键装机）" }));
      expect(scrollSpy).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("button", { name: "对话 / 文本" })).toBeNull();
    } finally {
      if (prevScroll) proto.scrollIntoView = prevScroll;
      else delete proto.scrollIntoView;
    }
  });

  it("槽位4：切离子页 → 向导关闭（legacy tab_active resetWizard 同款，停轮询）", async () => {
    const { listeners, state } = stubStore();
    stubFetch();
    await mountIsland();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "部署向导" }));
    await screen.findByRole("button", { name: "对话 / 文本" });
    state.active = false;
    await act(async () => { listeners.tab_active![0]!("tab-requests"); });
    expect(screen.queryByRole("button", { name: "对话 / 文本" })).toBeNull();
  });

  it("槽位4：装载成功 → onInstalled → packs-status 重取（装机状态即时反映）", async () => {
    stubStore();
    const calls = stubFetch();
    await mountIsland();
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/packs/status")).toHaveLength(1));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "部署向导" }));
    await user.click(await screen.findByRole("button", { name: "对话 / 文本" }));
    await user.click(screen.getByRole("button", { name: "llama.cpp" }));
    await user.click(screen.getByRole("button", { name: "本地 GGUF（下载权重 → 装载）" }));
    const input = await screen.findByPlaceholderText("在 ModelScope 搜索 GGUF 模型…");
    await user.type(input, "qwen");
    await user.click(await screen.findByRole("button", { name: /Qwen/ }, { timeout: 3000 }));
    await screen.findByText(/模型：org\/qwen/);
    await user.click(screen.getByRole("button", { name: "一键部署" }));
    // configured 已含 org__qwen → 跳过下载直装 → onInstalled → status 重取
    await waitFor(() =>
      expect(calls.filter((u) => u === "/admin/packs/status")).toHaveLength(2), { timeout: 5000 });
    expect((await screen.findAllByText(/已装载（未启动服务/)).length).toBeGreaterThan(0);
  }, 15000);
});
