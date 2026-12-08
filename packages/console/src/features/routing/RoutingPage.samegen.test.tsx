import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RoutingPage } from "./RoutingPage";

// 块1 T3 RED：旧草稿不覆盖新端点 + 组合提交原子性（定稿路线图第一批 RED
// 「两页基于旧绑定同时编辑（只改 binding 场景）」）。
// 审计 B5：RoutingPage.save 只对 profile 做 #8-2 快照防御，binding 却用刚读到
// 的新 revision 提交旧草稿 URL——另一页只改端点时，较早的草稿仍能覆盖较新的
// 端点；profile/binding 拆两次 PUT，第二次失败也不等于第一次未生效（部分成功），
// 重试还会因 nextFreeId 撞出重复 ID。契约：编辑既有条目 = 一次 PUT /admin/config
// 组合提交（profiles+bindings 同 expected），binding 纳入快照防御。
import { beforeEach } from "vitest";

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

const PROFILE_U1 = {
  kind: "cloud", models: ["demo-model"], credential_ref: "upstreams/u1",
  ingress: { openai: true, anthropic: true }, enabled: true,
  source: "user", note: "",
};
const BINDING_U1 = {
  openai_base_url: "http://127.0.0.1:8007",
  anthropic_base_url: "http://127.0.0.1:8007",
  host_scope: "this-host",
};
const STATUS_OK = {
  name: "atlasfabric", version: "0.1.11", started_at: "t",
  upstreams: 1, requests_total: 0,
  capabilities: { engine_domain: false, gpu: false },
  upstreams_health: [{ id: "u1", state: "ok", last_checked: null }],
};

/** 可变双域 store：GET 取当前代；旧单域 PUT 与新组合提交都按真实 CAS 语义落 store。 */
function makeStore(): {
  profiles: { revision: number; profiles: Record<string, Record<string, unknown>> };
  bindings: { revision: number; bindings: Record<string, Record<string, unknown>> };
} {
  return {
    profiles: { revision: 2, profiles: { u1: { ...PROFILE_U1 } } },
    bindings: { revision: 1, bindings: { u1: { ...BINDING_U1 } } },
  };
}

type Store = ReturnType<typeof makeStore>;

function stubFetch(store: Store, opts: {
  configPut?: (body: Record<string, unknown>) => Response;
  profilesPut?: (body: Record<string, unknown>) => Response | undefined;
  bindingsPut?: (body: Record<string, unknown>) => Response | undefined;
} = {}) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    const method = init?.method ?? "GET";
    if (path === "/admin/profiles" && method === "PUT") {
      const body = JSON.parse(String(init?.body));
      if (opts.profilesPut) { const r = opts.profilesPut(body); if (r !== undefined) return r; }
      if (store.profiles.revision !== body.expected_revision) return jsonResponse({ error: "revision_conflict", current_revision: store.profiles.revision }, 409);
      store.profiles = { revision: store.profiles.revision + 1, profiles: body.profiles };
      return jsonResponse({ revision: store.profiles.revision });
    }
    if (path === "/admin/bindings" && method === "PUT") {
      const body = JSON.parse(String(init?.body));
      if (opts.bindingsPut) { const r = opts.bindingsPut(body); if (r !== undefined) return r; }
      if (store.bindings.revision !== body.expected_revision) return jsonResponse({ error: "revision_conflict", current_revision: store.bindings.revision }, 409);
      store.bindings = { revision: store.bindings.revision + 1, bindings: body.bindings };
      return jsonResponse({ revision: store.bindings.revision });
    }
    if (path === "/admin/config" && method === "PUT") {
      const body = JSON.parse(String(init?.body));
      if (opts.configPut) return opts.configPut(body);
      // 真实组合提交语义：任一提交域 stale → 409 零写入；否则两域同增一代
      const exp = (body.expected ?? {}) as Record<string, unknown>;
      for (const d of ["profiles", "bindings"] as const) {
        if (body[d] != null && store[d].revision !== exp[d]) {
          return jsonResponse({
            error: "revision_conflict",
            current: { profiles: store.profiles.revision, bindings: store.bindings.revision, keys: 0 },
          }, 409);
        }
      }
      if (body.profiles != null) store.profiles = { revision: store.profiles.revision + 1, profiles: body.profiles as Record<string, Record<string, unknown>> };
      if (body.bindings != null) store.bindings = { revision: store.bindings.revision + 1, bindings: body.bindings as Record<string, Record<string, unknown>> };
      return jsonResponse({
        revisions: { profiles: store.profiles.revision, bindings: store.bindings.revision, keys: 0 },
        instance: "test0001",
        config_version: `cfg-test0001-p${store.profiles.revision}-b${store.bindings.revision}-k0`,
      });
    }
    if (path === "/admin/profiles") return jsonResponse(store.profiles);
    if (path === "/admin/bindings") return jsonResponse(store.bindings);
    if (path === "/api/status") return jsonResponse(STATUS_OK);
    throw new Error(`unexpected fetch: ${method} ${path}`);
  });
}

beforeEach(() => {});

describe("RoutingPage 同代提交（块1 T3）", () => {
  it("T3-A 两页基于旧绑定同时编辑：只改 binding 的后来者不得被旧草稿 URL 覆盖", async () => {
    const store = makeStore();
    vi.stubGlobal("fetch", stubFetch(store));
    renderPage();
    await screen.findByTestId("route-list");
    // 页面 A：打开编辑（草稿 URL = 8007），只改模型
    await userEvent.setup().click(screen.getByTestId("route-edit-u1"));
    expect(screen.getByTestId("route-base-url")).toHaveValue("http://127.0.0.1:8007");
    await userEvent.setup().type(screen.getByTestId("route-models"), ", m2");
    // 页面 B：只改 binding 端点（8007 → 8009），profiles 不动
    store.bindings = {
      revision: 2,
      bindings: { u1: { ...BINDING_U1, openai_base_url: "http://127.0.0.1:8009" } },
    };
    // 页面 A 保存：携旧草稿 URL 的编辑必须整体被拒（conflict），零部分写入
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-conflict")).toHaveTextContent("已被他人修改");
    // 较新端点存活：store bindings 仍是 B 的 8009
    expect(store.bindings.bindings.u1.openai_base_url).toBe("http://127.0.0.1:8009");
    expect(store.bindings.revision).toBe(2);
    // 零部分写入：profiles（模型编辑）也未落盘
    expect(store.profiles.revision).toBe(2);
    expect(store.profiles.profiles.u1.models).toEqual(["demo-model"]);
  });

  it("T3-B 组合提交原子性：保存失败 → 两域都不落盘（无半代）", async () => {
    const store = makeStore();
    vi.stubGlobal("fetch", stubFetch(store, {
      configPut: () => jsonResponse({ error: "boom" }, 500),
      // 旧拆分路径：profiles PUT 照常成功（用于证明新契约不再拆分）
      profilesPut: undefined,
    }));
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-api-key"), "sk-new");
    await userEvent.setup().type(screen.getByTestId("route-models"), "vlm");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    expect(await screen.findByTestId("route-failed")).toBeInTheDocument();
    // 两域零写入：profiles 不因拆分 PUT 而先行生效
    expect(store.profiles.revision).toBe(2);
    expect(store.profiles.profiles.u2).toBeUndefined();
    expect(store.bindings.revision).toBe(1);
    expect(store.bindings.bindings.u2).toBeUndefined();
  });

  it("T3-C 失败重试不产生重复 ID：原子失败后重试仍用同一新 id", async () => {
    const store = makeStore();
    let failFirst = true;
    const applyConfig = (body: Record<string, unknown>) => {
      const exp = (body.expected ?? {}) as Record<string, unknown>;
      for (const d of ["profiles", "bindings"] as const) {
        if (body[d] != null && store[d].revision !== exp[d]) {
          return jsonResponse({ error: "revision_conflict", current: { profiles: store.profiles.revision, bindings: store.bindings.revision, keys: 0 } }, 409);
        }
      }
      if (body.profiles != null) store.profiles = { revision: store.profiles.revision + 1, profiles: body.profiles as Record<string, Record<string, unknown>> };
      if (body.bindings != null) store.bindings = { revision: store.bindings.revision + 1, bindings: body.bindings as Record<string, Record<string, unknown>> };
      return jsonResponse({
        revisions: { profiles: store.profiles.revision, bindings: store.bindings.revision, keys: 0 },
        instance: "test0001",
        config_version: `cfg-test0001-p${store.profiles.revision}-b${store.bindings.revision}-k0`,
      });
    };
    vi.stubGlobal("fetch", stubFetch(store, {
      configPut: (body) => (failFirst ? jsonResponse({ error: "boom" }, 500) : applyConfig(body)),
      // 旧拆分路径同样首败（RED 走到重复 ID 断言）：bindings PUT 500 → 半写
      bindingsPut: () => (failFirst ? jsonResponse({ error: "boom" }, 500) : undefined),
    }));
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().type(screen.getByTestId("route-base-url"), "http://127.0.0.1:8003");
    await userEvent.setup().type(screen.getByTestId("route-models"), "vlm");
    await userEvent.setup().click(screen.getByTestId("route-save")); // 第一次：失败
    await screen.findByTestId("route-failed");
    failFirst = false;
    await userEvent.setup().click(screen.getByTestId("route-save")); // 重试
    await waitFor(() => expect(screen.getByTestId("route-ok")).toHaveTextContent("已保存"));
    // 恰好一个新条目（u2），无 u3 孤儿（拆分 PUT + nextFreeId 的重复 ID 面已移除）
    expect(Object.keys(store.profiles.profiles).sort()).toEqual(["u1", "u2"]);
    expect(Object.keys(store.bindings.bindings).sort()).toEqual(["u1", "u2"]);
  });

  it("T3-D 编辑既有条目：一次 PUT /admin/config（双域同 expected），不再拆分双 PUT", async () => {
    const store = makeStore();
    const f = stubFetch(store);
    vi.stubGlobal("fetch", f);
    renderPage();
    await screen.findByTestId("route-list");
    await userEvent.setup().click(screen.getByTestId("route-edit-u1"));
    await userEvent.setup().type(screen.getByTestId("route-models"), ", demo-model-2");
    await userEvent.setup().click(screen.getByTestId("route-save"));
    await waitFor(() => expect(screen.getByTestId("route-ok")).toHaveTextContent("已保存"));
    const commits = f.mock.calls.filter(([input, init]) =>
      String(input).includes("/admin/config") && init?.method === "PUT");
    expect(commits).toHaveLength(1);
    const body = JSON.parse(String(commits[0]?.[1]?.body));
    expect(body.expected).toEqual({ profiles: 2, bindings: 1 });
    expect(body.profiles.u1.models).toEqual(["demo-model", "demo-model-2"]);
    expect(body.profiles.u1.key).toBeUndefined(); // 留空 = 保持原值（write-only）
    expect(body.bindings.u1.openai_base_url).toBe("http://127.0.0.1:8007");
    // 拆分双 PUT 不再出现
    expect(f.mock.calls.filter(([input, init]) =>
      init?.method === "PUT" && (String(input).includes("/admin/profiles") || String(input).includes("/admin/bindings")),
    )).toHaveLength(0);
    // store 两域同代前进
    expect(store.profiles.revision).toBe(3);
    expect(store.bindings.revision).toBe(2);
  });
});
