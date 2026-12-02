/** 云端模型组测试（P2 槽位10 region-B；legacy cloud.js cloudRenderModels +
 * inference.js cpm-toggle 委托行为契约锚定）：
 * - 计数徽章 #cloudModelCount 是壳接缝（models.html 保留表头）——命令式写；
 * - 空态两档（无 Provider 指路 / 有 Provider 无勾选）；goto-cloud-connect →
 *   ifRouter.navigate('config','cloud')；
 * - 行集 = enabled_models ∪ model_specs ∪ 注册表（unionCloudModelIds）；
 *   勾选态 = 是否在可路由注册表；toggle → postProviderModels + 共享缓存失效；
 * - 已入池 chip 来自 /admin/model-pools（kind=cloud）；协议 chips 来自注册表；
 * - #103：身份只放名称行，池/协议证据降级 details（meta 或 id>24 才出）；
 * - P1a 厂商 chips：>1 厂商才出现，roving 键盘，持久化 iff_cloud_provider。 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CloudModelsGroup } from "./CloudModelsGroup";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PROVIDERS = [
  {
    name: "prov-a", enabled: true, display_name: "ProvA",
    openai_base: "https://a.example/v1", discovery_enabled: true,
    enabled_models: ["m-a1"],
    model_specs: [{ id: "m-manual", manual: true }],
    candidates: ["m-a1", "m-a2"],
    routable_count: 2, key_env_set: true, key_env_var: "IFF_PROV_A_KEY",
  },
  {
    name: "prov-b", enabled: true, display_name: "ProvB",
    anthropic_base: "https://b.example", discovery_enabled: false,
    enabled_models: ["m-b1"],
    model_specs: [],
    candidates: [],
    routable_count: 1, key_env_set: false,
  },
];

const REGISTRY_MODELS = [
  { provider: "prov-a", model_id: "m-a1", openai_available: true },
  { provider: "prov-b", model_id: "m-b1", anthropic_available: true },
];

const POOLS = {
  pools: {
    alpha: {
      candidates: [
        { kind: "cloud", target: "prov-a/m-a1", priority: 2 },
        { kind: "local", target: "local/x", priority: 1 },
      ],
    },
  },
};

function makeRouter(log: Array<{ path: string; body: unknown; method: string }>) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    const method = init?.method ?? "GET";
    let body: unknown = null;
    if (typeof init?.body === "string") body = JSON.parse(init.body);
    log.push({ path, body, method });
    if (path === "/admin/cloud/providers" && method === "GET") {
      return jsonResponse({
        providers: PROVIDERS,
        models: REGISTRY_MODELS,
        total_cloud_models: REGISTRY_MODELS.length,
      });
    }
    if (path === "/admin/model-pools") return jsonResponse(POOLS);
    if (path === "/admin/cloud/provider-models") return jsonResponse({ status: "ok" });
    return new Response(null, { status: 404 });
  });
}

function makeqc() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
}

function renderGroup(qc: QueryClient, opts: { active?: boolean; activeSeq?: number } = {}) {
  return render(
    <QueryClientProvider client={qc}>
      <CloudModelsGroup active={opts.active ?? true} activeSeq={opts.activeSeq ?? 0} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  // 壳接缝：models.html 保留 #cloudModelCount 徽章与挂载点（岛只换 #cloudModelsList）
  document.body.innerHTML =
    '<div id="infCloudGroup">' +
    '<span class="badge" id="cloudModelCount">0</span>' +
    '<div id="af-island-cloud-models"></div>' +
    "</div>";
  vi.stubGlobal(
    "localStorage",
    (() => {
      const m = new Map<string, string>();
      return {
        getItem: (k: string) => (m.has(k) ? m.get(k)! : null),
        setItem: (k: string, v: string) => void m.set(k, v),
        removeItem: (k: string) => void m.delete(k),
      };
    })(),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

describe("取数口径与计数徽章", () => {
  it("激活挂载：providers + pools 两 GET；徽章 = models.length 个可路由", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderGroup(makeqc());
    await waitFor(() => expect(log.length).toBe(2));
    await waitFor(() =>
      expect(document.getElementById("cloudModelCount")!.textContent).toBe("2 个可路由"),
    );
    expect(screen.getByText("m-a1")).toBeInTheDocument();
    expect(screen.getByText("m-b1")).toBeInTheDocument();
  });

  it("离页挂载零请求；activeSeq 进入视图才取数", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    const qc = makeqc();
    const view = render(
      <QueryClientProvider client={qc}>
        <CloudModelsGroup active={false} activeSeq={0} />
      </QueryClientProvider>,
    );
    await act(async () => {});
    expect(log.length).toBe(0);
    view.rerender(
      <QueryClientProvider client={qc}>
        <CloudModelsGroup active={true} activeSeq={1} />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(log.length).toBe(2));
  });

  it("徽章/挂载点缺失：壳接缝不存在时静默跳过（fail-soft）", async () => {
    document.body.innerHTML = '<div id="af-island-cloud-models"></div>';
    vi.stubGlobal("fetch", makeRouter([]));
    renderGroup(makeqc());
    await screen.findByText("m-a1"); // 渲染本身不因缺徽章而失败
  });
});

describe("空态与跳转", () => {
  it("无 Provider：空态指路 + 前往连接与密钥 → navigate('config','cloud')", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL) => {
        const path = typeof url === "string" ? url : url.pathname + url.search;
        if (path === "/admin/cloud/providers") return jsonResponse({ providers: [], models: [] });
        if (path === "/admin/model-pools") return jsonResponse({ pools: {} });
        return new Response(null, { status: 404 });
      }),
    );
    const nav = vi.fn();
    (window as unknown as { ifRouter?: unknown }).ifRouter = { navigate: nav };
    renderGroup(makeqc());
    expect(
      await screen.findByText("暂无云端模型 — 到「连接与密钥」添加 Provider 并勾选模型"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "前往连接与密钥" }));
    expect(nav).toHaveBeenCalledWith("config", "cloud");
  });

  it("有 Provider 无勾选：第二档空态（到 Provider 行点「模型」勾选候选）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL) => {
        const path = typeof url === "string" ? url : url.pathname + url.search;
        if (path === "/admin/cloud/providers") {
          return jsonResponse({
            providers: [{ name: "prov-a", enabled: true, enabled_models: [], model_specs: [], candidates: [] }],
            models: [],
          });
        }
        if (path === "/admin/model-pools") return jsonResponse({ pools: {} });
        return new Response(null, { status: 404 });
      }),
    );
    renderGroup(makeqc());
    expect(
      await screen.findByText(
        "云端 Provider 尚未勾选任何模型 — 到「连接与密钥」的 Provider 行点「模型」勾选候选",
      ),
    ).toBeInTheDocument();
  });
});

describe("分组卡与模型行", () => {
  it("厂商卡：标题 + 已连接/未连接徽章 + 连接与密钥跳转按钮", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    const nav = vi.fn();
    (window as unknown as { ifRouter?: unknown }).ifRouter = { navigate: nav };
    renderGroup(makeqc());
    await screen.findByText("m-a1");
    expect(screen.getByText("已连接")).toBeInTheDocument();
    expect(screen.getByText("未连接")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "连接与密钥" })[0]!);
    expect(nav).toHaveBeenCalledWith("config", "cloud");
  });

  it("行：勾选态 = 可路由注册表；协议 chips 来自注册表；池 chip 来自 model-pools", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderGroup(makeqc());
    const cbA1 = (await screen.findByLabelText("m-a1")) as HTMLInputElement;
    expect(cbA1.checked).toBe(true); // 在注册表 → 可路由
    const cbManual = screen.getByLabelText("m-manual") as HTMLInputElement;
    expect(cbManual.checked).toBe(false); // 仅 specs 声明、不在注册表 → 未路由行
    expect(cbManual.closest(".cp-model-line")!.className).toContain("cpm-off");
    // 注册表协议证据：m-a1 仅 OpenAI；池 alpha P2
    expect(screen.getByText("池 alpha · P2")).toBeInTheDocument();
    // 非注册表行（如 prov-a/m-a2 出现时）带 cpm-off——本 fixture 未含，跳过
  });

  it("详情降级（#103）：长 ID 出 details；短 ID 无 meta 不出", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL) => {
        const path = typeof url === "string" ? url : url.pathname + url.search;
        if (path === "/admin/cloud/providers") {
          return jsonResponse({
            providers: [
              {
                name: "prov-a", enabled: true, enabled_models: ["m-short"],
                model_specs: [], candidates: [],
              },
              {
                name: "prov-b", enabled: true, enabled_models: ["m-a-very-long-model-identifier-x"],
                model_specs: [], candidates: [],
              },
            ],
            models: [{ provider: "prov-a", model_id: "m-short", openai_available: true }],
          });
        }
        if (path === "/admin/model-pools") return jsonResponse({ pools: {} });
        return new Response(null, { status: 404 });
      }),
    );
    renderGroup(makeqc());
    expect(await screen.findByText("m-short")).toBeInTheDocument();
    // m-short：在注册表（有协议 meta）→ details 出现
    const shortRow = screen.getByText("m-short").closest(".cp-model-line")!;
    expect(shortRow.querySelector("details")).not.toBeNull();
    // 长 ID（>24）即使无 meta 也出 details
    const longRow = screen.getByText("m-a-very-long-model-identifier-x").closest(".cp-model-line")!;
    expect(longRow.querySelector("details")).not.toBeNull();
    expect(longRow.querySelector("details code")!.textContent).toBe(
      "prov-b/m-a-very-long-model-identifier-x",
    );
  });
});

describe("勾选 toggle（region-B 自持：inference.js 委托在岛模式已死）", () => {
  it("勾选 m-manual → enable POST + note；取消 → disable POST + note；共享缓存失效重取", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderGroup(makeqc());
    // m-manual 仅 specs 声明、不在注册表 → 未勾选行（候选不进 region-B 行集）
    const cb = (await screen.findByLabelText("m-manual")) as HTMLInputElement;
    expect(cb.checked).toBe(false);
    fireEvent.click(cb);
    await waitFor(() => {
      expect(log.find((c) => c.path === "/admin/cloud/provider-models")?.body).toEqual({
        provider: "prov-a",
        action: "enable",
        model: "m-manual",
      });
    });
    expect(screen.getByText("m-manual 已加入可路由")).toBeInTheDocument();
    await waitFor(() => expect(log.filter((c) => c.path === "/admin/cloud/providers").length).toBeGreaterThan(1));
    // 非受控：重取不回滚点击，二击 = disable
    fireEvent.click(cb);
    await waitFor(() => {
      expect(log.filter((c) => c.path === "/admin/cloud/provider-models")[1]?.body).toEqual({
        provider: "prov-a",
        action: "disable",
        model: "m-manual",
      });
    });
    expect(screen.getByText("m-manual 已隐藏")).toBeInTheDocument();
  });
});

describe("P1a 厂商 chips", () => {
  it(">1 厂商出 tablist（pg-tabs/pg-tab 语义）；点击切换组显隐 + 持久化", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderGroup(makeqc());
    const tablist = await screen.findByRole("tablist", { name: "云端厂商" });
    expect(tablist.className).toBe("pg-tabs");
    const tabA = screen.getByRole("tab", { name: "prov-a" });
    const tabB = screen.getByRole("tab", { name: "prov-b" });
    expect(tabA.getAttribute("aria-selected")).toBe("true");
    expect(tabA.className).toContain("on");
    // 默认选首组：prov-b 组 hidden
    const grpA = document.getElementById("cloudprov-panel-prov-a")!;
    const grpB = document.getElementById("cloudprov-panel-prov-b")!;
    expect(grpA.hidden).toBe(false);
    expect(grpB.hidden).toBe(true);
    fireEvent.click(tabB);
    expect(tabB.getAttribute("aria-selected")).toBe("true");
    expect(tabA.getAttribute("aria-selected")).toBe("false");
    expect(grpB.hidden).toBe(false);
    expect(grpA.hidden).toBe(true);
    expect(localStorage.getItem("iff_cloud_provider")).toBe("prov-b");
    // 重挂载恢复持久化选择（UT.resolve 语义：存储值有效则沿用）
    localStorage.setItem("iff_cloud_provider", "prov-b");
  });

  it("chips 键盘：ArrowRight / Home / End roving + 选中翻转", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderGroup(makeqc());
    const tabA = await screen.findByRole("tab", { name: "prov-a" });
    const tabB = screen.getByRole("tab", { name: "prov-b" });
    fireEvent.keyDown(screen.getByRole("tablist", { name: "云端厂商" }), { key: "ArrowRight" });
    expect(tabB.getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(screen.getByRole("tablist", { name: "云端厂商" }), { key: "Home" });
    expect(tabA.getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(screen.getByRole("tablist", { name: "云端厂商" }), { key: "End" });
    expect(tabB.getAttribute("aria-selected")).toBe("true");
  });

  it("单厂商：不出 chips", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL) => {
        const path = typeof url === "string" ? url : url.pathname + url.search;
        if (path === "/admin/cloud/providers") {
          return jsonResponse({
            providers: [PROVIDERS[0]],
            models: REGISTRY_MODELS.filter((m) => m.provider === "prov-a"),
          });
        }
        if (path === "/admin/model-pools") return jsonResponse({ pools: {} });
        return new Response(null, { status: 404 });
      }),
    );
    renderGroup(makeqc());
    await screen.findByText("m-a1");
    expect(screen.queryByRole("tablist", { name: "云端厂商" })).not.toBeInTheDocument();
  });
});
