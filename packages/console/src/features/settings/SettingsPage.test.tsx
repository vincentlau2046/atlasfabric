import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingsPage } from "./SettingsPage";

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const KEYS_VIEW = { revision: 1, keys: [{ id: "local", key: "sk-atlas-local-abcdef1234567890" }] };

describe("SettingsPage", () => {
  it("连接信息：console_url = origin、api_url = origin/v1", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(KEYS_VIEW)));
    renderPage();
    expect(await screen.findByTestId("conn-console-url")).toHaveTextContent("http://localhost:3000");
    expect(screen.getByTestId("conn-api-url")).toHaveTextContent("http://localhost:3000/v1");
  });

  it("keys 掩码渲染：完整 key 值任何路径不出现", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(KEYS_VIEW)));
    const { container } = renderPage();
    expect(await screen.findByTestId("key-row-local")).toHaveTextContent("sk-…7890");
    expect(container.textContent).not.toContain("abcdef1234567890");
  });

  it("添加密钥：PUT 全集 CAS、revision 前进、表单清空", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/keys" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        expect(body.expected_revision).toBe(1);
        expect(body.keys.some((k: { id: string }) => k.id === "agent2")).toBe(true);
        return jsonResponse({ revision: 2 });
      }
      return jsonResponse(KEYS_VIEW);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().type(screen.getByTestId("key-new-id"), "agent2");
    await userEvent.setup().type(screen.getByTestId("key-new-key"), "sk-new-agent-key-123456");
    await userEvent.setup().click(screen.getByTestId("key-save"));
    await waitFor(() => expect(screen.getByTestId("key-ok")).toHaveTextContent("已保存"));
    expect(screen.getByTestId("key-new-id")).toHaveValue("");
  });

  it("删除密钥：PUT 去除该行（桩模拟持久化）；确认文案警示最后一把", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    let stored = KEYS_VIEW;
    let rev = KEYS_VIEW.revision;
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/keys" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        stored = { revision: rev + 1, keys: body.keys };
        rev += 1;
        return jsonResponse({ revision: rev });
      }
      return jsonResponse(stored);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().click(screen.getByTestId("key-del-local"));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(String(confirm.mock.calls[0][0])).toContain("401"); // 最后一把：删除后全部推理请求 401
    await waitFor(() => expect(screen.queryByTestId("key-row-local")).not.toBeInTheDocument(), { timeout: 2000 });
  });

  it("删除取消 → 不发起 PUT", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const f = vi.fn(async (_i: RequestInfo | URL, init?: RequestInit) =>
      init?.method === "PUT" ? jsonResponse({ revision: 2 }) : jsonResponse(KEYS_VIEW));
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().click(screen.getByTestId("key-del-local"));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(f.mock.calls.filter((c) => c[1]?.method === "PUT")).toHaveLength(0);
    expect(screen.getByTestId("key-row-local")).toBeInTheDocument();
  });

  it("重复 id：已存在 id 不发起保存，行内提示", async () => {
    const f = vi.fn(async (_i: RequestInfo | URL, init?: RequestInit) =>
      init?.method === "PUT" ? jsonResponse({ revision: 2 }) : jsonResponse(KEYS_VIEW));
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().type(screen.getByTestId("key-new-id"), "local");
    await userEvent.setup().type(screen.getByTestId("key-new-key"), "sk-x-1234567890123456");
    await userEvent.setup().click(screen.getByTestId("key-save"));
    expect(await screen.findByTestId("key-dup")).toBeInTheDocument();
    expect(f.mock.calls.filter((c) => c[1]?.method === "PUT")).toHaveLength(0);
  });

  it("保存失败：错误体经 apiErrorMessage 呈现（取 error 字段）+ role=alert", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_i: RequestInfo | URL, init?: RequestInit) =>
      init?.method === "PUT"
        ? jsonResponse({ revision: 2 })
        : jsonResponse({ error: "boom-detail" }, 500)));
    renderPage();
    await screen.findByTestId("keys-error"); // 初始查询失败也照常可提交（表单独立于表格）
    await userEvent.setup().type(screen.getByTestId("key-new-id"), "a2");
    await userEvent.setup().type(screen.getByTestId("key-new-key"), "sk-y-1234567890123456");
    await userEvent.setup().click(screen.getByTestId("key-save"));
    const failed = await screen.findByTestId("key-failed");
    expect(failed.textContent).toBe("保存失败：boom-detail");
    expect(failed).toHaveAttribute("role", "alert");
  });

  it("网关宕机 → 试验台友好提示（不透出 Failed to fetch）+ role=alert", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/v1/chat/completions") throw new TypeError("Failed to fetch");
      return jsonResponse(KEYS_VIEW);
    }));
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().type(screen.getByTestId("try-model"), "demo");
    await userEvent.setup().type(screen.getByTestId("try-prompt"), "ping");
    await userEvent.setup().click(screen.getByTestId("try-send"));
    const err = await screen.findByTestId("try-error");
    expect(err.textContent).toContain("无法连接网关");
    expect(err.textContent).not.toContain("Failed to fetch");
    expect(err).toHaveAttribute("role", "alert");
  });

  it("添加密钥有在途防抖：点击后按钮禁用（双击不写重复凭据）", async () => {
    let resolvePut: (r: Response) => void = () => {};
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/keys" && init?.method === "PUT") {
        await new Promise<Response>((r) => { resolvePut = r; });
        return jsonResponse({ revision: 2 });
      }
      return jsonResponse(KEYS_VIEW);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().type(screen.getByTestId("key-new-id"), "agent2");
    await userEvent.setup().type(screen.getByTestId("key-new-key"), "sk-new-agent-key-123456");
    const user = userEvent.setup();
    await user.click(screen.getByTestId("key-save"));
    await user.click(screen.getByTestId("key-save")); // 在途中的第二次点击
    expect(f.mock.calls.filter((c) => c[1]?.method === "PUT").length).toBeLessThanOrEqual(1);
    resolvePut(new Response(JSON.stringify({ revision: 2 }), { status: 200 }));
    await waitFor(() => expect(screen.getByTestId("key-ok")).toHaveTextContent("已保存"));
  });

  it("手改配置防御：/admin/keys 响应缺 keys 字段不白屏，落空态", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ revision: 1 })));
    renderPage();
    expect(await screen.findByTestId("keys-empty")).toBeInTheDocument();
  });

  it("试验台：取第一条 key 发推理请求并展示响应文本", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/v1/chat/completions") {
        const body = JSON.parse(String(init?.body));
        expect(body.model).toBe("demo");
        return jsonResponse({ choices: [{ message: { content: "pong" } }] });
      }
      return jsonResponse(KEYS_VIEW);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().type(screen.getByTestId("try-model"), "demo");
    await userEvent.setup().type(screen.getByTestId("try-prompt"), "ping");
    await userEvent.setup().click(screen.getByTestId("try-send"));
    await waitFor(() => expect(screen.getByTestId("try-output")).toHaveTextContent("pong"));
  });
});
