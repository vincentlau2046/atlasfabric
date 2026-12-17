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
      return jsonResponse({ name: "atlasfabric", version: "0.1.2", started_at: "", root: "", upstreams: 0, requests_total: 0 });
    }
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

  it("heading 契约保留：AtlasFabric Console", () => {
    stubGateway();
    renderWithProviders(<Shell />);
    expect(screen.getByRole("heading", { name: "AtlasFabric Console" })).toBeInTheDocument();
  });

  it("index.html <title> = AtlasFabric Console（产品自命名不残留 IF）", () => {
    const html = readFileSync("index.html", "utf-8");
    expect(html).toContain("<title>AtlasFabric Console</title>");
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
