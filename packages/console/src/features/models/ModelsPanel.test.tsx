/** 模型工作台面板测试（P2 槽位8；legacy inference.js 836 行行为契约逐一锚定）：
 * - 引擎页内 Tab：固定序 → 未知字母序 → other → 云端恒末位；默认选中 =
 *   固定序首个含运行/休眠的引擎 → 首个存在引擎 → cloud；iff_models_tab
 *   持久化 + 会话内选中态跨重建保持；切 Tab 零取数；
 * - 模型卡：主名 = served_name（内部名进 title）；运行 4 槽/停止 2 槽塌缩；
 *   状态点 ok/warn/中性；Sleep 仅 vllm；场景徽标 default 灰显非 default 琥珀；
 * - 建议启动主色纪律：GPU 空闲时独占组首个停止卡唯一 btn-pri + 建议 徽标；
 * - 在池提示：池 chips + 「在池 N →」跳路由页；无池零池 UI；
 * - 生命周期操作：显式确认弹窗（stop danger）；200 内嵌失败不报成功；
 *   回滚/落点不符强制快照；操作成功 forceRefresh；
 * - 场景弹窗三阶段：选择集（default (= model.yaml) 标签）→ 差异预览
 *   （issues/clamp_notes/重启警告）→ 应用并重启（本地 scenario_active 刷新）；
 * - 云端 tab 切换翻 #infCloudGroup 可见性（壳外节点，命令式 seam）；
 * - 孤儿动作桥：goto-deploy/goto-cloud-connect/cpm-toggle（壳 DOM 由在役
 *   cloud.js 渲染，legacy 委托随 inference.js 退场——岛补委托桥）。 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ModelsPanel } from "./ModelsPanel";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function modelRow(over: Record<string, unknown> = {}) {
  const base = {
    name: "m-vllm", mode: "exclusive", type: "vllm", active: true,
    quantization: "NVFP4", context_window: 128000, served_name: "m-vllm",
  };
  // served_name 跟随最终 name（除非显式覆盖）——覆盖 name 不覆盖 served 会
  // 无意造出 pack 式别名卡（首轮 RED 的 15 连败根因）
  return { ...base, ...over, served_name: over.served_name ?? over.name ?? base.served_name };
}

const SERVICES = {
  "m-vllm": { mode: "exclusive", type: "vllm", port: 8001 },
  "m-cf": { mode: "shared", type: "comfyui", port: 8009 },
};

function snapshot(over: {
  models?: unknown[]; sleep_states?: Record<string, string>;
  status?: Record<string, unknown>;
} = {}) {
  return {
    models: over.models ?? [
      modelRow(),
      modelRow({ name: "m-nf", type: "ninfer", active: false }),
      modelRow({ name: "m-cf", type: "comfyui", mode: "shared", quantization: null }),
    ],
    sleep_states: over.sleep_states ?? {},
    services_info: SERVICES,
    status: over.status ?? { gpu_mode: "idle", scenario_active: { "m-vllm": "mtp" } },
  };
}

type Listener = (p?: unknown) => void;

function stubStore(snap: Record<string, unknown>) {
  const listeners: Record<string, Listener[]> = {};
  const store = {
    get: (k: string) => snap[k],
    set: vi.fn(),
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: vi.fn(() => true),
    forceRefresh: vi.fn(),
  };
  vi.stubGlobal("store", store);
  return { listeners, store };
}

function stubRouter() {
  vi.stubGlobal("ifRouter", { navigate: vi.fn(), parseHash: vi.fn(() => null) });
  return (window as { ifRouter?: { navigate: ReturnType<typeof vi.fn> } }).ifRouter!;
}

type Route = (path: string, init?: RequestInit) => Response | Promise<Response>;

function fetchRouter(route: Route) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function okRouter(pools: unknown = { revision: 1, configured: true, pools: {} }) {
  return fetchRouter((path) => {
    if (path.startsWith("/admin/model-pools")) return jsonResponse(pools);
    if (path.startsWith("/admin/tune/scenarios")) {
      return jsonResponse({ model: "m1", choices: ["default", "mtp"], active: "mtp" });
    }
    if (path.startsWith("/admin/tune/preview")) {
      return jsonResponse({
        model: "m1", preset: "mtp", active_preset: "mtp",
        before: { max_tokens: 4096 }, after: { max_tokens: 8192 },
        changed: { max_tokens: 4096 }, issues: ["❌ 引擎不支持"], clamp_notes: ["收敛到上限"],
      });
    }
    if (path.startsWith("/admin/tune")) return jsonResponse({ status: "applied", active_preset: "mtp" });
    if (path === "/switch" || path === "/stop" || path === "/sleep" || path === "/wake") {
      return jsonResponse({ status: "ok" });
    }
    return new Response(null, { status: 404 });
  });
}

function renderPanel(props: { active?: boolean; activeSeq?: number; refreshSeq?: number } = {}) {
  return render(
    <ModelsPanel
      active={props.active ?? true}
      activeSeq={props.activeSeq ?? 0}
      refreshSeq={props.refreshSeq ?? 0}
    />,
  );
}

const POOL_DEF = {
  revision: 2, configured: true,
  pools: {
    alpha: {
      enabled: true, strategy: "priority_failover", allowed_locations: ["local"],
      accept_declared: false, allow_cross_location: false, max_attempts: 2,
      deadline_ms: 60000, issues: [],
      candidates: [
        { id: "c1", priority: 10, kind: "local", target: "pack-abc", features: [], evidence: {} },
        { id: "c2", priority: null, kind: "cloud", target: "prov/gpt", features: [], evidence: {} },
      ],
    },
  },
};

beforeEach(() => {
  localStorage.clear();
  window.location.hash = "#/models";
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  localStorage.clear();
  window.location.hash = "";
  document.getElementById("infCloudGroup")?.remove();
});

describe("ModelsPanel（P2 槽位8 模型工作台）", () => {
  it("引擎 Tab：固定序 + 未知字母序 + other 恒在云端前；默认选中首个含运行模型的引擎", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore(snapshot({
      models: [
        modelRow(),
        modelRow({ name: "m-nf", type: "ninfer", active: false }),
        modelRow({ name: "m-cf", type: "comfyui", mode: "shared", quantization: null }),
        modelRow({ name: "m-x", type: "marlin", active: false }),
        modelRow({ name: "m-o", type: "", active: false }),
      ],
    }));
    renderPanel();
    // NInfer 只有停止卡 → 默认选中 = vLLM（首个含运行模型的固定序引擎）
    await waitFor(() => expect(screen.getByRole("tab", { name: /vLLM/ }))
      .toHaveAttribute("aria-selected", "true"));
    const names = screen.getAllByRole("tab").map((t) => t.textContent);
    expect(names).toEqual([
      expect.stringContaining("NInfer"),
      expect.stringContaining("vLLM"),
      expect.stringContaining("ComfyUI"),
      expect.stringContaining("Marlin"),
      expect.stringContaining("Other"),
      expect.stringContaining("云端"),
    ]);
  });

  it("模型卡：主名/引擎徽标/状态点/运行 4 槽（端口 uptime 精度 场景）+ Sleep 仅 vllm", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore(snapshot());
    renderPanel();
    await screen.findByText("m-vllm");
    // 运行卡 4 槽
    expect(screen.getByText(":8001")).toBeInTheDocument();
    // 运行卡两张（m-vllm + m-cf）各带 uptime 槽
    expect(screen.getAllByText(/^0m \d+s$/)).toHaveLength(2);
    expect(screen.getAllByText("NVFP4")).toHaveLength(2); // m-vllm 运行卡 + m-nf 停止卡
    expect(screen.getByText("mtp")).toBeInTheDocument(); // 场景徽标（非 default）
    // 端口 dt/dd 对（两张运行卡各一组）
    expect(screen.getAllByText("端口")).toHaveLength(2);
    expect(screen.getAllByText("uptime")).toHaveLength(2);
    // Sleep 仅 vllm 运行卡；ComfyUI 运行卡无 Sleep
    const sleepBtns = screen.getAllByRole("button", { name: /Sleep/ });
    expect(sleepBtns).toHaveLength(1);
    // 停止卡（m-nf）：塌缩 2 槽（模式/精度），无端口/uptime
    expect(screen.getByText("模式")).toBeInTheDocument();
    expect(screen.getAllByText("独占").length).toBeGreaterThan(0);
    // 启动按钮（停止卡——在 NInfer 面板，先切 tab）
    fireEvent.click(screen.getByRole("tab", { name: /NInfer/ }));
    expect(screen.getAllByRole("button", { name: /启动/ }).length).toBeGreaterThan(0);
  });

  it("休眠卡：Wake + Stop、无启动；状态点 warn（sleeping L2）", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore(snapshot({ sleep_states: { "m-vllm": "L2" } }));
    renderPanel();
    await screen.findByText("m-vllm");
    expect(screen.getByRole("button", { name: /Wake/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Stop/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Sleep/ })).not.toBeInTheDocument();
    // m-nf 的 启动 在 NInfer 面板——默认选中 vLLM（ninfer 面板 hidden，
    // getByRole 不见 hidden 内元素）→ 先切到 NInfer tab
    fireEvent.click(screen.getByRole("tab", { name: /NInfer/ }));
    expect(screen.getAllByRole("button", { name: /启动/ })).toHaveLength(1); // 仅 m-nf
  });

  it("建议启动主色纪律：GPU 空闲 → 独占组首个停止卡唯一 btn-pri + 建议 徽标", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore(snapshot({
      models: [
        modelRow({ name: "m-a", type: "vllm", active: false }),
        modelRow({ name: "m-b", type: "vllm", active: false }),
        modelRow({ name: "m-s", type: "ollama", mode: "shared", active: false }),
      ],
      status: { gpu_mode: "idle", scenario_active: {} },
    }));
    renderPanel();
    await screen.findByText("m-a");
    const pri = document.querySelectorAll(".if-card .btn-pri");
    expect(pri).toHaveLength(1);
    expect(pri[0].getAttribute("title")).toBe("GPU 空闲，建议启动");
    expect(screen.getByText("建议")).toBeInTheDocument();
    // GPU 忙 → 无推荐
  });

  it("GPU 非空闲 → 无建议徽标", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore(snapshot({
      models: [modelRow({ active: false })],
      status: { gpu_mode: "exclusive", scenario_active: {} },
    }));
    renderPanel();
    await screen.findByText("m-vllm");
    expect(document.querySelector(".if-card .btn-pri")).toBeNull();
    expect(screen.queryByText("建议")).not.toBeInTheDocument();
  });

  it("served_name 主名 + 内部名 title；在池 chips + 跳路由页；无池零池 UI", async () => {
    vi.stubGlobal("fetch", okRouter(POOL_DEF));
    stubStore(snapshot({
      models: [
        modelRow({ name: "pack-abc", served_name: "served-x" }),
        modelRow({ name: "m-nf", type: "ninfer", active: false }),
      ],
    }));
    const router = stubRouter();
    renderPanel();
    await screen.findByText("served-x");
    expect(screen.getByText("served-x").getAttribute("title")).toBe("pack-abc");
    // 在池 chips（m-vllm 在池 alpha · P10）；云端候选不产生本地 chips
    expect(screen.getByText(/池 alpha · P10/)).toBeInTheDocument();
    const poolBtn = screen.getByRole("button", { name: /在池 1/ });
    fireEvent.click(poolBtn);
    expect(router.navigate).toHaveBeenCalledWith("routing", null);
    // m-nf 无池 → 无池 UI（只有 m-vllm 一处 chips）
    expect(screen.getAllByText(/池 alpha/)).toHaveLength(1);
  });

  it("切 Tab 零取数 + 会话内选中态跨重建保持 + iff_models_tab 持久化", async () => {
    const fetchMock = okRouter();
    vi.stubGlobal("fetch", fetchMock);
    stubStore(snapshot());
    const { rerender } = renderPanel();
    await screen.findByText("m-vllm");
    // 切 Tab 零取数 = 全路由零新增（不只 model-pools——任何隐式重取都算违约）
    const totalAfterLoad = fetchMock.mock.calls.length;
    const poolsAfterLoad = fetchMock.mock.calls.filter(([u]) =>
      String(u).startsWith("/admin/model-pools")).length;
    fireEvent.click(screen.getByRole("tab", { name: /NInfer/ }));
    expect(screen.getByRole("tab", { name: /NInfer/ })).toHaveAttribute("aria-selected", "true");
    expect(localStorage.getItem("iff_models_tab")).toBe("ninfer");
    expect(fetchMock.mock.calls.length).toBe(totalAfterLoad);
    expect(fetchMock.mock.calls.filter(([u]) =>
      String(u).startsWith("/admin/model-pools")).length).toBe(poolsAfterLoad);
    // 快照重渲染（轮询重建）→ 会话选中态保持 + 仍零取数
    rerender(<ModelsPanel active activeSeq={0} refreshSeq={0} />);
    expect(fetchMock.mock.calls.length).toBe(totalAfterLoad);
    expect(screen.getByRole("tab", { name: /NInfer/ })).toHaveAttribute("aria-selected", "true");
  });

  it("uptime 锚定时机 = 进入模型页首渲染（离页挂载不锚定——legacy renderInference 页内跑同款）", async () => {
    const dateSpy = vi.spyOn(Date, "now");
    try {
      dateSpy.mockReturnValue(1_700_000_000_000);
      vi.stubGlobal("fetch", okRouter());
      stubStore(snapshot());
      // 用户在其它视图时岛已挂载；10 分钟后才进入模型页
      const { rerender } = renderPanel({ active: false, activeSeq: 0 });
      await screen.findByText("m-vllm");
      dateSpy.mockReturnValue(1_700_000_000_000 + 600_000);
      rerender(<ModelsPanel active activeSeq={1} refreshSeq={0} />);
      // 锚定于进入时刻 → uptime 从 0 起算（锚定于挂载则会显示 10m 0s）
      await waitFor(() => expect(screen.getAllByText("0m 0s")).toHaveLength(2));
    } finally {
      dateSpy.mockRestore();
    }
  });

  it("存储值命中 → 沿用；云端 tab 翻 #infCloudGroup 可见性（引擎面板随之隐显）", async () => {
    localStorage.setItem("iff_models_tab", "cloud");
    document.body.insertAdjacentHTML(
      "beforeend", '<section id="infCloudGroup">LEGACY-CLOUD</section>');
    vi.stubGlobal("fetch", okRouter());
    stubStore(snapshot());
    renderPanel();
    await screen.findByText("m-vllm");
    expect(screen.getByRole("tab", { name: /云端/ })).toHaveAttribute("aria-selected", "true");
    const cloud = document.getElementById("infCloudGroup")!;
    expect(cloud.hidden).toBe(false);
    // 切回引擎 tab → 云端组隐藏
    fireEvent.click(screen.getByRole("tab", { name: /vLLM/ }));
    expect(cloud.hidden).toBe(true);
    // 引擎面板 section hidden 翻转
    const panel = document.getElementById("modelstab-panel-vllm")!;
    expect(panel.hidden).toBe(false);
    fireEvent.click(screen.getByRole("tab", { name: /云端/ }));
    expect(panel.hidden).toBe(true);
  });

  it("无引擎模型 → 无 Tab 栏，云端组保持可见", async () => {
    document.body.insertAdjacentHTML(
      "beforeend", '<section id="infCloudGroup">LEGACY-CLOUD</section>');
    vi.stubGlobal("fetch", okRouter());
    stubStore(snapshot({ models: [] }));
    renderPanel();
    await waitFor(() => expect(screen.queryByRole("tab")).not.toBeInTheDocument());
    expect(document.getElementById("infCloudGroup")!.hidden).toBe(false);
  });

  it("stop 流：danger 确认弹窗（原文案）→ 取消零请求 → 确定 POST + note + forceRefresh", async () => {
    const fetchMock = vi.fn(async (_u: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        expect(String(init?.body)).toBe(JSON.stringify({ model: "m-vllm" }));
      }
      return jsonResponse({ status: "ok" });
    });
    vi.stubGlobal("fetch", fetchMock);
    const { store } = stubStore(snapshot());
    stubRouter();
    renderPanel();
    await screen.findByText("m-vllm");
    fireEvent.click(screen.getAllByRole("button", { name: /Stop/ })[0]);
    expect(await screen.findByText("将停止 m-vllm，进程立即终止。确定？")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(fetchMock.mock.calls.filter(([u]) => String(u) === "/stop")).toHaveLength(0);
    // 再开 → 确定
    fireEvent.click(screen.getAllByRole("button", { name: /Stop/ })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "确定" }));
    await screen.findByText("m-vllm 已停止");
    expect(store.forceRefresh).toHaveBeenCalled();
    expect(screen.getByRole("status")).toHaveTextContent("m-vllm 已停止");
  });

  it("switch 受管闸拒绝（200 status:error）→ hint + 下一步文案，不刷新；成功路径 forceRefresh", async () => {
    const fetchMock = vi.fn(async (u: string) => {
      if (u === "/switch") {
        return jsonResponse({ status: "error", hint: "GPU 被占用", action: "先停止当前模型" });
      }
      return jsonResponse({ status: "ok" });
    });
    vi.stubGlobal("fetch", fetchMock);
    const { store } = stubStore(snapshot());
    stubRouter();
    renderPanel();
    await screen.findByText("m-vllm");
    // 启动 m-nf（switch）——在 NInfer 面板，先切 tab（hidden 内按钮不可达）
    fireEvent.click(screen.getByRole("tab", { name: /NInfer/ }));
    fireEvent.click(screen.getAllByRole("button", { name: /启动/ })[0]);
    expect(await screen.findByText(/将切换到 m-nf/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "确定" }));
    await screen.findByText("操作失败: GPU 被占用。下一步：先停止当前模型");
    expect(store.forceRefresh).not.toHaveBeenCalled();
    expect(screen.getByRole("status").className).toContain("error");
  });

  it("switch 回滚成功 → 强制快照刷新（refresh:true）", async () => {
    vi.stubGlobal("fetch", vi.fn(async (u: string) => {
      if (u === "/switch") return jsonResponse({ status: "switched", model: "old", rollback: "succeeded" });
      return jsonResponse({ status: "ok" });
    }));
    const { store } = stubStore(snapshot());
    stubRouter();
    renderPanel();
    await screen.findByText("m-vllm");
    fireEvent.click(screen.getByRole("tab", { name: /NInfer/ })); // m-nf 在 NInfer 面板
    fireEvent.click(screen.getAllByRole("button", { name: /启动/ })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "确定" }));
    await screen.findByText("操作失败: 切换到 m-nf 失败，已恢复 old");
    expect(store.forceRefresh).toHaveBeenCalled();
  });

  it("stop 200 内嵌 status:error → 不报成功", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ status: "error", message: "未在运行" })));
    stubStore(snapshot());
    stubRouter();
    renderPanel();
    await screen.findByText("m-vllm");
    fireEvent.click(screen.getAllByRole("button", { name: /Stop/ })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "确定" }));
    await screen.findByText("操作失败: 未在运行");
  });

  it("场景弹窗三阶段：选择集 → 差异预览（issues/clamp/警告）→ 应用（本地徽标刷新 + forceRefresh + 关闭）", async () => {
    const fetchMock = okRouter(POOL_DEF);
    vi.stubGlobal("fetch", fetchMock);
    const { store } = stubStore(snapshot());
    stubRouter();
    renderPanel();
    await screen.findByText("m-vllm");
    fireEvent.click(screen.getAllByRole("button", { name: /场景/ })[0]);
    expect(await screen.findByText("场景预设 · m-vllm")).toBeInTheDocument();
    // 阶段 1：选择集 + default 标签 + active 预选
    const sel = screen.getByRole("combobox") as HTMLSelectElement;
    await waitFor(() => expect(sel).not.toBeDisabled());
    expect(sel.value).toBe("mtp");
    const optionTexts = Array.from(sel.options).map((o) => o.textContent);
    expect(optionTexts).toEqual(["default (= model.yaml)", "mtp"]);
    // 阶段 2：预览
    fireEvent.click(screen.getByRole("button", { name: /预览差异/ }));
    expect(await screen.findByText("max_tokens")).toBeInTheDocument();
    expect(screen.getByText(/4096 → 8192/)).toBeInTheDocument();
    expect(screen.getByText(/❌ 引擎不支持/)).toBeInTheDocument();
    expect(screen.getByText(/⚙ 收敛到上限/)).toBeInTheDocument();
    expect(screen.getByText(/应用将重启 m-vllm（NInfer 约 3-6s）/)).toBeInTheDocument();
    // 阶段 3：应用
    fireEvent.click(screen.getByRole("button", { name: /应用并重启/ }));
    await screen.findByText("m-vllm 场景 mtp 已应用并重启");
    expect(store.set).toHaveBeenCalled();
    expect(store.forceRefresh).toHaveBeenCalled();
    expect(screen.queryByText("场景预设 · m-vllm")).not.toBeInTheDocument();
  });

  it("场景选择集失败 → 错误 note + 弹窗关闭", async () => {
    vi.stubGlobal("fetch", vi.fn(async (u: string) => {
      if (String(u).startsWith("/admin/tune/scenarios")) {
        return jsonResponse({ error: "unknown model: m-vllm" }, 404);
      }
      return jsonResponse({ revision: 1, configured: true, pools: {} });
    }));
    stubStore(snapshot());
    stubRouter();
    renderPanel();
    await screen.findByText("m-vllm");
    fireEvent.click(screen.getAllByRole("button", { name: /场景/ })[0]);
    await screen.findByText("获取场景列表失败: unknown model: m-vllm");
    expect(screen.queryByText("场景预设 · m-vllm")).not.toBeInTheDocument();
  });

  it("孤儿动作桥：goto-deploy → navigate('config','packs') + 折叠段展开 + 滚动", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore(snapshot());
    const router = stubRouter();
    document.body.insertAdjacentHTML("beforeend", `
      <section id="tab-inference">
        <button data-action="goto-deploy">前往部署</button>
        <details class="pack-ext-details"><summary>s</summary>
          <section id="deploySection"></section></details>
      </section>`);
    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy;
    renderPanel();
    await screen.findByText("m-vllm");
    fireEvent.click(document.querySelector('[data-action="goto-deploy"]')!);
    await waitFor(() => expect(scrollSpy).toHaveBeenCalled());
    expect(router.navigate).toHaveBeenCalledWith("config", "packs");
    expect((document.querySelector(".pack-ext-details") as HTMLDetailsElement).open).toBe(true);
    document.getElementById("tab-inference")?.remove();
  });

  it("孤儿动作桥：cpm-toggle 只认 checkbox 自身 click（label 双触发守卫）", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore(snapshot());
    stubRouter();
    const doCpmToggle = vi.fn();
    vi.stubGlobal("doCpmToggle", doCpmToggle);
    document.body.insertAdjacentHTML("beforeend", `
      <section id="tab-inference">
        <label data-action="cpm-toggle" data-provider="prov" data-model="gpt-x">
          <input type="checkbox" checked /><span>gpt-x 文本</span>
        </label>
      </section>`);
    renderPanel();
    await screen.findByText("m-vllm");
    // label 文本 click → 浏览器/jsdom 都会转发一次 checkbox click（守卫只认
    // target=checkbox 的事件）→ 恰一次触发、绝不双触发（E 终审 Important 契约）
    fireEvent.click(screen.getByText("gpt-x 文本"));
    expect(doCpmToggle).toHaveBeenCalledTimes(1);
    expect(doCpmToggle.mock.calls[0]?.slice(0, 2)).toEqual(["prov", "gpt-x"]);
    // 直接点 checkbox 自身 → 合法独立第二次触发
    fireEvent.click(document.querySelector('#tab-inference input[type="checkbox"]')!);
    expect(doCpmToggle).toHaveBeenCalledTimes(2);
    expect(doCpmToggle.mock.calls[1]?.slice(0, 2)).toEqual(["prov", "gpt-x"]);
    // checked 值不钉死：jsdom 激活行为后置（读旧值）vs 浏览器 pre-click 激活
    // （读新值）——legacy 语义本就是「事件时刻的 checked」，属环境差异非契约
    document.getElementById("tab-inference")?.remove();
  });

  it("sync_meta 触发快照重渲染（休眠状态变化翻转操作按钮）；离页 gate 不重渲染", async () => {
    const snap = snapshot() as Record<string, unknown>;
    const { listeners } = stubStore(snap);
    vi.stubGlobal("fetch", okRouter());
    stubRouter();
    renderPanel();
    await screen.findByText("m-vllm");
    expect(screen.queryByRole("button", { name: /Wake/ })).not.toBeInTheDocument();
    // 快照变化 + sync_meta → Wake 出现
    snap.sleep_states = { "m-vllm": "L2" };
    act(() => { listeners.sync_meta?.[0]?.(); });
    expect(await screen.findByRole("button", { name: /Wake/ })).toBeInTheDocument();
  });

  it("refreshSeq 强刷 → 池索引重取；active=false 时 sync_meta 不重取", async () => {
    const fetchMock = okRouter(POOL_DEF);
    vi.stubGlobal("fetch", fetchMock);
    const { listeners, store } = stubStore(snapshot());
    store.isGroupActive = vi.fn(() => false);
    stubRouter();
    const { rerender } = renderPanel({ active: false });
    await waitFor(() => expect(fetchMock).toHaveBeenCalled()); // 初始 pool 取数（active=false 也取——岛挂载即取一次）
    const poolsCalls = () => fetchMock.mock.calls.filter(([u]) =>
      String(u).startsWith("/admin/model-pools")).length;
    const before = poolsCalls();
    // 离页 sync_meta → 不重取池（gate 在 sync_meta 重渲染，pool 取数只在 enter/refresh）
    act(() => { listeners.sync_meta?.[0]?.(); });
    expect(poolsCalls()).toBe(before);
    // refreshSeq++ → 重取
    rerender(<ModelsPanel active={false} activeSeq={0} refreshSeq={1} />);
    await waitFor(() => expect(poolsCalls()).toBe(before + 1));
  });
});
