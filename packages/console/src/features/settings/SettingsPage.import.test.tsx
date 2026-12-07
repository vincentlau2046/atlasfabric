import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingsPage } from "./SettingsPage";

/* 0.1.6 终审 I4/I7：配置导入卡挂载在**出货的**产品设置路由（SettingsPage），
 * 与岛设置页共享 ImportCard；确认导入绑定预览指纹（expected_fingerprint）；
 * 路径再编辑即作废预览（UI 侧失效）。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PREVIEW_OK = {
  source_fingerprint: "fp-page-1",
  upstreams: [
    { name: "relay-a", base_url: "https://relay-a.example", models: ["model-a"], has_key: true },
  ],
  keys: { count: 1, migratable: false, note: "IF security.db 仅存 digest" },
  conflicts: [],
  unparseable: [],
  invalid: [],
  skipped: [],
};

afterEach(() => {
  vi.unstubAllGlobals();
});

function fetchRouter(route: (path: string, init?: RequestInit) => Response | Promise<Response>) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

describe("SettingsPage 配置导入卡（出货路由）", () => {
  it("预览后确认导入：apply 携带 expected_fingerprint（I7 绑定）", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      if (path === "/admin/import/apply") {
        applyCalls.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
        return jsonResponse({ status: "applied", imported_upstreams: ["relay-a"], skipped: [], fingerprint: "fp-page-1" });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await user.type(screen.getByLabelText("IF 配置根路径"), "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(screen.getByText(/已导入/)).toBeTruthy());
    expect(applyCalls[0]).toEqual({
      source_path: "/tmp/ifroot",
      confirmed: true,
      overwrite: false,
      expected_fingerprint: "fp-page-1",
    });
  });

  it("确认表呈现决策字段（分类/默认开关/anthropic 声明）+ source_host 随 apply 提交（终审 I15）", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    const PREVIEW_DECISION = {
      ...PREVIEW_OK,
      upstreams: [
        { name: "local-engine", base_url: "http://127.0.0.1:10100", models: ["m1"], has_key: false,
          category: "engine", enabled: false, ingress_anthropic: true,
          anthropic_mode: "passthrough", anthropic_base_url: "http://127.0.0.1:10100" },
        { name: "relay-a", base_url: "https://relay-a.example", models: ["model-a"], has_key: true,
          category: "cloud", enabled: true, ingress_anthropic: true,
          anthropic_mode: "bridge", anthropic_base_url: null },
        // 自动评审 #9：overwrite 保留管理员态（I8）——预览行如实报告落盘后
        // 状态，既有停用云条目不得显示「启用」
        { name: "relay-disabled", base_url: "https://relay-b.example", models: ["model-b"], has_key: true,
          category: "cloud", enabled: false, ingress_anthropic: true,
          anthropic_mode: "bridge", anthropic_base_url: null },
      ],
    };
    const f = fetchRouter((path, init) => {
      if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_DECISION);
      if (path === "/admin/import/apply") {
        applyCalls.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
        return jsonResponse({ status: "applied", imported_upstreams: ["local-engine", "relay-a"], skipped: [], fingerprint: "fp-page-1" });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await user.type(screen.getByLabelText("IF 配置根路径"), "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("local-engine")).toBeTruthy());
    // 决策字段显式呈现：引擎条目默认停用；anthropic 声明模式 + 端点
    expect(screen.getByTestId("imp-cat-local-engine")).toHaveTextContent("引擎");
    expect(screen.getByTestId("imp-cat-local-engine")).toHaveTextContent("停用");
    expect(screen.getByTestId("imp-cat-relay-a")).toHaveTextContent("云");
    // 自动评审 #9：停用云条目（overwrite 保留）如实呈现「停用」，不得按分类硬编码「启用」
    expect(screen.getByTestId("imp-cat-relay-disabled")).toHaveTextContent("云");
    expect(screen.getByTestId("imp-cat-relay-disabled")).toHaveTextContent("停用");
    expect(screen.getByTestId("imp-anth-local-engine")).toHaveTextContent("直通");
    expect(screen.getByTestId("imp-anth-local-engine")).toHaveTextContent("127.0.0.1:10100");
    expect(screen.getByTestId("imp-anth-relay-a")).toHaveTextContent("桥接");
    // 操作者声明来源机器 → 随 apply 提交（引擎条目 note 标注用）
    await user.type(screen.getByLabelText("来源机器标注（可选）"), "if-source-host");
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(applyCalls.length).toBe(1));
    expect(applyCalls[0].source_host).toBe("if-source-host");
  });

  it("source_host 留空 → apply 不携带该字段（不伪造来源，终审 I15）", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      if (path === "/admin/import/apply") {
        applyCalls.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
        return jsonResponse({ status: "applied", imported_upstreams: ["relay-a"], skipped: [], fingerprint: "fp-page-1" });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await user.type(screen.getByLabelText("IF 配置根路径"), "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(applyCalls.length).toBe(1));
    expect(applyCalls[0]).toEqual({
      source_path: "/tmp/ifroot",
      confirmed: true,
      overwrite: false,
      expected_fingerprint: "fp-page-1",
    });
  });

  it("路径再编辑 → 预览与裁决作废（I7 UI 失效）", async () => {
    const user = userEvent.setup();
    const f = fetchRouter((path) => {
      if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    const input = screen.getByLabelText("IF 配置根路径");
    await user.type(input, "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.type(input, "x"); // 源变了 → 旧预览必须失效
    await waitFor(() => expect(screen.queryByText("relay-a")).toBeNull());
  });

  it("409 冲突清单呈现，覆盖导入显式再按（与岛页同契约）", async () => {
    const user = userEvent.setup();
    const applyCalls: Array<Record<string, unknown>> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
      if (path === "/admin/import/preview") return jsonResponse(PREVIEW_OK);
      if (path === "/admin/import/apply") {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        applyCalls.push(body);
        if (body.overwrite !== true) return jsonResponse({ error: "import_conflict", conflicts: [{ name: "relay-a", kind: "upstream", reason: "同名 upstream 内容不同（base_url/models/密钥）" }] }, 409);
        return jsonResponse({ status: "applied", imported_upstreams: ["relay-a"], skipped: [], fingerprint: "fp-page-1" });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await user.type(screen.getByLabelText("IF 配置根路径"), "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText("relay-a")).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "确认导入" }));
    await waitFor(() => expect(screen.getByText(/同名 upstream 内容不同/)).toBeTruthy());
    expect(applyCalls).toHaveLength(1); // 不自动重试
    await user.click(screen.getByRole("button", { name: "覆盖导入" }));
    await waitFor(() => expect(screen.getByText(/已导入/)).toBeTruthy());
    expect(applyCalls[1].overwrite).toBe(true);
  });
});

/* 0.1.8 ④：出货设置路由上的三域导入卡——观测数据域 smoke（共享 ImportCard）。 */

describe("SettingsPage 导入卡三域（出货路由）", () => {
  it("观测数据域预览：请求体含 domain，渲染聚合摘要", async () => {
    const user = userEvent.setup();
    const calls: Array<{ path: string; body: unknown }> = [];
    const f = fetchRouter((path, init) => {
      if (path === "/admin/keys") return jsonResponse({ revision: 1, keys: [] });
      if (path === "/admin/import/preview") {
        calls.push({ path, body: JSON.parse(String(init?.body)) });
        return jsonResponse({
          domain: "observability",
          source_fingerprint: "fp-obs-page",
          request_log: { rows: 3, first_ts: "2026-12-01T00:00:00Z", last_ts: "2026-12-02T00:00:00Z", truncated: false,
            models: [{ model: "if-model-a", requests: 2, tokens_in: 100, tokens_in_cached: 10, tokens_out: 50 }] },
          power: null,
          token_stats: null,
          security: { count: 4, migratable: false, note: "IF security.db 仅存 digest", present: true },
          partial: [],
          previous: null,
        });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await user.click(screen.getByRole("button", { name: "观测数据" }));
    await user.type(screen.getByLabelText("IF 配置根路径"), "/tmp/ifroot");
    await user.click(screen.getByRole("button", { name: "预览" }));
    await waitFor(() => expect(screen.getByText(/请求 3 条/)).toBeTruthy());
    expect(calls[0].body).toEqual({ source_path: "/tmp/ifroot", domain: "observability" });
  });
});
