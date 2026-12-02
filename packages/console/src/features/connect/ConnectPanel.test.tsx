import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ConnectPanel } from "./ConnectPanel";

/* legacy connect.js 行为契约逐一锚定（P2 槽位2）：
 * 进入只 GET；托管/回退显式确认；409 重读重确认不自动重试；401 专用提示；
 * api_key 一次性——请求发出即清空、关弹窗即清空；写入后提示重启生效。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

const STATUS = {
  clients: [
    { client: "claude", state: "managed", target: "this_gateway", revision: "r1" },
    { client: "codex", state: "unmanaged", target: "unset", revision: "r2" },
  ],
};
const KEYS = {
  active: true, policy: "all", enforced: true, key_count: 1, password_set: false,
  keys: [{ id: "k1", name: "inferfabric-app", created_at: "2026-12-02" }],
};

type Route = (path: string, init?: RequestInit) => Response | Promise<Response>;

function fetchRouter(route: Route) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function renderPanel(active = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  let seq = 0;
  const utils = render(
    <QueryClientProvider client={qc}>
      <ConnectPanel active={active} activeSeq={seq} />
    </QueryClientProvider>,
  );
  // 同一 client 只变 active prop（换 client 实例不会让已挂载 observer 重订阅）；
  // activeSeq 模拟岛侧「每次 tab_active 事件 +1」——切页清输入是每事件语义
  return {
    ...utils,
    setActive: (next: boolean) => {
      seq += 1;
      utils.rerender(
        <QueryClientProvider client={qc}>
          <ConnectPanel active={next} activeSeq={seq} />
        </QueryClientProvider>,
      );
    },
  };
}

describe("ConnectPanel（P2 槽位2 connect 岛）", () => {
  it("行渲染：客户端标签 + 状态/指向文案；managed→回退、unmanaged→托管、conflict 无按钮", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/connect/status") return jsonResponse(STATUS);
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      return new Response(null, { status: 404 });
    }));
    renderPanel();
    expect(await screen.findByText("Claude Code")).toBeInTheDocument();
    expect(screen.getByText(/已托管/)).toBeInTheDocument();
    expect(screen.getByText(/指向：本机网关/)).toBeInTheDocument();
    expect(screen.getByText("Codex")).toBeInTheDocument();
    expect(screen.getByText(/未托管（现有配置将保留）/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "回退" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "托管到本网关" })).toBeInTheDocument();
    // 进入页面只 GET，无写请求
    expect(screen.queryByRole("button", { name: /确认写入/ })).not.toBeInTheDocument();
  });

  it("conflict 状态行无操作按钮 + 空状态文案", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/connect/status") return jsonResponse({
        clients: [
          { client: "claude", state: "conflict", target: "unknown", revision: "r9" },
        ],
      });
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      return new Response(null, { status: 404 });
    }));
    const { unmount } = renderPanel();
    await screen.findByText(/状态冲突/);
    expect(screen.queryByRole("button", { name: "回退" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "托管到本网关" })).not.toBeInTheDocument();
    unmount();
    // 空状态（全新挂载，避免旧 query 缓存串场）
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/connect/status") return jsonResponse({ clients: [] });
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      return new Response(null, { status: 404 });
    }));
    renderPanel();
    expect(await screen.findByText("暂无客户端状态")).toBeInTheDocument();
  });

  it("托管弹窗：显式确认结构（key 下拉来自 security 元数据 + 一次性明文输入）；取消即清", async () => {
    const fetchMock = fetchRouter((path) => {
      if (path === "/admin/connect/status") return jsonResponse(STATUS);
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPanel();
    await screen.findByText("Claude Code");
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    expect(await screen.findByText(/托管 Codex 到本网关/)).toBeInTheDocument();
    // key 元数据仅名称/ID（明文永不回显）
    expect(screen.getByLabelText(/使用已有 API 密钥/)).toHaveDisplayValue("inferfabric-app");
    expect(screen.getByLabelText(/粘贴该密钥的明文/)).toHaveAttribute("type", "password");
    expect(screen.queryByText("sk-")).not.toBeInTheDocument();
    // 取消：弹窗关闭 + 明文从 DOM 清除
    await userEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(screen.queryByText(/托管 Codex 到本网关/)).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.filter((c) => String(c[0]).includes("/admin/connect/apply"))).toHaveLength(0);
  });

  it("缺密钥校验：未选/未粘明文 → 请选择密钥并粘贴明文，不发请求", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/connect/status") return jsonResponse(STATUS);
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      return new Response(null, { status: 404 });
    }));
    renderPanel();
    await screen.findByText("Claude Code");
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    await screen.findByText(/托管 Codex 到本网关/);
    await userEvent.click(screen.getByRole("button", { name: "确认写入" }));
    expect(await screen.findByText("请选择密钥并粘贴明文")).toBeInTheDocument();
  });

  it("确认写入：POST 契约体 + 明文在请求发出即清空 + 成功提示重启生效 + 重读状态", async () => {
    let releaseApply: ((r: Response) => void) | null = null;
    const applyGate = new Promise<Response>((resolve) => { releaseApply = resolve; });
    const gets = vi.fn();
    const fetchMock = fetchRouter((path, init) => {
      if (path === "/admin/connect/status") { gets(); return jsonResponse(STATUS); }
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      if (path === "/admin/connect/apply" && init?.method === "POST") {
        return applyGate; // 挂起：观察「发出即清空」
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPanel();
    await screen.findByText("Claude Code");
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    await screen.findByText(/托管 Codex 到本网关/);
    const plain = screen.getByLabelText(/粘贴该密钥的明文/);
    await userEvent.type(plain, "sk-once-123");
    await userEvent.click(screen.getByRole("button", { name: "确认写入" }));

    // 请求已发出但未返回：明文已清空（一次性，不留在 DOM）
    await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]) === "/admin/connect/apply")).toBe(true));
    expect(plain).toHaveValue("");
    // body 契约
    const call = fetchMock.mock.calls.find((c) => String(c[0]) === "/admin/connect/apply")!;
    expect(JSON.parse(String(call[1]?.body))).toEqual({
      client: "codex", expected_revision: "r2", confirmed: true,
      key_id: "k1", api_key: "sk-once-123",
    });

    releaseApply!(jsonResponse({ client: "claude", state: "managed", target: "this_gateway", revision: "r3" }));
    expect(await screen.findByText(/已写入 — 需重启 Codex 生效/)).toBeInTheDocument();
    expect(screen.queryByText(/托管 Codex 到本网关/)).not.toBeInTheDocument();
    // 成功后重读 status（不凭变更响应推断实际状态）
    await waitFor(() => expect(gets.mock.calls.length).toBeGreaterThanOrEqual(2));
  });

  it("409：专用提示 + 关弹窗 + 重读状态 + 绝不自动重试", async () => {
    const fetchMock = fetchRouter((path, init) => {
      if (path === "/admin/connect/status") return jsonResponse(STATUS);
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      if (path === "/admin/connect/rollback" && init?.method === "POST") {
        return jsonResponse({ error: "claude: changed externally", code: "conflict" }, 409);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPanel();
    await screen.findByText("Claude Code");
    await userEvent.click(screen.getByRole("button", { name: "回退" }));
    expect(await screen.findByText(/回退 Claude Code 配置/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "确认回退" }));
    expect(await screen.findByText(/配置已在外部变化（409）— 已重读状态，请重新确认/)).toBeInTheDocument();
    expect(screen.queryByText(/回退 Claude Code 配置/)).not.toBeInTheDocument();
    await waitFor(() => expect(fetchMock.mock.calls.filter((c) => String(c[0]) === "/admin/connect/status").length).toBeGreaterThanOrEqual(2));
    // 绝不自动重试：rollback POST 只有 1 次
    expect(fetchMock.mock.calls.filter((c) => String(c[0]) === "/admin/connect/rollback")).toHaveLength(1);
  });

  it("401：专用提示不被通用错误覆盖", async () => {
    vi.stubGlobal("fetch", fetchRouter((path, init) => {
      if (path === "/admin/connect/status") return jsonResponse(STATUS);
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      if (path === "/admin/connect/apply" && init?.method === "POST") {
        return jsonResponse({ error: "unauthorized" }, 401);
      }
      return new Response(null, { status: 404 });
    }));
    renderPanel();
    await screen.findByText("Claude Code");
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    await screen.findByText(/托管 Codex 到本网关/);
    await userEvent.type(screen.getByLabelText(/粘贴该密钥的明文/), "sk-any");
    await userEvent.click(screen.getByRole("button", { name: "确认写入" }));
    expect(await screen.findByText(/401：请求被拒绝 — 请刷新页面后重试/)).toBeInTheDocument();
    // 弹窗保留（legacy 401 只 toast，不关弹窗）
    expect(screen.getByText(/托管 Codex 到本网关/)).toBeInTheDocument();
  });

  it("通用错误：弹窗内 失败：<message> + apply 明文清空", async () => {
    vi.stubGlobal("fetch", fetchRouter((path, init) => {
      if (path === "/admin/connect/status") return jsonResponse(STATUS);
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      if (path === "/admin/connect/apply" && init?.method === "POST") {
        return jsonResponse({ error: "claude: backup failed", code: "io_error" }, 500);
      }
      return new Response(null, { status: 404 });
    }));
    renderPanel();
    await screen.findByText("Claude Code");
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    await screen.findByText(/托管 Codex 到本网关/);
    await userEvent.type(screen.getByLabelText(/粘贴该密钥的明文/), "sk-x");
    await userEvent.click(screen.getByRole("button", { name: "确认写入" }));
    expect(await screen.findByText("失败：claude: backup failed")).toBeInTheDocument();
    expect(screen.getByLabelText(/粘贴该密钥的明文/)).toHaveValue("");
  });

  it("Esc 关闭弹窗；切页（active=false）不留一次性输入", async () => {
    const fetchMock = fetchRouter((path) => {
      if (path === "/admin/connect/status") return jsonResponse(STATUS);
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const { setActive } = renderPanel();
    await screen.findByText("Claude Code");
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    await screen.findByText(/托管 Codex 到本网关/);
    await userEvent.type(screen.getByLabelText(/粘贴该密钥的明文/), "sk-esc");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByText(/托管 Codex 到本网关/)).not.toBeInTheDocument();
    // 切页：active=false → 弹窗态清空（即使之前没关）
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    expect(screen.getByText(/托管 Codex 到本网关/)).toBeInTheDocument();
    act(() => { setActive(false); });
    expect(screen.queryByText(/托管 Codex 到本网关/)).not.toBeInTheDocument();
    // 再开：明文不残留
    await userEvent.click(screen.getByRole("button", { name: "托管到本网关" }));
    expect(screen.getByLabelText(/粘贴该密钥的明文/)).toHaveValue("");
  });

  it("手动接入示例：origin 派生 + 复制到剪贴板 + 状态行", async () => {
    const writeText = vi.fn<(t: string) => Promise<void>>(async () => {});
    Object.assign(navigator, { clipboard: { writeText } });
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/connect/status") return jsonResponse(STATUS);
      if (path === "/admin/security/status") return jsonResponse(KEYS);
      return new Response(null, { status: 404 });
    }));
    renderPanel();
    await screen.findByText("Claude Code");
    const origin = window.location.origin;
    expect(screen.getByText(`${origin}/v1`)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "复制 OpenAI Base URL" }));
    expect(writeText).toHaveBeenCalledWith(`${origin}/v1`);
    expect(await screen.findByText("已复制 Base URL")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "复制 Anthropic Base URL" }));
    expect(writeText).toHaveBeenLastCalledWith(origin);
  });
});
