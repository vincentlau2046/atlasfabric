import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ModelsPage } from "./ModelsPage";

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ModelsPage />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("ModelsPage", () => {
  it("两上游多模型聚合目录（模型/来源/标识/host）", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input
        : input instanceof URL ? input.toString() : input.url;
      const path = url.replace(/^https?:\/\/[^/]+/, "");
      if (path === "/admin/upstreams") {
        return jsonResponse({
          revision: 3,
          upstreams: {
            u1: { base_url: "http://127.0.0.1:8007", api_key: "sk-x", models: ["qwen3", "qwen38"] },
            u2: { base_url: "http://127.0.0.1:11434/v1", api_key: "sk-y", models: ["llama"] },
          },
        });
      }
      if (path === "/admin/engines") {
        return jsonResponse({
          revision: 1,
          engines: {
            en1: { type: "vllm", models: ["nvfp4-a"], port: 8007, gpu_role: "exclusive",
                   launch: { argv: ["x"] } },
          },
        });
      }
      throw new Error(`unexpected fetch: ${path}`);
    }));
    renderPage();
    expect(await screen.findByTestId("model-dir")).toBeInTheDocument();
    expect(screen.getByText("qwen3")).toBeInTheDocument();
    expect(screen.getByText("llama")).toBeInTheDocument();
    expect(screen.getByText("nvfp4-a")).toBeInTheDocument();
    expect(screen.getByText("引擎")).toBeInTheDocument();
    expect(screen.getAllByText("上游").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("u1")).toHaveLength(2);
    expect(screen.getByText("127.0.0.1:11434")).toBeInTheDocument();
  });

  it("仅引擎无上游 → 引擎模型照常入目录", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input
        : input instanceof URL ? input.toString() : input.url;
      const path = url.replace(/^https?:\/\/[^/]+/, "");
      if (path === "/admin/upstreams") {
        return jsonResponse({ revision: 0, upstreams: {} });
      }
      if (path === "/admin/engines") {
        return jsonResponse({
          revision: 1,
          engines: { en1: { type: "vllm", models: ["only-engine-model"], port: 8010,
                            gpu_role: "shared", launch: { argv: ["x"] } } },
        });
      }
      throw new Error(`unexpected fetch: ${path}`);
    }));
    renderPage();
    expect(await screen.findByTestId("model-dir")).toBeInTheDocument();
    expect(screen.getByText("only-engine-model")).toBeInTheDocument();
    expect(screen.getByText("en1")).toBeInTheDocument();
  });

  it("空 upstreams + 空引擎 → 空态文案", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input
        : input instanceof URL ? input.toString() : input.url;
      const path = url.replace(/^https?:\/\/[^/]+/, "");
      if (path === "/admin/upstreams") {
        return jsonResponse({ revision: 0, upstreams: {} });
      }
      if (path === "/admin/engines") {
        return jsonResponse({ revision: 0, engines: {} });
      }
      throw new Error(`unexpected fetch: ${path}`);
    }));
    renderPage();
    expect(await screen.findByTestId("model-dir-empty")).toBeInTheDocument();
  });

  it("读取失败 → 错误态", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({}, 500)));
    renderPage();
    expect(await screen.findByTestId("model-dir-error")).toBeInTheDocument();
  });
});
