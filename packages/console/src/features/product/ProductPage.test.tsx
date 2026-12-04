import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProductPage } from "./ProductPage";

/* 产品控制台单页契约（实施计划 Task 5）：
 * - StatusCard：version/root/upstreams 数/请求数（/api/status，5s 轮询）；
 * - UpstreamsCard：保存 = GET 读 revision → PUT 全集 + expected_revision，
 *   409 → 「配置已被他人修改，请刷新」且不静默覆盖（只发一次 PUT）；
 * - TryCard：非流式 POST /v1/chat/completions，展示响应文本/错误态；
 * - 全部示例合成（demo-model / sk-try / 127.0.0.1 端口），脱敏红线。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>;

function router(handlers: Record<string, Handler>, calls: { path: string; init?: RequestInit }[] = []) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    const path = new URL(url, "http://localhost").pathname;
    calls.push({ path, init });
    const h = handlers[path];
    if (!h) throw new Error(`no fetch handler for ${path}`);
    return h(url, init);
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const STATUS = {
  name: "atlasfabric",
  version: "0.1.1rc1",
  started_at: "2026-12-04T00:00:00+00:00",
  root: "/home/demo/.atlasfabric",
  upstreams: 2,
  requests_total: 42,
};

const EXISTING = {
  revision: 7,
  upstreams: {
    u1: { base_url: "http://127.0.0.1:9101", api_key: "sk-old", models: ["demo-model"] },
  },
};

describe("ProductPage", () => {
  it("test_status_card_renders_fields", async () => {
    vi.stubGlobal("fetch", router({
      "/api/status": () => jsonResponse(STATUS),
      "/admin/upstreams": () => jsonResponse({ revision: 0, upstreams: {} }),
      "/admin/keys": () => jsonResponse({ revision: 0, keys: [] }),
    }));
    render(<ProductPage />);
    await waitFor(() => expect(screen.getByTestId("status-version")).toHaveTextContent("0.1.1rc1"));
    expect(screen.getByTestId("status-root")).toHaveTextContent("/home/demo/.atlasfabric");
    expect(screen.getByTestId("status-upstreams")).toHaveTextContent("2");
    expect(screen.getByTestId("status-requests")).toHaveTextContent("42");
  });

  it("test_upstream_save_sends_full_set_with_revision", async () => {
    const calls: { path: string; init?: RequestInit }[] = [];
    const putBodies: unknown[] = [];
    vi.stubGlobal("fetch", router({
      "/admin/upstreams": (_url, init) => {
        if (!init || init.method === "GET") return jsonResponse(EXISTING);
        putBodies.push(JSON.parse(String(init.body)));
        return jsonResponse({ revision: 8 });
      },
      "/api/status": () => jsonResponse(STATUS),
      "/admin/keys": () => jsonResponse({ revision: 0, keys: [] }),
    }, calls));
    const user = userEvent.setup();
    render(<ProductPage />);
    await waitFor(() => expect(screen.getByText("u1")).toBeInTheDocument());
    await user.type(screen.getByLabelText("上游地址"), "http://127.0.0.1:9102");
    await user.type(screen.getByLabelText("上游 API Key"), "sk-new");
    await user.type(screen.getByLabelText("模型列表（逗号分隔）"), "m1, m2");
    await user.click(screen.getByRole("button", { name: "保存上游" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    const body = putBodies[0] as { expected_revision: number; upstreams: Record<string, unknown> };
    expect(body.expected_revision).toBe(7);
    expect(Object.keys(body.upstreams)).toContain("u1");
    expect(Object.keys(body.upstreams)).toHaveLength(2);
    expect(body.upstreams.u2).toEqual({
      base_url: "http://127.0.0.1:9102",
      api_key: "sk-new",
      models: ["m1", "m2"],
    });
  });

  it("test_upstream_conflict_shows_retry_hint", async () => {
    const calls: { path: string; init?: RequestInit }[] = [];
    vi.stubGlobal("fetch", router({
      "/admin/upstreams": (_url, init) => {
        if (!init || init.method === "GET") return jsonResponse(EXISTING);
        return jsonResponse(
          { error: "revision_conflict", current_revision: 9 }, 409);
      },
      "/api/status": () => jsonResponse(STATUS),
      "/admin/keys": () => jsonResponse({ revision: 0, keys: [] }),
    }, calls));
    const user = userEvent.setup();
    render(<ProductPage />);
    await waitFor(() => expect(screen.getByText("u1")).toBeInTheDocument());
    await user.type(screen.getByLabelText("上游地址"), "http://127.0.0.1:9103");
    await user.type(screen.getByLabelText("上游 API Key"), "sk-c");
    await user.type(screen.getByLabelText("模型列表（逗号分隔）"), "m1");
    await user.click(screen.getByRole("button", { name: "保存上游" }));
    await waitFor(() =>
      expect(screen.getByText("配置已被他人修改，请刷新")).toBeInTheDocument());
    const puts = calls.filter((c) => c.path === "/admin/upstreams" && c.init?.method === "PUT");
    expect(puts).toHaveLength(1); // 不静默覆盖、不自动重试
  });

  it("test_try_card_renders_response_text", async () => {
    vi.stubGlobal("fetch", router({
      "/api/status": () => jsonResponse(STATUS),
      "/admin/upstreams": () => jsonResponse({ revision: 0, upstreams: {} }),
      "/admin/keys": () => jsonResponse({ revision: 1, keys: [{ id: "k1", key: "sk-try" }] }),
      "/v1/chat/completions": () => jsonResponse({
        id: "chatcmpl-1", choices: [{ message: { role: "assistant", content: "合成回复内容" } }],
      }),
    }));
    const user = userEvent.setup();
    render(<ProductPage />);
    await user.type(screen.getByLabelText("模型"), "demo-model");
    await user.type(screen.getByLabelText("提示词"), "你好");
    await user.click(screen.getByRole("button", { name: "发送" }));
    await waitFor(() => expect(screen.getByTestId("try-output")).toHaveTextContent("合成回复内容"));
  });

  it("test_try_card_streams_error_surfacing", async () => {
    vi.stubGlobal("fetch", router({
      "/api/status": () => jsonResponse(STATUS),
      "/admin/upstreams": () => jsonResponse({ revision: 0, upstreams: {} }),
      "/admin/keys": () => jsonResponse({ revision: 1, keys: [{ id: "k1", key: "sk-try" }] }),
      "/v1/chat/completions": () => jsonResponse({ error: { message: "upstream boom" } }, 500),
    }));
    const user = userEvent.setup();
    render(<ProductPage />);
    await user.type(screen.getByLabelText("模型"), "demo-model");
    await user.type(screen.getByLabelText("提示词"), "你好");
    await user.click(screen.getByRole("button", { name: "发送" }));
    await waitFor(() => expect(screen.getByTestId("try-error")).toHaveTextContent("500"));
  });
});
