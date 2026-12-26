import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { Shell } from "./Shell";

afterEach(() => {
  vi.unstubAllGlobals();
  window.location.hash = "";
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

/** Shell 测试统一 stub：status 页请求空 payload，其余 404。 */
function stubGateway() {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    if (path === "/api/status") {
      return jsonResponse({ name: "atlasfabric", version: "0.1.2", started_at: "", root: "", upstreams: 0, requests_total: 0, capabilities: { engine_domain: true, gpu: true } });
    }
    if (path === "/admin/engines") {
      return jsonResponse({ revision: 4, engines: { e1: { type: "generic", models: ["lm-1"], port: 9301, gpu_role: "exclusive",
        launch: { argv: [] }, params: { ctx_size: 8192, batch_size: 128 }, anthropic_native: true } } });
    }
    if (path === "/api/engines") return jsonResponse({ engines: { e1: { ownership: "stopped" } }, switch_target: null });
    if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "x", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "x", state: "ok", gpus: [] } });
    if (path === "/admin/deploy/options") return jsonResponse({ capabilities: [], engines: [], platform: { os: "linux", arch: "x64", nvidia: false } });
    if (path === "/admin/packs/catalog") return jsonResponse({ packs: [] });
    if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
    if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
    if (path === "/admin/cloud/providers") {
      return jsonResponse({ providers: [{ name: "prov-a", enabled: true, openai_base: "https://a.example/v1",
        anthropic_base: null, anthropic_auth: "x-api-key", enabled_models: ["m1"], model_specs: [{ id: "m1" }],
        aliases: {}, key_env_set: false, candidates: [], routable_count: 1, model_count: 1, config_fingerprint: "fp-1" }],
        models: [{ provider: "prov-a", model_id: "m1", openai_available: true, anthropic_available: true }], total_cloud_models: 1 });
    }
    if (path === "/admin/profiles") return jsonResponse({ revision: 1, profiles: {} });
    if (path === "/admin/bindings") return jsonResponse({ revision: 1, bindings: {} });
    if (path === "/admin/oauth/accounts") return jsonResponse({ accounts: [] });
    if (path === "/admin/quota") return jsonResponse({ generated_at: "t", window_ttl_s: 60, providers: {} });
    if (path === "/admin/cloud/presets") return jsonResponse({ presets: [] });
    return jsonResponse({}, 404);
  }));
}

function renderWithProviders(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("Shell（S6 六区工作台骨架）", () => {
  it("六区导航渲染（O5 设计 §1 四字名；v0.1.40 模型池→路由池组）", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    for (const zone of ["网关总览", "路由池组", "本地推理", "云端接入", "用量观测", "系统设置"]) {
      expect(screen.getByRole("button", { name: zone })).toBeInTheDocument();
    }
    // 旧十二区标签不再出现在主壳导航
    for (const gone of ["模型", "请求", "路由", "能力包", "向导", "异常"]) {
      expect(screen.queryByRole("button", { name: new RegExp(`^${gone}$`) })).toBeNull();
    }
  });

  it("点击导航切换内容区（hash 深链语义）", async () => {
    stubGateway();
    const user = userEvent.setup();
    renderWithProviders(<Shell />);
    await user.click(screen.getByRole("button", { name: "路由池组" }));
    expect(window.location.hash).toBe("#/pools");
    expect(await screen.findByTestId("workbench-pools")).toBeInTheDocument();
  });

  it("无 hash 缺省落在网关总览（#/status）", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    expect(screen.getByTestId("workbench-status")).toBeInTheDocument();
  });

  it("dist 版本 footer 契约保留（版本可见）", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    expect(screen.getByTestId("dist-version")).toHaveTextContent(/dist \d+\.\d+\.\d+/);
  });

  it("dist 版本 = npm 产品版本（v0.1.40 起同源 packages/product/package.json，面板不再各自漂移）", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    const productPkg = JSON.parse(
      readFileSync("../product/package.json", "utf-8")) as { version: string };   // cwd = packages/console（与 index.html 同款相对读法）
    expect(screen.getByTestId("dist-version")).toHaveTextContent(`dist ${productPkg.version}`);
  });

  it("heading 契约保留：AtlasFabric", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    expect(screen.getByRole("heading", { name: "AtlasFabric" })).toBeInTheDocument();
    expect(screen.getByText("@AtlasWork")).toBeInTheDocument();
    expect(screen.getByTestId("atlasfabric-logo")).toBeInTheDocument();
  });

  it("index.html <title> = AtlasFabric（产品自命名不残留 IF）", () => {
    const html = readFileSync("index.html", "utf-8");
    expect(html).toContain("<title>AtlasFabric</title>");
    expect(html).not.toContain("InferFabric Console");
  });
});

describe("S6 旧 Hash 路由重定向（O5 设计 §1 映射表）", () => {
  const MAP: [string, string][] = [
    ["models", "local"],
    ["packs", "local"],
    ["wizard", "local"],
    ["routing", "cloud"],
    ["requests", "usage"],
    ["anomaly", "usage"],
    ["security", "settings"],
  ];

  for (const [from, to] of MAP) {
    it(`旧 hash #/${from} → #/${to}（工作台挂载 + 地址替换）`, async () => {
      stubGateway();
      window.location.hash = `#/${from}`;
      renderWithProviders(<Shell />);
      expect(await screen.findByTestId(`workbench-${to}`)).toBeInTheDocument();
      expect(window.location.hash).toBe(`#/${to}`);
    });
  }
});

// W3（§4 脏表单离开守卫）：nav 写 hash 前拦截——取消=零地址操作；离开=切渲染。
describe("W3 Shell 离开守卫", () => {
  it("脏表单点 nav：不切渲染不出地址；留在此页=零地址操作；离开=切换", async () => {
    stubGateway();
    const user = userEvent.setup();
    renderWithProviders(<Shell />);
    await user.click(screen.getByTestId("nav-local"));
    await screen.findByTestId("workbench-local");
    const port = await screen.findByTestId("param-port");
    await user.type(port, "1");                       // 编辑 → 脏
    await user.click(screen.getByTestId("nav-status"));
    const guard = await screen.findByTestId("shell-leave-guard");
    expect(guard).toBeInTheDocument();
    expect(screen.queryByTestId("workbench-status")).toBeNull();   // 渲染未切（草稿保活）
    expect(screen.getByTestId("workbench-local")).toBeInTheDocument();
    expect(window.location.hash).toBe("#/local");                   // 地址未写（零地址操作）
    await user.click(screen.getByTestId("shell-leave-stay"));
    expect(screen.queryByTestId("shell-leave-guard")).toBeNull();
    expect(window.location.hash).toBe("#/local");                   // 取消=零地址操作
    expect(screen.getByTestId("workbench-local")).toBeInTheDocument();
    await user.click(screen.getByTestId("nav-status"));
    await user.click(screen.getByTestId("shell-leave-go"));
    await screen.findByTestId("workbench-status");
    expect(window.location.hash).toBe("#/status");
  });

  it("干净表单点 nav：直接切换（守卫不触发）", async () => {
    stubGateway();
    const user = userEvent.setup();
    renderWithProviders(<Shell />);
    await user.click(screen.getByTestId("nav-local"));
    await screen.findByTestId("workbench-local");
    await user.click(screen.getByTestId("nav-status"));
    await screen.findByTestId("workbench-status");
    expect(screen.queryByTestId("shell-leave-guard")).toBeNull();
    expect(window.location.hash).toBe("#/status");
  });
});

// W3 C3（A1 回归入库）：Cloud 脏表单 nav 守卫（此前仅临时探针——防退化）
describe("W3 C3 Cloud 脏守卫", () => {
  it("Cloud 编辑后点 nav：守卫弹出+渲染不切+地址不动", async () => {
    stubGateway();
    const user = userEvent.setup();
    renderWithProviders(<Shell />);
    await user.click(screen.getByTestId("nav-cloud"));
    const base = await screen.findByTestId("cloud-openai-base-prov-a");
    await user.type(base, "x");                      // 编辑 → 脏（A1：route "cloud" 聚合）
    await user.click(screen.getByTestId("nav-status"));
    expect(await screen.findByTestId("shell-leave-guard")).toBeInTheDocument();
    expect(screen.queryByTestId("workbench-status")).toBeNull();
    expect(screen.getByTestId("workbench-cloud")).toBeInTheDocument();
    expect(window.location.hash).toBe("#/cloud");
    await user.click(screen.getByTestId("shell-leave-stay"));
    expect(window.location.hash).toBe("#/cloud");    // 零地址操作
  });
});
