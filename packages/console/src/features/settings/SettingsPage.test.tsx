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
  vi.restoreAllMocks();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function pathnameOf(call: [RequestInfo | URL, RequestInit?]) {
  return new URL(typeof call[0] === "string" ? call[0] : call[0].toString(), "http://localhost").pathname;
}

// 块1 T1 RED：真实脱敏 GET /admin/keys 形状（服务端剥离 key/key_digest，
// 只出 id/ref + 安全元数据）。旧 fixture 携带明文 key 掩盖了两处契约破裂：
// ① maskKey(k.key) 对 undefined 取 length → 渲染崩溃；② 保存把脱敏列表重组
// 为全量 PUT，凭空重建不存在的明文。新契约：UI 只显示安全元数据；新增/吊销
// 走 /admin/security/* 意图写；试验台不反向从列表取明文。
const KEYS_VIEW = {
  revision: 3,
  keys: [{ id: "local", ref: "keys/local", name: "local", created_at: "2026-12-08T00:00:00Z" }],
};

describe("SettingsPage（脱敏密钥契约）", () => {
  it("连接信息：console_url = origin、api_url = origin/v1", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(KEYS_VIEW)));
    renderPage();
    expect(await screen.findByTestId("conn-console-url")).toHaveTextContent("http://localhost:3000");
    expect(screen.getByTestId("conn-api-url")).toHaveTextContent("http://localhost:3000/v1");
  });

  it("keys 以真实脱敏形状渲染：id/名称/创建时间可见，无 key 字段不崩溃", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(KEYS_VIEW)));
    const { container } = renderPage();
    expect(await screen.findByTestId("key-row-local")).toHaveTextContent("local");
    // 页面任何路径不出现完整密钥形状字符串（识别摘要本就不出 HTTP 面）
    expect(container.textContent).not.toMatch(/sk-[A-Za-z0-9_-]{12,}/);
  });

  it("新增密钥按意图写：POST /admin/security/keys（名称），一次性展示返回值，不发起全量 PUT", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = pathnameOf([input, init]);
      if (path === "/admin/security/keys" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ name: "agent2" });
        return jsonResponse({ status: "ok", key: "sk-af-issued-once-value-0001", name: "agent2" });
      }
      expect(path).toBe("/admin/keys");
      return jsonResponse(KEYS_VIEW);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().type(screen.getByTestId("key-new-name"), "agent2");
    await userEvent.setup().click(screen.getByTestId("key-save"));
    const issued = await screen.findByTestId("key-issued");
    expect(issued.textContent).toContain("sk-af-issued-once-value-0001");
    expect(issued.textContent).toContain("仅显示一次");
    expect(f.mock.calls.filter((c) => c[1]?.method === "PUT")).toHaveLength(0);
    expect(screen.getByTestId("key-new-name")).toHaveValue("");
  });

  it("吊销按意图写：POST /admin/security/keys/revoke {id}；确认文案警示最后一把；不发起全量 PUT", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    let stored = KEYS_VIEW;
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = pathnameOf([input, init]);
      if (path === "/admin/security/keys/revoke" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ id: "local" });
        stored = { revision: 4, keys: [] };
        return jsonResponse({ status: "ok" });
      }
      expect(path).toBe("/admin/keys");
      return jsonResponse(stored);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().click(screen.getByTestId("key-del-local"));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(String(confirm.mock.calls[0][0])).toContain("401"); // 最后一把：删除后全部推理请求 401
    await waitFor(() => expect(screen.getByTestId("keys-empty")).toBeInTheDocument());
    expect(screen.queryByTestId("key-row-local")).not.toBeInTheDocument();
    expect(f.mock.calls.filter((c) => c[1]?.method === "PUT")).toHaveLength(0);
  });

  it("创建重名 → 服务端 400 错误透出 + role=alert（意图写无前端重复判断）", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = pathnameOf([input, init]);
      if (path === "/admin/security/keys" && init?.method === "POST") {
        return jsonResponse({ error: "key name already exists" }, 400);
      }
      return jsonResponse(KEYS_VIEW);
    }));
    renderPage();
    await screen.findByTestId("key-row-local");
    await userEvent.setup().type(screen.getByTestId("key-new-name"), "local");
    await userEvent.setup().click(screen.getByTestId("key-save"));
    const failed = await screen.findByTestId("key-failed");
    expect(failed.textContent).toContain("key name already exists");
    expect(failed).toHaveAttribute("role", "alert");
  });

  it("试验台：密钥值必须显式提供（不从列表反取明文），Bearer 用填入值", async () => {
    const v1Calls: RequestInit[] = [];
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = pathnameOf([input, init]);
      if (path === "/v1/chat/completions") {
        v1Calls.push(init ?? {});
        const headers = (init?.headers ?? {}) as Record<string, string>;
        expect(headers.Authorization).toBe("Bearer sk-pasted-by-user-0001");
        expect(JSON.parse(String(init?.body)).model).toBe("demo");
        return jsonResponse({ choices: [{ message: { content: "pong" } }] });
      }
      return jsonResponse(KEYS_VIEW);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("key-row-local");
    const user = userEvent.setup();
    // 列表在册但未填密钥值 → 行内提示，不发起 /v1 请求（列表无明文可反取）
    await user.type(screen.getByTestId("try-model"), "demo");
    await user.type(screen.getByTestId("try-prompt"), "ping");
    await user.click(screen.getByTestId("try-send"));
    const err = await screen.findByTestId("try-error");
    expect(err).toHaveAttribute("role", "alert");
    expect(err.textContent).toContain("密钥");
    expect(v1Calls).toHaveLength(0);
    // 填入值 → Bearer 使用填入值（与列表条目无关）
    await user.type(screen.getByTestId("try-key"), "sk-pasted-by-user-0001");
    await user.click(screen.getByTestId("try-send"));
    await waitFor(() => expect(screen.getByTestId("try-output")).toHaveTextContent("pong"));
    expect(v1Calls).toHaveLength(1);
  });

  it("网关宕机 → 试验台友好提示（不透出 Failed to fetch）+ role=alert", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = pathnameOf([input, init]);
      if (path === "/v1/chat/completions") throw new TypeError("Failed to fetch");
      return jsonResponse(KEYS_VIEW);
    }));
    renderPage();
    await screen.findByTestId("key-row-local");
    const user = userEvent.setup();
    await user.type(screen.getByTestId("try-key"), "sk-pasted-by-user-0001");
    await user.type(screen.getByTestId("try-model"), "demo");
    await user.type(screen.getByTestId("try-prompt"), "ping");
    await user.click(screen.getByTestId("try-send"));
    const err = await screen.findByTestId("try-error");
    expect(err.textContent).toContain("无法连接网关");
    expect(err.textContent).not.toContain("Failed to fetch");
    expect(err).toHaveAttribute("role", "alert");
  });

  it("GET /admin/keys 失败 → keys-error 提示（表格与试验台独立可用）", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (pathnameOf([input, init]) === "/admin/keys") return jsonResponse({ error: "boom-detail" }, 500);
      return jsonResponse({ choices: [{ message: { content: "pong" } }] });
    }));
    renderPage();
    expect(await screen.findByTestId("keys-error")).toBeInTheDocument();
  });

  it("手改配置防御：/admin/keys 响应缺 keys 字段不白屏，落空态", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ revision: 1 })));
    renderPage();
    expect(await screen.findByTestId("keys-empty")).toBeInTheDocument();
  });
});
