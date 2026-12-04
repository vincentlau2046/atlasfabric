import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RoutingPage } from "./RoutingPage";

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <RoutingPage />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const VIEW = {
  revision: 2,
  upstreams: {
    u1: { base_url: "http://127.0.0.1:8007", api_key: "sk-a", models: ["qwen3"] },
  },
};

describe("RoutingPage", () => {
  it("列表渲染 upstream（id/地址/模型，密钥不回显）", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      return path === "/admin/upstreams" ? jsonResponse(VIEW) : jsonResponse({}, 404);
    }));
    renderPage();
    expect(await screen.findByTestId("route-list")).toBeInTheDocument();
    expect(screen.getByText("u1")).toBeInTheDocument();
    expect(screen.getByText("http://127.0.0.1:8007")).toBeInTheDocument();
    expect(screen.queryByText("sk-a")).not.toBeInTheDocument();
  });

  it("添加成功：PUT 全集 CAS、revision 前进、表单清空、列表重载", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/upstreams" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        expect(body.expected_revision).toBe(2);
        expect(body.upstreams.u2).toBeDefined();
        return jsonResponse({ revision: 3 });
      }
      return jsonResponse(VIEW);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-api-key"), "sk-new");
    await userEvent.setup().type(screen.getByTestId("route-models"), "vlm, ocr");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    await waitFor(() => expect(screen.getByTestId("route-ok")).toHaveTextContent("已保存"));
    expect(screen.getByTestId("route-base-url")).toHaveValue("");
  });

  it("新增 id 不与现存冲突（删除后留 {u2} 时新 id 为 u3，不静默覆盖）", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/upstreams" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        expect(Object.keys(body.upstreams)).toContain("u3");
        expect(body.upstreams.u2).toEqual(VIEW.upstreams.u1); // 现存项原样保留
        return jsonResponse({ revision: 3 });
      }
      return jsonResponse({ revision: 2, upstreams: { u2: VIEW.upstreams.u1 } });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-api-key"), "sk-new");
    await userEvent.setup().type(screen.getByTestId("route-models"), "vlm");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    await waitFor(() => expect(screen.getByTestId("route-ok")).toHaveTextContent("已保存"));
  });

  it("读取失败（网关宕机）时保存如实报错，不静默无操作", async () => {
    const f = vi.fn(async () => jsonResponse({}, 500));
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-error");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-api-key"), "sk-new");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-failed")).toBeInTheDocument();
  });

  it("手改配置防御：upstreams null / keys 缺字段不白屏，落空态", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/upstreams") return jsonResponse({ revision: 1, upstreams: null });
      return jsonResponse({ revision: 1 });
    }));
    renderPage();
    await screen.findByTestId("route-list-empty");
  });

  it("409 → 冲突提示 + 表单输入保留（不静默覆盖）", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/upstreams" && init?.method === "PUT") {
        return jsonResponse({ error: "revision_conflict", current_revision: 9 }, 409);
      }
      return jsonResponse(VIEW);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-conflict")).toHaveTextContent("已被他人修改");
    expect(screen.getByTestId("route-base-url")).toHaveValue("http://127.0.0.1:8003");
  });

  it("400 invalid_config → issues 列表透出", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/upstreams" && init?.method === "PUT") {
        return jsonResponse({ error: "invalid_config", issues: ["u2: base_url must start with http:// or https://"] }, 400);
      }
      return jsonResponse(VIEW);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-invalid")).toHaveTextContent("base_url must start with");
  });

  it("网络错 → failed 消息（verdict 吸收 model-pools 语义）", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/upstreams" && init?.method === "PUT") {
        throw new TypeError("Failed to fetch");
      }
      return jsonResponse(VIEW);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-failed")).toBeInTheDocument();
  });
});
