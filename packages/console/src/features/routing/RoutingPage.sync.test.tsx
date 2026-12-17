// 块2 T2 RED：路由页接入版本同步层——投影版本驱动（去自建 5s 轮询）、
// 编辑中代变更横幅（有草稿只提示冲突、保留输入、禁止盲目重存）、离线标旧。
import { act, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RoutingPage, routingPageQueryOptions } from "./RoutingPage";
import { modelsPageQueryOptions } from "../models/ModelsPage";
import { useConfigSync } from "../../lib/configSync";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PROFILES = {
  revision: 2,
  profiles: {
    u1: {
      kind: "cloud", models: ["demo-model"], credential_ref: "upstreams/u1",
      ingress: { openai: true, anthropic: true }, enabled: true,
      source: "user", note: "",
    },
  },
};
const BINDINGS = {
  revision: 1,
  bindings: {
    u1: { openai_base_url: "http://127.0.0.1:8007", anthropic_base_url: "http://127.0.0.1:8007", host_scope: "this-host" },
  },
};
const STATUS_OK = {
  name: "atlasfabric", version: "0.1.11", started_at: "t",
  upstreams: 1, requests_total: 0,
  capabilities: { engine_domain: false, gpu: false },
  upstreams_health: [{ id: "u1", state: "ok", last_checked: null }],
};

function ver(inst: string, p: number, b: number) {
  return { instance: inst, revisions: { profiles: p, bindings: b, keys: 0 },
           config_version: `cfg-${inst}-p${p}-b${b}-k0`,
           integrity: { profiles: "ok", bindings: "ok", keys: "ok", engines: "unknown" } };
}

/** 带同步层的页面组合（等价 App 挂载形态）。 */
function renderWithSync() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  function Page() {
    useConfigSync();
    return <RoutingPage />;
  }
  const utils = render(
    <QueryClientProvider client={qc}>
      <Page />
    </QueryClientProvider>,
  );
  return { qc, ...utils };
}

describe("T2 路由页版本驱动同步", () => {
  it("RED: 无自建投影轮询——页面查询参数零 interval（版本驱动）", () => {
    const r = routingPageQueryOptions();
    // 键不存在（而非显式 undefined）——参数对象里根本没有 interval 字段
    expect(Object.hasOwn(r.upstreams, "refetchInterval")).toBe(false);
    expect(Object.hasOwn(r.status, "refetchInterval")).toBe(false);
    const m = modelsPageQueryOptions();
    expect(Object.hasOwn(m.upstreams, "refetchInterval")).toBe(false);
    expect(Object.hasOwn(m.engines, "refetchInterval")).toBe(false);
  });

  it("RED: 代变更 → 投影在版本轮询周期内追平（≤5s 预算），新端点上屏", async () => {
    let profiles = PROFILES;
    let bindings = BINDINGS;
    let version = ver("i1", 2, 1);
    const f = vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/profiles") return jsonResponse(profiles);
      if (path === "/admin/bindings") return jsonResponse(bindings);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/config/version") return jsonResponse(version);
      throw new Error(`unexpected: ${path}`);
    });
    vi.stubGlobal("fetch", f);
    renderWithSync();
    expect(await screen.findByText("http://127.0.0.1:8007", {}, { timeout: 3000 })).toBeInTheDocument();
    // 他页保存：端点换 8008、代前移 → 最坏 2s 版本轮询 + 失效重取
    profiles = { ...PROFILES, revision: 3 };
    bindings = { revision: 2, bindings: { u1: { ...BINDINGS.bindings.u1, openai_base_url: "http://127.0.0.1:8008", anthropic_base_url: "http://127.0.0.1:8008" } } };
    version = ver("i1", 3, 2);
    expect(await screen.findByText("http://127.0.0.1:8008", {}, { timeout: 5000 })).toBeInTheDocument();
  });

  it("RED: 编辑中代变更 → 冲突横幅、输入保留、零自动重存", async () => {
    let version = ver("i1", 2, 1);
    let profiles = PROFILES;
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/profiles") return jsonResponse(profiles);
      if (path === "/admin/bindings") return jsonResponse(BINDINGS);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/config/version") return jsonResponse(version);
      if (path === "/admin/config" && init?.method === "PUT") throw new Error("禁止盲目重存");
      throw new Error(`unexpected: ${path}`);
    });
    vi.stubGlobal("fetch", f);
    renderWithSync();
    await userEvent.click(await screen.findByTestId("route-edit-u1"));
    const input = screen.getByTestId("route-base-url");
    await userEvent.clear(input);
    await userEvent.type(input, "http://127.0.0.1:9999");
    // 别处保存：代前移 → 下一轮询取到 → 横幅提示
    version = ver("i1", 3, 2);
    profiles = { ...PROFILES, revision: 3 };
    act(() => { window.dispatchEvent(new Event("online")); });
    expect(await screen.findByTestId("route-gen-conflict")).toBeInTheDocument();
    expect(input).toHaveValue("http://127.0.0.1:9999"); // 输入保留
    const puts = f.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === "PUT");
    expect(puts.length).toBe(0); // 禁止盲目重存
  });

  it("RED: 版本源离线 → 页面标旧；恢复后追平", async () => {
    let versionOk = false;
    const f = vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse(BINDINGS);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/config/version") {
        return versionOk ? jsonResponse(ver("i1", 2, 1)) : jsonResponse({ error: "x" }, 503);
      }
      throw new Error(`unexpected: ${path}`);
    });
    vi.stubGlobal("fetch", f);
    renderWithSync();
    expect(await screen.findByTestId("route-list")).toBeInTheDocument();
    expect(await screen.findByTestId("route-stale")).toBeInTheDocument();
    versionOk = true;
    window.dispatchEvent(new Event("online"));
    await waitFor(() => expect(screen.queryByTestId("route-stale")).toBeNull());
  });
});

describe("T3 保存回执绑代校验（B2-3 + Mac 评审 S1 修订）", () => {
  /** 版本端点令牌可变：putBody 触发时切换（模拟提交后服务端新代），
   * thirdParty 模拟他人再提交（回执后版本端点给出不同代）。 */
  function stubT3(opts: { receipt: string }) {
    let version: ReturnType<typeof ver> = ver("i1", 2, 1); // 初始轮询代（落后于回执——真实时序）
    const hooks = { onPut: () => {} };
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse(BINDINGS);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/config/version") return jsonResponse(version);
      if (path === "/admin/config" && init?.method === "PUT") {
        hooks.onPut();
        return jsonResponse({ revisions: { profiles: 4, bindings: 3, keys: 0 },
                             instance: "i1", config_version: opts.receipt });
      }
      throw new Error(`unexpected: ${path}`);
    });
    vi.stubGlobal("fetch", f);
    return { hooks, setVersion: (v: ReturnType<typeof ver>) => { version = v; } };
  }

  it("RED: 自己保存（回执=刷新后最新代）→ 无 save-stale（S1 主路径不误报）", async () => {
    const s = stubT3({ receipt: "cfg-i1-p4-b3-k0" });
    s.hooks.onPut = () => s.setVersion(ver("i1", 4, 3)); // 服务端代=我们的提交
    renderWithSync();
    await userEvent.click(await screen.findByTestId("route-edit-u1"));
    await userEvent.click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-ok")).toBeInTheDocument();
    expect(screen.queryByTestId("route-save-stale")).toBeNull();
  });

  it("RED: 回执后他人再提交（刷新代≠回执代）→ save-stale 诚实提示", async () => {
    const s = stubT3({ receipt: "cfg-i1-p4-b3-k0" });
    s.hooks.onPut = () => s.setVersion(ver("i1", 9, 8)); // 他人已再提交
    renderWithSync();
    await userEvent.click(await screen.findByTestId("route-edit-u1"));
    await userEvent.click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-ok")).toBeInTheDocument();
    // 徽标经下一轮询周期（≤2s）判定到达
    expect(await screen.findByTestId("route-save-stale", {}, { timeout: 3500 })).toBeInTheDocument();
  });
});
