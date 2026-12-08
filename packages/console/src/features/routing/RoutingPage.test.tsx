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

/** 0.1.9 A1 分层事实源：/admin/profiles + /admin/bindings（+ /api/status 健康） */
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
  name: "atlasfabric", version: "0.1.9", started_at: "t",
  upstreams: 1, requests_total: 0,
  capabilities: { engine_domain: false, gpu: false },
  upstreams_health: [{ id: "u1", state: "ok", last_checked: null }],
};

function stubDefault(overrides?: { profiles?: unknown; bindings?: unknown; status?: unknown }) {
  return vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    if (path === "/admin/profiles") return jsonResponse(overrides?.profiles ?? PROFILES);
    if (path === "/admin/bindings") return jsonResponse(overrides?.bindings ?? BINDINGS);
    if (path === "/api/status") return jsonResponse(overrides?.status ?? STATUS_OK);
    throw new Error(`unexpected fetch: ${path}`);
  });
}

describe("RoutingPage（0.1.9 C：分层事实源 + 健康徽标 + 接入声明）", () => {
  it("列表渲染合并行（id/地址/模型/健康徽标），密钥不回显", async () => {
    vi.stubGlobal("fetch", stubDefault());
    renderPage();
    expect(await screen.findByTestId("route-list")).toBeInTheDocument();
    expect(screen.getByText("u1")).toBeInTheDocument();
    expect(screen.getByText("http://127.0.0.1:8007")).toBeInTheDocument();
    expect(screen.getByTestId("route-health-u1")).toHaveTextContent("正常");
    expect(screen.queryByText("sk-a")).not.toBeInTheDocument();
  });

  it.each([
    ["ok", "正常", false],
    ["down", "不可达", true],
    ["unbound", "未绑定", true],
    ["disabled", "已停用", false],
  ] as const)("健康徽标 %s → %s，操作置灰=%s", async (state, label, greyed) => {
    vi.stubGlobal("fetch", stubDefault({
      status: { ...STATUS_OK, upstreams_health: [{ id: "u1", state, last_checked: null }] },
      bindings: state === "unbound" ? { revision: 1, bindings: {} } : BINDINGS,
      profiles: state === "disabled" ? { ...PROFILES, profiles: { u1: { ...PROFILES.profiles.u1, enabled: false } } } : PROFILES,
    }));
    renderPage();
    expect(await screen.findByTestId("route-health-u1")).toHaveTextContent(label);
    const toggle = screen.getByTestId("route-toggle-u1");
    if (greyed) expect(toggle).toBeDisabled();
    else expect(toggle).not.toBeDisabled();
  });

  it("未探测过的活跃上游呈 down（fail-closed）且操作置灰", async () => {
    vi.stubGlobal("fetch", stubDefault({
      status: { ...STATUS_OK, upstreams_health: [] },
    }));
    renderPage();
    expect(await screen.findByTestId("route-health-u1")).toHaveTextContent("不可达");
    expect(screen.getByTestId("route-toggle-u1")).toBeDisabled();
  });

  it("添加成功：profiles PUT 带 ingress/key、bindings PUT 带端点，桥接（无 anthropic 端点）默认", async () => {
    const f = stubDefault();
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-api-key"), "sk-new");
    await userEvent.setup().type(screen.getByTestId("route-models"), "vlm, ocr");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    await waitFor(() => expect(screen.getByTestId("route-ok")).toHaveTextContent("已保存"));
    const putCalls = f.mock.calls.filter(([, init]) => init?.method === "PUT");
    const profPut = putCalls.find(([input]) => String(input).includes("/admin/profiles"));
    const bndPut = putCalls.find(([input]) => String(input).includes("/admin/bindings"));
    expect(profPut).toBeDefined();
    const profBody = JSON.parse(String(profPut?.[1]?.body));
    expect(profBody.expected_revision).toBe(2);
    expect(profBody.profiles.u2).toMatchObject({
      models: ["vlm", "ocr"], enabled: true,
      ingress: { openai: true, anthropic: true }, key: "sk-new",
    });
    expect(bndPut).toBeDefined();
    const bndBody = JSON.parse(String(bndPut?.[1]?.body));
    expect(bndBody.expected_revision).toBe(1);
    expect(bndBody.bindings.u2).toMatchObject({ openai_base_url: "http://127.0.0.1:8003" });
    expect(bndBody.bindings.u2.anthropic_base_url).toBeUndefined(); // 桥接：无 anthropic 端点
    expect(screen.getByTestId("route-base-url")).toHaveValue("");
  });

  it("直通：anthropic 端点填写 → bindings.anthropic_base_url 落值，模式显示 直通", async () => {
    const f = stubDefault();
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-anthropic-base-url"), "http://127.0.0.1:8004");
    expect(screen.getByTestId("route-anthropic-mode")).toHaveTextContent("直通");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    await waitFor(() => expect(screen.getByTestId("route-ok")).toHaveTextContent("已保存"));
    const bndPut = f.mock.calls.find(([input, init]) => String(input).includes("/admin/bindings") && init?.method === "PUT");
    const bndBody = JSON.parse(String(bndPut?.[1]?.body));
    expect(bndBody.bindings.u2.anthropic_base_url).toBe("http://127.0.0.1:8004");
  });

  it("关闭：取消勾选 → ingress.anthropic=false、anthropic 端点输入隐藏、模式显示 关闭", async () => {
    const f = stubDefault();
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().click(screen.getByTestId("route-anthropic-enabled"));
    expect(screen.getByTestId("route-anthropic-mode")).toHaveTextContent("关闭");
    expect(screen.queryByTestId("route-anthropic-base-url")).not.toBeInTheDocument();
    await userEvent.setup().type(screen.getByTestId("route-models"), "vlm");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    await waitFor(() => expect(screen.getByTestId("route-ok")).toHaveTextContent("已保存"));
    const profPut = f.mock.calls.find(([input, init]) => String(input).includes("/admin/profiles") && init?.method === "PUT");
    const profBody = JSON.parse(String(profPut?.[1]?.body));
    expect(profBody.profiles.u2.ingress).toEqual({ openai: true, anthropic: false });
  });

  it("编辑：载入现存行、留空 key 保持原值（明文不出 GET）、保存改原 id", async () => {
    const f = stubDefault();
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().click(screen.getByTestId("route-edit-u1"));
    expect(screen.getByTestId("route-base-url")).toHaveValue("http://127.0.0.1:8007");
    expect(screen.getByTestId("route-anthropic-base-url")).toHaveValue("http://127.0.0.1:8007");
    expect(screen.getByTestId("route-anthropic-mode")).toHaveTextContent("直通");
    await userEvent.setup().type(screen.getByTestId("route-models"), ", demo-model-2");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    await waitFor(() => expect(screen.getByTestId("route-ok")).toHaveTextContent("已保存"));
    const profPut = f.mock.calls.find(([input, init]) => String(input).includes("/admin/profiles") && init?.method === "PUT");
    const profBody = JSON.parse(String(profPut?.[1]?.body));
    expect(profBody.profiles.u1).toBeDefined();
    expect(profBody.profiles.u2).toBeUndefined(); // 编辑不新建
    expect(profBody.profiles.u1.key).toBeUndefined(); // 留空 = 保持原值
    expect(profBody.profiles.u1.models).toEqual(["demo-model", "demo-model-2"]);
  });

  it("停用切换：profiles PUT 翻转 enabled", async () => {
    const f = stubDefault();
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().click(screen.getByTestId("route-toggle-u1"));
    await waitFor(() => {
      const profPut = f.mock.calls.find(([input, init]) => String(input).includes("/admin/profiles") && init?.method === "PUT");
      expect(profPut).toBeDefined();
      const profBody = JSON.parse(String(profPut?.[1]?.body));
      expect(profBody.profiles.u1.enabled).toBe(false);
    });
  });

  it("409 → 冲突提示 + 表单输入保留（不静默覆盖）", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/profiles" && init?.method === "PUT") {
        return jsonResponse({ error: "revision_conflict", current_revision: 9 }, 409);
      }
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse(BINDINGS);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      throw new Error(`unexpected fetch: ${path}`);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-models"), "m");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-conflict")).toHaveTextContent("已被他人修改");
    expect(screen.getByTestId("route-base-url")).toHaveValue("http://127.0.0.1:8003");
  });

  it("400 invalid_config → issues 列表透出", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/profiles" && init?.method === "PUT") {
        return jsonResponse({ error: "invalid_config", issues: ["u2: ingress 必须含 openai/anthropic 两个布尔"] }, 400);
      }
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse(BINDINGS);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      throw new Error(`unexpected fetch: ${path}`);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-models"), "m");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-invalid")).toHaveTextContent("ingress 必须含");
  });

  it("网络错 → failed 消息", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/profiles" && init?.method === "PUT") throw new TypeError("Failed to fetch");
      if (path === "/admin/profiles") return jsonResponse(PROFILES);
      if (path === "/admin/bindings") return jsonResponse(BINDINGS);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      throw new Error(`unexpected fetch: ${path}`);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-models"), "m");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-failed")).toBeInTheDocument();
  });

  it("手改配置防御：profiles null 不白屏，落空态", async () => {
    vi.stubGlobal("fetch", stubDefault({ profiles: { revision: 1, profiles: null } }));
    renderPage();
    await screen.findByTestId("route-list-empty");
  });
});

describe("RoutingPage 并发写防御（安全评审 #8）", () => {
  it("编辑 stale 防御：表单打开后条目被他人修改 → 保存拒绝且不发 PUT", async () => {
    const TIGHTENED = {
      revision: 3,
      profiles: { u1: { ...PROFILES.profiles.u1, ingress: { openai: true, anthropic: false } } },
    };
    let gets = 0;
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/profiles" && init?.method === "PUT") {
        throw new Error("stale save must not PUT");
      }
      if (path === "/admin/profiles") {
        gets += 1;
        return jsonResponse(gets === 1 ? PROFILES : TIGHTENED);
      }
      if (path === "/admin/bindings") return jsonResponse(BINDINGS);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      throw new Error(`unexpected fetch: ${path}`);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().click(screen.getByTestId("route-edit-u1"));
    await userEvent.setup().type(screen.getByTestId("route-models"), ", m2");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-conflict")).toHaveTextContent("已被他人修改");
  });

  it("停用并发防御：目标态已被他人达成 → no-op，不回写启用", async () => {
    const DISABLED = {
      revision: 3,
      profiles: { u1: { ...PROFILES.profiles.u1, enabled: false } },
    };
    let gets = 0;
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/profiles" && init?.method === "PUT") {
        throw new Error("no-op toggle must not PUT");
      }
      if (path === "/admin/profiles") {
        gets += 1;
        return jsonResponse(gets === 1 ? PROFILES : DISABLED);
      }
      if (path === "/admin/bindings") return jsonResponse(BINDINGS);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      throw new Error(`unexpected fetch: ${path}`);
    });
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().click(screen.getByTestId("route-toggle-u1"));
    expect(await screen.findByTestId("route-ok")).toBeInTheDocument();
  });
});
